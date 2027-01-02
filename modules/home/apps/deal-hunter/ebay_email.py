#!/usr/bin/env python3
"""IMAP fetcher for eBay saved-search alert emails (AutomatedSearches.com + direct eBay links)."""
from __future__ import annotations

import email
from email import policy
import hashlib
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

from common import Listing, STATE_DIR, clean_url, parse_price


MAX_INITIAL_MESSAGES = 40
MAX_MESSAGES_PER_SWEEP = 60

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

EBAY_SITE_NAME_TO_DOMAIN: dict[str, tuple[str, str]] = {
    "germany": ("ebay.de", "DE"),
    "deutschland": ("ebay.de", "DE"),
    "france": ("ebay.fr", "FR"),
    "italy": ("ebay.it", "IT"),
    "italia": ("ebay.it", "IT"),
    "netherlands": ("ebay.nl", "NL"),
    "nederland": ("ebay.nl", "NL"),
    "spain": ("ebay.es", "ES"),
    "españa": ("ebay.es", "ES"),
    "belgium": ("ebay.be", "BE"),
    "belgium (fr)": ("ebay.be", "BE"),
    "belgium (nl)": ("ebay.be", "BE"),
    "austria": ("ebay.at", "AT"),
    "österreich": ("ebay.at", "AT"),
    "ireland": ("ebay.ie", "IE"),
    "poland": ("ebay.pl", "PL"),
    "uk": ("ebay.co.uk", "UK"),
    "united kingdom": ("ebay.co.uk", "UK"),
    "us": ("ebay.com", "US"),
    "united states": ("ebay.com", "US"),
    "canada": ("ebay.ca", "CA"),
    "australia": ("ebay.com.au", "AU"),
}

EBAY_ITEM_URL_RE = re.compile(
    r"https?://(?:www\.|m\.)?(ebay\.(?:de|fr|it|nl|es|be|at|ie|pl|co\.uk|com))"
    r"(?:/itm/(?:[^/?#\"'<>]+/)?(\d{9,14})|[/?][^\"'\s<>]*?[?&](?:item|itm)=(\d{9,14}))",
    re.IGNORECASE,
)

AS_GO_URL_RE = re.compile(
    r"^https?://(?:www\.)?automatedsearches\.com/g/\?(.+)$",
    re.IGNORECASE,
)

AS_CARD_MARKER_RE = re.compile(
    r"(?:Quantity:|Buy\s*It\s*Now:|Current\s*Bid:|Starting\s*Bid:|Shipping:|Total:|eBay\s+Site:|Location:)",
    re.IGNORECASE,
)

SELLER_LINK_TEXT_RE = re.compile(
    r"\(\d[\d,.\s]*\)\s*\d+(?:[.,]\d+)?%\s*$"
)

REDIRECT_PARAM_KEYS = ("mpre", "url", "u", "target", "redirect", "dest", "destination", "href")

PRICE_TOKEN_RE = re.compile(
    r"(?:"
    r"(?:EUR|€|£|GBP|CHF|\$|USD|JPY|¥)\s*\d{1,3}(?:[.,\s]\d{3})*(?:[.,]\d{1,2})?"
    r"|\d{1,3}(?:[.,\s]\d{3})*(?:[.,]\d{1,2})?\s*(?:EUR|€|£|GBP|CHF|\$|USD|JPY|¥)"
    r")",
    re.IGNORECASE,
)

AS_ITEM_PRICE_RE = re.compile(
    r"(?:Buy\s*It\s*Now|Current\s*Bid|Starting\s*Bid|Winning\s*Bid|Bid|Price|Prezzo|Prix|Preis)\s*:(?:\s*\|\s*|\s+)"
    r"((?:EUR|€|£|GBP|CHF|\$|USD|JPY|¥)\s*\d[\d.,\s]*|\d[\d.,]*\s*(?:EUR|€|£|GBP|CHF|\$|USD|JPY|¥))",
    re.IGNORECASE,
)

AS_SHIPPING_RE = re.compile(
    r"Shipping\s*:(?:\s*\|\s*|\s+)"
    r"((?:EUR|€|£|GBP|CHF|\$|USD|JPY|¥)\s*\d[\d.,\s]*|\d[\d.,]*\s*(?:EUR|€|£|GBP|CHF|\$|USD|JPY|¥)|Free|Kostenlos|Gratis)",
    re.IGNORECASE,
)

AS_TOTAL_RE = re.compile(
    r"Total\s*:(?:\s*\|\s*|\s+)"
    r"((?:EUR|€|£|GBP|CHF|\$|USD|JPY|¥)\s*\d[\d.,\s]*|\d[\d.,]*\s*(?:EUR|€|£|GBP|CHF|\$|USD|JPY|¥))",
    re.IGNORECASE,
)

AS_SITE_RE = re.compile(r"eBay\s+Site\s*:\s*([^|\r\n]+)", re.IGNORECASE)
AS_CONDITION_RE = re.compile(r"Condition\s*:\s*([^|\r\n]+)", re.IGNORECASE)
AS_LOCATION_RE = re.compile(r"Location\s*:\s*([^|\r\n]+)", re.IGNORECASE)
LOC_CC_SUFFIX_RE = re.compile(r",\s*([A-Z]{2})\s*$")

