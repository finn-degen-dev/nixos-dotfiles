#!/usr/bin/env python3
"""Modular Pan-European Deal Hunter Engine (parallel platforms + rate-limit backoff + batched background Gemini)."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import fcntl
import json
import os
import random
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus, urljoin

import httpx
from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ai_verify import (  # noqa: E402
    DEFAULT_GEMINI_MODELS,
    load_gemini_keys,
    verify_deals_batch_with_gemini,
)
from common import (  # noqa: E402
    HuntProfile,
    Listing,
    PlatformStatus,
    RateLimitError,
    STATE_DIR,
    XDG_CONFIG,
    XDG_DATA,
    clean_url,
    clear_rate_limit,
    extract_any_price_from_dict,
    get_cooldown_remaining,
    parse_price,
    parse_retry_after,
    record_rate_limit,
)
from ebay_email import fetch_ebay_email  # noqa: E402
from profiles import discover_profiles, load_profile  # noqa: E402


HARD_JUNK_REASON_TOKENS = (
    "wanted",
    "reserved",
    "pickup only",
    "repair / mod",
    "non-gaming appliance",
    "third-party",
    "accessory",
    "wrong model",
    "liquid damage",
    "multi-option",
    "empty box",
    "standalone",
    "manual/book",
    "loose spare",
    "non-nikon-1",
    "missing lightspeed",
    "over threshold",
)

BOT_MARKERS = (
    "validatecaptcha",
    "just a moment...",
    "cf-browser-verification",
    "zu viele anfragen",
    "too many requests",
    "verify you are human",
    "api-services-support@amazon",
)


def _check_rate_limit_response(platform: str, resp: httpx.Response) -> None:
    if resp.status_code in (429, 403, 503):
        ra = parse_retry_after(resp)
        raise RateLimitError(f"HTTP {resp.status_code}", retry_after=ra)
    body_low = resp.text[:8000].lower()
    if any(marker in body_low for marker in BOT_MARKERS):
        raise RateLimitError(f"{platform} bot check / rate limit")


def _fmt_wait(seconds: float) -> str:
    mins = max(1, int(round(seconds / 60.0)))
    return f"{mins}m"


# ---------------------------------------------------------------------------
# Secrets & Config Loader
# ---------------------------------------------------------------------------


def load_secrets() -> dict[str, str]:
    secrets: dict[str, str] = {}

    for env_path in (
        XDG_CONFIG / "ntfy" / "sops.env",
        XDG_CONFIG / "deal-hunter.env",
        XDG_CONFIG / "nikon-deals.env",
        Path(".env"),
    ):
        if env_path.is_file():
            for line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                secrets.setdefault(k.strip(), v.strip().strip('"').strip("'"))

    mcp_candidates = [
        Path.home() / ".gemini/config/mcp_config.json",
        Path.home() / ".gemini/antigravity-cli/mcp_config.json",
        Path.home() / ".gemini/antigravity/mcp_config.json",
        XDG_CONFIG / "antigravity/mcp_config.json",
        XDG_CONFIG / "deals-mcp.json",
        Path(".agents/mcp_config.json"),
    ]

    for mcp_cfg in mcp_candidates:
        if not mcp_cfg.is_file():
            continue
        try:
            data = json.loads(mcp_cfg.read_text(encoding="utf-8"))
        except Exception:
            continue

        servers = data.get("mcpServers", {})
        if not isinstance(servers, dict):
            continue

        for name, cfg in servers.items():
            if not isinstance(cfg, dict):
                continue
            name_low = name.lower()
            url = str(cfg.get("serverUrl") or cfg.get("url") or cfg.get("httpUrl") or "")
            url_low = url.lower()
            headers = {
                str(k).lower(): str(v)
                for k, v in (cfg.get("headers") or {}).items()
                if isinstance(cfg.get("headers"), dict)
            }
            env = cfg.get("env") if isinstance(cfg.get("env"), dict) else {}

            if "serpapi" in name_low or "serpapi" in url_low:
                m = re.search(r"mcp\.serpapi\.com/([^/?#]+)", url) or re.search(r"[?&]api_key=([^&#]+)", url)
                if m and not m.group(1).startswith("YOUR_"):
                    secrets.setdefault("SERPAPI_API_KEY", m.group(1))
                auth = headers.get("authorization", "")
                if auth.lower().startswith("bearer "):
                    tok = auth.split(" ", 1)[1].strip()
                    if tok and not tok.startswith("YOUR_"):
                        secrets.setdefault("SERPAPI_API_KEY", tok)
                if env.get("SERPAPI_API_KEY"):
                    secrets.setdefault("SERPAPI_API_KEY", str(env["SERPAPI_API_KEY"]).strip())

            if "apify" in name_low or "apify" in url_low:
                auth = headers.get("authorization", "")
                if auth.lower().startswith("bearer "):
                    tok = auth.split(" ", 1)[1].strip()
                    if tok and not tok.startswith("YOUR_"):
                        secrets.setdefault("APIFY_TOKEN", tok)
                m = re.search(r"[?&]token=([^&#]+)", url)
                if m and not m.group(1).startswith("YOUR_"):
                    secrets.setdefault("APIFY_TOKEN", m.group(1))
                if env.get("APIFY_TOKEN"):
                    secrets.setdefault("APIFY_TOKEN", str(env["APIFY_TOKEN"]).strip())

    for key in (
        "SERPAPI_API_KEY",
        "APIFY_TOKEN",
        "NTFY_URL",
        "NTFY_TOKEN",
        "DISCORD_WEBHOOK_URL",
        "TELEGRAM_BOT_TOKEN",
        "TELEGRAM_CHAT_ID",
        "EBAY_IMAP_USER",
        "EBAY_IMAP_PASSWORD",
        "EBAY_IMAP_HOST",
        "EBAY_IMAP_LABEL",
        "EBAY_IMAP_SENDER",
        "GMAIL_ADDRESS",
        "GMAIL_APP_PASSWORD",
    ):
        if os.environ.get(key):
            secrets[key] = os.environ[key].strip()

    if secrets.get("NTFY_URL") and not secrets["NTFY_URL"].startswith(("http://", "https://")):
        secrets["NTFY_URL"] = "https://ntfy.sh/" + secrets["NTFY_URL"].lstrip("/")

    return secrets


# ---------------------------------------------------------------------------
# SQLite State & Price-Drop Tracking
# ---------------------------------------------------------------------------


def _hydrate_listing_from_row(
    profile: HuntProfile,
    canonical_key: str,
    platform: str,
    title: str,
    url: str,
    last_price: float | None,
    matched_cat: str | None,
    is_new: bool,
) -> Listing:
    listing_id = canonical_key.split(":", 1)[1] if ":" in canonical_key else canonical_key
    price_val = float(last_price or 0.0)
    item = Listing(
        platform=platform,
        listing_id=listing_id,
        title=title,
        price_eur=price_val,
        shipping_eur=0.0,
        url=url,
        matched_category=matched_cat or "",
        total_eur=price_val,
        is_new=is_new,
    )
    probe = Listing(
        platform=platform,
        listing_id=listing_id,
        title=title,
        price_eur=price_val,
        shipping_eur=0.0,
        url=url,
    )
    profile.classify(probe)
    if probe.threshold_eur > 0:
        item.threshold_eur = probe.threshold_eur
        item.discount_pct = probe.discount_pct
        item.is_fixer_pick = probe.is_fixer_pick
        item.notes = list(probe.notes)
        if not item.matched_category and probe.matched_category:
            item.matched_category = probe.matched_category
    return item


class SeenDB:
    def __init__(self, path: Path, min_drop_eur: float = 3.0) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.min_drop_eur = min_drop_eur
        self.conn = sqlite3.connect(path, timeout=10.0)
        try:
            self.conn.execute("PRAGMA journal_mode=WAL")
            # Reduce flash wear on eMMC while remaining crash-safe under WAL
            self.conn.execute("PRAGMA synchronous=NORMAL")
            self.conn.execute("PRAGMA temp_store=MEMORY")
            self.conn.execute("PRAGMA busy_timeout=5000")
        except sqlite3.Error:
            pass
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS listings (
                canonical_key TEXT PRIMARY KEY,
                platform TEXT NOT NULL,
                title TEXT NOT NULL,
                url TEXT NOT NULL,
                first_seen TEXT NOT NULL,
                last_seen TEXT NOT NULL,
                last_price_eur REAL,
                lowest_price_eur REAL,
                matched_category TEXT,
                was_bargain INTEGER DEFAULT 0
            )
            """
        )
        existing_cols = {row[1] for row in self.conn.execute("PRAGMA table_info(listings)").fetchall()}
        for col, col_type in (
            ("ai_score", "INTEGER"),
            ("ai_confirmed", "INTEGER"),
            ("ai_verdict", "TEXT"),
            ("ai_reason", "TEXT"),
            ("ai_model", "TEXT"),
            ("ai_notify", "INTEGER DEFAULT 0"),
            ("ai_attempts", "INTEGER DEFAULT 0"),
        ):
            if col not in existing_cols:
                self.conn.execute(f"ALTER TABLE listings ADD COLUMN {col} {col_type}")
        self.conn.commit()

    def commit(self) -> None:
        self.conn.commit()

    def prune_hard_junk(self, profile: HuntProfile) -> int:
        """Clear previously saved bargain rows that now fail hard junk rules or tightened thresholds."""
        rows = self.conn.execute(
            """
            SELECT canonical_key, platform, title, url, last_price_eur, matched_category, ai_confirmed
            FROM listings
            WHERE was_bargain = 1 AND (ai_confirmed IS NULL OR ai_confirmed = 1)
            """
        ).fetchall()
        pruned_keys: list[tuple[str]] = []
        for canonical_key, platform, title, url, last_price, matched_cat, ai_confirmed in rows:
            lid = canonical_key.split(":", 1)[1] if ":" in canonical_key else canonical_key
            has_price = last_price is not None and float(last_price) > 0
            probe = Listing(
                platform=platform,
                listing_id=lid,
                title=title or "",
                price_eur=float(last_price) if has_price else 10.0,
                shipping_eur=0.0,
                url=url or "",
            )
            ok, reason = profile.classify(probe)
            if ok:
                continue
            low_reason = reason.lower()
            if "over threshold" in low_reason:
                if not has_price or ai_confirmed == 1:
                    continue
                # Avoid pruning bargains whose category matched using description text not stored in SQLite
                if matched_cat and probe.matched_category != matched_cat:
                    continue
            if any(tok in low_reason for tok in HARD_JUNK_REASON_TOKENS):
                pruned_keys.append((canonical_key,))
        if pruned_keys:
            self.conn.executemany(
                "UPDATE listings SET was_bargain = 0, ai_notify = 0 WHERE canonical_key = ?",
                pruned_keys,
            )
            self.conn.commit()
        return len(pruned_keys)

    def record_and_check_new(
        self,
        item: Listing,
        is_bargain: bool,
        *,
        queue_ai_notify: bool = False,
        commit: bool = True,
        last_seen_interval_s: int = 3600,
    ) -> tuple[bool, float]:
        now_dt = datetime.now(timezone.utc)
        now = now_dt.isoformat()
        row = self.conn.execute(
            """
            SELECT last_seen, last_price_eur, lowest_price_eur, matched_category,
                   was_bargain, ai_score, ai_confirmed, ai_verdict, ai_reason, ai_model, ai_notify
            FROM listings WHERE canonical_key = ?
            """,
            (item.canonical_key,),
        ).fetchone()

        price_now = item.total_eur if item.total_eur else (item.price_eur or 0.0)
        if row is None:
            self.conn.execute(
                """
                INSERT INTO listings
                (canonical_key, platform, title, url, first_seen, last_seen,
                 last_price_eur, lowest_price_eur, matched_category, was_bargain, ai_notify, ai_attempts)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                """,
                (
                    item.canonical_key,
                    item.platform,
                    item.title,
                    item.url,
                    now,
                    now,
                    price_now,
                    price_now,
                    item.matched_category,
                    1 if is_bargain else 0,
                    1 if (is_bargain and queue_ai_notify) else 0,
                ),
            )
            if commit:
                self.conn.commit()
            return (is_bargain, 0.0)

        (
            prev_last_seen,
            prev_last_price,
            prev_lowest,
            prev_cat,
            prev_was_bargain,
            ai_score,
            ai_confirmed,
            ai_verdict,
            ai_reason,
            ai_model,
            prev_notify,
        ) = row
        drop = 0.0
        if prev_lowest is not None and price_now > 0 and (prev_lowest - price_now) >= self.min_drop_eur:
            drop = round(prev_lowest - price_now, 2)
        new_lowest = min(prev_lowest, price_now) if prev_lowest is not None and price_now > 0 else price_now

        is_drop = drop >= self.min_drop_eur
        if ai_score is not None and not is_drop:
            item.ai_score = int(ai_score)
            item.ai_confirmed = None if ai_confirmed is None else bool(ai_confirmed)
            item.ai_verdict = str(ai_verdict or "")
            item.ai_reason = str(ai_reason or "")
            item.ai_model = str(ai_model or "")

        already_verified = ai_score is not None and not is_drop
        already_dismissed = ai_confirmed == 0 and not is_drop
        should_alert = is_bargain and not already_dismissed and not already_verified and (not prev_was_bargain or is_drop)

        if not is_bargain:
            new_notify = 0
        elif should_alert and queue_ai_notify:
            new_notify = 1
        else:
            new_notify = int(prev_notify or 0)

        # Skip redundant eMMC writes for unchanged listings refreshed within last_seen_interval_s
        if not is_drop:
            stale_last_seen = True
            if prev_last_seen:
                try:
                    prev_dt = datetime.fromisoformat(str(prev_last_seen).replace("Z", "+00:00"))
                    if prev_dt.tzinfo is None:
                        prev_dt = prev_dt.replace(tzinfo=timezone.utc)
                    stale_last_seen = (now_dt - prev_dt).total_seconds() >= last_seen_interval_s
                except Exception:
                    stale_last_seen = True
            same_price = (
                prev_last_price is not None
                and prev_lowest is not None
                and abs(float(prev_last_price) - price_now) < 0.01
                and abs(float(prev_lowest) - new_lowest) < 0.01
            )
            same_cat = (not item.matched_category) or (item.matched_category == (prev_cat or ""))
            same_bargain = int(bool(prev_was_bargain)) == (1 if is_bargain else 0)
            same_notify = int(prev_notify or 0) == new_notify
            if not stale_last_seen and same_price and same_cat and same_bargain and same_notify:
                return (should_alert, drop)

        if is_bargain and is_drop:
            self.conn.execute(
                """
                UPDATE listings
                SET last_seen = ?, last_price_eur = ?, lowest_price_eur = ?,
                    matched_category = COALESCE(NULLIF(?, ''), matched_category),
                    was_bargain = 1,
                    ai_score = NULL, ai_confirmed = NULL, ai_verdict = NULL,
                    ai_reason = NULL, ai_model = NULL,
                    ai_notify = ?, ai_attempts = 0
                WHERE canonical_key = ?
                """,
                (
                    now,
                    price_now,
                    new_lowest,
                    item.matched_category,
                    new_notify,
                    item.canonical_key,
                ),
            )
        else:
            self.conn.execute(
                """
                UPDATE listings
                SET last_seen = ?, last_price_eur = ?, lowest_price_eur = ?,
                    matched_category = COALESCE(NULLIF(?, ''), matched_category),
                    was_bargain = ?, ai_notify = ?
                WHERE canonical_key = ?
                """,
                (
                    now,
                    price_now,
                    new_lowest,
                    item.matched_category,
                    1 if is_bargain else 0,
                    new_notify,
                    item.canonical_key,
                ),
            )
        if commit:
            self.conn.commit()
        return (should_alert, drop)

    def get_notify_pending_bargains(self, profile: HuntProfile, limit: int) -> list[Listing]:
        if limit <= 0:
            return []
        rows = self.conn.execute(
            """
            SELECT canonical_key, platform, title, url, last_price_eur, matched_category
            FROM listings
            WHERE was_bargain = 1 AND ai_notify = 1
            ORDER BY first_seen DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [
            _hydrate_listing_from_row(profile, ck, plat, title, url, lp, mc, is_new=True)
            for ck, plat, title, url, lp, mc in rows
        ]

    def get_unverified_bargains(
        self,
        profile: HuntProfile,
        limit: int,
        exclude_keys: set[str],
        max_age_hours: int = 72,
        max_attempts: int = 3,
    ) -> list[Listing]:
        if limit <= 0:
            return []
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=max_age_hours)).isoformat()
        rows = self.conn.execute(
            """
            SELECT canonical_key, platform, title, url, last_price_eur, matched_category
            FROM listings
            WHERE was_bargain = 1 AND ai_score IS NULL
              AND (ai_confirmed IS NULL OR ai_confirmed = 1)
              AND COALESCE(ai_attempts, 0) < ?
              AND first_seen >= ?
            ORDER BY first_seen DESC
            LIMIT ?
            """,
            (max_attempts, cutoff, limit + len(exclude_keys)),
        ).fetchall()
        out: list[Listing] = []
        for ck, plat, title, url, lp, mc in rows:
            if ck in exclude_keys:
                continue
            out.append(_hydrate_listing_from_row(profile, ck, plat, title, url, lp, mc, is_new=False))
            if len(out) >= limit:
                break
        return out

    def update_ai_result(self, item: Listing, *, clear_notify: bool = False, inc_attempts: bool = True) -> None:
        notify_sql = ", ai_notify = 0" if clear_notify else ""
        att_sql = ", ai_attempts = COALESCE(ai_attempts, 0) + 1" if inc_attempts else ""
        self.conn.execute(
            f"""
            UPDATE listings
            SET ai_score = ?, ai_confirmed = ?, ai_verdict = ?, ai_reason = ?, ai_model = ?
                {notify_sql}{att_sql}
            WHERE canonical_key = ?
            """,
            (
                item.ai_score,
                None if item.ai_confirmed is None else (1 if item.ai_confirmed else 0),
                item.ai_verdict,
                item.ai_reason,
                item.ai_model,
                item.canonical_key,
            ),
        )
        self.conn.commit()

    def bump_ai_attempt(self, canonical_key: str, *, clear_notify: bool = False) -> None:
        notify_sql = ", ai_notify = 0" if clear_notify else ""
        self.conn.execute(
            f"""
            UPDATE listings
            SET ai_attempts = COALESCE(ai_attempts, 0) + 1 {notify_sql}
            WHERE canonical_key = ?
            """,
            (canonical_key,),
        )
        self.conn.commit()

    def count_unverified_bargains(self, max_attempts: int = 3, max_age_hours: int = 72) -> int:
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=max_age_hours)).isoformat()
        row = self.conn.execute(
            """
            SELECT COUNT(*) FROM listings
            WHERE was_bargain = 1 AND ai_score IS NULL
              AND (ai_confirmed IS NULL OR ai_confirmed = 1)
              AND (ai_notify = 1 OR (COALESCE(ai_attempts, 0) < ? AND first_seen >= ?))
            """,
            (max_attempts, cutoff),
        ).fetchone()
        return int(row[0] if row else 0)

    def close(self) -> None:
        self.conn.close()


# ---------------------------------------------------------------------------
# 1. Kleinanzeigen (FREE — Direct HTML first, MCP fallback only on non-429 failure)
# ---------------------------------------------------------------------------


class KleinanzeigenMCPClient:
    def __init__(self) -> None:
        self.proc: subprocess.Popen[str] | None = None
        self._req_id = 0
        self.search_tool_name = "kleinanzeigen_search"
        self.search_props: dict[str, Any] = {}

    def __enter__(self) -> KleinanzeigenMCPClient:
        npx = shutil.which("npx")
        if not npx:
            raise RuntimeError("npx not found in PATH")
        self.proc = subprocess.Popen(
            [npx, "-y", "kleinanzeigen-mcp-v2"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            bufsize=1,
        )
        self._call(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "deal-hunter", "version": "1.0.0"},
            },
        )
        self._notify("notifications/initialized", {})
        tools_res = self._call("tools/list", {})
        for t in tools_res.get("tools", []):
            if t.get("name") == "kleinanzeigen_search" or "search" in t.get("name", ""):
                self.search_tool_name = t["name"]
                self.search_props = t.get("inputSchema", {}).get("properties", {})
                break
        return self

    def __exit__(self, *_: Any) -> None:
        if self.proc:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=3)
            except Exception:
                self.proc.kill()

    def _notify(self, method: str, params: dict[str, Any]) -> None:
        assert self.proc and self.proc.stdin
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": method, "params": params}) + "\n")
        self.proc.stdin.flush()

    def _call(self, method: str, params: dict[str, Any], timeout: float = 35.0) -> dict[str, Any]:
        assert self.proc and self.proc.stdin and self.proc.stdout
        self._req_id += 1
        rid = self._req_id
        self.proc.stdin.write(
            json.dumps({"jsonrpc": "2.0", "id": rid, "method": method, "params": params}) + "\n"
        )
        self.proc.stdin.flush()

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError("kleinanzeigen-mcp-v2 closed stdout unexpectedly")
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            if msg.get("id") == rid:
                if "error" in msg:
                    raise RuntimeError(f"MCP error: {msg['error']}")
                return msg.get("result", {})
        raise TimeoutError(f"MCP call {method} timed out")

    def search(self, query: str, max_price: int, min_price: int = 0) -> list[dict[str, Any]]:
        args: dict[str, Any] = {}
        for key in ("query", "keywords", "q", "search", "searchTerm"):
            if key in self.search_props:
                args[key] = query
                break
        else:
            args["query"] = query

        for key in ("max_price", "maxPrice", "price_max", "priceMax"):
            if key in self.search_props:
                args[key] = max_price
                break

        if min_price > 0:
            for key in ("min_price", "minPrice", "price_min", "priceMin"):
                if key in self.search_props:
                    args[key] = min_price
                    break

        res = self._call("tools/call", {"name": self.search_tool_name, "arguments": args})
        if isinstance(res.get("structuredContent"), dict):
            sc = res["structuredContent"]
            for k in ("items", "listings", "results", "ads"):
                if isinstance(sc.get(k), list):
                    return sc[k]
        for block in res.get("content", []):
            if block.get("type") == "text":
                txt = block.get("text", "").strip()
                try:
                    parsed = json.loads(txt)
                    if isinstance(parsed, list):
                        return parsed
                    if isinstance(parsed, dict):
                        for k in ("items", "listings", "results", "ads"):
                            if isinstance(parsed.get(k), list):
                                return parsed[k]
                except json.JSONDecodeError:
                    pass
        return []


def scrape_kleinanzeigen_html(
    client: httpx.Client,
    query: str,
    max_price: int,
    min_price: int = 0,
) -> list[Listing]:
    slug = quote_plus(query).replace("+", "-")
    price_seg = f"s-preis:{min_price}:{max_price}" if min_price > 0 else f"s-preis::{max_price}"
    url = f"https://www.kleinanzeigen.de/{price_seg}/{slug}/k0"
    headers = {
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:135.0) Gecko/20100101 Firefox/135.0",
        "Accept-Language": "de-DE,de;q=0.9,en;q=0.8",
    }
    resp = client.get(url, headers=headers, timeout=15.0, follow_redirects=True)
    _check_rate_limit_response("kleinanzeigen", resp)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")
    out: list[Listing] = []
    for art in soup.select("article[data-adid], article.aditem"):
        ad_id = str(art.get("data-adid") or "").strip()

        ld: dict[str, Any] = {}
        ld_el = art.select_one('script[type="application/ld+json"]')
        if ld_el and ld_el.string:
            try:
                parsed_ld = json.loads(ld_el.string)
                if isinstance(parsed_ld, dict):
                    ld = parsed_ld
            except json.JSONDecodeError:
                pass

        link_el = art.select_one('h3 a[href*="/s-anzeige/"], a.ellipsis, a[href*="/s-anzeige/"]')
        raw_href = str(art.get("data-href") or (link_el.get("href", "") if link_el else "")).strip()
        if not raw_href:
            continue
        href = urljoin("https://www.kleinanzeigen.de", raw_href)

        title_raw = str(ld.get("title") or (link_el.get_text(" ", strip=True) if link_el else "")).strip()
        title = re.sub(r"\s+", " ", title_raw)
        if not title:
            continue

        price_el = art.select_one(".aditem-main--middle--price-shipping--price, p.text-title3")
        raw_p = price_el.get_text(" ", strip=True) if price_el else ""
        if not raw_p:
            for p_tag in art.select("p"):
                txt = p_tag.get_text(" ", strip=True)
                if "€" in txt or re.match(r"^(vb|zu verschenken|gratis)\b", txt, re.I):
                    raw_p = txt
                    break
        price_val, cur = parse_price(raw_p)

        desc_raw = str(ld.get("description") or "").strip()
        if not desc_raw:
            desc_el = art.select_one(".aditem-main--middle--description, p.text-onSurfaceSubdued")
            desc_raw = desc_el.get_text(" ", strip=True) if desc_el else ""
        desc = re.sub(r"\s+", " ", desc_raw)

        loc = "DE"
        loc_svg = art.select_one('svg[data-title="locationOutline"]')
        if loc_svg and loc_svg.parent:
            loc = loc_svg.parent.get_text(" ", strip=True) or "DE"
        else:
            loc_el = art.select_one(".aditem-main--top--left")
            if loc_el:
                loc = loc_el.get_text(" ", strip=True) or "DE"

        posted = ""
        cal_svg = art.select_one('svg[data-title="calendarOutline"]')
        if cal_svg and cal_svg.parent:
            posted = cal_svg.parent.get_text(" ", strip=True)

        out.append(
            Listing(
                platform="kleinanzeigen",
                listing_id=ad_id,
                title=title,
                price_eur=price_val,
                shipping_eur=None,
                url=href,
                location=loc,
                country="DE",
                description=desc,
                currency=cur,
                raw_price=raw_p,
                posted_at=posted,
                is_make_offer=("vb" in raw_p.lower() and price_val is None),
            )
        )
    return out


def fetch_kleinanzeigen(
    queries: list[tuple[str, int]],
    min_price: int = 0,
    debug: bool = False,
) -> tuple[list[Listing], str, bool]:
    results: list[Listing] = []
    seen_ids: set[str] = set()
    rate_limited = False
    rl_note = ""

    with httpx.Client(follow_redirects=True) as client:
        for idx, (q, max_p) in enumerate(queries):
            try:
                for item in scrape_kleinanzeigen_html(client, q, max_price=max_p, min_price=min_price):
                    if item.canonical_key not in seen_ids:
                        seen_ids.add(item.canonical_key)
                        results.append(item)
            except RateLimitError as rl:
                wait_s = record_rate_limit("kleinanzeigen", rl.reason, retry_after=rl.retry_after)
                rate_limited = True
                rl_note = f"paused {_fmt_wait(wait_s)} ({rl.reason})"
                break
            except Exception as exc:
                if debug:
                    print(f"[html:{q}] error: {exc}", file=sys.stderr)
            if idx + 1 < len(queries):
                time.sleep(random.uniform(0.55, 0.95))

    if results or rate_limited:
        detail = f"html-direct (free, {len(queries)}q)"
        if rl_note:
            detail += f" [{rl_note}]"
        return results, detail, rate_limited

    # Only fall back to MCP when HTML returned 0 hits without rate-limiting
    try:
        with KleinanzeigenMCPClient() as mcp:
            for q, max_p in queries:
                try:
                    rows = mcp.search(q, max_price=max_p, min_price=min_price)
                except Exception as exc:
                    if debug:
                        print(f"[mcp:{q}] error: {exc}", file=sys.stderr)
                    continue
                for r in rows:
                    ad_id = str(r.get("id") or r.get("ad_id") or r.get("adId") or "")
                    url = str(r.get("url") or r.get("link") or "")
                    if url and not url.startswith("http"):
                        url = urljoin("https://www.kleinanzeigen.de", url)
                    key = ad_id or url
                    if not key or key in seen_ids:
                        continue
                    seen_ids.add(key)
                    p_val, cur, raw_p = extract_any_price_from_dict(r)
                    ship_val = None
                    if r.get("shipping_price") is not None:
                        ship_val, _ = parse_price(r.get("shipping_price"))
                    results.append(
                        Listing(
                            platform="kleinanzeigen",
                            listing_id=ad_id,
                            title=str(r.get("title") or ""),
                            price_eur=p_val,
                            shipping_eur=ship_val,
                            url=url,
                            location=str(r.get("location") or r.get("city") or "DE"),
                            country="DE",
                            description=str(r.get("description") or r.get("snippet") or ""),
                            currency=cur,
                            raw_price=raw_p,
                            is_make_offer=("vb" in raw_p.lower() and p_val is None),
                        )
                    )
        return results, f"mcp fallback (free, {len(queries)}q)", False
    except Exception as exc:
        if debug:
            print(f"[mcp fallback] error: {exc}", file=sys.stderr)
        return results, f"html-direct (0 hits, {len(queries)}q)", False


# ---------------------------------------------------------------------------
# 2. Willhaben.at (FREE — Direct __NEXT_DATA__ JSON)
# ---------------------------------------------------------------------------


def _find_adverts(obj: Any) -> list[dict[str, Any]]:
    if isinstance(obj, dict):
        if "advertSummary" in obj and isinstance(obj["advertSummary"], list):
            return obj["advertSummary"]
        for v in obj.values():
            found = _find_adverts(v)
            if found:
                return found
    elif isinstance(obj, list):
        for v in obj:
            found = _find_adverts(v)
            if found:
                return found
    return []


def fetch_willhaben_direct(queries: list[str]) -> tuple[list[Listing], str, bool]:
    headers = {
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:135.0) Gecko/20100101 Firefox/135.0",
        "Accept-Language": "de-AT,de;q=0.9,en;q=0.8",
    }
    results: list[Listing] = []
    seen: set[str] = set()
    rate_limited = False
    rl_note = ""

    with httpx.Client(follow_redirects=True) as client:
        for idx, q in enumerate(queries):
            url = f"https://www.willhaben.at/iad/kaufen-und-verkaufen/marktplatz?keyword={quote_plus(q)}&rows=40"
            try:
                resp = client.get(url, headers=headers, timeout=18.0)
                _check_rate_limit_response("willhaben", resp)
                resp.raise_for_status()
            except RateLimitError as rl:
                wait_s = record_rate_limit("willhaben", rl.reason, retry_after=rl.retry_after)
                rate_limited = True
                rl_note = f"paused {_fmt_wait(wait_s)} ({rl.reason})"
                break
            except Exception:
                continue
            soup = BeautifulSoup(resp.text, "html.parser")
            script = soup.find("script", id="__NEXT_DATA__")
            if not script or not script.string:
                continue
            data = json.loads(script.string)
            for ad in _find_adverts(data):
                ad_id = str(ad.get("id") or "")
                if not ad_id or ad_id in seen:
                    continue
                seen.add(ad_id)
                attrs: dict[str, str] = {}
                for a in (ad.get("attributes") or {}).get("attribute", []):
                    name = a.get("name")
                    vals = a.get("values") or []
                    if name and vals:
                        attrs[name] = str(vals[0])

                seo_url = attrs.get("SEO_URL", "")
                ad_url = (
                    urljoin("https://www.willhaben.at/iad/", seo_url.lstrip("/"))
                    if seo_url
                    else f"https://www.willhaben.at/iad/object?adId={ad_id}"
                )
                raw_p = attrs.get("PRICE/AMOUNT") or attrs.get("PRICE") or attrs.get("PRICE_FOR_DISPLAY") or ""
                p_val, cur = parse_price(raw_p)
                loc = ", ".join(x for x in (attrs.get("LOCATION"), attrs.get("STATE")) if x) or "AT"
                results.append(
                    Listing(
                        platform="willhaben",
                        listing_id=ad_id,
                        title=str(ad.get("description") or attrs.get("HEADING") or ""),
                        price_eur=p_val,
                        shipping_eur=None,
                        url=ad_url,
                        location=loc,
                        country="AT",
                        description=attrs.get("BODY_DYN", ""),
                        currency=cur,
                        raw_price=raw_p,
                    )
                )
            if idx + 1 < len(queries):
                time.sleep(random.uniform(0.35, 0.65))

    detail = f"AT direct JSON (free, {len(queries)}q)"
    if rl_note:
        detail += f" [{rl_note}]"
    return results, detail, rate_limited


# ---------------------------------------------------------------------------
# 3 & 4. Marktplaats.nl & 2dehands.be (FREE — Adevinta JSON)
# ---------------------------------------------------------------------------


def fetch_adevinta_direct(
    platform: str,
    domain: str,
    cc: str,
    queries: list[str],
) -> tuple[list[Listing], str, bool]:
    headers = {
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:135.0) Gecko/20100101 Firefox/135.0",
        "Accept": "application/json",
    }
    results: list[Listing] = []
    seen: set[str] = set()
    rate_limited = False
    rl_note = ""

    with httpx.Client(follow_redirects=True) as client:
        for idx, q in enumerate(queries):
            try:
                resp = client.get(
                    f"https://{domain}/lrp/api/search",
                    params={
                        "query": q,
                        "limit": "30",
                        "offset": "0",
                        "searchInTitleAndDescription": "true",
                        "viewOptions": "list-view",
                    },
                    headers=headers,
                    timeout=18.0,
                )
                if resp.status_code in (429, 403, 503):
                    raise RateLimitError(f"HTTP {resp.status_code}", retry_after=parse_retry_after(resp))
                resp.raise_for_status()
                data = resp.json()
            except RateLimitError as rl:
                wait_s = record_rate_limit(platform, rl.reason, retry_after=rl.retry_after)
                rate_limited = True
                rl_note = f"paused {_fmt_wait(wait_s)} ({rl.reason})"
                break
            except Exception:
                continue
            for ad in data.get("listings", []):
                lid = str(ad.get("itemId") or "")
                if not lid or lid in seen:
                    continue
                seller_name = str((ad.get("sellerInformation") or {}).get("sellerName") or "")
                if lid.startswith("a") or "catawiki" in seller_name.lower():
                    continue
                seen.add(lid)
                p_info = ad.get("priceInfo") or {}
                p_type = str(p_info.get("priceType") or "")
                p_val, cur = parse_price(p_info)
                is_offer = p_type in ("FAST_BID", "MIN_BID", "SEE_DESCRIPTION") and (p_val is None or p_val < 5.0)
                vip = str(ad.get("vipUrl") or "")
                url = urljoin(f"https://{domain}", vip) if vip else f"https://{domain}/v/{lid}"
                loc_obj = ad.get("location") or {}
                city = str(loc_obj.get("cityName") or "")
                country_code = str(loc_obj.get("countryAbbreviation") or cc).upper()
                results.append(
                    Listing(
                        platform=platform,
                        listing_id=lid,
                        title=str(ad.get("title") or ""),
                        price_eur=p_val,
                        shipping_eur=None,
                        url=url,
                        location=f"{city}, {country_code}".strip(", "),
                        country=country_code,
                        description=str(ad.get("description") or ""),
                        currency=cur,
                        raw_price=p_type,
                        is_make_offer=is_offer,
                    )
                )
            if idx + 1 < len(queries):
                time.sleep(random.uniform(0.25, 0.45))

    detail = f"{cc} direct JSON (free, {len(queries)}q)"
    if rl_note:
        detail += f" [{rl_note}]"
    return results, detail, rate_limited


# ---------------------------------------------------------------------------
# 5. Vinted EU (FREE Direct svc-catalogue + Apify fallback)
# ---------------------------------------------------------------------------


def fetch_vinted_direct(queries: list[str]) -> tuple[list[Listing], str, bool]:
    base_headers = {
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:135.0) Gecko/20100101 Firefox/135.0",
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "de-DE,de;q=0.9,en;q=0.8",
        "Origin": "https://www.vinted.de",
        "Referer": "https://www.vinted.de/",
        "Platform": "web",
        "Locale": "de-DE",
        "X-Next-App": "marketplace-web",
    }
    results: list[Listing] = []
    seen: set[str] = set()
    rate_limited = False
    rl_note = ""

    with httpx.Client(follow_redirects=True, headers=base_headers, timeout=16.0) as vclient:
        warm = vclient.get("https://www.vinted.de/how_it_works", headers={"Accept": "text/html"})
        if warm.status_code in (401, 403, 429, 503):
            ra = parse_retry_after(warm)
            wait_s = record_rate_limit("vinted", f"warmup HTTP {warm.status_code}", retry_after=ra)
            raise RateLimitError(f"warmup HTTP {warm.status_code} (paused {_fmt_wait(wait_s)})", retry_after=ra)

        for idx, q in enumerate(queries):
            resp = vclient.get(
                "https://api.vinted.de/svc-catalogue/items",
                params={
                    "search_text": q,
                    "order": "newest_first",
                    "page": "1",
                    "per_page": "30",
                },
            )
            if resp.status_code in (401, 403, 404, 429, 503):
                ra = parse_retry_after(resp)
                if resp.status_code in (401, 403, 429, 503):
                    wait_s = record_rate_limit("vinted", f"HTTP {resp.status_code}", retry_after=ra)
                    rate_limited = True
                    rl_note = f"paused {_fmt_wait(wait_s)} (HTTP {resp.status_code})"
                    if not results:
                        raise RateLimitError(f"HTTP {resp.status_code} (paused {_fmt_wait(wait_s)})", retry_after=ra)
                elif not results:
                    raise PermissionError(f"Vinted svc-catalogue returned {resp.status_code}")
                break
            resp.raise_for_status()
            data = resp.json()
            rows = data.get("items") or data.get("catalog_items") or []
            for item in rows:
                lid = str(item.get("id") or "")
                if not lid or lid in seen:
                    continue
                seen.add(lid)
                p_obj = item.get("price") or item.get("total_item_price")
                p_val, cur = parse_price(p_obj)
                if isinstance(p_obj, dict) and p_obj.get("currency_code"):
                    cur = str(p_obj["currency_code"]).upper()
                url = str(item.get("url") or item.get("path") or "")
                if url and not url.startswith("http"):
                    url = urljoin("https://www.vinted.de", url)
                elif not url:
                    url = f"https://www.vinted.de/items/{lid}"
                user_obj = item.get("user") if isinstance(item.get("user"), dict) else {}
                cc = str(user_obj.get("country_iso_code") or "").upper()
                status = str(item.get("status") or "")
                brand = str(item.get("brand_title") or "")
                results.append(
                    Listing(
                        platform="vinted",
                        listing_id=lid,
                        title=str(item.get("title") or ""),
                        price_eur=p_val,
                        shipping_eur=None,
                        url=url,
                        location=cc or "EU",
                        country=cc,
                        description=f"{brand} {status}".strip(),
                        currency=cur,
                        raw_price=str(p_obj or ""),
                    )
                )
            if idx + 1 < len(queries):
                time.sleep(random.uniform(0.55, 0.95))

    detail = f"DE/EU svc-catalogue (free, {len(queries)}q)"
    if rl_note:
        detail += f" [{rl_note}]"
    return results, detail, rate_limited


# ---------------------------------------------------------------------------
# 6. Amazon EU (FREE direct HTML scrape + SerpApi engine=amazon fallback)
# ---------------------------------------------------------------------------


AMAZON_LANG_BY_DOMAIN: dict[str, str] = {
    "amazon.de": "de_DE",
    "amazon.fr": "fr_FR",
    "amazon.it": "it_IT",
    "amazon.nl": "nl_NL",
    "amazon.es": "es_ES",
}


def _parse_amazon_shipping(text: str) -> tuple[float | None, bool]:
    low = text.lower()
    if not low:
        return None, False
    is_prime_free = "prime" in low and ("gratis" in low or "kostenlos" in low or "free" in low)
    if ("gratis" in low or "kostenlos" in low or "free" in low) and "39" not in low:
        return 0.0, False
    m_pre = re.search(r"(?:versand|lieferung|delivery|livraison)\s*[:\-]?\s*(\d+[.,]\d{2})\s*€", low)
    if m_pre:
        val, _ = parse_price(m_pre.group(1))
        return val, False
    m_post = re.search(r"(\d+[.,]\d{2})\s*€\s*(?:versand|lieferung|delivery|livraison)", low)
    if m_post:
        val, _ = parse_price(m_post.group(1))
        return val, False
    return None, is_prime_free


def fetch_amazon_direct(
    jobs: list[tuple[str, str, str, dict[str, str]]],
    mode: str,
    debug: bool = False,
) -> tuple[list[Listing], str, bool]:
    results: list[Listing] = []
    seen_ids: set[str] = set()
    rate_limited = False
    rl_note = ""

    with httpx.Client(follow_redirects=True) as client:
        for idx, (dom, cc, q, extra) in enumerate(jobs):
            lang_tag = AMAZON_LANG_BY_DOMAIN.get(dom, "de_DE").replace("_", "-")
            headers = {
                "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:135.0) Gecko/20100101 Firefox/135.0",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": f"{lang_tag},{lang_tag.split('-')[0]};q=0.9,en;q=0.6",
                "Upgrade-Insecure-Requests": "1",
            }
            params: dict[str, str] = {"k": q}
            params.update(extra)

            try:
                resp = client.get(f"https://www.{dom}/s", params=params, headers=headers, timeout=18.0)
                _check_rate_limit_response("amazon", resp)
            except RateLimitError as rl:
                wait_s = record_rate_limit("amazon", rl.reason, retry_after=rl.retry_after)
                rate_limited = True
                rl_note = f"paused {_fmt_wait(wait_s)} ({rl.reason})"
                if not results:
                    raise RateLimitError(f"{rl.reason} ({rl_note})", retry_after=rl.retry_after)
                break
            except Exception as exc:
                if debug:
                    print(f"[amazon-direct:{dom}:{q}] error: {exc}", file=sys.stderr)
                continue

            if resp.status_code != 200:
                if debug:
                    print(f"[amazon-direct:{dom}:{q}] HTTP {resp.status_code}", file=sys.stderr)
                continue

            soup = BeautifulSoup(resp.text, "html.parser")
            cards = soup.select('div[data-component-type="s-search-result"][data-asin]')
            if not cards:
                continue

            for card in cards:
                asin = str(card.get("data-asin") or "").strip().upper()
                if not asin or len(asin) != 10 or asin in seen_ids:
                    continue
                classes = card.get("class") or []
                if "AdHolder" in classes or card.select_one(".puis-sponsored-label-text"):
                    continue

                h2 = card.select_one("h2")
                if not h2:
                    continue
                title = h2.get_text(" ", strip=True)
                if not title:
                    continue

                card_text_low = card.get_text(" ", strip=True).lower()
                if "derzeit nicht verfügbar" in card_text_low or "currently unavailable" in card_text_low:
                    continue

                raw_p = ""
                p_val: float | None = None
                cur = "EUR"
                for price_box in card.select(".a-price"):
                    box_classes = price_box.get("class") or []
                    if "a-text-price" in box_classes or price_box.get("data-a-strike") == "true":
                        continue
                    off = price_box.select_one(".a-offscreen")
                    if not off:
                        continue
                    cand = off.get_text(" ", strip=True)
                    if not cand or "/" in cand:
                        continue
                    parsed_p, parsed_cur = parse_price(cand)
                    if parsed_p is not None and parsed_p > 0:
                        raw_p, p_val, cur = cand, parsed_p, parsed_cur
                        break

                if p_val is None:
                    continue

                delivery_el = card.select_one('[data-cy="delivery-recipe"]') or card.select_one(".udm-primary-delivery-message")
                delivery_text = delivery_el.get_text(" ", strip=True) if delivery_el else ""
                has_prime = bool(card.select_one("i.a-icon-prime, span[aria-label*='Prime'], i[aria-label*='Prime']"))
                ship_val, prime_free_note = _parse_amazon_shipping(delivery_text)

                desc_parts = [x for x in (delivery_text, "Prime" if has_prime else "", "free w/ Prime" if prime_free_note else "") if x]
                seen_ids.add(asin)
                results.append(
                    Listing(
                        platform="amazon",
                        listing_id=asin,
                        title=title,
                        price_eur=p_val,
                        shipping_eur=ship_val,
                        url=f"https://www.{dom}/dp/{asin}",
                        location=f"{dom} (Prime)" if has_prime else dom,
                        country=cc,
                        description=" | ".join(desc_parts),
                        currency=cur,
                        raw_price=raw_p,
                    )
                )
            if idx + 1 < len(jobs):
                time.sleep(random.uniform(0.85, 1.35))

    if not results:
        raise PermissionError("Amazon direct HTML returned 0 parseable results (possible bot check)")

    detail = f"direct HTML (free, {len(jobs)}q, {mode})"
    if rl_note:
        detail += f" [{rl_note}]"
    return results, detail, rate_limited


def fetch_amazon_serpapi(
    api_key: str,
    jobs: list[tuple[str, str, str, dict[str, str]]],
    mode: str,
    debug: bool = False,
) -> tuple[list[Listing], str, bool]:
    results: list[Listing] = []
    seen_ids: set[str] = set()
    errors = 0
    last_err = ""

    with httpx.Client(follow_redirects=True) as client:
        for dom, cc, q, extra in jobs:
            params: dict[str, str] = {
                "engine": "amazon",
                "amazon_domain": dom,
                "language": AMAZON_LANG_BY_DOMAIN.get(dom, "de_DE"),
                "k": q,
                "api_key": api_key,
            }
            params.update(extra)
            try:
                resp = client.get("https://serpapi.com/search.json", params=params, timeout=30.0)
                resp.raise_for_status()
                data = resp.json()
                if data.get("error"):
                    raise RuntimeError(str(data["error"]))
                for r in data.get("organic_results", []):
                    if r.get("sponsored"):
                        continue
                    asin = str(r.get("asin") or "").strip().upper()
                    raw_url = str(r.get("link_clean") or r.get("link") or "")
                    lid = asin or raw_url
                    if not lid or lid in seen_ids:
                        continue

                    p_val: float | None = None
                    cur = "EUR"
                    raw_p = ""
                    if isinstance(r.get("extracted_price"), (int, float)):
                        p_val = float(r["extracted_price"])
                        raw_p = str(r.get("price") or f"{p_val:.2f} €")
                        _, cur = parse_price(raw_p)
                    else:
                        raw_p = str(r.get("price") or "")
                        p_val, cur = parse_price(raw_p)

                    delivery_raw = r.get("delivery") or []
                    if isinstance(delivery_raw, list):
                        delivery_text = " ".join(str(x) for x in delivery_raw)
                    else:
                        delivery_text = str(delivery_raw)
                    ship_val, prime_free_note = _parse_amazon_shipping(delivery_text)
                    has_prime = bool(r.get("prime"))

                    desc_parts = [x for x in (delivery_text, "Prime" if has_prime else "", "free w/ Prime" if prime_free_note else "") if x]
                    url = f"https://www.{dom}/dp/{asin}" if asin and len(asin) == 10 else clean_url(raw_url)
                    seen_ids.add(lid)
                    results.append(
                        Listing(
                            platform="amazon",
                            listing_id=lid,
                            title=str(r.get("title") or ""),
                            price_eur=p_val,
                            shipping_eur=ship_val,
                            url=url,
                            location=f"{dom} (Prime)" if has_prime else dom,
                            country=cc,
                            description=" | ".join(desc_parts),
                            currency=cur,
                            raw_price=raw_p,
                        )
                    )
            except Exception as exc:
                errors += 1
                msg = f"{type(exc).__name__}: {str(exc)[:80]}"
                if isinstance(exc, httpx.HTTPStatusError) and exc.response is not None:
                    try:
                        err_body = exc.response.json().get("error", "")
                    except Exception:
                        err_body = exc.response.text[:80]
                    msg = f"HTTP {exc.response.status_code}: {str(err_body)[:80]}"
                last_err = msg
                if debug:
                    print(f"[amazon-serpapi:{dom}:{q}] {msg}", file=sys.stderr)

    if errors and errors == len(jobs) and not results:
        raise RuntimeError(last_err or "all Amazon SerpApi queries failed")

    note = f"SerpApi ({len(jobs)}q, {mode})" + (f", {errors} failed ({last_err})" if errors else "")
    return results, note, False


# ---------------------------------------------------------------------------
# 7. eBay EU via SerpApi REST
# ---------------------------------------------------------------------------


def fetch_ebay(
    api_key: str,
    jobs: list[tuple[str, str, str, dict[str, str]]],
    mode: str,
    debug: bool = False,
) -> tuple[list[Listing], str, bool]:
    results: list[Listing] = []
    seen_ids: set[str] = set()
    errors = 0
    last_err = ""

    with httpx.Client(follow_redirects=True) as client:
        for dom, cc, q, extra in jobs:
            params: dict[str, str] = {
                "engine": "ebay",
                "ebay_domain": dom,
                "_nkw": q,
                "LH_PrefLoc": "1",
                "_sop": "10",
                "api_key": api_key,
            }
            params.update(extra)
            try:
                resp = client.get("https://serpapi.com/search.json", params=params, timeout=30.0)
                resp.raise_for_status()
                data = resp.json()
                if data.get("error"):
                    raise RuntimeError(str(data["error"]))
                for r in data.get("organic_results", []):
                    pid = str(r.get("product_id") or r.get("link") or "")
                    if not pid or pid in seen_ids:
                        continue
                    seen_ids.add(pid)
                    p_val, cur = parse_price(r.get("price"))
                    ship_val, _ = parse_price(r.get("shipping"))

                    exts = " ".join(str(x) for x in (r.get("extensions") or []) if isinstance(x, str))
                    raw_loc = str(r.get("location") or r.get("item_location") or "").strip()
                    loc_str = " | ".join(x for x in (dom, raw_loc) if x)
                    is_auction = extra.get("LH_Auction") == "1" or bool(re.search(r"\b(gebot|bid|enchère|offerte)\b", exts, re.I))
                    is_parts_query = extra.get("LH_ItemCondition") == "7000"
                    desc_parts = [str(x) for x in (r.get("subtitle"), r.get("condition"), exts) if x]
                    if is_parts_query and "defekt" not in " ".join(desc_parts).lower():
                        desc_parts.append("defekt")
                    if is_auction:
                        desc_parts.append("[AUCTION]")

                    results.append(
                        Listing(
                            platform="ebay",
                            listing_id=pid,
                            title=str(r.get("title") or ""),
                            price_eur=p_val,
                            shipping_eur=ship_val,
                            url=clean_url(str(r.get("link") or "")),
                            location=loc_str,
                            country=cc if not raw_loc else "",
                            description=" ".join(desc_parts),
                            currency=cur,
                            raw_price=str(
                                r.get("price", {}).get("raw", "")
                                if isinstance(r.get("price"), dict)
                                else r.get("price", "")
                            ),
                        )
                    )
            except Exception as exc:
                errors += 1
                msg = f"{type(exc).__name__}: {str(exc)[:80]}"
                if isinstance(exc, httpx.HTTPStatusError) and exc.response is not None:
                    try:
                        err_body = exc.response.json().get("error", "")
                    except Exception:
                        err_body = exc.response.text[:80]
                    msg = f"HTTP {exc.response.status_code}: {str(err_body)[:80]}"
                last_err = msg
                if debug:
                    print(f"[ebay:{dom}:{q}] {msg}", file=sys.stderr)

    if errors and errors == len(jobs) and not results:
        raise RuntimeError(last_err or "all eBay queries failed")

    note = f"{len(jobs)} queries ({mode})" + (f", {errors} failed ({last_err})" if errors else "")
    return results, note, False


# ---------------------------------------------------------------------------
# 8-9. Apify REST Scrapers (Vinted fallback, Subito, Leboncoin)
# ---------------------------------------------------------------------------


class ApifyQuotaError(RuntimeError):
    pass


def run_apify_actor(
    client: httpx.Client,
    token: str,
    actor_id: str,
    payload: dict[str, Any],
    timeout_s: int = 120,
) -> list[dict[str, Any]]:
    slug = actor_id.replace("/", "~")
    url = f"https://api.apify.com/v2/acts/{slug}/run-sync-get-dataset-items"
    resp = client.post(
        url,
        params={"token": token, "timeout": str(timeout_s), "memory": "1024"},
        json=payload,
        timeout=timeout_s + 20,
    )
    if resp.status_code == 402:
        raise ApifyQuotaError("Apify credits exhausted (402 Payment Required)")
    resp.raise_for_status()
    data = resp.json()
    return data if isinstance(data, list) else []


def _extract_str(d: dict[str, Any], *keys: str) -> str:
    for k in keys:
        v = d.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
        if isinstance(v, (int, float)):
            return str(v)
    return ""


def _extract_location(d: dict[str, Any], fallback: str) -> str:
    loc = d.get("location")
    if isinstance(loc, dict):
        parts = [str(loc.get(k)) for k in ("city", "city_label", "region", "country", "zipcode") if loc.get(k)]
        if parts:
            return ", ".join(parts)
    if isinstance(loc, str) and loc.strip():
        return loc.strip()
    return _extract_str(d, "city", "place", "town", "region", "country") or fallback


def fetch_vinted_apify(token: str, queries: list[str]) -> tuple[list[Listing], str, bool]:
    batches = [["de", "fr", "it", "nl", "es"], ["be", "at"]]
    results: list[Listing] = []
    seen: set[str] = set()

    with httpx.Client(follow_redirects=True) as client:
        for q in queries:
            for countries in batches:
                rows = run_apify_actor(
                    client,
                    token,
                    "kazkn/vinted-smart-scraper",
                    {
                        "workflowPreset": "QUICK_SEARCH",
                        "query": q,
                        "countries": countries,
                        "maxItems": 25,
                    },
                )
                for r in rows:
                    if r.get("recordType") == "ARBITRAGE_SUMMARY":
                        continue
                    url = _extract_str(r, "url", "itemUrl", "link")
                    lid = _extract_str(r, "id", "itemId") or url
                    if not lid or lid in seen:
                        continue
                    seen.add(lid)
                    p_val, cur, raw_p = extract_any_price_from_dict(r)
                    cc = _extract_str(r, "country", "countryCode").upper()
                    results.append(
                        Listing(
                            platform="vinted",
                            listing_id=lid,
                            title=_extract_str(r, "title", "name"),
                            price_eur=p_val,
                            shipping_eur=None,
                            url=url,
                            location=cc or "EU",
                            country=cc,
                            description=_extract_str(r, "description", "brand", "condition"),
                            currency=str(r.get("currency") or cur).upper(),
                            raw_price=raw_p,
                        )
                    )
    return results, "Apify 7 EU countries", False


def fetch_subito(token: str, urls: list[str]) -> tuple[list[Listing], str, bool]:
    results: list[Listing] = []
    seen: set[str] = set()
    with httpx.Client(follow_redirects=True) as client:
        for search_url in urls:
            rows = run_apify_actor(
                client,
                token,
                "azzouzana/subito-scraper-pro-by-search-url",
                {"searchUrl": search_url, "maxItems": 25},
            )
            for r in rows:
                url = _extract_str(r, "url", "link", "adUrl")
                lid = _extract_str(r, "id", "urn", "adId") or url
                if not lid or lid in seen:
                    continue
                seen.add(lid)
                p_val, cur, raw_p = extract_any_price_from_dict(r)
                if p_val is None and isinstance(r.get("features"), dict):
                    p_val, cur = parse_price(r["features"].get("price"))
                    raw_p = str(r["features"].get("price") or "")
                results.append(
                    Listing(
                        platform="subito",
                        listing_id=lid,
                        title=_extract_str(r, "title", "subject", "name"),
                        price_eur=p_val,
                        shipping_eur=None,
                        url=url,
                        location=_extract_location(r, "IT"),
                        country="IT",
                        description=_extract_str(r, "description", "body"),
                        currency=cur,
                        raw_price=raw_p,
                    )
                )
    return results, f"IT ({len(urls)} search URLs)", False


def fetch_leboncoin(token: str, urls: list[str]) -> tuple[list[Listing], str, bool]:
    with httpx.Client(follow_redirects=True) as client:
        rows = run_apify_actor(
            client,
            token,
            "saswave/advanced-leboncoin-scraper",
            {
                "search_urls": urls,
                "products_url": [],
                "max_items": 25,
            },
        )
    results: list[Listing] = []
    seen: set[str] = set()
    for r in rows:
        url = _extract_str(r, "url", "link", "ad_url")
        lid = _extract_str(r, "list_id", "id") or url
        if not lid or lid in seen:
            continue
        seen.add(lid)
        price_raw = r.get("price")
        if isinstance(price_raw, list) and price_raw:
            price_raw = price_raw[0]
        p_val, cur = parse_price(price_raw)
        if p_val is None:
            p_val, cur, _ = extract_any_price_from_dict(r)
        results.append(
            Listing(
                platform="leboncoin",
                listing_id=lid,
                title=_extract_str(r, "subject", "title", "name"),
                price_eur=p_val,
                shipping_eur=None,
                url=url,
                location=_extract_location(r, "FR"),
                country="FR",
                description=_extract_str(r, "body", "description"),
                currency=cur,
                raw_price=str(price_raw or ""),
            )
        )
    return results, f"FR ({len(urls)} search URLs)", False


# ---------------------------------------------------------------------------
# Report Rendering & Push Notifications
# ---------------------------------------------------------------------------


def _fmt_ai_cell(b: Listing, ai_queued: bool = False) -> str:
    if b.ai_score is None:
        return "queued" if ai_queued else "-"
    if b.ai_confirmed is False:
        return f"rej {b.ai_score}/10"
    return f"{b.ai_score}/10"


def render_markdown(
    profile: HuntProfile,
    statuses: list[PlatformStatus],
    bargains: list[Listing],
    rejected_ai: list[Listing],
    near_misses: list[Listing],
    make_offers: list[Listing],
    show_all: bool,
    ai_queued_count: int = 0,
) -> str:
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    lines = [
        f"# {profile.title} — {now_str}",
        "",
    ]
    if ai_queued_count > 0:
        lines += [
            f"> _Gemini verification running in background ({ai_queued_count} queued). Live ratings & confirmed alerts follow automatically._",
            "",
        ]
    lines += [
        "## Platform Coverage",
        "",
        "| Platform | Status | Scanned | Bargains | New/Drops | Details |",
        "| :--- | :--- | ---: | ---: | ---: | :--- |",
    ]
    for s in statuses:
        lines.append(
            f"| {s.platform} | {s.status} | {s.raw_hits} | {s.bargains} | {s.new_bargains} | {s.detail} |"
        )

    if profile.show_fixer_section:
        fixer_picks = [b for b in bargains if b.is_fixer_pick or b.total_eur <= 45.0]
        if fixer_picks:
            lines += [
                "",
                f"## Cheap Fixer Picks ({len(fixer_picks)})",
                "",
                "| AI | Total (€) | Limit (€) | Platform | Notes | Title | Link |",
                "| :---: | ---: | ---: | :--- | :--- | :--- | :--- |",
            ]
            for b in sorted(fixer_picks, key=lambda x: (-(x.ai_score or 0), x.total_eur))[:15]:
                ship_mark = "~" if b.shipping_estimated else ""
                safe_title = b.title.replace("|", "/")[:52]
                notes_str = ", ".join(b.notes[:2])
                lines.append(
                    f"| {_fmt_ai_cell(b, ai_queued_count > 0)} | {ship_mark}€{b.total_eur:.2f} | €{b.threshold_eur:.0f} | {b.platform} | "
                    f"{notes_str} | {safe_title} | [Open]({b.url}) |"
                )

    label = "All Matching Bargains" if show_all else "New Bargains & Price Drops"
    lines += ["", f"## {label} ({len(bargains)})", ""]

    if not bargains:
        lines.append(profile.empty_message)
    else:
        lines += [
            "| # | AI | Deal | Total (€) | Limit (€) | Save | Platform | Notes | Link |",
            "| ---: | :---: | :--- | ---: | ---: | ---: | :--- | :--- | :--- |",
        ]
        for idx, b in enumerate(bargains, 1):
            drop_tag = f" -€{b.price_drop_eur:.0f}" if b.price_drop_eur > 0 else ""
            ship_mark = "~" if b.shipping_estimated else ""
            safe_title = b.title.replace("|", "/")[:55]
            notes_str = ", ".join(b.notes[:2]) if b.notes else b.location[:22]
            lines.append(
                f"| {idx} | {_fmt_ai_cell(b, ai_queued_count > 0)} | **{b.matched_category}**{drop_tag} — {safe_title} | "
                f"{ship_mark}€{b.total_eur:.2f} | €{b.threshold_eur:.0f} | "
                f"{b.discount_pct:.0f}% | {b.platform} | {notes_str} | [Open]({b.url}) |"
            )

        lines += ["", "## Top 8 Deal Cards", ""]
        for idx, b in enumerate(bargains[:8], 1):
            notes_str = f" · _{', '.join(b.notes)}_" if b.notes else ""
            drop_str = f" (**PRICE DROP -€{b.price_drop_eur:.2f}!**)" if b.price_drop_eur > 0 else ""
            ai_hdr = f" · **{b.ai_score}/10** ({b.ai_verdict})" if b.ai_score is not None else ""
            lines += [
                f"### {idx}. {b.matched_category} — €{b.total_eur:.2f} (max €{b.threshold_eur:.0f}, -{b.discount_pct:.0f}%){ai_hdr}{drop_str}",
                f"- **Title:** {b.title}",
                f"- **Price:** €{b.price_eur:.2f} + {'~' if b.shipping_estimated else ''}€{b.shipping_eur:.2f} shipping{notes_str}",
                f"- **Source:** `{b.platform}` ({b.location or b.country})",
            ]
            if b.ai_reason:
                lines.append(f"- **Gemini ({b.ai_model or 'ai'}):** {b.ai_reason}")
            lines += [
                f"- **Link:** {b.url}",
                "",
            ]

    if rejected_ai:
        lines += [
            "",
            f"## Filtered Out by Gemini Webpage Check ({len(rejected_ai)})",
            "",
            "| AI | Total (€) | Platform | Reason | Title | Link |",
            "| :---: | ---: | :--- | :--- | :--- | :--- |",
        ]
        for r in rejected_ai[:15]:
            safe_title = r.title.replace("|", "/")[:45]
            safe_reason = (r.ai_reason or r.ai_verdict or "rejected").replace("|", "/")[:75]
            lines.append(
                f"| {_fmt_ai_cell(r)} | €{r.total_eur:.2f} | {r.platform} | {safe_reason} | {safe_title} | [Open]({r.url}) |"
            )

    if profile.show_near_misses and near_misses:
        lines += [
            "",
            f"## Closest Near-Misses (within +{int(round((profile.near_miss_factor - 1) * 100))}% of threshold — great for haggling / VB!)",
            "",
            "| Category | Total (€) | Limit (€) | Platform | Title | Link |",
            "| :--- | ---: | ---: | :--- | :--- | :--- |",
        ]
        for n in near_misses[:20]:
            safe_title = n.title.replace("|", "/")[:55]
            lines.append(
                f"| {n.matched_category} | ~€{n.total_eur:.0f} | €{n.threshold_eur:.0f} | "
                f"{n.platform} | {safe_title} | [Open]({n.url}) |"
            )

    if profile.show_make_offers and make_offers:
        lines += [
            "",
            "## Make-an-Offer / Bieden / VB / €1 / Free Watchlist",
            "",
            "| Category | Platform | Location | Note | Title | Link |",
            "| :--- | :--- | :--- | :--- | :--- | :--- |",
        ]
        for m in make_offers[:20]:
            safe_title = m.title.replace("|", "/")[:55]
            note = ", ".join(m.notes[:1]) or (m.raw_price[:18] if m.raw_price else "VB/Offer")
            lines.append(
                f"| {m.matched_category} | {m.platform} | {m.location[:18]} | {note} | {safe_title} | [Open]({m.url}) |"
            )

    return "\n".join(lines) + "\n"


def send_notifications(
    client: httpx.Client,
    profile: HuntProfile,
    secrets: dict[str, str],
    bargains: list[Listing],
    *,
    tag_unverified: bool = False,
) -> None:
    if not bargains:
        return
    top = bargains[:8]
    summary_lines = []
    for b in top:
        drop = f" [DROP -€{b.price_drop_eur:.0f}]" if b.price_drop_eur > 0 else ""
        if b.ai_score is not None:
            ai_tag = f"[{b.ai_score}/10] "
        elif tag_unverified:
            ai_tag = "[unverified] "
        else:
            ai_tag = ""
        limit_str = f" (≤€{b.threshold_eur:.0f})" if b.threshold_eur > 0 else ""
        ai_line = f"\n  AI: {b.ai_reason}" if b.ai_reason else ""
        summary_lines.append(
            f"• {ai_tag}{b.matched_category}{drop}: €{b.total_eur:.0f}{limit_str} "
            f"[{b.platform}] {b.title[:55]}{ai_line}\n  {b.url}"
        )
    body = "\n".join(summary_lines)
    title = (
        profile.ntfy_title(bargains)
        if profile.ntfy_title
        else f"{profile.title}: {len(bargains)} new deal(s)!"
    )
    priority = profile.ntfy_priority(bargains) if profile.ntfy_priority else "default"
    if any(b.ai_score is not None and b.ai_score >= 8 for b in top):
        priority = "high"

    if secrets.get("NTFY_URL"):
        headers = {
            "Title": title,
            "Tags": profile.ntfy_tags,
            "Priority": priority,
        }
        if secrets.get("NTFY_TOKEN"):
            headers["Authorization"] = f"Bearer {secrets['NTFY_TOKEN']}"
        try:
            client.post(secrets["NTFY_URL"], content=body.encode("utf-8"), headers=headers, timeout=15.0)
        except Exception as e:
            print(f"[warn] ntfy notification failed: {e}", file=sys.stderr)

    if secrets.get("DISCORD_WEBHOOK_URL"):
        try:
            client.post(
                secrets["DISCORD_WEBHOOK_URL"],
                json={"content": f"**{title}**\n{body[:1850]}"},
                timeout=15.0,
            )
        except Exception as e:
            print(f"[warn] Discord notification failed: {e}", file=sys.stderr)

    if secrets.get("TELEGRAM_BOT_TOKEN") and secrets.get("TELEGRAM_CHAT_ID"):
        try:
            client.post(
                f"https://api.telegram.org/bot{secrets['TELEGRAM_BOT_TOKEN']}/sendMessage",
                json={
                    "chat_id": secrets["TELEGRAM_CHAT_ID"],
                    "text": f"{title}\n\n{body[:3800]}",
                    "disable_web_page_preview": True,
                },
                timeout=15.0,
            )
        except Exception as e:
            print(f"[warn] Telegram notification failed: {e}", file=sys.stderr)


# ---------------------------------------------------------------------------
# Detached Background AI Worker
# ---------------------------------------------------------------------------


def spawn_ai_worker(profile_name: str, db_path: Path, args: argparse.Namespace) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    log_path = STATE_DIR / f"ai-{profile_name}.log"
    if log_path.is_file() and log_path.stat().st_size > 65536:
        try:
            log_path.write_text("", encoding="utf-8")
        except OSError:
            pass

    cmd = [
        sys.executable,
        str(Path(__file__).resolve()),
        profile_name,
        "--ai-worker",
        "--db",
        str(db_path),
        "--ai-min-score",
        str(args.ai_min_score),
        "--ai-max",
        str(args.ai_max),
        "--ai-batch-size",
        str(args.ai_batch_size),
    ]
    if args.ai_model:
        cmd.extend(["--ai-model", args.ai_model])
    if args.no_notify:
        cmd.append("--no-notify")
    if args.debug:
        cmd.append("--debug")

    try:
        log_fh = log_path.open("ab")
        subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=log_fh,
            stderr=log_fh,
            start_new_session=True,
            close_fds=True,
        )
        log_fh.close()
    except Exception as exc:
        print(f"[warn] failed to spawn background AI worker for {profile_name}: {exc}", file=sys.stderr)


def run_ai_worker(profile: HuntProfile, args: argparse.Namespace, secrets: dict[str, str], db_path: Path) -> int:
    gemini_keys = load_gemini_keys()
    if not gemini_keys:
        return 0

    STATE_DIR.mkdir(parents=True, exist_ok=True)
    lock_path = STATE_DIR / f"ai-{profile.name}.lock"
    lock_fh = lock_path.open("w", encoding="utf-8")
    try:
        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock_fh.close()
        return 0

    models = list(DEFAULT_GEMINI_MODELS)
    if args.ai_model:
        models = [args.ai_model] + [m for m in models if m != args.ai_model]

    rank_fn = profile.rank_score or (lambda x: x.discount_pct + (12.0 if x.price_drop_eur > 0 else 0.0))
    db = SeenDB(db_path, min_drop_eur=profile.min_drop_eur)
    backfill_remaining = max(0, args.ai_max)

    try:
        with httpx.Client(follow_redirects=True) as client:
            while True:
                # 1. Always process brand-new / price-drop deals FIRST (with live webpage check)
                priority_items = db.get_notify_pending_bargains(profile, limit=args.ai_batch_size)
                if priority_items:
                    verified = verify_deals_batch_with_gemini(
                        client,
                        profile,
                        priority_items,
                        gemini_keys,
                        models=models,
                        batch_size=args.ai_batch_size,
                        max_workers=3,
                        fetch_pages=(len(priority_items) <= 25),
                        debug=args.debug,
                    )
                    verified_map = {item.canonical_key: item for item in verified}
                    to_notify: list[Listing] = []

                    for item in priority_items:
                        v = verified_map.get(item.canonical_key)
                        if v is not None:
                            db.update_ai_result(v, clear_notify=True, inc_attempts=True)
                            if v.ai_confirmed is not False and (v.ai_score is None or v.ai_score >= args.ai_min_score):
                                to_notify.append(v)
                        else:
                            db.bump_ai_attempt(item.canonical_key, clear_notify=True)
                            to_notify.append(item)

                    if to_notify and not args.no_notify:
                        to_notify.sort(
                            key=lambda it: (it.ai_score if it.ai_score is not None else 6, rank_fn(it)),
                            reverse=True,
                        )
                        send_notifications(client, profile, secrets, to_notify, tag_unverified=True)
                    print(
                        f"[{datetime.now().strftime('%H:%M:%S')}] {profile.name}: priority batch={len(priority_items)} "
                        f"verified={len(verified_map)} notified={len(to_notify)}",
                        flush=True,
                    )
                    if get_cooldown_remaining("gemini") > 0:
                        break
                    continue

                # 2. Drain backfill queue in large 100+ item batches (skip detail scraping when >15 items to avoid 429s)
                if backfill_remaining > 0 and get_cooldown_remaining("gemini") <= 0:
                    batch_limit = min(args.ai_batch_size, backfill_remaining)
                    backfill_items = db.get_unverified_bargains(
                        profile,
                        batch_limit,
                        set(),
                        max_age_hours=72,
                        max_attempts=3,
                    )
                    if not backfill_items:
                        break
                    verified = verify_deals_batch_with_gemini(
                        client,
                        profile,
                        backfill_items,
                        gemini_keys,
                        models=models,
                        batch_size=args.ai_batch_size,
                        max_workers=3,
                        fetch_pages=(len(backfill_items) <= 15),
                        debug=args.debug,
                    )
                    verified_keys = {item.canonical_key for item in verified}
                    for item in backfill_items:
                        if item.canonical_key in verified_keys:
                            db.update_ai_result(item, clear_notify=False, inc_attempts=True)
                        else:
                            db.bump_ai_attempt(item.canonical_key, clear_notify=False)
                    backfill_remaining -= len(backfill_items)
                    print(
                        f"[{datetime.now().strftime('%H:%M:%S')}] {profile.name}: backfill batch={len(backfill_items)} "
                        f"verified={len(verified_keys)}",
                        flush=True,
                    )
                    continue

                break
    finally:
        db.close()
        try:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)
        except Exception:
            pass
        lock_fh.close()
    return 0


# ---------------------------------------------------------------------------
# Parallel Platform Fetch Dispatcher
# ---------------------------------------------------------------------------


def _fetch_single_platform(
    plat: str,
    profile: HuntProfile,
    args: argparse.Namespace,
    secrets: dict[str, str],
) -> tuple[PlatformStatus, list[Listing], bool]:
    st = PlatformStatus(platform=plat, status="OK")
    cooldown = get_cooldown_remaining(plat)
    if cooldown > 0:
        st.status = "COOLDOWN"
        st.detail = f"paused {_fmt_wait(cooldown)} (rate-limit backoff)"
        return st, [], True

    try:
        if plat == "kleinanzeigen":
            if not profile.kleinanzeigen_queries:
                st.status, st.detail = "SKIPPED", "no queries configured"
                return st, [], False
            items, st.detail, rl = fetch_kleinanzeigen(
                profile.kleinanzeigen_queries,
                min_price=profile.kleinanzeigen_min_price,
                debug=args.debug,
            )
            return st, items, rl

        if plat == "willhaben":
            if not profile.willhaben_queries:
                st.status, st.detail = "SKIPPED", "no queries configured"
                return st, [], False
            items, st.detail, rl = fetch_willhaben_direct(profile.willhaben_queries)
            return st, items, rl

        if plat == "marktplaats":
            if not profile.adevinta_queries:
                st.status, st.detail = "SKIPPED", "no queries configured"
                return st, [], False
            items, st.detail, rl = fetch_adevinta_direct(
                "marktplaats", "www.marktplaats.nl", "NL", profile.adevinta_queries
            )
            return st, items, rl

        if plat == "2dehands":
            if not profile.adevinta_queries:
                st.status, st.detail = "SKIPPED", "no queries configured"
                return st, [], False
            items, st.detail, rl = fetch_adevinta_direct(
                "2dehands", "www.2dehands.be", "BE", profile.adevinta_queries
            )
            return st, items, rl

        if plat == "vinted":
            if not profile.vinted_queries and not profile.vinted_apify_queries:
                st.status, st.detail = "SKIPPED", "no queries configured"
                return st, [], False
            try:
                items, st.detail, rl = fetch_vinted_direct(profile.vinted_queries)
                return st, items, rl
            except Exception as direct_err:
                tok = secrets.get("APIFY_TOKEN", "")
                if tok and profile.vinted_apify_queries and not args.skip_apify and not args.free_only:
                    items, st.detail, rl = fetch_vinted_apify(tok, profile.vinted_apify_queries)
                    return st, items, rl
                if isinstance(direct_err, RateLimitError):
                    st.status = "COOLDOWN"
                    st.detail = f"rate-limited: {str(direct_err)[:75]}"
                    return st, [], True
                st.status = "SKIPPED"
                st.detail = f"direct blocked ({str(direct_err)[:70]}); no Apify fallback"
                return st, [], False

        if plat == "amazon":
            jobs = profile.amazon_jobs.get(args.ebay_mode) or profile.amazon_jobs.get("compact") or []
            if not jobs:
                st.status, st.detail = "SKIPPED", "no Amazon jobs configured"
                return st, [], False
            try:
                items, st.detail, rl = fetch_amazon_direct(jobs, mode=args.ebay_mode, debug=args.debug)
                return st, items, rl
            except Exception as direct_err:
                key = secrets.get("SERPAPI_API_KEY", "")
                if key and not args.free_only:
                    items, st.detail, rl = fetch_amazon_serpapi(key, jobs, mode=args.ebay_mode, debug=args.debug)
                    return st, items, rl
                if isinstance(direct_err, RateLimitError):
                    st.status = "COOLDOWN"
                    st.detail = f"rate-limited: {str(direct_err)[:75]}"
                    return st, [], True
                st.status = "SKIPPED"
                st.detail = f"direct blocked ({str(direct_err)[:70]}); {'--free-only active' if args.free_only else 'missing SERPAPI_API_KEY'}"
                return st, [], False

        if plat == "ebay_email":
            items, st.detail, rl = fetch_ebay_email(profile.name, secrets, debug=args.debug)
            if not items and (
                "missing EBAY_IMAP" in st.detail
                or "not found" in st.detail
                or "IMAP auth/error" in st.detail
                or "IMAP error" in st.detail
            ):
                st.status = "ERROR" if "error" in st.detail.lower() else "SKIPPED"
            return st, items, rl

        if plat == "ebay":
            jobs = profile.ebay_jobs.get(args.ebay_mode) or profile.ebay_jobs.get("compact") or []
            if not jobs:
                st.status, st.detail = "SKIPPED", "no eBay jobs configured"
                return st, [], False
            key = secrets.get("SERPAPI_API_KEY", "")
            if not key:
                st.status, st.detail = "SKIPPED", "missing SERPAPI_API_KEY"
                return st, [], False
            items, st.detail, rl = fetch_ebay(key, jobs, mode=args.ebay_mode, debug=args.debug)
            return st, items, rl

        if plat == "subito":
            if not profile.subito_urls:
                st.status, st.detail = "SKIPPED", "no Subito URLs configured"
                return st, [], False
            tok = secrets.get("APIFY_TOKEN", "")
            if not tok:
                st.status, st.detail = "SKIPPED", "missing APIFY_TOKEN"
                return st, [], False
            items, st.detail, rl = fetch_subito(tok, profile.subito_urls)
            return st, items, rl

        if plat == "leboncoin":
            if not profile.leboncoin_urls:
                st.status, st.detail = "SKIPPED", "no Leboncoin URLs configured"
                return st, [], False
            tok = secrets.get("APIFY_TOKEN", "")
            if not tok:
                st.status, st.detail = "SKIPPED", "missing APIFY_TOKEN"
                return st, [], False
            items, st.detail, rl = fetch_leboncoin(tok, profile.leboncoin_urls)
            return st, items, rl

        st.status, st.detail = "SKIPPED", "unknown platform"
        return st, [], False
    except ApifyQuotaError as qerr:
        st.status = "SKIPPED"
        st.detail = str(qerr)
        return st, [], False
    except RateLimitError as rl:
        wait_s = record_rate_limit(plat, rl.reason, retry_after=rl.retry_after)
        st.status = "COOLDOWN"
        st.detail = f"paused {_fmt_wait(wait_s)} ({rl.reason})"
        return st, [], True
    except Exception as exc:
        st.status = "ERROR"
        st.detail = f"{type(exc).__name__}: {str(exc)[:90]}"
        return st, [], False


# ---------------------------------------------------------------------------
# Sweep Orchestrator & CLI
# ---------------------------------------------------------------------------


def run_sweep(
    profile: HuntProfile,
    args: argparse.Namespace,
    selected: list[str],
    secrets: dict[str, str],
    db: SeenDB,
    db_path: Path,
    report_path: Path,
) -> None:
    db.prune_hard_junk(profile)

    gemini_keys = [] if args.no_ai else load_gemini_keys()
    use_bg_ai = bool(gemini_keys) and args.ai_max > 0 and args.ai_bg and not args.ai_all
    queue_ai_notify = use_bg_ai and not args.no_notify

    statuses: list[PlatformStatus] = []
    display_bargains: list[Listing] = []
    notify_bargains: list[Listing] = []
    near_misses: list[Listing] = []
    make_offers: list[Listing] = []

    # Scrape all independent platforms concurrently while keeping gentle pacing inside each domain
    results_by_plat: dict[str, tuple[PlatformStatus, list[Listing], bool]] = {}
    with ThreadPoolExecutor(max_workers=max(1, len(selected))) as pool:
        future_map = {
            pool.submit(_fetch_single_platform, plat, profile, args, secrets): plat
            for plat in selected
        }
        for fut in as_completed(future_map):
            plat = future_map[fut]
            results_by_plat[plat] = fut.result()

    # Batch all DB writes into a single transaction per sweep to minimize eMMC fsync wear
    for plat in selected:
        st, raw_items, rate_limited = results_by_plat[plat]
        if rate_limited and st.status == "OK":
            st.status = "COOLDOWN"
        if not rate_limited and st.status == "OK" and raw_items:
            clear_rate_limit(plat)

        st.raw_hits = len(raw_items)
        for item in raw_items:
            is_bargain, reason = profile.classify(item)
            should_alert, drop = db.record_and_check_new(
                item,
                is_bargain,
                queue_ai_notify=queue_ai_notify,
                commit=False,
            )
            if is_bargain:
                st.bargains += 1
                item.price_drop_eur = drop
                item.is_new = should_alert
                if should_alert:
                    st.new_bargains += 1
                    notify_bargains.append(item)
                if args.include_seen or should_alert:
                    display_bargains.append(item)
            else:
                if profile.show_make_offers and item.is_make_offer and item.matched_category:
                    make_offers.append(item)
                elif (
                    profile.show_near_misses
                    and item.matched_category
                    and item.threshold_eur > 0
                    and 0 < item.total_eur <= item.threshold_eur * profile.near_miss_factor
                ):
                    near_misses.append(item)
                if args.debug and reason not in profile.debug_ignore_reasons:
                    print(
                        f"[debug:{plat}] €{item.price_eur} | {item.title[:55]} -> {reason}",
                        file=sys.stderr,
                    )

        statuses.append(st)

    db.commit()

    rank_fn = profile.rank_score or (lambda x: x.discount_pct + (12.0 if x.price_drop_eur > 0 else 0.0))
    display_bargains.sort(key=rank_fn, reverse=True)
    notify_bargains.sort(key=rank_fn, reverse=True)
    near_misses.sort(key=lambda x: (x.total_eur / x.threshold_eur) if x.threshold_eur else 99.0)

    ai_queued_count = 0
    if use_bg_ai:
        ai_queued_count = db.count_unverified_bargains(max_attempts=3)
        if ai_queued_count > 0 and get_cooldown_remaining("gemini") <= 0:
            spawn_ai_worker(profile.name, db_path, args)
    elif gemini_keys and args.ai_max > 0:
        models = list(DEFAULT_GEMINI_MODELS)
        if args.ai_model:
            models = [args.ai_model] + [m for m in models if m != args.ai_model]

        primary_pool = list(display_bargains) if args.ai_all else list(notify_bargains)
        to_verify: list[Listing] = []
        queued_keys: set[str] = set()
        for item in primary_pool:
            if len(to_verify) >= args.ai_max:
                break
            if item.ai_score is not None and not item.is_new and not args.ai_all:
                continue
            if item.canonical_key in queued_keys:
                continue
            queued_keys.add(item.canonical_key)
            to_verify.append(item)

        remaining = args.ai_max - len(to_verify)
        if remaining > 0:
            to_verify.extend(
                db.get_unverified_bargains(profile, remaining, queued_keys, max_age_hours=72, max_attempts=3)
            )

        if to_verify:
            with httpx.Client(follow_redirects=True) as ai_client:
                verified = verify_deals_batch_with_gemini(
                    ai_client,
                    profile,
                    to_verify,
                    gemini_keys,
                    models=models,
                    batch_size=args.ai_batch_size,
                    max_workers=3,
                    fetch_pages=(len(to_verify) <= 20),
                    debug=args.debug,
                )
            verified_keys = {item.canonical_key for item in verified}
            for item in to_verify:
                if item.canonical_key in verified_keys:
                    db.update_ai_result(item, clear_notify=True, inc_attempts=True)
                else:
                    db.bump_ai_attempt(item.canonical_key, clear_notify=False)

    def ai_passes(item: Listing) -> bool:
        if item.ai_score is None:
            return True
        if item.ai_confirmed is False:
            return False
        return item.ai_score >= args.ai_min_score

    rejected_ai = [b for b in display_bargains if not ai_passes(b)]
    display_bargains = [b for b in display_bargains if ai_passes(b)]
    notify_bargains = [b for b in notify_bargains if ai_passes(b)]

    def final_rank(item: Listing) -> tuple[int, float]:
        return (item.ai_score if item.ai_score is not None else 6, rank_fn(item))

    display_bargains.sort(key=final_rank, reverse=True)
    notify_bargains.sort(key=final_rank, reverse=True)

    report = render_markdown(
        profile,
        statuses,
        display_bargains,
        rejected_ai,
        near_misses,
        make_offers,
        show_all=args.include_seen,
        ai_queued_count=ai_queued_count,
    )
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(report, encoding="utf-8")
    print(report)

    if not use_bg_ai and not args.no_notify and notify_bargains:
        with httpx.Client(follow_redirects=True) as notify_client:
            send_notifications(notify_client, profile, secrets, notify_bargains)


def main() -> int:
    parser = argparse.ArgumentParser(description="Modular Pan-European Deal Hunter (Parallel + Rate-Limit Safe + Gemini)")
    parser.add_argument(
        "profile",
        nargs="?",
        help="Hunt profile name (e.g. nikon, parts, sd_card). Omit with --list to show installed profiles.",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="List all available hunt profiles and exit",
    )
    parser.add_argument(
        "--platforms",
        default="",
        help="Comma-separated platforms overriding the profile default",
    )
    parser.add_argument(
        "--free-only",
        action="store_true",
        help="Only run the profile's 100%% free direct platforms",
    )
    parser.add_argument(
        "--skip-apify",
        action="store_true",
        help="Skip Apify platforms (subito, leboncoin, vinted Apify fallback)",
    )
    parser.add_argument(
        "--ebay-mode",
        choices=("compact", "full"),
        default="compact",
        help="SerpApi eBay / Amazon job set (compact or full)",
    )
    parser.add_argument(
        "--include-seen",
        action="store_true",
        help="Display all matching bargains even if already seen in SQLite",
    )
    parser.add_argument(
        "--no-notify",
        action="store_true",
        help="Disable push notifications for this run",
    )
    parser.add_argument(
        "--no-ai",
        action="store_true",
        help="Disable Step-2 Gemini webpage verification and 1-10 scoring",
    )
    parser.add_argument(
        "--ai-bg",
        action="store_true",
        help="Run Step-2 Gemini verification & alerts in a detached background worker (non-blocking)",
    )
    parser.add_argument(
        "--ai-worker",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--ai-all",
        action="store_true",
        help="Run Gemini verification synchronously on all displayed bargains (even already-seen ones)",
    )
    parser.add_argument(
        "--ai-min-score",
        type=int,
        default=5,
        help="Minimum Gemini 1-10 rating required to confirm & notify a deal (default: 5)",
    )
    parser.add_argument(
        "--ai-max",
        type=int,
        default=200,
        help="Maximum listings to verify with Gemini per sweep/worker backfill (default: 200)",
    )
    parser.add_argument(
        "--ai-batch-size",
        type=int,
        default=100,
        help="Number of listings rated together per Gemini API call (default: 100)",
    )
    parser.add_argument(
        "--ai-model",
        default="",
        help="Preferred Gemini model ID (default: gemini-4-hydrogen with automatic fallbacks)",
    )
    parser.add_argument(
        "--watch",
        type=float,
        default=0.0,
        metavar="MINUTES",
        help="Loop continuously every N minutes",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Print rejected listings & fetch diagnostics to stderr",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=None,
        help="Override SQLite state database path",
    )
    args = parser.parse_args()

    if args.list or not args.profile:
        profiles = discover_profiles()
        print("Available deal-hunter profiles:")
        for name in sorted(profiles):
            p = profiles[name]
            print(f"  - {name:<12} {p.description} (default: {','.join(p.default_platforms)})")
        return 0 if args.list else 1

    try:
        profile = load_profile(args.profile)
    except KeyError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    data_dir = XDG_DATA / profile.data_dir_name
    db_path = args.db or (data_dir / "seen.db")
    report_path = data_dir / "latest-report.md"
    secrets = load_secrets()

    if args.ai_worker:
        return run_ai_worker(profile, args, secrets, db_path)

    if args.free_only:
        selected = list(profile.free_platforms)
    elif args.platforms:
        selected = [p.strip().lower() for p in args.platforms.split(",") if p.strip()]
    else:
        selected = list(profile.default_platforms)

    if args.skip_apify:
        selected = [p for p in selected if p not in {"subito", "leboncoin"}]

    db = SeenDB(db_path, min_drop_eur=profile.min_drop_eur)

    try:
        while True:
            run_sweep(profile, args, selected, secrets, db, db_path, report_path)
            if args.watch <= 0:
                break
            print(f"[watch:{profile.name}] Sleeping {args.watch:g} min before next sweep...", file=sys.stderr)
            time.sleep(args.watch * 60.0)
    except KeyboardInterrupt:
        print(f"\n[watch:{profile.name}] Stopped.", file=sys.stderr)
    finally:
        db.close()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
