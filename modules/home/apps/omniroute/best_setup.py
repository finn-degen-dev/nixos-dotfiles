#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


SKIP_PATTERNS = [
    re.compile(p, re.I)
    for p in (
        r"antigravity",
        r"embedding",
        r"imagen",
        r"\bveo\b",
        r"\btts\b",
        r"whisper",
        r"native-audio",
        r"audio",
        r"lyria",
        r"robotics",
        r"computer-use",
        r"deep-research",
        r"\baqa\b",
        r"bisect",
        r"nano-banana",
        r"gemma-",
    )
]

GEMINI_PRIORITY_PATTERNS = [
    r"gemini-4-hydrogen",
    r"gemini-4",
    r"gemini-3\.1-pro",
    r"gemini-3-pro",
    r"gemini-3\.8-flash",
    r"gemini-3(\.\d+)?-flash(?!-lite)",
    r"gemini-2\.5-pro",
    r"gemini-2\.5-flash(?!-lite)",
    r"gemini-.*-pro",
    r"gemini-.*-flash(?!-lite)",
    r"gemini-.*-flash-lite",
]

GEMINI_FAST_PATTERNS = [
    r"gemini-3\.8-flash",
    r"gemini-3(\.\d+)?-flash(?!-lite)",
    r"gemini-2\.5-flash(?!-lite)",
    r"gemini-.*-flash(?!-lite)",
    r"gemini-.*-flash-lite",
]

OPENROUTER_BACKUP_PATTERNS = [
    r"google/gemini-2\.5-pro",
    r"google/gemini-2\.5-flash",
    r"anthropic/claude-sonnet",
    r"deepseek/deepseek-r1",
    r"deepseek/deepseek-chat",
    r"qwen/qwen3-coder",
]

NVIDIA_BACKUP_PATTERNS = [
    r"deepseek-ai/deepseek-v3",
    r"deepseek-ai/deepseek-r1",
    r"qwen/qwen3-coder",
    r"nvidia/nemotron-3-ultra-550b-a55b",
    r"meta/llama-3\.3-70b-instruct",
]


def extract_json(raw: str) -> Any:
    if not raw or not raw.strip():
        return None
    decoder = json.JSONDecoder()
    for idx, ch in enumerate(raw):
        if ch in "{[":
            try:
                obj, _ = decoder.raw_decode(raw[idx:])
                return obj
            except json.JSONDecodeError:
                continue
    return None


def get_omniroute_token() -> str:
    env_file = Path(os.environ.get("DATA_DIR") or (Path.home() / ".omniroute")) / ".env"
    if env_file.is_file():
        for raw in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k in (
                "MANAGEMENT_TOKEN",
                "OMNIROUTE_MANAGEMENT_TOKEN",
                "OMNIROUTE_MANAGE_KEY",
                "ADMIN_TOKEN",
                "OMNIROUTE_API_KEY",
                "API_KEY",
            ) and v:
                return v
    return ""


def http_json(url: str, method: str = "GET", body: dict[str, Any] | None = None, token: str = "") -> tuple[int, Any]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers: dict[str, str] = {}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read().decode("utf-8", errors="ignore")
            return resp.status, json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="ignore")
        try:
            return exc.code, json.loads(raw)
        except Exception:
            return exc.code, {"error": raw}
    except Exception as exc:
        return 0, {"error": str(exc)}


def fetch_models(port: int, token: str) -> list[str]:
    status, payload = http_json(f"http://127.0.0.1:{port}/v1/models", token=token)
    if status == 200 and isinstance(payload, dict) and isinstance(payload.get("data"), list):
        ids = [str(m["id"]) for m in payload["data"] if isinstance(m, dict) and m.get("id")]
        if ids:
            return ids

    res = subprocess.run(["omniroute", "models", "--json"], capture_output=True, text=True, check=False)
    if res.returncode == 0:
        parsed = extract_json(res.stdout)
        items = parsed.get("data", parsed) if isinstance(parsed, dict) else parsed
        if isinstance(items, list):
            return [str(m["id"]) for m in items if isinstance(m, dict) and m.get("id")]
    return []


def fetch_connected_providers() -> set[str]:
    res = subprocess.run(["omniroute", "providers", "list", "--json"], capture_output=True, text=True, check=False)
    if res.returncode != 0:
        return set()
    payload = extract_json(res.stdout)
    if payload is None:
        return set()
    items = payload if isinstance(payload, list) else (
        payload.get("connections") or payload.get("providers") or payload.get("data") or []
    )
    out: set[str] = set()
    for item in items:
        if isinstance(item, dict):
            prov = str(item.get("provider") or item.get("providerId") or "").lower()
            if prov:
                out.add(prov)
    return out


def fetch_combos(port: int, token: str) -> list[dict[str, Any]]:
    status, payload = http_json(f"http://127.0.0.1:{port}/api/combos", token=token)
    if status == 200:
        items = payload if isinstance(payload, list) else (payload.get("combos") or payload.get("data") or [])
        if isinstance(items, list):
            return [x for x in items if isinstance(x, dict)]

    for cmd in (["omniroute", "combo", "list", "--json"], ["omniroute", "combos", "list", "--json"]):
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if res.returncode == 0:
            parsed = extract_json(res.stdout)
            if isinstance(parsed, list):
                return [x for x in parsed if isinstance(x, dict)]
            if isinstance(parsed, dict):
                items = parsed.get("combos") or parsed.get("data") or parsed.get("items") or []
                if isinstance(items, list):
                    return [x for x in items if isinstance(x, dict)]
    return []


def is_usable_model(model_id: str) -> bool:
    if model_id.startswith("auto") or model_id in ("gemini-best", "gemini-fast"):
        return False
    return not any(p.search(model_id) for p in SKIP_PATTERNS)


