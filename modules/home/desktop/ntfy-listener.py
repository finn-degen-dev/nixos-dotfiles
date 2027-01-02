#!/usr/bin/env python3
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any


XDG_CONFIG = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
XDG_DATA = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))
XDG_STATE = Path(os.environ.get("XDG_STATE_HOME") or (Path.home() / ".local" / "state"))

SOPS_ENV_PATH = XDG_CONFIG / "ntfy" / "sops.env"
FALLBACK_ENV_PATH = XDG_CONFIG / "nikon-deals.env"

NTFY_DATA_DIR = XDG_DATA / "ntfy"
JSONL_PATH = NTFY_DATA_DIR / "notifications.jsonl"
MD_PATH = NTFY_DATA_DIR / "notifications.md"
NIKON_MD_PATH = XDG_DATA / "nikon-deals" / "notifications.md"
PARTS_MD_PATH = XDG_DATA / "parts-deals" / "notifications.md"
CONTROLLERS_MD_PATH = XDG_DATA / "controller-deals" / "notifications.md"
MICE_MD_PATH = XDG_DATA / "mouse-deals" / "notifications.md"
YT_MD_PATH = XDG_DATA / "yt-radar" / "notifications.md"

STATE_DIR = XDG_STATE / "ntfy"
STATE_PATH = STATE_DIR / "state.json"

MAX_SEEN_IDS = 1000
RUNNING = True


def _stop_handler(_sig: int, _frame: Any) -> None:
    global RUNNING
    RUNNING = False


def parse_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k and v:
            values[k] = v
    return values


def normalize_ntfy_url(raw: str) -> str:
    url = raw.strip().rstrip("/")
    if not url:
        return ""
    if not url.startswith(("http://", "https://")):
        url = f"https://ntfy.sh/{url.lstrip('/')}"
    return url


def load_ntfy_config() -> tuple[str, str]:
    cfg: dict[str, str] = {}
    for candidate in (FALLBACK_ENV_PATH, SOPS_ENV_PATH):
        cfg.update(parse_env_file(candidate))
    if os.environ.get("NTFY_URL"):
        cfg["NTFY_URL"] = os.environ["NTFY_URL"].strip()
    if os.environ.get("NTFY_TOKEN"):
        cfg["NTFY_TOKEN"] = os.environ["NTFY_TOKEN"].strip()
    return normalize_ntfy_url(cfg.get("NTFY_URL", "")), cfg.get("NTFY_TOKEN", "").strip()


def load_state() -> dict[str, Any]:
    if STATE_PATH.is_file():
        try:
            data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {
                    "last_time": int(data.get("last_time") or 0),
                    "seen_ids": [str(x) for x in (data.get("seen_ids") or [])][-MAX_SEEN_IDS:],
                }
        except Exception:
            pass
    return {"last_time": 0, "seen_ids": []}


def save_state(state: dict[str, Any]) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    trimmed = {
        "last_time": int(state.get("last_time") or 0),
        "seen_ids": list(state.get("seen_ids") or [])[-MAX_SEEN_IDS:],
    }
    tmp = STATE_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(trimmed, indent=2), encoding="utf-8")
    os.replace(tmp, STATE_PATH)


def is_nikon_msg(msg: dict[str, Any]) -> bool:
    tags = [str(t).lower() for t in (msg.get("tags") or [])]
    blob = f"{msg.get('title', '')} {msg.get('message', '')}".lower()
    return "nikon" in blob or ("camera" in tags and "moneybag" in tags)


def is_parts_msg(msg: dict[str, Any]) -> bool:
    tags = [str(t).lower() for t in (msg.get("tags") or [])]
    blob = f"{msg.get('title', '')} {msg.get('message', '')}".lower()
    return "parts/laptop" in blob or "parts deals" in blob or ("computer" in tags and "moneybag" in tags)


def is_controllers_msg(msg: dict[str, Any]) -> bool:
    tags = [str(t).lower() for t in (msg.get("tags") or [])]
    blob = f"{msg.get('title', '')} {msg.get('message', '')}".lower()
    return "controller deals" in blob or ("video_game" in tags and "moneybag" in tags)


def is_mice_msg(msg: dict[str, Any]) -> bool:
    tags = [str(t).lower() for t in (msg.get("tags") or [])]
    blob = f"{msg.get('title', '')} {msg.get('message', '')}".lower()
    return "mouse deals" in blob or ("computer_mouse" in tags and "moneybag" in tags)


def is_yt_radar_msg(msg: dict[str, Any]) -> bool:
    blob = f"{msg.get('title', '')} {msg.get('message', '')}".lower()
    return "yt radar" in blob or "youtube radar" in blob


