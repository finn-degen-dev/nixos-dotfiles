#!/usr/bin/env python3
"""Step-2 webpage inspection and 1-10 deal confirmation via Gemini API (zero extra deps)."""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any

import httpx
from bs4 import BeautifulSoup

from common import HuntProfile, Listing, XDG_CONFIG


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


def _extract_json_object(raw: str) -> dict[str, Any]:
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass
    decoder = json.JSONDecoder()
    for idx, ch in enumerate(text):
        if ch == "{":
            try:
                obj, _ = decoder.raw_decode(text[idx:])
                if isinstance(obj, dict):
                    return obj
            except json.JSONDecodeError:
                continue
    raise ValueError("Gemini response did not contain a valid JSON object")


def _compact_ws(text: str, limit: int = 3200) -> str:
    cleaned = re.sub(r"[ \t]+", " ", text)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()[:limit]


def fetch_listing_page(client: httpx.Client, item: Listing) -> tuple[str, str]:
    """Fetch listing webpage and return (status, extracted_text).

    status is one of: 'ok', 'gone', 'blocked', 'error'.
    """
    if not item.url or not item.url.startswith(("http://", "https://")):
        return "error", ""

    headers = {
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:135.0) Gecko/20100101 Firefox/135.0",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "de-DE,de;q=0.9,en;q=0.8,nl;q=0.7",
    }
    try:
        resp = client.get(item.url, headers=headers, timeout=16.0, follow_redirects=True)
    except Exception as exc:
        return "error", f"Fetch error: {type(exc).__name__}"

    if resp.status_code in (404, 410):
        return "gone", f"HTTP {resp.status_code}"
    if resp.status_code in (401, 403, 429, 503):
        return "blocked", f"HTTP {resp.status_code}"
    if resp.status_code >= 400:
        return "error", f"HTTP {resp.status_code}"

    html_text = resp.text
    low = html_text.lower()
    if "validatecaptcha" in low or "just a moment..." in low or "cf-browser-verification" in low:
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
            ("#viewad-extra-info", "Posted"),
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

    extracted = _compact_ws("\n".join(parts), limit=3200)
    return ("ok", extracted) if extracted else ("blocked", "Empty page text")


def _call_gemini_json(
    client: httpx.Client,
    keys: list[str],
    models: list[str],
    system_instruction: str,
    prompt: str,
    debug: bool = False,
) -> tuple[dict[str, Any] | None, str, str]:
    body = {
        "systemInstruction": {"parts": [{"text": system_instruction}]},
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "temperature": 0.2,
        },
    }

    last_err = ""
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
                    timeout=35.0,
                )
                if resp.status_code == 200:
                    payload = resp.json()
                    cands = payload.get("candidates") or []
                    if not cands:
                        last_err = f"{model}#k{idx}: empty candidates"
                        continue
                    parts = (cands[0].get("content") or {}).get("parts") or []
                    raw_text = "".join(p.get("text", "") for p in parts if isinstance(p, dict))
                    return _extract_json_object(raw_text), model, ""
                if resp.status_code == 404:
                    last_err = f"{model}: 404 not found"
                    break
                if resp.status_code in (429, 500, 502, 503):
                    last_err = f"{model}#k{idx}: HTTP {resp.status_code}"
                    continue
                last_err = f"{model}#k{idx}: HTTP {resp.status_code} {resp.text[:140]}"
            except Exception as exc:
                last_err = f"{model}#k{idx}: {type(exc).__name__}: {str(exc)[:100]}"
            if debug:
                print(f"[ai_verify] {last_err}", file=sys.stderr)

    return None, "", last_err