def match_ranked(models: list[str], prefixes: tuple[str, ...], patterns: list[str], limit: int) -> list[str]:
    pool = [
        m for m in models
        if is_usable_model(m) and any(m.lower().startswith(px) for px in prefixes)
    ]
    selected: list[str] = []
    for pat in patterns:
        rx = re.compile(pat, re.I)
        for m in pool:
            if m not in selected and rx.search(m):
                selected.append(m)
                if len(selected) >= limit:
                    return selected
    return selected


def delete_existing_combo(port: int, token: str, name: str) -> None:
    for c in fetch_combos(port, token):
        if c.get("name") == name and c.get("id"):
            http_json(f"http://127.0.0.1:{port}/api/combos/{c['id']}", method="DELETE", token=token)

    subprocess.run(["omniroute", "combo", "delete", name, "--yes"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)


def combo_persisted(port: int, token: str, name: str) -> bool:
    for c in fetch_combos(port, token):
        if c.get("name") == name and c.get("models"):
            return True
    return False


def upsert_combo(port: int, token: str, name: str, strategy: str, models: list[str]) -> bool:
    delete_existing_combo(port, token, name)

    body = {
        "name": name,
        "strategy": strategy,
        "enabled": True,
        "models": [{"model": m} for m in models],
    }

    status, _ = http_json(f"http://127.0.0.1:{port}/api/combos", method="POST", body=body, token=token)
    if 200 <= status < 300 and combo_persisted(port, token, name):
        return True

    subprocess.run(
        ["omniroute", "api", "combos", "post-api-combos", "--body", json.dumps(body)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    if combo_persisted(port, token, name):
        return True

    for flag in ("--targets", "--models"):
        res = subprocess.run(
            ["omniroute", "combo", "create", name, "--strategy", strategy, flag, ",".join(models)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        if res.returncode == 0 and combo_persisted(port, token, name):
            return True
    return False


def switch_combo(name: str) -> None:
    res = subprocess.run(["omniroute", "combo", "switch", name], capture_output=True, text=True, check=False)
    if res.returncode != 0:
        subprocess.run(["omniroute", "combos", "switch", name], capture_output=True, text=True, check=False)


def main() -> int:
    parser = argparse.ArgumentParser(description="Auto-configure optimal Gemini-first OmniRoute combos")
    parser.add_argument("--port", type=int, default=20128)
    parser.add_argument(
        "--strategy",
        default="priority",
        choices=["priority", "round-robin", "reset-aware", "lkgp", "fill-first", "auto"],
        help="Routing strategy for gemini-best (default: priority)",
    )
    args = parser.parse_args()

    token = get_omniroute_token()
    all_models = fetch_models(args.port, token)
    connected = fetch_connected_providers()

    gemini_best_models = match_ranked(all_models, ("gemini/", "google/"), GEMINI_PRIORITY_PATTERNS, limit=6)
    gemini_fast_models = match_ranked(all_models, ("gemini/", "google/"), GEMINI_FAST_PATTERNS, limit=4)

    if not gemini_best_models and ("gemini" in connected or not connected):
        gemini_best_models = [
            "gemini/gemini-4-hydrogen",
            "gemini/gemini-3.1-pro",
            "gemini/gemini-3.8-flash",
            "gemini/gemini-2.5-pro",
            "gemini/gemini-2.5-flash",
        ]
    if not gemini_fast_models and ("gemini" in connected or not connected):
        gemini_fast_models = [
            "gemini/gemini-3.8-flash",
            "gemini/gemini-2.5-flash",
        ]

    or_backups = match_ranked(all_models, ("openrouter/", "open_router/"), OPENROUTER_BACKUP_PATTERNS, limit=3)
    if not or_backups and ("openrouter" in connected or "open_router" in connected):
        or_backups = [
            "openrouter/google/gemini-2.5-pro",
            "openrouter/google/gemini-2.5-flash",
        ]

    nv_backups = match_ranked(all_models, ("nvidia/", "nvidia_nim/"), NVIDIA_BACKUP_PATTERNS, limit=3)
    if not nv_backups and ("nvidia" in connected or "nvidia_nim" in connected):
        nv_backups = [
            "nvidia/nvidia/nemotron-3-ultra-550b-a55b",
        ]

    best_chain: list[str] = []
    for m in gemini_best_models + or_backups + nv_backups:
        if m not in best_chain:
            best_chain.append(m)

    fast_chain: list[str] = []
    for m in gemini_fast_models + or_backups[:1] + nv_backups[:1]:
        if m not in fast_chain:
            fast_chain.append(m)

    if not best_chain:
        print("No usable models found yet. Check 'omniroute providers list' and 'sops-edit'.", file=sys.stderr)
        return 1

    ok_best = upsert_combo(args.port, token, "gemini-best", args.strategy, best_chain)
    ok_fast = upsert_combo(args.port, token, "gemini-fast", "round-robin", fast_chain) if fast_chain else True

    if ok_best:
        switch_combo("gemini-best")
        print(f"Configured combo 'gemini-best' (strategy={args.strategy}):")
        for idx, m in enumerate(best_chain, start=1):
            print(f"  {idx}. {m}")
    else:
        print("Warning: Could not persist 'gemini-best' via API/CLI; falling back to 'auto/coding'.", file=sys.stderr)

    if ok_fast and fast_chain:
        print("Configured combo 'gemini-fast' (strategy=round-robin):")
        for idx, m in enumerate(fast_chain, start=1):
            print(f"  {idx}. {m}")

    subprocess.run(["omniroute", "doctor"], check=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
