#!/usr/bin/env python3
"""Step-2 webpage inspection and large-batch 1-10 deal confirmation via Gemini API (zero extra deps)."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import os
import re
import sys
import threading
import time
from pathlib import Path
from typing import Any

import httpx
from bs4 import BeautifulSoup

from common import (
    GEMINI_BACKOFF_STEPS,
    HuntProfile,
    Listing,
    XDG_CONFIG,
    clear_rate_limit,
    get_cooldown_remaining,
    parse_retry_after,
    record_rate_limit,
)


DEFAULT_GEMINI_MODELS: list[str] = [
    "gemini-4-hydrogen",
    "gemini-3.8-flash",
    "gemini-3.5-flash-lite",
    "gemini-2.5-flash",
]


def _clean_key_token(token: str) -> str:
    token = token.strip()
    while True:
        prev = token
        token = token.strip("[]()'\" \t\r\n")
        if token.startswith('\\"') and token.endswith('\\"'):
            token = token[2:-2]
        if token.startswith("\\'") and token.endswith("\\'"):
            token = token[2:-2]
        token = token.strip("[]()'\" \t\r\n")
        if token == prev:
            break
    return token


def _split_keys(raw_val: str) -> list[str]:
    raw_val = raw_val.strip()
    if not raw_val:
        return []
    try:
        parsed = json.loads(raw_val)
        if isinstance(parsed, str):
            try:
                parsed = json.loads(parsed)
            except Exception:
                pass
        if isinstance(parsed, list):
            return [_clean_key_token(str(x)) for x in parsed if _clean_key_token(str(x))]
        if isinstance(parsed, str) and parsed.strip():
            raw_val = parsed.strip()
    except Exception:
        pass
    out: list[str] = []
    for part in re.split(r"[,\s;]+", raw_val):
        tok = _clean_key_token(part)
        if tok and not tok.startswith("#"):
            out.append(tok)
    return out


def load_gemini_keys() -> list[str]:
    keys: list[str] = []
    seen: set[str] = set()

    def add_raw(raw: str) -> None:
        for k in _split_keys(raw):
            if k not in seen:
                seen.add(k)
                keys.append(k)

    for env_var in ("GEMINI_API_KEY", "GEMINI_API_KEYS"):
        if os.environ.get(env_var):
            add_raw(os.environ[env_var])

    keys_file = os.environ.get("DEAL_HUNTER_GEMINI_KEYS_FILE", "").strip()
    if keys_file and Path(keys_file).is_file():
        add_raw(Path(keys_file).read_text(encoding="utf-8", errors="ignore"))

    env_candidates = [
        Path(os.environ["DEAL_HUNTER_OMNIROUTE_ENV"]) if os.environ.get("DEAL_HUNTER_OMNIROUTE_ENV") else None,
        XDG_CONFIG / "omniroute" / "sops.env",
        XDG_CONFIG / "deal-hunter" / "sops.env",
        XDG_CONFIG / "deal-hunter.env",
        XDG_CONFIG / "nikon-deals.env",
        Path(".env"),
    ]
    for path in env_candidates:
        if not path or not path.is_file():
            continue
        for raw_line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip().upper() in ("GEMINI_API_KEY", "GEMINI_API_KEYS", "GOOGLE_API_KEY", "GOOGLE_API_KEYS"):
                add_raw(v)

    return keys


def _extract_json_payload(raw: str) -> Any:
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except Exception:
        pass
    decoder = json.JSONDecoder()
    for idx, ch in enumerate(text):
        if ch in "{[":
            try:
                obj, _ = decoder.raw_decode(text[idx:])
                return obj
            except json.JSONDecodeError:
                continue
    raise ValueError("Gemini response did not contain valid JSON")


def _compact_ws(text: str, limit: int = 1200) -> str:
    cleaned = re.sub(r"[ \t]+", " ", text)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()[:limit]


def fetch_listing_page(client: httpx.Client, item: Listing, char_limit: int = 1200) -> tuple[str, str]:
    """Fetch listing webpage and return (status, extracted_text).

    status is one of: 'ok', 'gone', 'cooldown', 'blocked', 'error'.
    """
    if not item.url or not item.url.startswith(("http://", "https://")):
        return "error", ""

    if get_cooldown_remaining(item.platform) > 0:
        return "cooldown", "Platform currently in rate-limit cooldown"

    headers = {
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:135.0) Gecko/20100101 Firefox/135.0",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "de-DE,de;q=0.9,en;q=0.8,nl;q=0.7",
    }
    try:
        resp = client.get(item.url, headers=headers, timeout=10.0, follow_redirects=True)
    except Exception as exc:
        return "error", f"Fetch error: {type(exc).__name__}"

    if resp.status_code in (404, 410):
        return "gone", f"HTTP {resp.status_code}"
    if resp.status_code in (401, 403, 429, 503):
        retry_after = parse_retry_after(resp)
        record_rate_limit(item.platform, f"detail HTTP {resp.status_code}", retry_after=retry_after)
        return "blocked", f"HTTP {resp.status_code}"
    if resp.status_code >= 400:
        return "error", f"HTTP {resp.status_code}"

    html_text = resp.text
    low = html_text.lower()
    if (
        "validatecaptcha" in low
        or "just a moment..." in low
        or "cf-browser-verification" in low
        or "zu viele anfragen" in low
        or "too many requests" in low
    ):
        record_rate_limit(item.platform, "detail bot check / rate limit")
        return "blocked", "Bot protection page"

    soup = BeautifulSoup(html_text, "html.parser")
    parts: list[str] = []

    if item.platform == "kleinanzeigen":
        if soup.select_one("#viewad-cntr-num") is None and ("anzeige ist nicht mehr verfügbar" in low or "wurde gelöscht" in low):
            return "gone", "Kleinanzeigen ad removed"
        for sel, lbl in (
            ("#viewad-title", "Title"),
            ("#viewad-price", "Price"),
            (".boxedarticle--details--shipping", "Shipping"),
            ("#viewad-locality", "Location"),
            ("#viewad-details", "Details"),
            ("#viewad-description-text", "Description"),
            ("#viewad-contact", "Seller"),
        ):
            el = soup.select_one(sel)
            if el:
                txt = el.get_text(" ", strip=True)
                if txt:
                    parts.append(f"{lbl}: {txt}")
        if soup.select_one(".is-reserved, [data-testid='ad-reserved']"):
            parts.insert(0, "STATUS: RESERVED")

    elif item.platform == "willhaben":
        script = soup.find("script", id="__NEXT_DATA__")
        if script and script.string:
            try:
                data = json.loads(script.string)
                page_props = (data.get("props") or {}).get("pageProps") or {}
                advert = page_props.get("advertDetails") or page_props.get("advert") or {}
                if isinstance(advert, dict) and advert:
                    desc = advert.get("description") or ""
                    status = advert.get("advertStatus") or ""
                    if status:
                        parts.append(f"Status: {status}")
                    if desc:
                        parts.append(f"Title: {desc}")
                    attrs = (advert.get("attributes") or {}).get("attribute") or []
                    for a in attrs:
                        name = str(a.get("name") or "")
                        vals = a.get("values") or []
                        if vals and name in ("BODY_DYN", "PRICE", "PRICE/AMOUNT", "STATE", "LOCATION", "CONDITION", "PAYLIVERY"):
                            parts.append(f"{name}: {vals[0]}")
            except Exception:
                pass

    elif item.platform in ("marktplaats", "2dehands"):
        for sel, lbl in (
            ("h1", "Title"),
            (".ListingHeader-price, [data-testid='listing-price']", "Price"),
            (".ListingHeader-status, .StatusBadge-root", "Status"),
            (".Description-description, [data-testid='description']", "Description"),
            (".Attributes-list, .Attributes-root", "Attributes"),
        ):
            el = soup.select_one(sel)
            if el:
                txt = el.get_text(" ", strip=True)
                if txt:
                    parts.append(f"{lbl}: {txt}")

    elif item.platform == "vinted":
        for meta_prop in ("og:title", "og:description", "product:price:amount", "product:price:currency"):
            m = soup.find("meta", attrs={"property": meta_prop}) or soup.find("meta", attrs={"name": meta_prop})
            if m and m.get("content"):
                parts.append(f"{meta_prop}: {m['content']}")

    if not parts:
        for tag in soup(["script", "style", "noscript", "svg", "header", "footer", "nav"]):
            tag.decompose()
        body_text = soup.get_text("\n", strip=True)
        if body_text:
            parts.append(body_text)

    extracted = _compact_ws("\n".join(parts), limit=char_limit)
    return ("ok", extracted) if extracted else ("blocked", "Empty page text")


def _fetch_pages_parallel(
    items: list[Listing],
    max_workers: int = 3,
    char_limit: int = 1200,
) -> list[tuple[str, str]]:
    if len(items) <= 1 or max_workers <= 1:
        with httpx.Client(follow_redirects=True) as single_client:
            return [fetch_listing_page(single_client, it, char_limit=char_limit) for it in items]

    tls = threading.local()
    clients: list[httpx.Client] = []
    clients_lock = threading.Lock()

    def get_client() -> httpx.Client:
        c = getattr(tls, "client", None)
        if c is None:
            c = httpx.Client(follow_redirects=True)
            tls.client = c
            with clients_lock:
                clients.append(c)
        return c

    def work(it: Listing) -> tuple[str, str]:
        return fetch_listing_page(get_client(), it, char_limit=char_limit)

    try:
        with ThreadPoolExecutor(max_workers=min(max_workers, len(items))) as pool:
            return list(pool.map(work, items))
    finally:
        for c in clients:
            try:
                c.close()
            except Exception:
                pass


def _call_gemini_json(
    client: httpx.Client,
    keys: list[str],
    models: list[str],
    system_instruction: str,
    prompt: str,
    timeout: float = 90.0,
    debug: bool = False,
) -> tuple[Any | None, str, str]:
    rem = get_cooldown_remaining("gemini")
    if rem > 0:
        return None, "", f"Gemini cooldown ({int(rem)}s remaining)"

    body = {
        "systemInstruction": {"parts": [{"text": system_instruction}]},
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "temperature": 0.2,
            "maxOutputTokens": 16384,
        },
    }

    last_err = ""
    saw_rate_limit = False
    max_retry_after: int | None = None

    for model in models:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        for idx, api_key in enumerate(keys, start=1):
            try:
                resp = client.post(
                    url,
                    headers={
                        "Content-Type": "application/json",
                        "x-goog-api-key": api_key,
                    },
                    json=body,
                    timeout=timeout,
                )
                if resp.status_code == 200:
                    clear_rate_limit("gemini")
                    payload = resp.json()
                    cands = payload.get("candidates") or []
                    if not cands:
                        last_err = f"{model}#k{idx}: empty candidates"
                        continue
                    parts = (cands[0].get("content") or {}).get("parts") or []
                    raw_text = "".join(p.get("text", "") for p in parts if isinstance(p, dict))
                    return _extract_json_payload(raw_text), model, ""
                if resp.status_code == 404:
                    last_err = f"{model}: 404 not found"
                    break
                if resp.status_code in (429, 503):
                    saw_rate_limit = True
                    ra = parse_retry_after(resp, min_s=15, max_s=600)
                    if ra is not None:
                        max_retry_after = max(max_retry_after or 0, ra)
                    last_err = f"{model}#k{idx}: HTTP {resp.status_code}"
                    time.sleep(1.5)
                    continue
                if resp.status_code in (500, 502):
                    last_err = f"{model}#k{idx}: HTTP {resp.status_code}"
                    time.sleep(1.0)
                    continue
                last_err = f"{model}#k{idx}: HTTP {resp.status_code} {resp.text[:140]}"
            except Exception as exc:
                last_err = f"{model}#k{idx}: {type(exc).__name__}: {str(exc)[:100]}"
            if debug:
                print(f"[ai_verify] {last_err}", file=sys.stderr)

    if saw_rate_limit:
        record_rate_limit(
            "gemini",
            last_err or "HTTP 429",
            retry_after=max_retry_after,
            backoff_steps=GEMINI_BACKOFF_STEPS,
        )

    return None, "", last_err


def _apply_verdict(item: Listing, entry: dict[str, Any], used_model: str, page_ok: bool) -> None:
    raw_score = entry.get("score")
    try:
        score = max(1, min(10, int(round(float(raw_score)))))
    except Exception:
        score = 5

    confirmed = bool(entry.get("confirmed", score >= 6))
    verdict = str(entry.get("verdict") or ("GOOD_DEAL" if confirmed else "SKIP")).strip().upper()[:24]
    reason = re.sub(r"\s+", " ", str(entry.get("reason") or "")).strip()[:160]

    red_flags = entry.get("red_flags")
    if isinstance(red_flags, list):
        flags = [str(f).strip() for f in red_flags if str(f).strip()][:2]
        if flags and not confirmed:
            suffix = f" ({', '.join(flags)})"
            if len(reason) + len(suffix) <= 180:
                reason = reason + suffix

    item.ai_score = score
    item.ai_confirmed = confirmed
    item.ai_verdict = verdict
    item.ai_reason = reason
    item.ai_model = used_model
    item.ai_page_checked = page_ok


def verify_deals_batch_with_gemini(
    client: httpx.Client,
    profile: HuntProfile,
    items: list[Listing],
    keys: list[str],
    models: list[str] | None = None,
    batch_size: int = 100,
    max_workers: int = 3,
    fetch_pages: bool = True,
    debug: bool = False,
) -> list[Listing]:
    """Verify and rate candidates in large Gemini batches (100+ items per call).

    When fetch_pages is False (used for large backfills), skips scraping detail pages
    to avoid rate-limiting classifieds and triage everything from title/price/snippet in one call.
    """
    if not keys or not items:
        return []

    model_list = list(models or DEFAULT_GEMINI_MODELS)
    override = os.environ.get("DEAL_HUNTER_GEMINI_MODEL", "").strip()
    if override and override not in model_list:
        model_list.insert(0, override)

    system_inst = (
        "You are a ruthless EU secondhand hardware & electronics deal verifier for a Germany-based buyer/flipper. "
        "You will be given a batch of candidate listings (often 20-120 at once). "
        "Evaluate EVERY listing independently to confirm whether it is a genuine, currently available bargain matching "
        "the hunt profile (NOT a knockoff, repair service, accessory/case/dongle/grip-tape/box only, reserved/sold listing, "
        "pickup-only ad, bait per-piece menu, wanted ad, missing critical parts, or unrepairable wreck). Return strict JSON only."
    )

    updated: list[Listing] = []
    chunk_size = max(1, batch_size)

    for start in range(0, len(items), chunk_size):
        chunk = items[start:start + chunk_size]
        is_large = len(chunk) > 30
        char_limit = 550 if is_large else 1200

        if fetch_pages:
            fetched = _fetch_pages_parallel(chunk, max_workers=max_workers, char_limit=char_limit)
        else:
            fetched = [("skipped", "") for _ in chunk]

        live_entries: list[tuple[int, Listing, str, str]] = []
        for idx, (item, (page_status, page_text)) in enumerate(zip(chunk, fetched)):
            if page_status == "gone":
                item.ai_score = 1
                item.ai_confirmed = False
                item.ai_verdict = "GONE"
                item.ai_reason = f"Listing already removed/unavailable ({page_text})."
                item.ai_model = "http-check"
                item.ai_page_checked = True
                updated.append(item)
            else:
                live_entries.append((idx, item, page_status, page_text))

        if not live_entries:
            continue

        batch_payload: list[dict[str, Any]] = []
        for idx, item, page_status, page_text in live_entries:
            entry_obj: dict[str, Any] = {
                "idx": idx,
                "plat": item.platform,
                "cat": item.matched_category,
                "title": item.title,
                "total": round(item.total_eur, 2),
            }
            if item.threshold_eur > 0:
                entry_obj["max"] = round(item.threshold_eur, 0)
            if item.price_eur is not None and not is_large:
                entry_obj["price"] = item.price_eur
                entry_obj["ship"] = item.shipping_eur
            if item.raw_price and item.raw_price != str(item.price_eur):
                entry_obj["raw_p"] = item.raw_price[:40]
            if item.description:
                entry_obj["snip"] = item.description[: (180 if is_large else 320)]
            if item.notes:
                entry_obj["notes"] = item.notes[:3]
            if page_status == "ok" and page_text:
                entry_obj["page"] = page_text
            batch_payload.append(entry_obj)

        reason_len = "max 90 chars" if is_large else "max 140 chars"
        prompt = f"""HUNT PROFILE: {profile.name} — {profile.title}
