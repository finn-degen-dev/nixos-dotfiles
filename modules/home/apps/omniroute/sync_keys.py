#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


HASH_PREFIX = "v2:"

PROVIDER_RULES: list[tuple[str, list[re.Pattern[str]]]] = [
    (
        "gemini",
        [
            re.compile(r"^(GEMINI|GOOGLE)_API_KEYS?$", re.I),
            re.compile(r"^(GEMINI|GOOGLE)_API_KEY_[A-Za-z0-9_]+$", re.I),
        ],
    ),
    (
        "nvidia",
        [
            re.compile(r"^NVIDIA(_NIM)?_(API_)?KEYS?$", re.I),
            re.compile(r"^NVIDIA(_NIM)?_(API_)?KEY_[A-Za-z0-9_]+$", re.I),
        ],
    ),
    (
        "openrouter",
        [
            re.compile(r"^OPEN_?ROUTER_API_KEYS?$", re.I),
            re.compile(r"^OPEN_?ROUTER_API_KEY_[A-Za-z0-9_]+$", re.I),
        ],
    ),
    (
        "groq",
        [
            re.compile(r"^GROQ_API_KEYS?$", re.I),
            re.compile(r"^GROQ_API_KEY_[A-Za-z0-9_]+$", re.I),
        ],
    ),
    (
        "cerebras",
        [
            re.compile(r"^CEREBRAS_API_KEYS?$", re.I),
            re.compile(r"^CEREBRAS_API_KEY_[A-Za-z0-9_]+$", re.I),
        ],
    ),
    (
        "mistral",
        [
            re.compile(r"^MISTRAL_API_KEYS?$", re.I),
            re.compile(r"^MISTRAL_API_KEY_[A-Za-z0-9_]+$", re.I),
        ],
    ),
    (
        "openai",
        [
            re.compile(r"^OPENAI_API_KEYS?$", re.I),
            re.compile(r"^OPENAI_API_KEY_[A-Za-z0-9_]+$", re.I),
        ],
    ),
    (
        "anthropic",
        [
            re.compile(r"^ANTHROPIC_API_KEYS?$", re.I),
            re.compile(r"^ANTHROPIC_API_KEY_[A-Za-z0-9_]+$", re.I),
        ],
    ),
]


def natural_key(text: str) -> list[Any]:
    return [int(tok) if tok.isdigit() else tok.lower() for tok in re.split(r"(\d+)", text)]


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
        elif " #" in v:
            v = v.split(" #", 1)[0].strip()
        if k and v:
            env_map[k] = v
    return env_map


def clean_token(token: str) -> str:
    token = token.strip()
    while True:
        prev = token
        token = token.strip("[]()'\" \t\r\n")
        if token.startswith('\\"') and token.endswith('\\"'):
            token = token[2:-2]
        if token.startswith("\\'") and token.endswith("\\'"):
            token = token[2:-2]
        if token.startswith('\\"'):
            token = token[2:]
        if token.endswith('\\"'):
            token = token[:-2]
        token = token.strip("[]()'\" \t\r\n")
        if token == prev:
            break
    return token


def split_keys(raw_val: str) -> list[str]:
    raw_val = raw_val.strip()
    try:
        parsed = json.loads(raw_val)
        if isinstance(parsed, str):
            try:
                parsed = json.loads(parsed)
            except Exception:
                pass
        if isinstance(parsed, list):
            return [clean_token(str(x)) for x in parsed if clean_token(str(x))]
        if isinstance(parsed, str) and parsed.strip():
            raw_val = parsed.strip()
    except Exception:
        pass

    out: list[str] = []
    for part in re.split(r"[,\s;]+", raw_val):
        token = clean_token(part)
        if token and not token.startswith("#"):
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


def get_omniroute_token() -> str:
    env_file = Path(os.environ.get("DATA_DIR") or (Path.home() / ".omniroute")) / ".env"
    if env_file.is_file():
        vals = parse_env_file(env_file)
        for key in (
            "MANAGEMENT_TOKEN",
            "OMNIROUTE_MANAGEMENT_TOKEN",
            "OMNIROUTE_MANAGE_KEY",
            "ADMIN_TOKEN",
            "OMNIROUTE_API_KEY",
            "API_KEY",
        ):
            if vals.get(key):
                return vals[key]
    return ""


