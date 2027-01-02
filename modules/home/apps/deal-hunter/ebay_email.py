#!/usr/bin/env python3
"""IMAP fetcher for eBay saved-search alert emails (e.g. AutomatedSearches.com)."""
from __future__ import annotations

import email
from email import policy
import html
import imaplib
import json
import os
from pathlib import Path
import re
import sys
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from bs4 import BeautifulSoup
import httpx

from common import Listing, STATE_DIR, clean_url, parse_price


MAX_INITIAL_MESSAGES = 40
MAX_MESSAGES_PER_SWEEP = 60
MAX_REDIRECT_RESOLVES = 15

UIDVALIDITY_RE = re.compile(r"UIDVALIDITY\s+(\d+)", re.IGNORECASE)

EBAY_DOMAIN_COUNTRY: dict[str, str] = {
    "ebay.de": "DE",
    "ebay.fr": "FR",
    "ebay.it": "IT",
    "ebay.nl": "NL",
    "ebay.es": "ES",
    "ebay.be": "BE",
    "ebay.at": "AT",
    "ebay.ie": "IE",
    "ebay.pl": "PL",
    "ebay.co.uk": "UK",
    "ebay.com": "",
}

EBAY_ITEM_URL_RE = re.compile(
    r"https?://(?:www\.|m\.)?(ebay\.(?:de|fr|it|nl|es|be|at|ie|pl|co\.uk|com))"
    r"(?:/itm/(?:[^/?#\"'<>]+/)?(\d{9,14})|[/?][^\"'\s<>]*?[?&](?:item|itm)=(\d{9,14}))",
    re.IGNORECASE,
)

EBAY_REDIRECT_HOST_RE = re.compile(
    r"(?:^|\.)(?:rover\.ebay\.\w+|ebay\.us|automatedsearches\.com|trk\.|click\.|links\.)",
    re.IGNORECASE,
)

REDIRECT_PARAM_KEYS = ("mpre", "url", "u", "target", "redirect", "dest", "destination", "href")

PRICE_TOKEN_RE = re.compile(
    r"(?:"
    r"(?:EUR|€|£|GBP|CHF|\$|USD|JPY|¥)\s*\d{1,3}(?:[.,\s]\d{3})*(?:[.,]\d{1,2})?"
    r"|\d{1,3}(?:[.,\s]\d{3})*(?:[.,]\d{1,2})?\s*(?:EUR|€|£|GBP|CHF|\$|USD|JPY|¥)"
    r")",
    re.IGNORECASE,
)

FREE_SHIP_RE = re.compile(
    r"(?:free\s+shipping|kostenloser?\s+versand|versand\s+kostenlos|gratis\s+versand|"
    r"livraison\s+gratuite|spedizione\s+gratuita|gratis\s+verzending|env[ií]o\s+gratis)",
    re.IGNORECASE,
)

SHIPPING_COST_RE = re.compile(
    r"(?:\+\s*|(?:versand|shipping|livraison|spedizione|verzending|env[ií]o|porto)[^\d€£$]{0,20})"
    r"((?:EUR|€|£|GBP|CHF|\$|USD)\s*\d{1,3}(?:[.,]\d{1,2})?|\d{1,3}(?:[.,]\d{1,2})?\s*(?:EUR|€|£|GBP|CHF|\$|USD))",
    re.IGNORECASE,
)

SKIP_LINK_TEXT_RE = re.compile(
    r"^\s*(?:unsubscribe|abmelden|manage\s+alerts?|edit\s+search|view\s+(?:all|search|in\s+browser)|"
    r"settings|privacy|terms|help|support|contact|log\s*in|sign\s*in|automated\s*searches?)\s*$",
    re.IGNORECASE,
)

PLAIN_URL_RE = re.compile(r"https?://[^\s<>\"')]+")


def _read_secret_file(path_str: str) -> str:
    if not path_str:
        return ""
    p = Path(path_str).expanduser()
    if not p.is_file():
        return ""
    return p.read_text(encoding="utf-8", errors="ignore").strip()


def _resolve_imap_config(secrets: dict[str, str]) -> dict[str, str]:
    user = (
        secrets.get("EBAY_IMAP_USER")
        or os.environ.get("EBAY_IMAP_USER")
        or _read_secret_file(os.environ.get("EBAY_IMAP_USER_FILE", ""))
        or secrets.get("GMAIL_ADDRESS")
        or ""
    ).strip()

    raw_pw = (
        secrets.get("EBAY_IMAP_PASSWORD")
        or os.environ.get("EBAY_IMAP_PASSWORD")
        or _read_secret_file(os.environ.get("EBAY_IMAP_PASS_FILE", ""))
        or secrets.get("GMAIL_APP_PASSWORD")
        or ""
    )
    password = "".join(unquote(raw_pw).split())

    host = (
        secrets.get("EBAY_IMAP_HOST")
        or os.environ.get("EBAY_IMAP_HOST")
        or "imap.gmail.com"
    ).strip()

    label = (
        secrets.get("EBAY_IMAP_LABEL")
        or os.environ.get("EBAY_IMAP_LABEL")
        or "Deals"
    ).strip()

    sender = (
        secrets.get("EBAY_IMAP_SENDER")
        or os.environ.get("EBAY_IMAP_SENDER")
        or "automatedsearches.com"
    ).strip().lower()

    return {
        "user": user,
        "password": password,
        "host": host,
        "label": label,
        "sender": sender,
    }


