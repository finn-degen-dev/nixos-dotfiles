#!/usr/bin/env python3
import argparse
import base64
import csv
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import uuid
import xml.etree.ElementTree as ET
from collections import Counter
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import jwt
import requests
import yaml
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

PAISA_DIR = Path.home() / "Documents" / "paisa"
DOWNLOADS_DIR = Path.home() / "Downloads"
ARCHIVE_DIR = PAISA_DIR / "archive"
CONFIG_PATH = Path.home() / ".config" / "paisa-sync" / "config.toml"
STATE_PATH = Path.home() / ".local" / "state" / "paisa-sync" / "state.json"

ENABLE_BANKING_API = "https://api.enablebanking.com"
WISE_API = "https://api.wise.com"
PYTR_SRC = "git+https://github.com/pytr-org/pytr.git"

DEFAULT_CONFIG = r"""# Paths support ~, $HOME, and $XDG_RUNTIME_DIR (great for sops-nix)

[general]
lookback_days = 45
auto_git_commit = true
auto_git_push = true
run_paisa_update = true

[enable_banking]
enabled = false
application_id = ""
private_key_path = "~/.config/sops-nix/secrets/enablebanking_pem"
aspsp_name = "Sparkasse Nürnberg"
aspsp_country = "DE"
wise_aspsp_name = "Wise"
wise_aspsp_country = "DE"
redirect_url = "https://localhost:8080/callback"

# Legacy direct Wise token (kept optional in case you ever want CSV/token fallback)
[wise]
enabled = false
token_path = ""
private_key_path = ""
currencies = ["EUR", "USD", "CNY", "DKK", "GBP", "PLN"]

[ecb_rates]
enabled = true
currencies = ["USD", "CNY", "DKK", "GBP", "PLN"]

[trade_republic]
enabled = false
phone_no = ""
since_date = ""

[rules.expenses]
"ALDI|REWE|NETTO|EDEKA|LIDL|EBL-NATURKOST|Meituan|Mcdonald|Vaffelbageren" = "Expenses:Food"
"VAG Nuernberg|DB Vertrieb|ORIENT MASTER|Shanghai Metro|Beijing Rail|Biletomat|Sparkasse Nuernberg|Tankstelle|Total Service" = "Expenses:Transport"
"ENTGELTABSCHLUSS|Entgeltabrechnung|Kontoführung" = "Expenses:Fees:Sparkasse"
"Wise Fee|Wise Conversion|ACCRUAL_CHECKOUT|FEE-CARD" = "Expenses:Fees:Wise"
"APPLE\\.COM|Apple\\.com|Racknerd|Digitalocean|Oracle" = "Expenses:Subscriptions"
"Amazon|kleinanzeigen|Kleinanzeigen|Aliexpress|Taobao|Mingchuang|Watsons|Gumroad|MEDPAK|H\\+M" = "Expenses:Shopping"
"Apotheke" = "Expenses:Health"

[rules.income]
"MARKUS DEGEN|KATHRIN PRECHTL" = "Income:Allowance"
"Games For Change" = "Income:Work:GamesForChange"
"Zins|Interest|Yield|Referral" = "Income:Interest"
"Refund|Erstattung" = "Income:Refunds"

[rules.transfers]
"Finn Mikka Degen|Finn Degen" = "Assets:Checking:Wise:EUR"
"""

GITIGNORE_CONTENT = """\
paisa.db
paisa.db-*
*.backup.*
*.bak
archive/
"""


def deep_merge(base: dict, override: dict) -> dict:
    merged = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k] = deep_merge(merged[k], v)
        else:
            merged[k] = v
    return merged


def load_config() -> dict:
    defaults = tomllib.loads(DEFAULT_CONFIG)
    if not CONFIG_PATH.exists():
        return defaults
    with CONFIG_PATH.open("rb") as f:
        user_cfg = tomllib.load(f)
    return deep_merge(defaults, user_cfg)


def load_state() -> dict:
    if not STATE_PATH.exists():
        return {
            "isin_map": {"IE00B3YLTY66": {"symbol": "SPYI", "yahoo": "SPYI.DE"}},
            "enable_banking_banks": {},
        }
    with STATE_PATH.open("r", encoding="utf-8") as f:
        data = json.load(f)
    data.setdefault("isin_map", {"IE00B3YLTY66": {"symbol": "SPYI", "yahoo": "SPYI.DE"}})
    banks = data.setdefault("enable_banking_banks", {})
    if "enable_banking" in data and "sparkasse" not in banks:
        banks["sparkasse"] = data.pop("enable_banking")
    return data


