#!/usr/bin/env python3
"""Tiny zero-dependency web UI for deal-hunter SQLite DBs (~0% CPU idle)."""
from __future__ import annotations

import argparse
import html
import os
import re
import sqlite3
import sys
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from common import read_rate_limits  # noqa: E402

XDG_DATA = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
XDG_CONFIG = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
MIN_VISIBLE_SCORE = 5


def _read_s5_profiles() -> list[str]:
    runner = SCRIPT_DIR / "s5-runner.sh"
    if not runner.is_file():
        return []
    try:
        text = runner.read_text(encoding="utf-8", errors="ignore")
        m = re.search(r"^\s*PROFILES=\(([^)]+)\)", text, re.MULTILINE)
        if m:
            return [tok.strip().strip('"').strip("'") for tok in m.group(1).split() if tok.strip()]
    except OSError:
        pass
    return []


def _load_profile_dir_maps() -> tuple[dict[str, str], dict[str, str]]:
    name_to_dir: dict[str, str] = {}
    dir_to_name: dict[str, str] = {}
    try:
        from profiles import discover_profiles

        for name, prof in discover_profiles().items():
            name_to_dir[name] = prof.data_dir_name
            dir_to_name[prof.data_dir_name] = name
    except Exception:
        pass
    return name_to_dir, dir_to_name


def discover_dbs() -> dict[str, Path]:
    dbs: dict[str, Path] = {}
    name_to_dir, dir_to_name = _load_profile_dir_maps()

    # Follow s5-runner.sh PROFILES strictly so removed profiles stop appearing even if old DBs remain on disk
    s5_profiles = _read_s5_profiles()
    if s5_profiles:
        for name in s5_profiles:
            subdir = name_to_dir.get(name, f"{name}-deals")
            dbs[name] = XDG_DATA / subdir / "seen.db"
        return dbs

    if XDG_DATA.is_dir():
        for d in sorted(XDG_DATA.iterdir()):
            db = d / "seen.db"
            if d.is_dir() and db.is_file():
                name = dir_to_name.get(d.name, d.name.removesuffix("-deals"))
                dbs.setdefault(name, db)
    return dbs


def has_gemini_key() -> bool:
    for var in ("GEMINI_API_KEY", "GEMINI_API_KEYS"):
        if os.environ.get(var, "").strip():
            return True
    keys_file = os.environ.get("DEAL_HUNTER_GEMINI_KEYS_FILE", "").strip()
    if keys_file and Path(keys_file).is_file() and Path(keys_file).stat().st_size > 0:
        return True
    for p in (
        XDG_CONFIG / "omniroute" / "sops.env",
        XDG_CONFIG / "deal-hunter" / "sops.env",
        XDG_CONFIG / "deal-hunter.env",
        XDG_CONFIG / "nikon-deals.env",
    ):
        if not p.is_file():
            continue
        try:
            for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
                s = line.strip()
                if not s or s.startswith("#") or "=" not in s:
                    continue
                k, v = s.split("=", 1)
                if k.strip().upper() in ("GEMINI_API_KEY", "GEMINI_API_KEYS", "GOOGLE_API_KEY", "GOOGLE_API_KEYS") and v.strip():
                    return True
        except OSError:
            pass
    return False


def battery_info() -> str:
    state_file = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "deal-hunter" / "battery.txt"
    if state_file.is_file():
        try:
            parts = state_file.read_text(encoding="utf-8").strip().split("|")
            cap = parts[0] if len(parts) > 0 else ""
            st = parts[1] if len(parts) > 1 else ""
            temp_raw = parts[2] if len(parts) > 2 else ""
            temp_str = f" · {int(temp_raw) / 10:.1f}°C" if temp_raw.lstrip("-").isdigit() else ""
            if cap:
                return f"S5 Battery: {cap}% ({st}{temp_str})"
        except OSError:
            pass
    bat = Path("/sys/class/power_supply/battery")
    if not bat.is_dir():
        return ""
    try:
        cap = (bat / "capacity").read_text().strip()
        st = (bat / "status").read_text().strip()
        return f"S5 Battery: {cap}% ({st})"
    except OSError:
        return ""


def active_cooldowns() -> dict[str, int]:
    now = time.time()
    out: dict[str, int] = {}
    for key, info in read_rate_limits().items():
        if not isinstance(info, dict):
            continue
        try:
            rem = float(info.get("until") or 0.0) - now
        except (TypeError, ValueError):
            continue
        if rem > 0:
            out[key] = max(1, int(round(rem / 60.0)))
    return out