def verify_deal_with_gemini(
    client: httpx.Client,
    profile: HuntProfile,
    item: Listing,
    keys: list[str],
    models: list[str] | None = None,
    debug: bool = False,
) -> bool:
    """Fetch listing page, ask Gemini to confirm & rate 1-10, and populate item.ai_* fields.

    Returns True if an AI verdict was obtained, False if skipped/failed.
    """
    if not keys:
        return False

    page_status, page_text = fetch_listing_page(client, item)
    if page_status == "gone":
        item.ai_score = 1
        item.ai_confirmed = False
        item.ai_verdict = "GONE"
        item.ai_reason = f"Listing already removed/unavailable ({page_text})."
        item.ai_model = "http-check"
        item.ai_page_checked = True
        return True

    model_list = list(models or DEFAULT_GEMINI_MODELS)
    override = os.environ.get("DEAL_HUNTER_GEMINI_MODEL", "").strip()
    if override and override not in model_list:
        model_list.insert(0, override)

    system_inst = (
        "You are a ruthless EU secondhand hardware & electronics deal verifier for a Germany-based buyer/flipper. "
        "Inspect the listing metadata and scraped webpage text to confirm whether it is a genuine, currently available "
        "bargain matching the hunt profile (NOT a knockoff, accessory/box only, reserved/sold listing, bait per-piece menu, "
        "wanted ad, missing critical parts, or unrepairable wreck). Return strict JSON only."
    )

    page_section = (
        f"WEBPAGE FETCH STATUS: {page_status}\n"
        f"WEBPAGE EXTRACTED TEXT:\n{page_text or '(unavailable — judge from metadata only and note uncertainty)'}"
    )

    prompt = f"""HUNT PROFILE: {profile.name} — {profile.title}
PROFILE DESCRIPTION: {profile.description}
PROFILE RULES & FLIP ECONOMICS:
{profile.ai_context or "Confirm authenticity, availability, condition, and total landed EUR value vs threshold."}

LISTING CANDIDATE:
- Platform: {item.platform} ({item.location or item.country})
- Matched Category: {item.matched_category}
- Title: {item.title}
- Price: €{item.price_eur if item.price_eur is not None else 'N/A'} | Shipping: {'~' if item.shipping_estimated else ''}€{item.shipping_eur if item.shipping_eur is not None else 0:.2f} | Total: €{item.total_eur:.2f} (Threshold: €{item.threshold_eur:.0f})
- Raw Price Text: {item.raw_price}
- Initial Snippet: {item.description[:500]}
- Classifier Notes: {', '.join(item.notes) or 'none'}
- URL: {item.url}

{page_section}

Rate this deal from 1 to 10:
- 9-10: Instant steal / huge flip margin, clearly genuine & available, easy/known fix or working steal.
- 7-8: Strong confirmed deal worth buying.
- 5-6: Borderline / minor ambiguity or modest margin (worth a quick manual look).
- 1-4: False positive, already reserved/sold, knockoff/third-party, accessory/box only, bait multi-item price, water/board-fried, or overpriced.

Return ONLY valid JSON:
{{
  "confirmed": true,
  "score": 8,
  "verdict": "INSTANT_BUY | GOOD_DEAL | MAYBE | SKIP | FALSE_POSITIVE",
  "reason": "One crisp sentence (max 140 chars) explaining condition, authenticity, and flip/value margin.",
  "red_flags": ["optional short tags"]
}}
"""

    parsed, used_model, err = _call_gemini_json(client, keys, model_list, system_inst, prompt, debug=debug)
    if not parsed:
        if debug and err:
            print(f"[ai_verify] failed for {item.url}: {err}", file=sys.stderr)
        return False

    raw_score = parsed.get("score")
    try:
        score = max(1, min(10, int(round(float(raw_score)))))
    except Exception:
        score = 5

    confirmed = bool(parsed.get("confirmed", score >= 6))
    verdict = str(parsed.get("verdict") or ("GOOD_DEAL" if confirmed else "SKIP")).strip().upper()[:24]
    reason = re.sub(r"\s+", " ", str(parsed.get("reason") or "")).strip()[:160]

    red_flags = parsed.get("red_flags")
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
    item.ai_page_checked = page_status == "ok"
    return True