def save_state(state: dict) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    with STATE_PATH.open("w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, sort_keys=True)


def expand_path(raw: str) -> Path:
    return Path(os.path.expandvars(raw)).expanduser()


def read_secret_text(path_str: str) -> str:
    p = expand_path(path_str)
    if not p.exists():
        raise FileNotFoundError(f"Secret file not found: {p}")
    return p.read_text(encoding="utf-8").strip()


def read_secret_bytes(path_str: str) -> bytes:
    p = expand_path(path_str)
    if not p.exists():
        raise FileNotFoundError(f"Secret file not found: {p}")
    return p.read_bytes()


def parse_decimal(val: str) -> Decimal:
    s = str(val).strip().replace("\u00a0", "").replace(" ", "")
    if not s:
        return Decimal("0")
    s = re.sub(r"[^0-9,.\-+]", "", s)
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return Decimal(s)
    except InvalidOperation:
        return Decimal("0")


def clean_payee(text: str) -> str:
    cleaned = re.sub(r"\s+", " ", text or "Unknown").strip()
    cleaned = cleaned.replace(";", ",")
    return cleaned[:120] if cleaned else "Unknown"


def collect_existing_entries() -> tuple[set[str], Counter[tuple[str, str, str]]]:
    seen_ids: set[str] = set()
    legacy_counts: Counter[tuple[str, str, str]] = Counter()
    id_pattern = re.compile(r";\s*id:\s*(\S+)")
    header_pattern = re.compile(r"^(\d{4})[-/](\d{2})[-/](\d{2})\s+")
    posting_pattern = re.compile(r"^\s+(.+?)\s+([+-]?\d+(?:\.\d+)?)\s+([A-Z]{3})(?:\s|$)")

    paths = [PAISA_DIR / "main.ledger", PAISA_DIR / "manual.ledger", *(PAISA_DIR / "accounts").glob("*.ledger")]
    for path in paths:
        if not path.exists():
            continue
        cur_date: str | None = None
        cur_has_id = False
        cur_postings: list[tuple[str, str, str]] = []

        def flush_tx() -> None:
            if cur_date and not cur_has_id:
                for item in cur_postings:
                    legacy_counts[item] += 1

        for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            m_hdr = header_pattern.match(line)
            if m_hdr:
                flush_tx()
                cur_date = f"{m_hdr.group(1)}-{m_hdr.group(2)}-{m_hdr.group(3)}"
                cur_has_id = False
                cur_postings = []
                m_id = id_pattern.search(line)
                if m_id:
                    seen_ids.add(m_id.group(1))
                    cur_has_id = True
                continue

            m_id = id_pattern.search(line)
            if m_id:
                seen_ids.add(m_id.group(1))
                cur_has_id = True

            if cur_date and not cur_has_id:
                m_post = posting_pattern.match(line)
                if m_post:
                    acct = m_post.group(1).strip()
                    amt_norm = f"{Decimal(m_post.group(2)):.2f} {m_post.group(3)}"
                    cur_postings.append((cur_date, acct, amt_norm))

        flush_tx()

    return seen_ids, legacy_counts


def consume_legacy_match(
    legacy_counts: Counter[tuple[str, str, str]],
    seen_ids: set[str],
    date_iso: str,
    ledger_acct: str,
    amt: Decimal,
    cur: str,
    tx_id: str,
) -> bool:
    sig = (date_iso, ledger_acct, f"{amt:.2f} {cur}")
    if legacy_counts.get(sig, 0) > 0:
        legacy_counts[sig] -= 1
        seen_ids.add(tx_id)
        return True
    return False


def categorize(payee: str, memo: str, amount: Decimal, cfg: dict, is_sparkasse: bool = False) -> str:
    haystack = f"{payee} {memo}".strip()
    rules = cfg.get("rules", {})
    for pat, acct in rules.get("transfers", {}).items():
        if re.search(pat, haystack, re.IGNORECASE):
            if is_sparkasse and amount < 0:
                return acct
            return "Equity:Transfers:Internal"
    if amount >= 0:
        for pat, acct in rules.get("income", {}).items():
            if re.search(pat, haystack, re.IGNORECASE):
                return acct
        return "Income:Misc"
    for pat, acct in rules.get("expenses", {}).items():
        if re.search(pat, haystack, re.IGNORECASE):
            return acct
    return "Expenses:Todo"


def format_entry(date_str: str, payee: str, tx_id: str, postings: list[tuple[str, str]]) -> str:
    header = f"{date_str.replace('-', '/')} {clean_payee(payee)}  ; id: {tx_id}"
    lines = [header]
    for acct, amt in postings:
        if amt:
            lines.append(f"    {acct:<48} {amt}")
        else:
            lines.append(f"    {acct}")
    return "\n".join(lines) + "\n\n"


def append_entries(ledger_file: Path, entries: list[str]) -> int:
    if not entries:
        return 0
    ledger_file.parent.mkdir(parents=True, exist_ok=True)
    prefix = ""
    if ledger_file.exists():
        existing = ledger_file.read_text(encoding="utf-8")
        if existing and not existing.endswith("\n\n"):
            prefix = "\n" if existing.endswith("\n") else "\n\n"
    with ledger_file.open("a", encoding="utf-8") as f:
        f.write(prefix + "".join(entries))
    return len(entries)


def make_eb_headers(cfg: dict) -> dict[str, str]:
    eb = cfg["enable_banking"]
    now = int(dt.datetime.now(dt.timezone.utc).timestamp())
    private_key = read_secret_bytes(eb["private_key_path"])
    token = jwt.encode(
        {
            "iss": "enablebanking.com",
            "aud": "api.enablebanking.com",
            "iat": now,
            "exp": now + 3600,
        },
        private_key,
        algorithm="RS256",
        headers={"kid": eb["application_id"]},
    )
    return {"Authorization": f"Bearer {token}"}


def auth_eb_bank(
    cfg: dict,
    state: dict,
    bank_key: str,
    aspsp_name: str,
    aspsp_country: str,
    fallback_countries: list[str] | None = None,
) -> None:
    eb = cfg["enable_banking"]
    if not eb.get("application_id") or not eb.get("private_key_path"):
        raise SystemExit("Set [enable_banking] application_id and private_key_path in config.toml first.")
    headers = make_eb_headers(cfg)
    valid_until = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=175)).isoformat()

    countries_to_try = [aspsp_country] + [c for c in (fallback_countries or []) if c != aspsp_country]
    auth_resp = None
    used_country = aspsp_country
    for country in countries_to_try:
        body = {
            "access": {"valid_until": valid_until},
            "aspsp": {"name": aspsp_name, "country": country},
            "state": str(uuid.uuid4()),
            "redirect_url": eb["redirect_url"],
            "psu_type": "personal",
        }
        r = requests.post(f"{ENABLE_BANKING_API}/auth", json=body, headers=headers, timeout=30)
        if r.ok:
            auth_resp = r.json()
            used_country = country
            break
        if r.status_code not in (400, 404):
            raise SystemExit(f"Enable Banking /auth failed ({r.status_code}): {r.text}")
    if not auth_resp:
        raise SystemExit(f"Enable Banking /auth failed for {aspsp_name} ({countries_to_try}). Check ASPSP name/country.")

    print(f"\n[{bank_key}] Open this URL in your browser ({aspsp_name}, {used_country}) and approve:\n")
    print(f"  {auth_resp['url']}\n")
    redirected = input("Paste the full redirected callback URL here: ").strip()
    code_vals = parse_qs(urlparse(redirected).query).get("code")
    if not code_vals:
        raise SystemExit("No ?code= parameter found in pasted URL.")
    s = requests.post(f"{ENABLE_BANKING_API}/sessions", json={"code": code_vals[0]}, headers=headers, timeout=30)
    if not s.ok:
        raise SystemExit(f"Enable Banking /sessions failed ({s.status_code}): {s.text}")
    session_data = s.json()
    state["enable_banking_banks"][bank_key] = {
        "session_id": session_data.get("session_id"),
        "aspsp": aspsp_name,
        "country": used_country,
        "accounts": [
            {
                "uid": a["uid"],
                "iban": (a.get("account_id") or {}).get("iban", ""),
                "name": a.get("name", ""),
                "currency": a.get("currency", ""),
            }
            for a in session_data.get("accounts", [])
        ],
    }
    save_state(state)
    accts = state["enable_banking_banks"][bank_key]["accounts"]
    print(f"Saved Enable Banking '{bank_key}' session with {len(accts)} account(s):")
    for a in accts:
        print(f"  - {a.get('currency') or '?'} | {a.get('iban') or a['uid']} | {a.get('name')}")


