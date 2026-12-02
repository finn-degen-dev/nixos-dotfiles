#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any


PROVIDER_RULES: list[tuple[str, list[re.Pattern[str]]]] = [
    (
        "gemini",
        [
            re.compile(r"^(GEMINI|GOOGLE)_API_KEYS?$"),
            re.compile(r"^(GEMINI|GOOGLE)_API_KEY_[A-Za-z0-9_]+$"),
        ],
    ),
    (
        "nvidia",
        [
            re.compile(r"^NVIDIA(_NIM)?_(API_)?KEYS?$"),
            re.compile(r"^NVIDIA(_NIM)?_(API_)?KEY_[A-Za-z0-9_]+$"),
        ],
    ),
    (
        "openrouter",
        [
            re.compile(r"^OPEN_?ROUTER_API_KEYS?$"),
            re.compile(r"^OPEN_?ROUTER_API_KEY_[A-Za-z0-9_]+$"),
        ],
    ),
    (
        "groq",
        [
            re.compile(r"^GROQ_API_KEYS?$"),
            re.compile(r"^GROQ_API_KEY_[A-Za-z0-9_]+$"),
        ],
    ),
    (
        "cerebras",
        [
            re.compile(r"^CEREBRAS_API_KEYS?$"),
            re.compile(r"^CEREBRAS_API_KEY_[A-Za-z0-9_]+$"),
        ],
    ),
    (
        "mistral",
        [
            re.compile(r"^MISTRAL_API_KEYS?$"),
            re.compile(r"^MISTRAL_API_KEY_[A-Za-z0-9_]+$"),
        ],
    ),
    (
        "openai",
        [
            re.compile(r"^OPENAI_API_KEYS?$"),
            re.compile(r"^OPENAI_API_KEY_[A-Za-z0-9_]+$"),
        ],
    ),
    (
        "anthropic",
        [
            re.compile(r"^ANTHROPIC_API_KEYS?$"),
            re.compile(r"^ANTHROPIC_API_KEY_[A-Za-z0-9_]+$"),
        ],
    ),
]


def natural_key(text: str) -> list[Any]:
    return [int(tok) if tok.isdigit() else tok.lower() for tok in re.split(r"(\d+)", text)]


def parse_env_file(path: Path) -> dict[str, str]:
    env_map: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip()
        if len(v) >= 2 and ((v[0] == v[-1] == '"') or (v[0] == v[-1] == "'")):
            v = v[1:-1]
        if k and v:
            env_map[k] = v
    return env_map


def split_keys(raw_val: str) -> list[str]:
    out: list[str] = []
    for part in re.split(r"[,\s;]+", raw_val.strip()):
        token = part.strip()
        if token:
            out.append(token)
    return out


def collect_provider_keys(env_map: dict[str, str]) -> dict[str, list[str]]:
    collected: dict[str, list[str]] = {}
    for provider, patterns in PROVIDER_RULES:
        seen: set[str] = set()
        ordered: list[str] = []
        matching_vars = sorted(
            [k for k in env_map if any(p.match(k) for p in patterns)],
            key=natural_key,
        )
        for var in matching_vars:
            for key_val in split_keys(env_map[var]):
                if key_val not in seen:
                    seen.add(key_val)
                    ordered.append(key_val)
        if ordered:
            collected[provider] = ordered
    return collected


def list_connections() -> list[dict[str, Any]]:
    res = subprocess.run(
        ["omniroute", "providers", "list", "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0 or not res.stdout.strip():
        return []
    try:
        payload = json.loads(res.stdout)
    except json.JSONDecodeError:
        return []
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if isinstance(payload, dict):
        for key in ("connections", "providers", "data", "items"):
            val = payload.get(key)
            if isinstance(val, list):
                return [x for x in val if isinstance(x, dict)]
    return []


def main() -> int:
    parser = argparse.ArgumentParser(description="Sync SOPS API keys into OmniRoute")
    parser.add_argument("env_file", help="Path to SOPS-decrypted .env file")
    parser.add_argument("state_dir", help="OmniRoute state directory")
    parser.add_argument("--if-changed", action="store_true", help="Skip if SOPS hash unchanged and sops-* connections exist")
    parser.add_argument("--replace", action="store_true", help="Remove existing sops-* connections before importing")
    parser.add_argument("--no-test", action="store_true", help="Skip running omniroute providers test-all")
    args = parser.parse_args()

    env_path = Path(args.env_file)
    state_dir = Path(args.state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    hash_file = state_dir / ".sops-sync.sha256"

    if not env_path.is_file() or env_path.stat().st_size == 0:
        print(f"No SOPS env file found at {env_path}. Add keys with 'sops-edit' and run 'nrs'.")
        return 0

    raw_bytes = env_path.read_bytes()
    cur_hash = hashlib.sha256(raw_bytes).hexdigest()
    prev_hash = hash_file.read_text(encoding="utf-8").strip() if hash_file.is_file() else ""

    existing = list_connections()
    existing_sops = [
        c for c in existing
        if str(c.get("name") or "").startswith("sops-")
    ]

    if args.if_changed and not args.replace and cur_hash == prev_hash and existing_sops:
        return 0

    env_map = parse_env_file(env_path)
    provider_keys = collect_provider_keys(env_map)
    if not provider_keys:
        print(f"Warning: No provider API keys found in {env_path}.")
        return 0

    should_replace = args.replace or (cur_hash != prev_hash and bool(existing_sops))
    if should_replace and existing_sops:
        print(f"Refreshing {len(existing_sops)} SOPS provider connection(s)...")
        for conn in existing_sops:
            target = str(conn.get("id") or conn.get("name") or "")
            if target:
                subprocess.run(
                    ["omniroute", "providers", "remove", target, "--yes"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
        existing = list_connections()

    existing_names = {str(c.get("name") or "") for c in existing}
    added = 0

    for provider, keys in provider_keys.items():
        for idx, key_val in enumerate(keys, start=1):
            conn_name = f"sops-{provider}-{idx}"
            if conn_name in existing_names:
                continue

            child_env = os.environ.copy()
            child_env["OMNIROUTE_CRED_VALUE"] = key_val
            res = subprocess.run(
                [
                    "omniroute",
                    "providers",
                    "add",
                    provider,
                    "--credential-env",
                    "OMNIROUTE_CRED_VALUE",
                    "--name",
                    conn_name,
                ],
                env=child_env,
                capture_output=True,
                text=True,
                check=False,
            )
            if res.returncode == 0:
                print(f"  + Added {conn_name} ({provider})")
                added += 1
            else:
                err = (res.stderr or res.stdout or "").strip()
                print(f"  ! Failed to add {conn_name} ({provider}): {err}", file=sys.stderr)

    hash_file.write_text(cur_hash + "\n", encoding="utf-8")

    if added == 0 and not should_replace:
        print("All SOPS provider keys are already synced in OmniRoute.")

    if not args.no_test:
        print("Testing configured OmniRoute provider connections...")
        subprocess.run(["omniroute", "providers", "test-all"], check=False)

    return 0


if __name__ == "__main__":
    sys.exit(main())