RULES & FLIP ECONOMICS:
{profile.ai_context or "Confirm authenticity, availability, condition, and total landed EUR value vs max."}

RATING RUBRIC (1-10):
- 9-10: Instant steal / huge flip margin, clearly genuine, easy/known fix or crazy-low working price.
- 7-8: Strong confirmed deal worth buying.
- 5-6: Borderline / modest margin or needs quick manual check.
- 1-4: False positive, repair/mod service, reserved/sold, knockoff/3rd-party, accessory/case/dongle/grip-tape/PCB/box only, missing required dongle, pickup-only, bait multi-item price, water/board-fried, or overpriced.

CANDIDATE LISTINGS ({len(batch_payload)} items):
{json.dumps(batch_payload, ensure_ascii=False)}

Return ONLY valid JSON with one entry for EVERY `idx` in the input:
{{"results":[{{"idx":0,"confirmed":true,"score":8,"verdict":"INSTANT_BUY|GOOD_DEAL|MAYBE|SKIP|FALSE_POSITIVE","reason":"{reason_len}"}}]}}
"""

        parsed, used_model, err = _call_gemini_json(
            client,
            keys,
            model_list,
            system_inst,
            prompt,
            timeout=(90.0 if is_large else 45.0),
            debug=debug,
        )
        if parsed is None:
            if debug and err:
                print(f"[ai_verify] batch ({len(live_entries)} items) failed: {err}", file=sys.stderr)
            continue

        raw_results = parsed if isinstance(parsed, list) else parsed.get("results") if isinstance(parsed, dict) else []
        if not isinstance(raw_results, list):
            continue

        by_idx: dict[int, dict[str, Any]] = {}
        for row in raw_results:
            if not isinstance(row, dict):
                continue
            try:
                r_idx = int(row.get("idx"))
            except Exception:
                continue
            by_idx[r_idx] = row

        for idx, item, page_status, _ in live_entries:
            verdict_row = by_idx.get(idx)
            if verdict_row is None:
                continue
            _apply_verdict(item, verdict_row, used_model, page_status == "ok")
            updated.append(item)

    return updated


def verify_deal_with_gemini(
    client: httpx.Client,
    profile: HuntProfile,
    item: Listing,
    keys: list[str],
    models: list[str] | None = None,
    debug: bool = False,
) -> bool:
    """Single-listing convenience wrapper around verify_deals_batch_with_gemini."""
    return bool(
        verify_deals_batch_with_gemini(
            client,
            profile,
            [item],
            keys,
            models=models,
            batch_size=1,
            max_workers=1,
            fetch_pages=True,
            debug=debug,
        )
    )