def extract_eb_payee(tx: dict, amt: Decimal, bank_key: str) -> tuple[str, str]:
    raw_remit = [s.strip() for s in (tx.get("remittance_information") or []) if str(s).strip()]
    memo = " ".join(raw_remit)
    cp = (tx.get("creditor") or {}).get("name") if amt < 0 else (tx.get("debtor") or {}).get("name")
    cp = (cp or "").strip()
    if cp and not (bank_key == "wise" and cp.upper().startswith("CARD-")):
        return cp, memo
    for line in raw_remit:
        if not re.match(r"^(POS|CARD-)\b", line, re.IGNORECASE):
            return line, memo
    return cp or memo or (tx.get("bank_transaction_code") or {}).get("description", bank_key.title()), memo


def fetch_eb_transactions(
    headers: dict[str, str],
    uid: str,
    date_from: str,
    date_to: str,
    bank_key: str,
) -> list[dict]:
    txs: list[dict] = []
    continuation: str | None = None
    seen_continuations: set[str] = set()
    cur_from = date_from

    while True:
        params = {"date_from": cur_from, "date_to": date_to}
        if continuation:
            params["continuation_key"] = continuation
        r = requests.get(f"{ENABLE_BANKING_API}/accounts/{uid}/transactions", headers=headers, params=params, timeout=30)
        if r.status_code == 422 and "WRONG_TRANSACTIONS_PERIOD" in r.text and not continuation:
            cur_from = (dt.date.today() - dt.timedelta(days=30)).isoformat()
            r = requests.get(
                f"{ENABLE_BANKING_API}/accounts/{uid}/transactions",
                headers=headers,
                params={"date_from": cur_from, "date_to": date_to},
                timeout=30,
            )
        if r.status_code in (401, 403):
            print(f"[{bank_key}] Consent expired/unauthorized ({r.status_code}). Run: paisa-sync auth-{bank_key}", file=sys.stderr)
            return txs
        r.raise_for_status()
        payload = r.json()
        txs.extend(payload.get("transactions", []))
        next_cont = payload.get("continuation_key")
        if not next_cont or next_cont in seen_continuations:
            break
        seen_continuations.add(next_cont)
        continuation = next_cont
    return txs


def sync_eb_bank(
    cfg: dict,
    state: dict,
    bank_key: str,
    seen_ids: set[str],
    legacy_counts: Counter[tuple[str, str, str]],
) -> list[str]:
    bank_state = state.get("enable_banking_banks", {}).get(bank_key, {})
    accounts = bank_state.get("accounts", [])
    if not accounts:
        return []
    headers = make_eb_headers(cfg)
    lookback = int(cfg["general"].get("lookback_days", 45))
    if bank_key == "wise":
        lookback = min(lookback, 89)
    date_from = (dt.date.today() - dt.timedelta(days=lookback)).isoformat()
    date_to = dt.date.today().isoformat()
    out: list[str] = []

    for acct in accounts:
        uid = acct["uid"]
        iban = acct.get("iban", "")
        acct_cur = (acct.get("currency") or "").strip().upper()
        for tx in fetch_eb_transactions(headers, uid, date_from, date_to, bank_key):
            if tx.get("status", "BOOK") != "BOOK":
                continue
            bdate = tx.get("booking_date") or tx.get("value_date")
            if not bdate:
                continue
            amt_obj = tx.get("transaction_amount", {})
            amt = parse_decimal(amt_obj.get("amount", "0"))
            if amt == 0:
                continue
            cur = (amt_obj.get("currency") or acct_cur or "EUR").strip().upper()
            if tx.get("credit_debit_indicator") == "DBIT" and amt > 0:
                amt = -amt
            elif tx.get("credit_debit_indicator") == "CRDT" and amt < 0:
                amt = -amt
            payee, memo = extract_eb_payee(tx, amt, bank_key)
            ref = tx.get("entry_reference") or tx.get("transaction_id") or hashlib.sha256(
                f"{uid}|{bdate}|{amt:.2f}|{cur}|{payee}|{memo}".encode()
            ).hexdigest()[:16]
            tx_id = f"eb:{bank_key}:{cur}:{ref}"
            if tx_id in seen_ids:
                continue

            if bank_key == "wise":
                ledger_acct = f"Assets:Checking:Wise:{cur}"
                if re.search(r"^(Converted|Wise FX)\b", f"{payee} {memo}", re.IGNORECASE):
                    counter = "Equity:Transfers:FX"
                else:
                    counter = categorize(payee, memo, amt, cfg, is_sparkasse=False)
            else:
                ledger_acct = "Assets:Checking:Sparkasse:Savings" if iban.endswith("15233950") else "Assets:Checking:Sparkasse:Main"
                counter = categorize(payee, memo, amt, cfg, is_sparkasse=True)

            if consume_legacy_match(legacy_counts, seen_ids, bdate[:10], ledger_acct, amt, cur, tx_id):
                continue

            seen_ids.add(tx_id)
            out.append(format_entry(bdate[:10], payee, tx_id, [(ledger_acct, f"{amt:.2f} {cur}"), (counter, "")]))
    return out