def rel_time(iso_str: str) -> str:
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        mins = max(0, int((datetime.now(timezone.utc) - dt).total_seconds() // 60))
        if mins < 60:
            return f"{mins}m ago"
        hrs = mins // 60
        if hrs < 48:
            return f"{hrs}h ago"
        return f"{hrs // 24}d ago"
    except Exception:
        return iso_str[:16]


def dismiss_deal(db_path: Path, canonical_key: str) -> None:
    if not db_path.is_file() or not canonical_key:
        return
    conn = sqlite3.connect(db_path, timeout=5.0)
    try:
        conn.execute("PRAGMA busy_timeout=5000")
        cols = {row[1] for row in conn.execute("PRAGMA table_info(listings)").fetchall()}
        for col, col_type in (
            ("ai_score", "INTEGER"),
            ("ai_confirmed", "INTEGER"),
            ("ai_verdict", "TEXT"),
            ("ai_reason", "TEXT"),
            ("ai_model", "TEXT"),
            ("ai_notify", "INTEGER DEFAULT 0"),
        ):
            if col not in cols:
                conn.execute(f"ALTER TABLE listings ADD COLUMN {col} {col_type}")
        conn.execute(
            """
            UPDATE listings
            SET ai_confirmed = 0, ai_score = 0, ai_verdict = 'DISMISSED',
                ai_reason = 'Dismissed manually', ai_notify = 0
            WHERE canonical_key = ?
            """,
            (canonical_key,),
        )
        conn.commit()
    finally:
        conn.close()


def query_deals(db_path: Path, window: str, plat: str, q: str) -> tuple[list[dict], dict[str, int]]:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout=5000")
        cols = {row[1] for row in conn.execute("PRAGMA table_info(listings)").fetchall()}
        has_ai = "ai_score" in cols and "ai_confirmed" in cols
        has_notify = "ai_notify" in cols
        has_attempts = "ai_attempts" in cols
        if has_ai:
            valid_filter = (
                f"was_bargain=1 AND (ai_confirmed IS NULL OR "
                f"(ai_confirmed=1 AND (ai_score IS NULL OR ai_score>={MIN_VISIBLE_SCORE})))"
            )
            rejected_filter = f"was_bargain=1 AND (ai_confirmed=0 OR (ai_score IS NOT NULL AND ai_score<{MIN_VISIBLE_SCORE}))"
        else:
            valid_filter = "was_bargain=1"
            rejected_filter = "0"

        now = datetime.now(timezone.utc)
        t24 = (now - timedelta(hours=24)).isoformat()
        t72 = (now - timedelta(hours=72)).isoformat()
        if has_ai:
            if has_notify and has_attempts:
                queued_count = conn.execute(
                    """
                    SELECT COUNT(*) FROM listings
                    WHERE was_bargain=1 AND ai_score IS NULL
                      AND (ai_confirmed IS NULL OR ai_confirmed=1)
                      AND (COALESCE(ai_notify, 0)=1 OR (COALESCE(ai_attempts, 0)<3 AND first_seen>=?))
                    """,
                    (t72,),
                ).fetchone()[0]
            elif has_attempts:
                queued_count = conn.execute(
                    """
                    SELECT COUNT(*) FROM listings
                    WHERE was_bargain=1 AND ai_score IS NULL
                      AND (ai_confirmed IS NULL OR ai_confirmed=1)
                      AND COALESCE(ai_attempts, 0)<3 AND first_seen>=?
                    """,
                    (t72,),
                ).fetchone()[0]
            else:
                queued_count = conn.execute(
                    """
                    SELECT COUNT(*) FROM listings
                    WHERE was_bargain=1 AND ai_score IS NULL
                      AND (ai_confirmed IS NULL OR ai_confirmed=1)
                      AND first_seen>=?
                    """,
                    (t72,),
                ).fetchone()[0]
        else:
            queued_count = 0

        counts = {
            "24h": conn.execute(f"SELECT COUNT(*) FROM listings WHERE {valid_filter} AND first_seen>=?", (t24,)).fetchone()[0],
            "72h": conn.execute(f"SELECT COUNT(*) FROM listings WHERE {valid_filter} AND first_seen>=?", (t72,)).fetchone()[0],
            "top": conn.execute("SELECT COUNT(*) FROM listings WHERE was_bargain=1 AND ai_confirmed=1 AND ai_score>=7").fetchone()[0] if has_ai else 0,
            "live": conn.execute(f"SELECT COUNT(*) FROM listings WHERE {valid_filter} AND last_seen>=?", (t24,)).fetchone()[0],
            "all": conn.execute(f"SELECT COUNT(*) FROM listings WHERE {valid_filter}").fetchone()[0],
            "rejected": conn.execute(f"SELECT COUNT(*) FROM listings WHERE {rejected_filter}").fetchone()[0] if has_ai else 0,
            "queued": queued_count,
        }

        where = [rejected_filter] if (window == "rejected" and has_ai) else [valid_filter]
        params: list[str] = []
        if window == "24h":
            where.append("first_seen >= ?")
            params.append(t24)
        elif window == "72h":
            where.append("first_seen >= ?")
            params.append(t72)
        elif window == "top" and has_ai:
            where.append("ai_confirmed = 1 AND ai_score >= 7")
        elif window == "live":
            where.append("last_seen >= ?")
            params.append(t24)
        if plat:
            where.append("platform = ?")
            params.append(plat)
        if q:
            where.append("(title LIKE ? OR matched_category LIKE ?)")
            params.extend([f"%{q}%", f"%{q}%"])

        if window == "top" and has_ai:
            order = "ai_score DESC, first_seen DESC"
        elif window == "live":
            order = "last_seen DESC"
        else:
            order = "first_seen DESC"

        sql = f"SELECT * FROM listings WHERE {' AND '.join(where)} ORDER BY {order} LIMIT 250"
        rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
        for r in rows:
            if has_ai and r.get("ai_score") is None and r.get("ai_confirmed") != 0:
                notify_pending = bool(r.get("ai_notify")) if has_notify else False
                attempts = int(r.get("ai_attempts") or 0) if has_attempts else 0
                recent = str(r.get("first_seen") or "") >= t72
                r["_is_queued"] = notify_pending or (recent and attempts < 3)
            else:
                r["_is_queued"] = False
        return rows, counts
    finally:
        conn.close()


CSS = """
*{box-sizing:border-box}
body{margin:0;padding:14px;background:#0d0e11;color:#e6e6ea;font:13px/1.45 ui-monospace,SFMono-Regular,Menlo,monospace}
a{color:#7da6ff;text-decoration:none} a:hover{text-decoration:underline}
.top{display:flex;flex-wrap:wrap;gap:8px;align-items:center;justify-content:space-between;margin-bottom:12px}
.tabs{display:flex;flex-wrap:wrap;gap:6px;align-items:center}
.pill{padding:4px 10px;border-radius:6px;background:#18191e;border:1px solid #27282f;color:#c8cacf}
.pill.on{background:#4c50bc;border-color:#5b5fce;color:#fff;font-weight:600}
.pill.pending{opacity:0.65}
form.filter{display:flex;flex-wrap:wrap;gap:6px;margin:10px 0}
input,select,button{background:#131418;color:#e6e6ea;border:1px solid #27282f;border-radius:6px;padding:5px 8px;font:inherit}
button{background:#4c50bc;border-color:#4c50bc;color:#fff;cursor:pointer}
button.x{background:transparent;border-color:#27282f;color:#8c8f9a;padding:2px 6px;font-size:11px}
button.x:hover{border-color:#e05555;color:#ea6969}
.meta{color:#8c8f9a;font-size:12px}
.reason{color:#b5b7c0;font-size:11px;margin-top:3px}
table{width:100%;border-collapse:collapse;background:#131418;border:1px solid #27282f}
th,td{padding:7px 8px;border-bottom:1px solid #1e1f25;text-align:left;vertical-align:top}
th{color:#8c8f9a;font-size:11px;text-transform:uppercase;background:#18191e}
tr:hover td{background:#18191e}
.p{white-space:nowrap;color:#4cd47d;font-weight:600}
.drop{color:#e5b75f;font-size:11px}
.tag{display:inline-block;padding:1px 6px;border-radius:4px;background:#18191e;border:1px solid #27282f;color:#b5b7c0;font-size:11px}
.ai{display:inline-block;padding:1px 6px;border-radius:4px;font-size:11px;font-weight:600;white-space:nowrap}
.ai-hi{background:rgba(59,179,106,0.18);border:1px solid #3bb36a;color:#4cd47d}
.ai-mid{background:rgba(212,163,75,0.16);border:1px solid #d4a34b;color:#e5b75f}
.ai-low{background:rgba(224,85,85,0.16);border:1px solid #e05555;color:#ea6969}
.ai-wait{background:rgba(76,80,188,0.16);border:1px solid #4c50bc;color:#b5b7c0}
pre{background:#131418;border:1px solid #27282f;padding:12px;overflow:auto;white-space:pre-wrap;font-size:12px}
@media(max-width:720px){.hide-m{display:none}}
"""


def render_ai_badge(score: int | None, verdict: str = "", ai_enabled: bool = False, is_queued: bool = False) -> str:
    if verdict == "DISMISSED":
        return "<span class='ai ai-low'>hidden</span>"
    if score is None:
        return "<span class='ai ai-wait'>queued</span>" if (ai_enabled and is_queued) else "<span class=meta>-</span>"
    cls = "ai-hi" if score >= 8 else ("ai-mid" if score >= 6 else "ai-low")
    return f"<span class='ai {cls}'>{score}/10</span>"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args: object) -> None:
        return  # Keep stdout/disk completely quiet

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path != "/dismiss":
            self.send_error(404)
            return
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(min(length, 4096)).decode("utf-8", errors="ignore")
        form = parse_qs(raw)
        prof = form.get("p", [""])[0]
        key = form.get("key", [""])[0]
        back = form.get("back", ["/"])[0]
        if not back.startswith("/"):
            back = "/"

        dbs = discover_dbs()
        if prof in dbs and key:
            try:
                dismiss_deal(dbs[prof], key)
            except Exception:
                pass

        self.send_response(303)
        self.send_header("Location", back)
        self.end_headers()

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path != "/":
            self.send_error(404)
            return

        dbs = discover_dbs()
        qs = parse_qs(parsed.query)
        prof = qs.get("p", [next(iter(dbs), "")])[0]
        if prof not in dbs and dbs:
            prof = next(iter(dbs))
        window = qs.get("w", ["24h"])[0]
        plat = qs.get("plat", [""])[0]
        q = qs.get("q", [""])[0].strip()

        def link(**kw: str) -> str:
            base = {"p": prof, "w": window, "plat": plat, "q": q}
            base.update(kw)
            return "/?" + urlencode({k: v for k, v in base.items() if v})

        cur_back = link()
        ai_enabled = has_gemini_key()
        cooldowns = active_cooldowns()

        rows: list[dict] = []
        counts: dict[str, int] = {}
        if prof in dbs and dbs[prof].is_file():
            rows, counts = query_deals(dbs[prof], window, plat, q)

        body: list[str] = [f"<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><title>Deal Hunter</title><style>{CSS}</style>"]

        bat = battery_info()
        queued = counts.get("queued", 0)
        if ai_enabled:
            if "gemini" in cooldowns:
                ai_note = f"Gemini: cooldown {cooldowns['gemini']}m"
            elif queued > 0:
                ai_note = f"Gemini: ON ({queued} queued)"
            else:
                ai_note = "Gemini: ON"
        else:
            ai_note = "Gemini: no key"

        plat_cd = [f"{k} {v}m" for k, v in sorted(cooldowns.items()) if k != "gemini"]
        cd_note = f"Paused: {', '.join(plat_cd)}" if plat_cd else ""

        now_ts = time.time()
        freshest_mtime = 0.0
        for db_p in dbs.values():
            r_p = db_p.parent / "latest-report.md"
            if r_p.is_file():
                freshest_mtime = max(freshest_mtime, r_p.stat().st_mtime)

        rep_note = ""
        if prof in dbs:
            rep = dbs[prof].parent / "latest-report.md"
            if rep.is_file():
                tab_ago = max(0, int((now_ts - rep.stat().st_mtime) // 60))
                if freshest_mtime > 0:
                    s5_ago = max(0, int((now_ts - freshest_mtime) // 60))
                    rep_note = f"Last sweep: {tab_ago}m ago" if tab_ago == s5_ago else f"Last sweep: {tab_ago}m ago (S5: {s5_ago}m ago)"
                else:
                    rep_note = f"Last sweep: {tab_ago}m ago"

        prof_tabs = "".join(
            f"<a class='pill{' on' if name == prof else ''}{'' if db_p.is_file() else ' pending'}' href='{link(p=name, plat='', q='')}'>{html.escape(name)}</a>"
            for name, db_p in dbs.items()
        )
        info_bits = " · ".join(x for x in (rep_note, ai_note, cd_note, bat) if x)
        body.append(f"<div class=top><div class=tabs><b>Deal Hunter</b>{prof_tabs}</div><div class=meta>{html.escape(info_bits)}</div></div>")

        if prof not in dbs:
            body.append("<p class=meta>No deal-hunter profiles found yet.</p>")
        elif not dbs[prof].is_file():
            body.append(
                f"<p class=meta>Profile <b>{html.escape(prof)}</b> is configured and queued — waiting for its first sweep on the S5.</p>"
            )
        else:
            win_defs = [
                ("24h", f"New 24h ({counts['24h']})"),
                ("72h", f"New 72h ({counts['72h']})"),
                ("top", f"AI 7+ ({counts['top']})"),
                ("live", f"Active 24h ({counts['live']})"),
                ("all", f"All Deals ({counts['all']})"),
                ("rejected", f"Hidden ({counts['rejected']})"),
                ("report", "Latest Report"),
            ]
            win_tabs = "".join(
                f"<a class='pill{' on' if wk == window else ''}' href='{link(w=wk)}'>{html.escape(lbl)}</a>"
                for wk, lbl in win_defs
            )
            body.append(f"<div class=tabs>{win_tabs}</div>")

            if window == "report":
                rep = dbs[prof].parent / "latest-report.md"
                txt = rep.read_text(encoding="utf-8", errors="ignore") if rep.is_file() else "No report yet."
                body.append(f"<pre>{html.escape(txt)}</pre>")
            else:
                plats = ["", "kleinanzeigen", "willhaben", "marktplaats", "2dehands", "vinted", "ebay", "amazon"]
                opts = "".join(
                    f"<option value='{p}'{' selected' if p == plat else ''}>{p or 'All platforms'}</option>"
                    for p in plats
                )
                body.append(
                    f"<form class=filter method=get>"
                    f"<input type=hidden name=p value='{html.escape(prof)}'>"
                    f"<input type=hidden name=w value='{html.escape(window)}'>"
                    f"<select name=plat>{opts}</select>"
                    f"<input name=q value='{html.escape(q)}' placeholder='Filter title/category…'>"
                    f"<button type=submit>Filter</button>"
                    f"</form>"
                )
                if not rows:
                    body.append("<p class=meta>No deals match this filter.</p>")
                else:
                    show_dismiss = window != "rejected"
                    act_th = "<th></th>" if show_dismiss else ""
                    body.append(f"<table><tr><th>Price</th><th>AI</th><th>Deal</th><th>Platform</th><th class=hide-m>Category</th><th>First / Seen</th>{act_th}</tr>")
                    for r in rows:
                        price = r.get("last_price_eur") or 0.0
                        low = r.get("lowest_price_eur") or price
                        p_html = f"€{price:.0f}"
                        if low < price - 0.5:
                            p_html += f"<div class=drop>min €{low:.0f}</div>"
                        ai_reason = r.get("ai_reason") or ""
                        reason_html = f"<div class=reason>{html.escape(ai_reason)}</div>" if ai_reason else ""
                        act_td = ""
                        if show_dismiss:
                            act_td = (
                                "<td><form method=post action=/dismiss style='margin:0'>"
                                f"<input type=hidden name=p value='{html.escape(prof)}'>"
                                f"<input type=hidden name=key value='{html.escape(r['canonical_key'])}'>"
                                f"<input type=hidden name=back value='{html.escape(cur_back)}'>"
                                "<button class=x type=submit title='Hide this listing'>✕</button>"
                                "</form></td>"
                            )
                        body.append(
                            "<tr>"
                            f"<td class=p>{p_html}</td>"
                            f"<td>{render_ai_badge(r.get('ai_score'), str(r.get('ai_verdict') or ''), ai_enabled, bool(r.get('_is_queued')))}</td>"
                            f"<td><a href='{html.escape(r['url'])}' target=_blank rel=noopener>{html.escape(r['title'])}</a>{reason_html}</td>"
                            f"<td><span class=tag>{html.escape(r['platform'])}</span></td>"
                            f"<td class=hide-m>{html.escape(r.get('matched_category') or '')}</td>"
                            f"<td class=meta>{rel_time(r['first_seen'])}<br>seen {rel_time(r['last_seen'])}</td>"
                            f"{act_td}"
                            "</tr>"
                        )
                    body.append("</table>")

        payload = "".join(body).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def main() -> None:
    ap = argparse.ArgumentParser(description="Tiny deal-hunter web dashboard")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8080)
    args = ap.parse_args()
    ThreadingHTTPServer((args.host, args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