def get_db_path() -> Path:
    return Path(os.environ.get("DATA_DIR") or (Path.home() / ".omniroute")) / "storage.sqlite"


def list_connections() -> list[dict[str, Any]]:
    res = subprocess.run(
        ["omniroute", "providers", "list", "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode == 0:
        payload = extract_json(res.stdout)
        if isinstance(payload, list):
            return [x for x in payload if isinstance(x, dict)]
        if isinstance(payload, dict):
            for key in ("connections", "providers", "data", "items"):
                val = payload.get(key)
                if isinstance(val, list):
                    return [x for x in val if isinstance(x, dict)]

    db_path = get_db_path()
    if db_path.is_file():
        try:
            with sqlite3.connect(str(db_path), timeout=5.0) as conn:
                conn.row_factory = sqlite3.Row
                rows = conn.execute("SELECT * FROM provider_connections").fetchall()
                return [dict(r) for r in rows]
        except Exception:
            pass
    return []


def connection_is_active(conn: dict[str, Any]) -> bool:
    if "isActive" in conn:
        return bool(conn["isActive"])
    if "is_active" in conn:
        return bool(conn["is_active"])
    return True


def remove_connection(conn: dict[str, Any]) -> None:
    cid = str(conn.get("id") or "")
    cname = str(conn.get("name") or "")
    for target in (cid, cname):
        if not target:
            continue
        res = subprocess.run(
            ["omniroute", "providers", "remove", target, "--yes"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        if res.returncode == 0:
            return

    db_path = get_db_path()
    if cid and db_path.is_file():
        try:
            with sqlite3.connect(str(db_path), timeout=5.0) as db:
                db.execute("DELETE FROM provider_connections WHERE id = ?", (cid,))
                db.commit()
        except Exception:
            pass


def activate_sops_connections(port: int, names: set[str]) -> None:
    if not names:
        return
    token = get_omniroute_token()
    conns = [c for c in list_connections() if str(c.get("name") or "") in names]

    for conn in conns:
        if connection_is_active(conn):
            continue
        cid = str(conn.get("id") or "")
        cname = str(conn.get("name") or "")

        subprocess.run(
            ["omniroute", "providers", "edit", cid or cname, "--active"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )

        if cid and token:
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/providers/{cid}",
                data=json.dumps({"isActive": True}).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {token}",
                },
                method="PATCH",
            )
            try:
                urllib.request.urlopen(req, timeout=5).close()
            except Exception:
                pass

    db_path = get_db_path()
    if db_path.is_file():
        try:
            with sqlite3.connect(str(db_path), timeout=5.0) as db:
                cols = {row[1] for row in db.execute("PRAGMA table_info(provider_connections)").fetchall()}
                if "is_active" in cols and "name" in cols:
                    placeholders = ",".join("?" for _ in names)
                    db.execute(
                        f"UPDATE provider_connections SET is_active = 1 "
                        f"WHERE name IN ({placeholders}) AND (is_active IS NULL OR is_active != 1)",
                        tuple(names),
                    )
                    db.commit()
        except Exception:
            pass


def test_via_server(port: int, token: str, cid: str) -> tuple[bool, str]:
    headers: dict[str, str] = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/providers/{cid}/test",
        data=b"{}",
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="ignore") or "{}")
            if payload.get("valid") is True:
                return True, "ok"
            return False, str(payload.get("error") or payload.get("message") or payload)
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="ignore")
        if exc.code in (401, 403):
            return False, "__auth__"
        try:
            payload = json.loads(raw)
            return False, str(payload.get("error") or payload.get("message") or f"HTTP {exc.code}")
        except Exception:
            return False, f"HTTP {exc.code}"
    except Exception as exc:
        return False, str(exc)