def sync_sparkasse_csv(
    cfg: dict,
    seen_ids: set[str],
    legacy_counts: Counter[tuple[str, str, str]],
) -> list[str]:
    out: list[str] = []
    for path in sorted(DOWNLOADS_DIR.glob("*umsatz*.csv")):
        raw = path.read_text(encoding="latin-1", errors="replace")
        reader = csv.DictReader(raw.splitlines(), delimiter=";")
        for row in reader:
            date_raw = row.get("Buchungstag") or row.get("Valutadatum") or ""
            m = re.match(r"^(\d{2})\.(\d{2})\.(\d{2,4})$", date_raw.strip())
            if not m:
                continue
            day, mon, yr = m.groups()
            yr = f"20{yr}" if len(yr) == 2 else yr
            bdate = f"{yr}-{mon}-{day}"
            amt = parse_decimal(row.get("Betrag", "0"))
            if amt == 0:
                continue
            cur = (row.get("Waehrung") or row.get("Währung") or "EUR").strip()
            payee = (row.get("Beguenstigter/Zahlungspflichtiger") or row.get("Begünstigter/Zahlungspflichtiger") or "").strip()
            memo = (row.get("Verwendungszweck") or row.get("Buchungstext") or "").strip()
            if not payee:
                payee = memo or "Sparkasse"
            iban = (row.get("Auftragskonto") or "").replace(" ", "")
            ledger_acct = "Assets:Checking:Sparkasse:Savings" if iban.endswith("15233950") else "Assets:Checking:Sparkasse:Main"
            h = hashlib.sha256(f"{iban}|{bdate}|{amt:.2f}|{cur}|{payee}|{memo}".encode()).hexdigest()[:16]
            tx_id = f"spcsv:{h}"
            if tx_id in seen_ids:
                continue
            if consume_legacy_match(legacy_counts, seen_ids, bdate, ledger_acct, amt, cur, tx_id):
                continue
            seen_ids.add(tx_id)
            counter = categorize(payee, memo, amt, cfg, is_sparkasse=True)
            out.append(format_entry(bdate, payee, tx_id, [(ledger_acct, f"{amt:.2f} {cur}"), (counter, "")]))
        ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
        shutil.move(str(path), str(ARCHIVE_DIR / path.name))
    return out


def wise_request(method: str, url: str, token: str, sca_key_bytes: bytes | None, **kwargs) -> requests.Response:
    headers = dict(kwargs.pop("headers", {}))
    headers["Authorization"] = f"Bearer {token}"
    r = requests.request(method, url, headers=headers, timeout=30, **kwargs)
    if r.status_code == 403 and "x-2fa-approval" in {k.lower() for k in r.headers}:
        if not sca_key_bytes:
            raise RuntimeError("Wise requested SCA (x-2fa-approval) but [wise].private_key_path is empty.")
        approval = next(v for k, v in r.headers.items() if k.lower() == "x-2fa-approval")
        key = serialization.load_pem_private_key(sca_key_bytes, password=None)
        sig = key.sign(approval.encode("utf-8"), padding.PKCS1v15(), hashes.SHA256())
        headers["x-2fa-approval"] = approval
        headers["X-Signature"] = base64.b64encode(sig).decode("ascii")
        r = requests.request(method, url, headers=headers, timeout=30, **kwargs)
    return r


def sync_wise_api(
    cfg: dict,
    seen_ids: set[str],
    legacy_counts: Counter[tuple[str, str, str]],
) -> list[str]:
    wise_cfg = cfg["wise"]
    token = read_secret_text(wise_cfg["token_path"])
    sca_key = read_secret_bytes(wise_cfg["private_key_path"]) if wise_cfg.get("private_key_path") else None
    prof_r = wise_request("GET", f"{WISE_API}/v1/profiles", token, sca_key)
    prof_r.raise_for_status()
    profiles = prof_r.json()
    personal = next((p for p in profiles if p.get("type") == "personal"), profiles[0])
    pid = personal["id"]

    bal_r = wise_request("GET", f"{WISE_API}/v4/profiles/{pid}/balances", token, sca_key, params={"types": "STANDARD"})
    bal_r.raise_for_status()
    balances = bal_r.json()

    lookback = int(cfg["general"].get("lookback_days", 45))
    end_dt = dt.datetime.now(dt.timezone.utc)
    start_dt = end_dt - dt.timedelta(days=lookback)
    allowed_curs = set(wise_cfg.get("currencies") or [])
    out: list[str] = []

    for bal in balances:
        cur = bal.get("currency", "")
        bid = bal.get("id")
        if allowed_curs and cur not in allowed_curs:
            continue
        stmt_r = wise_request(
            "GET",
            f"{WISE_API}/v1/profiles/{pid}/balance-statements/{bid}/statement.json",
            token,
            sca_key,
            params={
                "currency": cur,
                "intervalStart": start_dt.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
                "intervalEnd": end_dt.strftime("%Y-%m-%dT%H:%M:%S.999Z"),
                "type": "COMPACT",
            },
        )
        if not stmt_r.ok:
            print(f"[wise] Statement fetch for {cur} failed ({stmt_r.status_code}): {stmt_r.text}", file=sys.stderr)
            continue
        for tx in stmt_r.json().get("transactions", []):
            ref = tx.get("referenceNumber") or hashlib.sha256(json.dumps(tx, sort_keys=True).encode()).hexdigest()[:14]
            tx_id = f"wise:{ref}:{cur}"
            if tx_id in seen_ids:
                continue
            bdate = (tx.get("date") or "")[:10]
            amt_info = tx.get("amount") or {}
            amt = Decimal(str(amt_info.get("value", "0")))
            wise_acct = f"Assets:Checking:Wise:{cur}"
            if consume_legacy_match(legacy_counts, seen_ids, bdate, wise_acct, amt, cur, tx_id):
                continue
            seen_ids.add(tx_id)
            details = tx.get("details") or {}
            payee = details.get("merchant", {}).get("name") or details.get("description") or tx.get("type") or "Wise"
            fee_val = Decimal(str((tx.get("totalFees") or {}).get("value", "0")))
            tx_type = (details.get("type") or tx.get("type") or "").upper()
            if tx_type == "CONVERSION":
                counter = "Equity:Transfers:FX"
            else:
                counter = categorize(payee, details.get("paymentReference") or "", amt, cfg)
            postings = [(wise_acct, f"{amt:.2f} {cur}")]
            if fee_val > 0 and tx_type != "CONVERSION":
                postings.append(("Expenses:Fees:Wise", f"{fee_val:.2f} {cur}"))
            postings.append((counter, ""))
            out.append(format_entry(bdate, payee, tx_id, postings))
    return out