def format_markdown_entry(record: dict[str, Any]) -> str:
    ts = record.get("received_at") or ""
    title = record.get("title") or record.get("topic") or "ntfy"
    topic = record.get("topic") or ""
    prio = record.get("priority", 3)
    tags = [str(t) for t in (record.get("tags") or []) if str(t)]
    click = str(record.get("click") or "").strip()
    body = str(record.get("message") or "").strip()

    meta_parts = []
    if topic:
        meta_parts.append(f"**Topic:** `{topic}`")
    meta_parts.append(f"**Priority:** {prio}")
    if tags:
        meta_parts.append(f"**Tags:** `{', '.join(tags)}`")
    if click:
        meta_parts.append(f"**Link:** {click}")

    lines = [
        f"## {ts} — {title}",
        f"- {' | '.join(meta_parts)}",
        "",
        body or "_(empty message)_",
        "",
    ]
    return "\n".join(lines) + "\n"


def append_markdown(path: Path, header: str, entry: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    need_header = not path.exists() or path.stat().st_size == 0
    with path.open("a", encoding="utf-8") as f:
        if need_header:
            f.write(f"# {header}\n\n")
        f.write(entry)


def save_notification(msg: dict[str, Any]) -> dict[str, Any]:
    event_time = int(msg.get("time") or time.time())
    local_ts = dt.datetime.fromtimestamp(event_time).astimezone().strftime("%Y-%m-%d %H:%M:%S")
    record = {
        "id": str(msg.get("id") or ""),
        "time": event_time,
        "received_at": local_ts,
        "topic": str(msg.get("topic") or ""),
        "title": str(msg.get("title") or ""),
        "message": str(msg.get("message") or ""),
        "priority": int(msg.get("priority") or 3),
        "tags": [str(t) for t in (msg.get("tags") or []) if str(t)],
        "click": str(msg.get("click") or ""),
    }

    NTFY_DATA_DIR.mkdir(parents=True, exist_ok=True)
    with JSONL_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")

    md_entry = format_markdown_entry(record)
    append_markdown(MD_PATH, "ntfy Notification Archive", md_entry)
    if is_nikon_msg(record):
        append_markdown(NIKON_MD_PATH, "Nikon 1 Deals — Saved Notifications", md_entry)
    if is_parts_msg(record):
        append_markdown(PARTS_MD_PATH, "Parts & Laptop Steals — Saved Notifications", md_entry)
    if is_controllers_msg(record):
        append_markdown(CONTROLLERS_MD_PATH, "Controller Deals — Saved Notifications", md_entry)
    if is_mice_msg(record):
        append_markdown(MICE_MD_PATH, "Mouse Deals — Saved Notifications", md_entry)
    if is_yt_radar_msg(record):
        append_markdown(YT_MD_PATH, "DACH YouTube Radar — Saved Notifications", md_entry)

    return record


def pick_icon(record: dict[str, Any]) -> str:
    tags = {t.lower() for t in record.get("tags", [])}
    title_low = record.get("title", "").lower()
    if is_nikon_msg(record) or "camera" in tags:
        return "camera-photo"
    if is_controllers_msg(record) or "video_game" in tags:
        return "input-gaming"
    if is_mice_msg(record) or "computer_mouse" in tags:
        return "input-mouse"
    if is_parts_msg(record) or "computer" in tags:
        return "computer"
    if is_yt_radar_msg(record) or "tv" in tags:
        return "video-x-generic"
    if tags & {"warning", "rotating_light", "x", "skull"} or "failed" in title_low or "error" in title_low:
        return "dialog-error"
    return "dialog-information"


def desktop_notify(record: dict[str, Any]) -> None:
    if not shutil.which("notify-send"):
        return
    prio = int(record.get("priority") or 3)
    urgency = "critical" if prio >= 4 else ("low" if prio <= 2 else "normal")
    title = record.get("title") or f"ntfy: {record.get('topic') or 'Notification'}"
    body = (record.get("message") or "").strip()
    if len(body) > 700:
        body = body[:697].rstrip() + "..."
    icon = pick_icon(record)

    cmd = ["notify-send", "-a", "ntfy", "-u", urgency, "-i", icon, "--", title, body]
    try:
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=False)
    except Exception:
        pass