FREE_SHIP_RE = re.compile(
    r"(?:free\s+shipping|kostenloser?\s+versand|versand\s+kostenlos|gratis\s+versand|"
    r"livraison\s+gratuite|spedizione\s+gratuita|gratis\s+verzending|env[ií]o\s+gratis)",
    re.IGNORECASE,
)

SKIP_LINK_TEXT_RE = re.compile(
    r"^\s*(?:unsubscribe|abmelden|manage\s+alerts?|edit\s+search|view\s+(?:all|search|in\s+browser|item)|"
    r"view\s*/\s*edit|click\s+here|change\s+time\s+zone|search|see\s+details|"
    r"best\s+offer|or\s+best\s+offer|make\s+offer|buy\s*it\s*now|watch\s+item|add\s+to\s+watch\s*list|"
    r"settings|privacy|terms|help|support|contact|log\s*in|sign\s*in|automated\s*searches?)\s*$",
    re.IGNORECASE,
)

PLAIN_URL_RE = re.compile(r"https?://[^\s<>\"')]+")


def _is_non_listing_text(text: str) -> bool:
    if not text or len(text) < 10:
        return True
    if SKIP_LINK_TEXT_RE.match(text):
        return True
    if SELLER_LINK_TEXT_RE.search(text):
        return True
    return False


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


def _extract_as_token_id(href: str) -> str | None:
    """Extract a stable item ID from AutomatedSearches /g/?a!b!<item_tok>!... redirect URLs."""
    m = AS_GO_URL_RE.match(html.unescape(href.strip()))
    if not m:
        return None
    query = m.group(1).strip()
    parts = [p for p in query.split("!") if p]
    if len(parts) >= 3 and re.match(r"^[A-Za-z0-9_-]{4,20}$", parts[2]):
        return f"as_{parts[2]}"
    digest = hashlib.sha1(query.encode("utf-8", "ignore")).hexdigest()[:14]
    return f"as_{digest}"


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


def _has_multiple_listings(node: Any) -> bool:
    tokens: set[str] = set()
    for a in node.find_all("a", href=True):
        href = str(a.get("href") or "")
        if "/g/?" not in href and "/itm/" not in href:
            continue
        txt = re.sub(r"\s+", " ", a.get_text(" ", strip=True))
        if _is_non_listing_text(txt):
            continue
        tok = _extract_as_token_id(href)
        if tok:
            tokens.add(tok)
        else:
            m = EBAY_ITEM_URL_RE.search(href)
            if m:
                tokens.add(m.group(2) or m.group(3))
        if len(tokens) > 1:
            return True
    return False


def _find_as_card_text(anchor: Any) -> str:
    cur = anchor
    best = re.sub(r"\s+", " ", anchor.get_text(" | ", strip=True))
    for _ in range(5):
        parent = getattr(cur, "parent", None)
        if parent is None or getattr(parent, "name", "") in ("body", "html", "[document]"):
            break
        txt = re.sub(r"\s+", " ", parent.get_text(" | ", strip=True))
        if len(txt) > 1600:
            break
        if _has_multiple_listings(parent):
            break
        best = txt
        if ("Location:" in txt or "eBay Site:" in txt) and ("Total:" in txt or "Shipping:" in txt):
            break
        cur = parent
    return best


def _parse_as_card(href: str, title: str, block: str) -> Listing | None:
    item_id = _extract_as_token_id(href)
    if not item_id:
        return None
    if not AS_CARD_MARKER_RE.search(block):
        return None

    p_val: float | None = None
    cur = "EUR"
    raw_p = ""
    ship_val: float | None = None

    m_price = AS_ITEM_PRICE_RE.search(block)
    if m_price:
        raw_p = m_price.group(1).strip()
        p_val, cur = parse_price(raw_p)

    m_ship = AS_SHIPPING_RE.search(block)
    if m_ship:
        ship_raw = m_ship.group(1).strip()
        if ship_raw.lower() in ("free", "kostenlos", "gratis"):
            ship_val = 0.0
        else:
            s_val, s_cur = parse_price(ship_raw)
            if s_val is not None and s_cur == cur:
                ship_val = s_val

    if p_val is None:
        m_total = AS_TOTAL_RE.search(block)
        if m_total:
            raw_p = m_total.group(1).strip()
            p_val, cur = parse_price(raw_p)
            if ship_val is None:
                ship_val = 0.0
        else:
            m_any = PRICE_TOKEN_RE.search(block)
            if m_any:
                raw_p = m_any.group(0).strip()
                p_val, cur = parse_price(raw_p)

    domain = ""
    country = ""
    m_site = AS_SITE_RE.search(block)
    if m_site:
        site_name = m_site.group(1).strip().lower()
        for key, (dom, cc) in EBAY_SITE_NAME_TO_DOMAIN.items():
            if site_name == key or site_name.startswith(key):
                domain, country = dom, cc
                break

    loc_raw = ""
    m_loc = AS_LOCATION_RE.search(block)
    if m_loc:
        loc_raw = m_loc.group(1).strip()
        m_cc = LOC_CC_SUFFIX_RE.search(loc_raw)
        if m_cc:
            country = m_cc.group(1).upper()

    location = " | ".join(x for x in (domain, loc_raw) if x) or domain or country

    desc_parts: list[str] = []
    m_cond = AS_CONDITION_RE.search(block)
    if m_cond:
        desc_parts.append(f"Condition: {m_cond.group(1).strip()}")
    if re.search(r"\bBest\s+Offer\b", block, re.IGNORECASE):
        desc_parts.append("Best Offer")
    if re.search(r"\b(?:Current\s+Bid|Starting\s+Bid|Bids?)\b", block, re.IGNORECASE):
        desc_parts.append("[AUCTION]")

    return Listing(
        platform="ebay",
        listing_id=item_id,
        title=title[:220],
        price_eur=p_val,
        shipping_eur=ship_val,
        url=html.unescape(href.strip()),
        location=location,
        country=country,
        description=" | ".join(desc_parts)[:360],
        currency=cur,
        raw_price=raw_p,
    )