def sync_wise_csv(
    cfg: dict,
    seen_ids: set[str],
    legacy_counts: Counter[tuple[str, str, str]],
) -> list[str]:
    out: list[str] = []
    for path in sorted(DOWNLOADS_DIR.glob("statement_*.csv")):
        with path.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                ref = (row.get("TransferWise ID") or row.get("ID") or "").strip()
                cur = (row.get("Currency") or "EUR").strip()
                amt = parse_decimal(row.get("Amount", "0"))
                date_raw = (row.get("Date") or "").strip()
                m = re.match(r"^(\d{2})-(\d{2})-(\d{4})$", date_raw)
                bdate = f"{m.group(3)}-{m.group(2)}-{m.group(1)}" if m else date_raw[:10]
                payee = (row.get("Merchant") or row.get("Description") or "Wise").strip()
                tx_id = f"wisecsv:{ref}:{cur}" if ref else f"wisecsv:{hashlib.sha256(f'{bdate}|{amt}|{cur}|{payee}'.encode()).hexdigest()[:14]}"
                if tx_id in seen_ids:
                    continue
                wise_acct = f"Assets:Checking:Wise:{cur}"
                if consume_legacy_match(legacy_counts, seen_ids, bdate, wise_acct, amt, cur, tx_id):
                    continue
                seen_ids.add(tx_id)
                counter = categorize(payee, row.get("Payment Reference") or "", amt, cfg)
                out.append(format_entry(bdate, payee, tx_id, [(wise_acct, f"{amt:.2f} {cur}"), (counter, "")]))
        ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
        shutil.move(str(path), str(ARCHIVE_DIR / path.name))
    return out


def resolve_yahoo_ticker(isin: str) -> tuple[str, str] | None:
    try:
        r = requests.get(
            "https://query1.finance.yahoo.com/v1/finance/search",
            params={"q": isin, "quotesCount": 10, "newsCount": 0},
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=15,
        )
        r.raise_for_status()
        quotes = r.json().get("quotes", [])
    except Exception as exc:
        print(f"[yahoo] Lookup failed for {isin}: {exc}", file=sys.stderr)
        return None
    if not quotes:
        return None
    preferred = sorted(
        quotes,
        key=lambda q: (
            0 if str(q.get("symbol", "")).endswith(".DE") else 1 if str(q.get("symbol", "")).endswith((".F", ".DU", ".MU")) else 2,
            0 if q.get("quoteType") in ("ETF", "EQUITY") else 1,
        ),
    )
    yahoo_code = preferred[0].get("symbol", "")
    if not yahoo_code:
        return None
    base = re.sub(r"\.[A-Z]+$", "", yahoo_code).upper()
    symbol = re.sub(r"[^A-Z0-9_]", "", base) or isin
    return symbol, yahoo_code


def ensure_commodity_tracked(isin: str, state: dict) -> str:
    isin = isin.strip().upper()
    if not isin:
        return "UNKNOWN"
    isin_map = state["isin_map"]
    if isin in isin_map:
        symbol = isin_map[isin]["symbol"]
        yahoo_code = isin_map[isin]["yahoo"]
    else:
        resolved = resolve_yahoo_ticker(isin)
        if resolved:
            symbol, yahoo_code = resolved
        else:
            symbol, yahoo_code = isin, ""
        isin_map[isin] = {"symbol": symbol, "yahoo": yahoo_code}
        save_state(state)

    paisa_yaml = PAISA_DIR / "paisa.yaml"
    if not paisa_yaml.exists() or not yahoo_code:
        return symbol

    cfg_yaml = yaml.safe_load(paisa_yaml.read_text(encoding="utf-8")) or {}
    commodities = cfg_yaml.setdefault("commodities", [])
    if any(c.get("name") == symbol for c in commodities if isinstance(c, dict)):
        return symbol

    provider = "yahoo"
    for c in commodities:
        if isinstance(c, dict) and isinstance(c.get("price"), dict) and c["price"].get("provider") == "com-yahoo":
            provider = "com-yahoo"
            break

    commodities.append(
        {
            "name": symbol,
            "type": "stock",
            "price": {
                "provider": provider,
                "code": yahoo_code,
            },
        }
    )
    paisa_yaml.write_text(yaml.safe_dump(cfg_yaml, sort_keys=False, allow_unicode=True), encoding="utf-8")
    print(f"[paisa.yaml] Auto-added commodity tracker: {symbol} ({isin} -> {yahoo_code})")
    return symbol