def _quote_mailbox(name: str) -> str:
    escaped = name.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _cursor_path(profile_name: str) -> Path:
    safe = re.sub(r"[^a-zA-Z0-9_-]+", "_", profile_name or "default")
    return STATE_DIR / f"ebay-imap-{safe}.json"


def _load_cursor(profile_name: str) -> dict[str, Any]:
    path = _cursor_path(profile_name)
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {"uidvalidity": "", "last_uid": 0}


def _save_cursor(profile_name: str, uidvalidity: str, last_uid: int) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    path = _cursor_path(profile_name)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(
        json.dumps({"uidvalidity": uidvalidity, "last_uid": int(last_uid)}, indent=2),
        encoding="utf-8",
    )
    os.replace(tmp, path)


def _extract_ebay_item(url: str) -> tuple[str, str, str] | None:
    """Return (item_id, canonical_url, domain) if url resolves directly to an eBay item."""
    if not url:
        return None

    candidate = html.unescape(url.strip())
    for _ in range(3):
        m = EBAY_ITEM_URL_RE.search(candidate)
        if m:
            domain = m.group(1).lower()
            item_id = m.group(2) or m.group(3)
            return item_id, clean_url(f"https://www.{domain}/itm/{item_id}"), domain

        parsed = urlparse(candidate)
        qs = parse_qs(parsed.query)
        nxt = ""
        for key in REDIRECT_PARAM_KEYS:
            vals = qs.get(key)
            if vals and vals[0]:
                nxt = unquote(vals[0])
                break
        if not nxt or nxt == candidate:
            break
        candidate = nxt

    return None