def run_listener() -> int:
    signal.signal(signal.SIGTERM, _stop_handler)
    signal.signal(signal.SIGINT, _stop_handler)

    state = load_state()
    seen_set = set(state["seen_ids"])
    backoff = 2.0

    while RUNNING:
        ntfy_url, ntfy_token = load_ntfy_config()
        if not ntfy_url:
            print("[ntfy-listener] NTFY_URL not configured yet; waiting 60s...", file=sys.stderr, flush=True)
            for _ in range(60):
                if not RUNNING:
                    return 0
                time.sleep(1)
            continue

        since_param = str(max(1, state["last_time"] - 5)) if state["last_time"] > 0 else "24h"
        stream_url = f"{ntfy_url}/json?{urllib.parse.urlencode({'since': since_param})}"
        headers = {
            "User-Agent": "nixos-dotfiles-ntfy-listener/1.0",
            "Accept": "application/x-ndjson, application/json",
        }
        if ntfy_token:
            headers["Authorization"] = f"Bearer {ntfy_token}"

        req = urllib.request.Request(stream_url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=90) as resp:
                backoff = 2.0
                while RUNNING:
                    raw_line = resp.readline()
                    if not raw_line:
                        break
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line:
                        continue
                    try:
                        msg = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(msg, dict):
                        continue
                    if msg.get("event") != "message":
                        continue

                    msg_id = str(msg.get("id") or "")
                    if msg_id and msg_id in seen_set:
                        continue

                    record = save_notification(msg)
                    desktop_notify(record)

                    if msg_id:
                        state["seen_ids"].append(msg_id)
                        seen_set.add(msg_id)
                        if len(state["seen_ids"]) > MAX_SEEN_IDS:
                            state["seen_ids"] = state["seen_ids"][-MAX_SEEN_IDS:]
                            seen_set = set(state["seen_ids"])
                    if record["time"] > state["last_time"]:
                        state["last_time"] = record["time"]
                    save_state(state)
        except urllib.error.HTTPError as exc:
            print(f"[ntfy-listener] HTTP {exc.code} from ntfy; retrying in {backoff:.0f}s", file=sys.stderr, flush=True)
        except Exception as exc:
            if RUNNING:
                print(f"[ntfy-listener] Stream interrupted ({type(exc).__name__}: {exc}); reconnecting in {backoff:.0f}s", file=sys.stderr, flush=True)

        if not RUNNING:
            break
        sleep_until = time.monotonic() + backoff
        while RUNNING and time.monotonic() < sleep_until:
            time.sleep(0.5)
        backoff = min(30.0, backoff * 2.0)

    return 0


def run_history(args: argparse.Namespace) -> int:
    if not JSONL_PATH.is_file():
        print(f"No saved ntfy notifications yet ({JSONL_PATH}).")
        return 0

    records: list[dict[str, Any]] = []
    for line in JSONL_PATH.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if args.nikon and not is_nikon_msg(rec):
            continue
        if args.parts and not is_parts_msg(rec):
            continue
        if args.controllers and not is_controllers_msg(rec):
            continue
        if args.mice and not is_mice_msg(rec):
            continue
        if args.yt and not is_yt_radar_msg(rec):
            continue
        if args.grep:
            hay = f"{rec.get('title', '')} {rec.get('message', '')} {' '.join(rec.get('tags') or [])}".lower()
            if args.grep.lower() not in hay:
                continue
        records.append(rec)

    selected = records[-args.limit:] if args.limit > 0 else records
    if args.json:
        print(json.dumps(selected, indent=2, ensure_ascii=False))
        return 0

    if not selected:
        print("No matching notifications found.")
        return 0

    for rec in selected:
        ts = rec.get("received_at") or ""
        title = rec.get("title") or rec.get("topic") or "ntfy"
        tags = ",".join(rec.get("tags") or [])
        tag_str = f" [{tags}]" if tags else ""
        print(f"=== {ts} | {title}{tag_str} ===")
        msg = str(rec.get("message") or "").strip()
        if msg:
            print(msg)
        if rec.get("click"):
            print(f"Link: {rec['click']}")
        print("")

    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="ntfy desktop notification listener & local archive viewer")
    parser.add_argument("--history", action="store_true", help="Print saved notifications instead of listening")
    parser.add_argument("-n", "--limit", type=int, default=15, help="Number of recent notifications to show (0 = all)")
    parser.add_argument("--nikon", action="store_true", help="Filter for Nikon 1 deal notifications")
    parser.add_argument("--parts", action="store_true", help="Filter for Parts & Laptop deal notifications")
    parser.add_argument("--controllers", action="store_true", help="Filter for Controller deal notifications")
    parser.add_argument("--mice", action="store_true", help="Filter for Mouse deal notifications")
    parser.add_argument("--yt", action="store_true", help="Filter for DACH YouTube Radar notifications")
    parser.add_argument("--grep", default="", help="Case-insensitive text filter for --history")
    parser.add_argument("--json", action="store_true", help="Output JSON array in --history mode")
    args = parser.parse_args()

    if args.history:
        return run_history(args)
    return run_listener()


if __name__ == "__main__":
    raise SystemExit(main())