def normalize_tr_date(raw_date: str) -> str | None:
    s = raw_date.strip()
    m_iso = re.match(r"^(\d{4})-(\d{2})-(\d{2})(?:[T\s].*)?$", s)
    if m_iso:
        return f"{m_iso.group(1)}-{m_iso.group(2)}-{m_iso.group(3)}"
    m_eu = re.match(r"^(\d{2})[./](\d{2})[./](\d{4})(?:\s.*)?$", s)
    if m_eu:
        return f"{m_eu.group(3)}-{m_eu.group(2)}-{m_eu.group(1)}"
    return None


def detect_tr_cutoff_date(cfg: dict) -> str:
    configured = (cfg.get("trade_republic", {}).get("since_date") or "").strip()
    if configured:
        return configured
    tr_ledger = PAISA_DIR / "accounts" / "traderepublic.ledger"
    if not tr_ledger.exists():
        return ""
    header_pattern = re.compile(r"^(\d{4})[-/](\d{2})[-/](\d{2})\s+")
    dates: list[str] = []
    opening_dates: list[str] = []
    cur_date: str | None = None
    has_opening = False
    for line in tr_ledger.read_text(encoding="utf-8", errors="ignore").splitlines():
        m_hdr = header_pattern.match(line)
        if m_hdr:
            if cur_date and has_opening:
                opening_dates.append(cur_date)
            cur_date = f"{m_hdr.group(1)}-{m_hdr.group(2)}-{m_hdr.group(3)}"
            dates.append(cur_date)
            has_opening = False
            continue
        if cur_date and "Equity:OpeningBalances" in line:
            has_opening = True
    if cur_date and has_opening:
        opening_dates.append(cur_date)
    if opening_dates and dates and min(dates) == max(opening_dates):
        return max(opening_dates)
    return ""


def parse_tr_rows(
    rows: list[dict],
    source_tag: str,
    state: dict,
    seen_ids: set[str],
    legacy_counts: Counter[tuple[str, str, str]],
    cutoff_date: str = "",
) -> list[str]:
    out: list[str] = []
    cash_acct = "Assets:Checking:TradeRepublic:Cash"
    for row in rows:
        bdate = normalize_tr_date(row.get("date") or row.get("Date") or "")
        if not bdate:
            continue
        if cutoff_date and bdate <= cutoff_date:
            continue
        tx_type = (row.get("type") or row.get("Type") or "").strip().upper()
        cur = (row.get("currency") or row.get("Currency") or "EUR").strip()
        val = parse_decimal(row.get("amount") or row.get("Value") or "0")
        fee = abs(parse_decimal(row.get("fee") or row.get("Fees") or "0"))
        tax = abs(parse_decimal(row.get("tax") or row.get("Taxes") or "0"))
        shares = abs(parse_decimal(row.get("shares") or row.get("Shares") or "0"))
        isin = (row.get("ISIN") or row.get("isin") or row.get("symbol") or "").strip()
        note = (row.get("name") or row.get("Note") or row.get("description") or tx_type).strip()
        raw_id = (row.get("transaction_id") or "").strip()
        tx_id = f"{source_tag}:{raw_id}" if raw_id else f"{source_tag}:{hashlib.sha256(f'{bdate}|{tx_type}|{val}|{isin}|{shares}|{note}'.encode()).hexdigest()[:16]}"
        if tx_id in seen_ids:
            continue
        if consume_legacy_match(legacy_counts, seen_ids, bdate, cash_acct, val, cur, tx_id):
            continue
        seen_ids.add(tx_id)

        if isin and shares > 0 and tx_type in ("BUY", "SELL", "SAVINGS_PLAN_EXECUTION", "TRADE_INVOICE", "SAVINGS_PLAN"):
            sym = ensure_commodity_tracked(isin, state)
            eq_acct = f"Assets:Equity:TradeRepublic:{sym}"
            is_sell = tx_type == "SELL"
            net_cash = val if val != 0 else Decimal("0")
            gross = abs(net_cash) + fee + tax if is_sell else abs(net_cash) - fee - tax
            postings: list[tuple[str, str]] = [
                (cash_acct, f"{net_cash:.2f} {cur}"),
                (eq_acct, f"{'-' if is_sell else ''}{shares} {sym} @@ {gross:.2f} {cur}"),
            ]
            if fee > 0:
                postings.append(("Expenses:Fees:TradeRepublic", f"{fee:.2f} {cur}"))
            if tax > 0:
                postings.append(("Expenses:Taxes:CapitalGains", f"{tax:.2f} {cur}"))
            out.append(format_entry(bdate, f"Trade Republic {tx_type.title()}: {note}", tx_id, postings))
        elif tx_type in ("INTEREST", "INTEREST_PAYOUT"):
            out.append(format_entry(bdate, "Trade Republic Interest", tx_id, [(cash_acct, f"{val:.2f} {cur}"), ("Income:Interest:TradeRepublic", "")]))
        elif tx_type in ("DIVIDEND", "DIVIDENDS"):
            sym = ensure_commodity_tracked(isin, state) if isin else "Misc"
            postings = [(cash_acct, f"{val:.2f} {cur}")]
            if tax > 0:
                postings.append(("Expenses:Taxes:CapitalGains", f"{tax:.2f} {cur}"))
            postings.append((f"Income:Dividends:{sym}", ""))
            out.append(format_entry(bdate, f"Dividend: {note}", tx_id, postings))
        elif tx_type in ("DEPOSIT", "REMOVAL", "TRANSFER_IN", "TRANSFER_OUT", "PAYIN", "PAYOUT"):
            out.append(format_entry(bdate, f"Trade Republic {note}", tx_id, [(cash_acct, f"{val:.2f} {cur}"), ("Equity:Transfers:Internal", "")]))
        else:
            counter = "Income:Misc" if val >= 0 else "Expenses:Misc"
            out.append(format_entry(bdate, f"Trade Republic: {note}", tx_id, [(cash_acct, f"{val:.2f} {cur}"), (counter, "")]))
    return out