def _extract_listings_from_html(html_body: str) -> dict[str, Listing]:
    soup = BeautifulSoup(html_body, "html.parser")
    found: dict[str, Listing] = {}

    for a_tag in soup.find_all("a", href=True):
        href = str(a_tag.get("href") or "").strip()
        if not href.startswith(("http://", "https://")):
            continue
        is_as = "/g/?" in href
        if not is_as and "ebay." not in href and "itm" not in href:
            continue

        title = re.sub(r"\s+", " ", a_tag.get_text(" ", strip=True))
        if not title:
            img = a_tag.find("img", alt=True)
            if img:
                title = re.sub(r"\s+", " ", str(img.get("alt") or "").strip())
        if _is_non_listing_text(title):
            continue

        if is_as and AS_GO_URL_RE.match(html.unescape(href)):
            block = _find_as_card_text(a_tag)
            candidate = _parse_as_card(href, title, block)
            if candidate is None:
                continue
            item_id = candidate.listing_id
        else:
            resolved = _extract_ebay_item(href)
            if resolved is None:
                continue
            item_id, canonical_url, domain = resolved
            block = _find_as_card_text(a_tag)
            p_val: float | None = None
            cur = "EUR"
            raw_p = ""
            m_price = PRICE_TOKEN_RE.search(block)
            if m_price:
                raw_p = m_price.group(0).strip()
                p_val, cur = parse_price(raw_p)
            ship_val = 0.0 if FREE_SHIP_RE.search(block) else None
            candidate = Listing(
                platform="ebay",
                listing_id=item_id,
                title=title[:220],
                price_eur=p_val,
                shipping_eur=ship_val,
                url=canonical_url,
                location=domain,
                country=EBAY_DOMAIN_COUNTRY.get(domain, ""),
                description=block[:360],
                currency=cur,
                raw_price=raw_p,
            )

        prev = found.get(item_id)
        if prev is None:
            found[item_id] = candidate
        else:
            prev_score = (1 if prev.price_eur is not None else 0) + (0.5 if prev.shipping_eur is not None else 0) + min(1.0, len(prev.title) / 80.0)
            cand_score = (1 if candidate.price_eur is not None else 0) + (0.5 if candidate.shipping_eur is not None else 0) + min(1.0, len(candidate.title) / 80.0)
            if cand_score > prev_score:
                found[item_id] = candidate

    return found


def _extract_listings_from_text(text_body: str) -> dict[str, Listing]:
    found: dict[str, Listing] = {}
    lines = text_body.splitlines()
    for idx, line in enumerate(lines):
        for raw_url in PLAIN_URL_RE.findall(line):
            window = " | ".join(lines[max(0, idx - 3):min(len(lines), idx + 5)])
            title = ""
            for cand_line in reversed(lines[max(0, idx - 3):idx + 1]):
                stripped = PLAIN_URL_RE.sub("", cand_line).strip(" -*•|")
                if not _is_non_listing_text(stripped) and not PRICE_TOKEN_RE.fullmatch(stripped):
                    title = stripped
                    break
            if not title:
                continue

            if AS_GO_URL_RE.match(html.unescape(raw_url)):
                item = _parse_as_card(raw_url, title, window)
                if item and item.listing_id not in found:
                    found[item.listing_id] = item
                continue

            resolved = _extract_ebay_item(raw_url)
            if resolved is None:
                continue
            item_id, canonical_url, domain = resolved
            p_val: float | None = None
            cur = "EUR"
            raw_p = ""
            m_price = PRICE_TOKEN_RE.search(window)
            if m_price:
                raw_p = m_price.group(0).strip()
                p_val, cur = parse_price(raw_p)
            ship_val = 0.0 if FREE_SHIP_RE.search(window) else None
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
                    extracted.update(_extract_listings_from_html(h))
                if not extracted:
                    for t in text_parts:
                        extracted.update(_extract_listings_from_text(t))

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