def test_connections(port: int, sops_names: set[str], key_lengths: dict[str, int]) -> None:
    print("Testing configured OmniRoute provider connections via server...")
    token = get_omniroute_token()
    conns = [c for c in list_connections() if str(c.get("name") or "") in sops_names]
    if not conns:
        print("No SOPS connections found to test.")
        return

    for conn in sorted(conns, key=lambda c: str(c.get("name") or "")):
        cid = str(conn.get("id") or "")
        cname = str(conn.get("name") or "")
        prov = str(conn.get("provider") or conn.get("providerId") or "")
        if cid:
            ok, msg = test_via_server(port, token, cid)
            if msg == "__auth__":
                res = subprocess.run(
                    ["omniroute", "providers", "test", cid, "--json"],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                parsed = extract_json(res.stdout)
                if isinstance(parsed, dict) and parsed.get("valid") is True:
                    ok, msg = True, "ok"
                else:
                    ok = res.returncode == 0
                    msg = str((parsed or {}).get("error") or (res.stderr or res.stdout or "").strip() or "test failed")
        else:
            ok, msg = False, "missing connection id"

        if ok:
            print(f"  PASS {cname} ({prov})")
        else:
            klen = key_lengths.get(cname, 0)
            print(f"  FAIL {cname} ({prov}, key_len={klen}): {msg}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Sync SOPS API keys into OmniRoute")
    parser.add_argument("env_file", help="Path to SOPS-decrypted .env file")
    parser.add_argument("state_dir", help="OmniRoute state directory")
    parser.add_argument("--port", type=int, default=20128, help="OmniRoute port")
    parser.add_argument("--if-changed", action="store_true", help="Skip if SOPS hash unchanged and active sops-* connections exist")
    parser.add_argument("--replace", action="store_true", help="Remove existing sops-* connections before importing")
    parser.add_argument("--no-test", action="store_true", help="Skip testing connections after sync")
    args = parser.parse_args()

    env_path = Path(args.env_file)
    state_dir = Path(args.state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    hash_file = state_dir / ".sops-sync.sha256"

    if not env_path.is_file() or env_path.stat().st_size == 0:
        print(f"No SOPS env file found at {env_path}. Add keys with 'sops-edit' and run 'nrs'.")
        return 0

    raw_bytes = env_path.read_bytes()
    cur_hash = HASH_PREFIX + hashlib.sha256(raw_bytes).hexdigest()
    prev_hash = hash_file.read_text(encoding="utf-8").strip() if hash_file.is_file() else ""

    env_map = parse_env_file(env_path)
    provider_keys = collect_provider_keys(env_map)
    if not provider_keys:
        print(f"Warning: No provider API keys found in {env_path}.")
        return 0

    expected_names: set[str] = set()
    key_lengths: dict[str, int] = {}
    for provider, keys in provider_keys.items():
        for idx, key_val in enumerate(keys, start=1):
            cname = f"sops-{provider}-{idx}"
            expected_names.add(cname)
            key_lengths[cname] = len(key_val)

    existing = list_connections()
    existing_sops = [c for c in existing if str(c.get("name") or "").startswith("sops-")]
    existing_sops_names = [str(c.get("name") or "") for c in existing_sops]
    has_duplicates = len(existing_sops_names) != len(set(existing_sops_names))
    has_inactive = any(not connection_is_active(c) for c in existing_sops)

    if (
        args.if_changed
        and not args.replace
        and cur_hash == prev_hash
        and set(existing_sops_names) == expected_names
        and not has_duplicates
        and not has_inactive
    ):
        return 0

    should_replace = args.replace or has_duplicates or (cur_hash != prev_hash and bool(existing_sops))
    if should_replace and existing_sops:
        print(f"Refreshing {len(existing_sops)} SOPS provider connection(s)...")
        for conn in existing_sops:
            remove_connection(conn)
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
                print(f"  + Added {conn_name} ({provider}, len={len(key_val)})")
                added += 1
            else:
                err = (res.stderr or res.stdout or "").strip()
                print(f"  ! Failed to add {conn_name} ({provider}): {err}", file=sys.stderr)

    activate_sops_connections(args.port, expected_names)
    hash_file.write_text(cur_hash + "\n", encoding="utf-8")

    if added == 0 and not should_replace:
        print("All SOPS provider keys are active and synced in OmniRoute.")

    if not args.no_test:
        test_connections(args.port, expected_names, key_lengths)

    return 0


if __name__ == "__main__":
    sys.exit(main())