def _is_candidate_redirect(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        return False
    return bool(host and EBAY_REDIRECT_HOST_RE.search(host))


def _resolve_redirect_once(client: httpx.Client, url: str) -> str:
    cur = url
    for _ in range(3):
        hit = _extract_ebay_item(cur)
        if hit:
            return cur
        try:
            resp = client.head(cur, follow_redirects=False, timeout=5.0)
            loc = resp.headers.get("location") or ""
            if not loc and resp.status_code in (405, 403, 400):
                resp = client.get(cur, follow_redirects=False, timeout=5.0)
                loc = resp.headers.get("location") or ""
            if not loc:
                break
            if loc.startswith("/"):
                parsed = urlparse(cur)
                loc = f"{parsed.scheme}://{parsed.netloc}{loc}"
            cur = loc
        except Exception:
            break
    return cur


def _extract_price_and_shipping(text: str) -> tuple[float | None, str, str, float | None]:
    p_val: float | None = None
    cur = "EUR"
    raw_p = ""

    m_price = PRICE_TOKEN_RE.search(text)
    if m_price:
        raw_p = m_price.group(0).strip()
        p_val, cur = parse_price(raw_p)

    ship_val: float | None = None
    if FREE_SHIP_RE.search(text):
        ship_val = 0.0
    else:
        m_ship = SHIPPING_COST_RE.search(text)
        if m_ship:
            ship_raw = m_ship.group(1).strip()
            if ship_raw != raw_p:
                s_val, s_cur = parse_price(ship_raw)
                if s_val is not None and s_cur == cur:
                    ship_val = s_val

    return p_val, cur, raw_p, ship_val


def _clean_context_text(node: Any, anchor: Any) -> str:
    cur = anchor
    best = anchor.get_text(" ", strip=True)
    for _ in range(4):
        parent = getattr(cur, "parent", None)
        if parent is None or getattr(parent, "name", "") in ("body", "html", "[document]"):
            break
        txt = re.sub(r"\s+", " ", parent.get_text(" ", strip=True))
        if len(txt) > 900:
            break
        if len(PRICE_TOKEN_RE.findall(txt)) > 2:
            break
        best = txt
        if PRICE_TOKEN_RE.search(txt):
            break
        cur = parent
    return best


def _extract_listings_from_html(
    html_body: str,
    resolve_client: httpx.Client,
    resolve_budget: list[int],
) -> dict[str, Listing]:
    soup = BeautifulSoup(html_body, "html.parser")
    found: dict[str, Listing] = {}

    for a_tag in soup.find_all("a", href=True):
        href = str(a_tag.get("href") or "").strip()
        if not href.startswith(("http://", "https://")):
            continue

        title = re.sub(r"\s+", " ", a_tag.get_text(" ", strip=True))
        if not title:
            img = a_tag.find("img", alt=True)
            if img:
                title = re.sub(r"\s+", " ", str(img.get("alt") or "").strip())
        if SKIP_LINK_TEXT_RE.match(title):
            continue

        resolved = _extract_ebay_item(href)
        if resolved is None and _is_candidate_redirect(href) and len(title) >= 8 and resolve_budget[0] > 0:
            resolve_budget[0] -= 1
            final_url = _resolve_redirect_once(resolve_client, href)
            resolved = _extract_ebay_item(final_url)

        if resolved is None:
            continue

        item_id, canonical_url, domain = resolved
        context = _clean_context_text(soup, a_tag)
        p_val, cur, raw_p, ship_val = _extract_price_and_shipping(context)
        country = EBAY_DOMAIN_COUNTRY.get(domain, "")
        location = domain

        if not title or len(title) < 4:
            continue

        prev = found.get(item_id)
        candidate = Listing(
            platform="ebay",
            listing_id=item_id,
            title=title[:220],
            price_eur=p_val,
            shipping_eur=ship_val,
            url=canonical_url,
            location=location,
            country=country,
            description=context[:360],
            currency=cur,
            raw_price=raw_p,
        )
        if prev is None:
            found[item_id] = candidate
        else:
            prev_score = (1 if prev.price_eur is not None else 0) + min(1, len(prev.title) / 80.0)
            cand_score = (1 if candidate.price_eur is not None else 0) + min(1, len(candidate.title) / 80.0)
            if cand_score > prev_score:
                found[item_id] = candidate

    return found


def _extract_listings_from_text(
    text_body: str,
    resolve_client: httpx.Client,
    resolve_budget: list[int],
) -> dict[str, Listing]:
    found: dict[str, Listing] = {}
    lines = text_body.splitlines()
    for idx, line in enumerate(lines):
        for raw_url in PLAIN_URL_RE.findall(line):
            resolved = _extract_ebay_item(raw_url)
            if resolved is None and _is_candidate_redirect(raw_url) and resolve_budget[0] > 0:
                resolve_budget[0] -= 1
                resolved = _extract_ebay_item(_resolve_redirect_once(resolve_client, raw_url))
            if resolved is None:
                continue

            item_id, canonical_url, domain = resolved
            window = "\n".join(lines[max(0, idx - 3):min(len(lines), idx + 2)])
            title = ""
            for cand_line in reversed(lines[max(0, idx - 3):idx + 1]):
                stripped = PLAIN_URL_RE.sub("", cand_line).strip(" -*•|")
                if len(stripped) >= 6 and not PRICE_TOKEN_RE.fullmatch(stripped):
                    title = stripped
                    break
            if not title:
                continue

            p_val, cur, raw_p, ship_val = _extract_price_and_shipping(window)
            if item_id not in found:
                found[item_id] = Listing(
                    platform="ebay",
                    listing_id=item_id,
                    title=title[:220],
                    price_eur=p_val,
                    shipping_eur=ship_val,
                    url=canonical_url,
                    location=domain,
                    country=EBAY_DOMAIN_COUNTRY.get(domain, ""),
                    description=re.sub(r"\s+", " ", window)[:360],
                    currency=cur,
                    raw_price=raw_p,
                )
    return found


def _extract_message_bodies(msg: email.message.EmailMessage) -> tuple[list[str], list[str]]:
    html_parts: list[str] = []
    text_parts: list[str] = []
    if msg.is_multipart():
        for part in msg.walk():
            if part.is_multipart():
                continue
            disp = (part.get_content_disposition() or "").lower()
            if disp == "attachment":
                continue
            ctype = (part.get_content_type() or "").lower()
            if ctype not in ("text/html", "text/plain"):
                continue
            try:
                content = str(part.get_content())
            except Exception:
                raw = part.get_payload(decode=True) or b""
                content = raw.decode(part.get_content_charset() or "utf-8", errors="replace")
            if ctype == "text/html":
                html_parts.append(content)
            else:
                text_parts.append(content)
    else:
        ctype = (msg.get_content_type() or "text/plain").lower()
        try:
            content = str(msg.get_content())
        except Exception:
            raw = msg.get_payload(decode=True) or b""
            content = raw.decode(msg.get_content_charset() or "utf-8", errors="replace")
        if ctype == "text/html":
            html_parts.append(content)
        else:
            text_parts.append(content)
    return html_parts, text_parts


def fetch_ebay_email(
    profile_name: str,
    secrets: dict[str, str],
    debug: bool = False,
) -> tuple[list[Listing], str, bool]:
    cfg = _resolve_imap_config(secrets)
    if not cfg["user"] or not cfg["password"]:
        return [], "missing EBAY_IMAP_USER/PASSWORD (set in deal-hunter.env or SOPS)", False

    cursor = _load_cursor(profile_name)
    results_by_id: dict[str, Listing] = {}
    scanned_msgs = 0
    matched_msgs = 0
    resolve_budget = [MAX_REDIRECT_RESOLVES]

    try:
        with imaplib.IMAP4_SSL(cfg["host"], 993, timeout=20) as imap:
            imap.login(cfg["user"], cfg["password"])
            typ, sel_data = imap.select(_quote_mailbox(cfg["label"]), readonly=True)
            if typ != "OK":
                return [], f"Gmail label '{cfg['label']}' not found (create filter first)", False

            uidvalidity = ""
            _, uv_resp = imap.response("UIDVALIDITY")
            if uv_resp and uv_resp[0]:
                uidvalidity = uv_resp[0].decode("ascii", errors="ignore").strip()
            if not uidvalidity:
                for entry in sel_data or []:
                    if isinstance(entry, bytes):
                        m = UIDVALIDITY_RE.search(entry.decode("ascii", errors="ignore"))
                        if m:
                            uidvalidity = m.group(1)
                            break

            last_uid = 0
            if cursor.get("uidvalidity") == uidvalidity:
                last_uid = int(cursor.get("last_uid") or 0)

            search_arg = f"UID {last_uid + 1}:*" if last_uid > 0 else "ALL"
            typ, search_data = imap.uid("SEARCH", None, search_arg)
            if typ != "OK" or not search_data or not search_data[0]:
                return [], f"IMAP {cfg['label']} (0 new msg)", False

            uids = sorted(
                int(tok)
                for tok in search_data[0].decode("ascii", errors="ignore").split()
                if tok.isdigit() and int(tok) > last_uid
            )
            if not uids:
                return [], f"IMAP {cfg['label']} (0 new msg)", False

            if last_uid == 0 and len(uids) > MAX_INITIAL_MESSAGES:
                uids = uids[-MAX_INITIAL_MESSAGES:]
            elif len(uids) > MAX_MESSAGES_PER_SWEEP:
                uids = uids[:MAX_MESSAGES_PER_SWEEP]

            new_max_uid = last_uid
            sender_filter = cfg["sender"]
            headers = {
                "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:135.0) Gecko/20100101 Firefox/135.0",
            }

            with httpx.Client(headers=headers, timeout=6.0) as resolve_client:
                for uid in uids:
                    typ, msg_data = imap.uid("FETCH", str(uid), "(BODY.PEEK[])")
                    if typ != "OK" or not msg_data:
                        break
                    raw_bytes = None
                    for part in msg_data:
                        if isinstance(part, tuple) and isinstance(part[1], (bytes, bytearray)):
                            raw_bytes = bytes(part[1])
                            break
                    if not raw_bytes:
                        new_max_uid = max(new_max_uid, uid)
                        continue

                    scanned_msgs += 1
                    msg = email.message_from_bytes(raw_bytes, policy=policy.default)
                    from_hdr = str(msg.get("From") or "").lower()
                    if sender_filter and sender_filter not in from_hdr:
                        new_max_uid = max(new_max_uid, uid)
                        continue

                    matched_msgs += 1
                    html_parts, text_parts = _extract_message_bodies(msg)
                    extracted: dict[str, Listing] = {}
                    for h in html_parts:
                        extracted.update(_extract_listings_from_html(h, resolve_client, resolve_budget))
                    if not extracted:
                        for t in text_parts:
                            extracted.update(_extract_listings_from_text(t, resolve_client, resolve_budget))

                    if debug:
                        subj = str(msg.get("Subject") or "")[:60]
                        print(
                            f"[ebay_email] uid={uid} subj={subj!r} -> {len(extracted)} item(s)",
                            file=sys.stderr,
                        )

                    for iid, listing in extracted.items():
                        results_by_id[iid] = listing
                    new_max_uid = max(new_max_uid, uid)

            if new_max_uid > last_uid or cursor.get("uidvalidity") != uidvalidity:
                _save_cursor(profile_name, uidvalidity, new_max_uid)
    except imaplib.IMAP4.error as exc:
        return [], f"IMAP auth/error: {str(exc)[:75]}", False
    except Exception as exc:
        return [], f"IMAP error ({type(exc).__name__}): {str(exc)[:65]}", False

    items = list(results_by_id.values())
    detail = f"IMAP '{cfg['label']}' ({matched_msgs}/{scanned_msgs} alert msg, {len(items)} items)"
    return items, detail, False