def sync_tr(
    cfg: dict,
    state: dict,
    seen_ids: set[str],
    legacy_counts: Counter[tuple[str, str, str]],
) -> list[str]:
    out: list[str] = []
    tr_cfg = cfg["trade_republic"]
    cutoff_date = detect_tr_cutoff_date(cfg)
    if tr_cfg.get("enabled"):
        lookback = int(cfg["general"].get("lookback_days", 45))
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "tr.csv"
            cmd = [
                "uvx",
                "--from",
                PYTR_SRC,
                "pytr",
                "export_transactions",
                "--v2",
                "--store_credentials",
            ]
            if tr_cfg.get("phone_no"):
                cmd.extend(["--phone_no", tr_cfg["phone_no"]])
            cmd.extend([
                "--lang",
                "en",
                "--last_days",
                str(lookback),
                "--sort",
                str(csv_path),
            ])
            res = subprocess.run(cmd, check=False)
            if res.returncode == 0 and csv_path.exists():
                lines = csv_path.read_text(encoding="utf-8-sig").splitlines()
                if lines:
                    delim = ";" if ";" in lines[0] else ","
                    rows = list(csv.DictReader(lines, delimiter=delim))
                    out.extend(parse_tr_rows(rows, "tr", state, seen_ids, legacy_counts, cutoff_date))
            else:
                print("[trade_republic] pytr export failed (session may need refresh: paisa-sync auth-tr).", file=sys.stderr)

    for path in sorted(DOWNLOADS_DIR.glob("*transaction*export*.csv")):
        with path.open("r", encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        out.extend(parse_tr_rows(rows, "trcsv", state, seen_ids, legacy_counts, cutoff_date))
        ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
        shutil.move(str(path), str(ARCHIVE_DIR / path.name))
    return out


def fetch_ecb_rates(currencies: set[str]) -> dict[tuple[str, str], Decimal]:
    urls = [
        "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist-90d.xml",
        "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml",
    ]
    xml_text = ""
    last_exc: Exception | None = None
    for url in urls:
        try:
            r = requests.get(url, timeout=20)
            r.raise_for_status()
            xml_text = r.text
            break
        except Exception as exc:
            last_exc = exc
    if not xml_text:
        raise RuntimeError(f"Failed to fetch ECB rates: {last_exc}")

    root = ET.fromstring(xml_text)
    rates: dict[tuple[str, str], Decimal] = {}
    for cube in root.iter():
        if not cube.tag.endswith("Cube"):
            continue
        date_iso = cube.attrib.get("time")
        if not date_iso or not re.match(r"^\d{4}-\d{2}-\d{2}$", date_iso):
            continue
        date_slash = date_iso.replace("-", "/")
        for child in cube:
            if not child.tag.endswith("Cube"):
                continue
            cur = (child.attrib.get("currency") or "").strip().upper()
            rate_raw = (child.attrib.get("rate") or "").strip()
            if not cur or cur == "EUR" or (currencies and cur not in currencies):
                continue
            try:
                eur_to_cur = Decimal(rate_raw)
                if eur_to_cur > 0:
                    rates[(date_slash, cur)] = (Decimal("1") / eur_to_cur).quantize(Decimal("0.000001"))
            except InvalidOperation:
                continue
    return rates


def ensure_prices_included() -> None:
    main_ledger = PAISA_DIR / "main.ledger"
    if not main_ledger.exists():
        return
    content = main_ledger.read_text(encoding="utf-8")
    if re.search(r"^\s*include\s+prices\.ledger\b", content, re.MULTILINE):
        return
    addition = "include prices.ledger\n"
    if content and not content.endswith("\n"):
        addition = "\n" + addition
    main_ledger.write_text(content + addition, encoding="utf-8")


def sync_ecb_rates(cfg: dict) -> int:
    ecb_cfg = cfg.get("ecb_rates", {})
    if not ecb_cfg.get("enabled", True):
        return 0
    raw_curs = ecb_cfg.get("currencies") or cfg.get("wise", {}).get("currencies") or ["USD", "CNY", "DKK", "GBP", "PLN"]
    currencies = {str(c).strip().upper() for c in raw_curs if str(c).strip().upper() != "EUR"}
    if not currencies:
        return 0

    try:
        fetched = fetch_ecb_rates(currencies)
    except Exception as exc:
        print(f"[ecb] Rate fetch skipped: {exc}", file=sys.stderr)
        return 0
    if not fetched:
        return 0

    prices_path = PAISA_DIR / "prices.ledger"
    existing: dict[tuple[str, str], str] = {}
    if prices_path.exists():
        p_re = re.compile(r"^P\s+(\d{4}/\d{2}/\d{2})\s+([A-Z]{3})\s+([0-9.]+)\s+EUR\s*$")
        for line in prices_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            m = p_re.match(line.strip())
            if m:
                existing[(m.group(1), m.group(2))] = m.group(3)

    changed = 0
    merged = dict(existing)
    for key, val in fetched.items():
        val_str = f"{val:.6f}"
        if existing.get(key) != val_str:
            merged[key] = val_str
            changed += 1

    if changed == 0 and prices_path.exists():
        ensure_prices_included()
        return 0

    PAISA_DIR.mkdir(parents=True, exist_ok=True)
    lines = [
        "; Official ECB reference exchange rates (1 <CUR> = X EUR)",
        "; Auto-updated by paisa-sync (source: ecb.europa.eu)",
        "",
    ]
    for date_slash, cur in sorted(merged.keys()):
        lines.append(f"P {date_slash} {cur} {merged[(date_slash, cur)]} EUR")
    prices_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    ensure_prices_included()
    return changed


def commit_and_push_repo(cfg: dict, msg: str) -> None:
    if not cfg["general"].get("auto_git_commit", True) or not (PAISA_DIR / ".git").exists():
        return
    status = subprocess.run(["git", "-C", str(PAISA_DIR), "status", "--porcelain"], capture_output=True, text=True, check=True)
    if not status.stdout.strip():
        return
    subprocess.run(["git", "-C", str(PAISA_DIR), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(PAISA_DIR), "commit", "-m", msg], check=True)
    if cfg["general"].get("auto_git_push", True):
        remotes = subprocess.run(["git", "-C", str(PAISA_DIR), "remote"], capture_output=True, text=True, check=True)
        if remotes.stdout.strip():
            subprocess.run(["git", "-C", str(PAISA_DIR), "push"], check=False)


def cmd_ecb_rates(cfg: dict) -> None:
    changed = sync_ecb_rates(cfg)
    print(f"Updated ECB exchange rates in {PAISA_DIR / 'prices.ledger'}: {changed} entries")
    if changed == 0:
        return
    if (PAISA_DIR / "main.ledger").exists():
        subprocess.run(["ledger", "-f", str(PAISA_DIR / "main.ledger"), "balance"], stdout=subprocess.DEVNULL, check=True)
        if cfg["general"].get("run_paisa_update", True):
            subprocess.run(["paisa", "update"], cwd=str(PAISA_DIR), check=False)
    commit_and_push_repo(cfg, f"fx: update ECB rates {dt.date.today().isoformat()} ({changed} entries)")


def cmd_init(state: dict) -> None:
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    if not CONFIG_PATH.exists():
        CONFIG_PATH.write_text(DEFAULT_CONFIG, encoding="utf-8")
        print(f"Created {CONFIG_PATH}")
    else:
        print(f"Config already exists: {CONFIG_PATH}")

    PAISA_DIR.mkdir(parents=True, exist_ok=True)
    (PAISA_DIR / "accounts").mkdir(parents=True, exist_ok=True)
    gitignore = PAISA_DIR / ".gitignore"
    if not gitignore.exists():
        gitignore.write_text(GITIGNORE_CONTENT, encoding="utf-8")
    if not (PAISA_DIR / ".git").exists():
        subprocess.run(["git", "-C", str(PAISA_DIR), "init"], check=True)
        subprocess.run(["git", "-C", str(PAISA_DIR), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(PAISA_DIR), "commit", "-m", "chore: initial paisa ledger snapshot"], check=False)
    save_state(state)
    print(f"Initialized state at {STATE_PATH} and Git repo in {PAISA_DIR}")


def cmd_sync(cfg: dict, state: dict) -> None:
    seen_ids, legacy_counts = collect_existing_entries()
    counts = {}

    sp_entries: list[str] = []
    wise_entries: list[str] = []

    if cfg["enable_banking"].get("enabled"):
        sp_entries.extend(sync_eb_bank(cfg, state, "sparkasse", seen_ids, legacy_counts))
        wise_entries.extend(sync_eb_bank(cfg, state, "wise", seen_ids, legacy_counts))

    sp_entries.extend(sync_sparkasse_csv(cfg, seen_ids, legacy_counts))
    counts["sparkasse"] = append_entries(PAISA_DIR / "accounts" / "sparkasse.ledger", sp_entries)

    if cfg["wise"].get("enabled"):
        wise_entries.extend(sync_wise_api(cfg, seen_ids, legacy_counts))
    wise_entries.extend(sync_wise_csv(cfg, seen_ids, legacy_counts))
    counts["wise"] = append_entries(PAISA_DIR / "accounts" / "wise.ledger", wise_entries)

    tr_entries = sync_tr(cfg, state, seen_ids, legacy_counts)
    counts["traderepublic"] = append_entries(PAISA_DIR / "accounts" / "traderepublic.ledger", tr_entries)

    fx_changed = sync_ecb_rates(cfg)
    counts["ecb_fx"] = fx_changed

    print("Imported new transactions:", counts)

    subprocess.run(["ledger", "-f", str(PAISA_DIR / "main.ledger"), "balance"], stdout=subprocess.DEVNULL, check=True)

    if cfg["general"].get("run_paisa_update", True):
        subprocess.run(["paisa", "update"], cwd=str(PAISA_DIR), check=False)

    msg = f"sync: {dt.date.today().isoformat()} (sp:{counts['sparkasse']} wise:{counts['wise']} tr:{counts['traderepublic']} fx:{fx_changed})"
    commit_and_push_repo(cfg, msg)


def main() -> None:
    parser = argparse.ArgumentParser(description="Bi-weekly automated sync for Paisa")
    parser.add_argument(
        "command",
        nargs="?",
        default="sync",
        choices=["init", "sync", "auth-sparkasse", "auth-wise", "auth-tr", "ecb-rates"],
    )
    args = parser.parse_args()

    cfg = load_config()
    state = load_state()

    if args.command == "init":
        cmd_init(state)
    elif args.command == "auth-sparkasse":
        eb = cfg["enable_banking"]
        auth_eb_bank(cfg, state, "sparkasse", eb["aspsp_name"], eb["aspsp_country"])
    elif args.command == "auth-wise":
        eb = cfg["enable_banking"]
        auth_eb_bank(
            cfg,
            state,
            "wise",
            eb.get("wise_aspsp_name", "Wise"),
            eb.get("wise_aspsp_country", "DE"),
            fallback_countries=["BE"],
        )
    elif args.command == "auth-tr":
        cmd = ["uvx", "--from", PYTR_SRC, "pytr", "login", "--v2", "--store_credentials"]
        phone_no = (cfg.get("trade_republic", {}).get("phone_no") or "").strip()
        if phone_no:
            cmd.extend(["--phone_no", phone_no])
        subprocess.run(cmd, check=True)
    elif args.command == "ecb-rates":
        cmd_ecb_rates(cfg)
    else:
        cmd_sync(cfg, state)


if __name__ == "__main__":
    main()
