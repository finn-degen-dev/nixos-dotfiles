#!/usr/bin/env python3
from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable


XDG_DATA = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
XDG_CONFIG = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))

FREE_PLATFORMS = ["kleinanzeigen", "willhaben", "marktplaats", "2dehands", "vinted"]
ALL_PLATFORMS = [
    "kleinanzeigen",
    "willhaben",
    "marktplaats",
    "2dehands",
    "vinted",
    "amazon",
    "ebay",
    "subito",
    "leboncoin",
]

# Strict 2-letter non-EU country codes (checked ONLY on item.country, never free text)
NON_EU_COUNTRY_CODES: set[str] = {
    "UK", "GB", "CH", "JP", "US", "CN", "HK", "TW", "KR", "TH", "SG", "AU", "CA", "NO", "RU", "TR",
}

NON_EU_NAME_RE = re.compile(
    r"\b("
    r"united kingdom|great britain|großbritannien|grossbritannien|"
    r"royaume-uni|regno unito|verenigd koninkrijk|reino unido|"
    r"england|scotland|wales|northern ireland|london|manchester|"
    r"switzerland|schweiz|suisse|svizzera|zwitserland|zürich|zurich|genf|geneva|basel|"
    r"japan|japon|giappone|japón|tokyo|osaka|kyoto|nagoya|fukuoka|"
    r"usa|u\.s\.a\.|united states|vereinigte staaten|états-unis|etats-unis|"
    r"stati uniti|verenigde staten|estados unidos|california|new york|"
    r"china|chine|cina|hong kong|hongkong|shenzhen|beijing|shanghai|"
    r"taiwan|south korea|südkorea|thailand|thailande|singapore|"
    r"australia|australien|canada|kanada|"
    r"norway|norwegen|norvège|noorwegen|russia|russland|turkey|türkei"
    r")\b",
    re.IGNORECASE,
)

NON_EUR_CURRENCY_RE = re.compile(r"(£|\bGBP\b|\bCHF\b|\bUSD\b|\bJPY\b|¥|\bCAD\b|\bAUD\b)", re.IGNORECASE)


@dataclass
class Listing:
    platform: str
    listing_id: str
    title: str
    price_eur: float | None
    shipping_eur: float | None
    url: str
    location: str = ""
    country: str = ""
    description: str = ""
    currency: str = "EUR"
    raw_price: str = ""
    posted_at: str = ""
    is_make_offer: bool = False

    # Populated by profile classifier
    matched_category: str = ""
    threshold_eur: float = 0.0
    total_eur: float = 0.0
    shipping_estimated: bool = False
    discount_pct: float = 0.0
    notes: list[str] = field(default_factory=list)
    price_drop_eur: float = 0.0
    is_new: bool = True
    is_fixer_pick: bool = False
    reject_reason: str = ""

    # Populated by Step-2 Gemini webpage verification
    ai_score: int | None = None
    ai_confirmed: bool | None = None
    ai_verdict: str = ""
    ai_reason: str = ""
    ai_model: str = ""
    ai_page_checked: bool = False

    @property
    def canonical_key(self) -> str:
        clean_id = self.listing_id.strip() if self.listing_id else ""
        if not clean_id:
            clean_id = hashlib.sha1(self.url.encode("utf-8", "ignore")).hexdigest()[:16]
        return f"{self.platform}:{clean_id}"


@dataclass
class PlatformStatus:
    platform: str
    status: str  # OK | SKIPPED | ERROR
    raw_hits: int = 0
    bargains: int = 0
    new_bargains: int = 0
    detail: str = ""


@dataclass
class HuntProfile:
    name: str
    title: str
    description: str
    data_dir_name: str
    default_platforms: list[str]
    free_platforms: list[str]
    classify: Callable[[Listing], tuple[bool, str]]

    kleinanzeigen_queries: list[tuple[str, int]] = field(default_factory=list)
    kleinanzeigen_min_price: int = 0
    willhaben_queries: list[str] = field(default_factory=list)
    adevinta_queries: list[str] = field(default_factory=list)
    vinted_queries: list[str] = field(default_factory=list)
    vinted_apify_queries: list[str] = field(default_factory=list)
    amazon_jobs: dict[str, list[tuple[str, str, str, dict[str, str]]]] = field(default_factory=dict)
    ebay_jobs: dict[str, list[tuple[str, str, str, dict[str, str]]]] = field(default_factory=dict)
    subito_urls: list[str] = field(default_factory=list)
    leboncoin_urls: list[str] = field(default_factory=list)

    min_drop_eur: float = 3.0
    show_fixer_section: bool = False
    show_near_misses: bool = False
    near_miss_factor: float = 1.45
    show_make_offers: bool = False
    empty_message: str = "_No new bargains under threshold on this sweep._"

    ntfy_title: Callable[[list[Listing]], str] | None = None
    ntfy_tags: str = "moneybag"
    ntfy_priority: Callable[[list[Listing]], str] | None = None
    rank_score: Callable[[Listing], float] | None = None
    debug_ignore_reasons: set[str] = field(default_factory=set)
    ai_context: str = ""


def parse_price(value: Any) -> tuple[float | None, str]:
    if value is None:
        return None, "EUR"
    if isinstance(value, (int, float)):
        return float(value), "EUR"
    if isinstance(value, dict):
        if value.get("priceType") in ("RESERVED", "NOT_APPLICABLE"):
            return None, "EUR"
        if isinstance(value.get("priceCents"), (int, float)):
            return round(float(value["priceCents"]) / 100.0, 2), "EUR"
        cur = str(
            value.get("currency")
            or value.get("currency_code")
            or value.get("currencyCode")
            or "EUR"
        ).upper()
        for k in ("extracted", "amount", "value", "price", "numeric", "raw", "formatted", "text"):
            if k in value and value[k] is not None:
                p, c2 = parse_price(value[k])
                if p is not None:
                    return p, cur if cur != "EUR" else c2
        if "from" in value:
            return parse_price(value["from"])
        return None, cur

    s = str(value).strip()
    if not s:
        return None, "EUR"

    cur = "EUR"
    if NON_EUR_CURRENCY_RE.search(s):
        m_cur = NON_EUR_CURRENCY_RE.search(s)
        cur = m_cur.group(0).upper() if m_cur else "NON_EUR"

    if re.search(r"\b(kostenlos\w*|gratis\w*|free|gratuit\w*|gratuito|zu verschenken)\b", s, re.I):
        return 0.0, cur

    m = re.search(r"(\d{1,3}(?:[.,\s]\d{3})*(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?)", s)
    if not m:
        return None, cur

    num = m.group(1).replace(" ", "")
    if "," in num and "." in num:
        if num.rfind(",") > num.rfind("."):
            num = num.replace(".", "").replace(",", ".")
        else:
            num = num.replace(",", "")
    elif "," in num:
        parts = num.split(",")
        if len(parts[-1]) == 3 and len(parts[0]) <= 3:
            num = "".join(parts)
        else:
            num = num.replace(",", ".")
    elif "." in num:
        parts = num.split(".")
        if len(parts[-1]) == 3 and len(parts[0]) <= 3:
            num = "".join(parts)

    try:
        return float(num), cur
    except ValueError:
        return None, cur


def extract_any_price_from_dict(row: dict[str, Any]) -> tuple[float | None, str, str]:
    preferred = (
        "price", "price_eur", "priceEur", "price_value", "priceValue",
        "price_text", "priceText", "formatted_price", "formattedPrice",
        "price_formatted", "raw_price", "preis", "amount", "priceInfo",
    )
    for k in preferred:
        if k in row and row[k] is not None and str(row[k]).strip() != "":
            p, cur = parse_price(row[k])
            if p is not None:
                return p, cur, str(row[k])
    for k, v in row.items():
        kl = str(k).lower()
        if any(tok in kl for tok in ("price", "preis", "eur", "amount")) and v is not None:
            if "ship" in kl or "versand" in kl:
                continue
            p, cur = parse_price(v)
            if p is not None:
                return p, cur, str(v)
    return None, "EUR", ""


def clean_url(url: str) -> str:
    m_ebay = re.match(r"(https?://www\.ebay\.[a-z.]+/itm/\d+)", url)
    if m_ebay:
        return m_ebay.group(1)
    m_amz = re.match(r"https?://(?:www\.)?(amazon\.[a-z.]+)/.*?/(?:dp|gp/product)/([A-Z0-9]{10})", url)
    if m_amz:
        return f"https://www.{m_amz.group(1)}/dp/{m_amz.group(2)}"
    return url


def is_eu_listing(item: Listing) -> tuple[bool, str]:
    if item.currency and item.currency.upper() not in ("EUR", "€", ""):
        return False, f"non-EUR currency ({item.currency})"
    if item.raw_price and NON_EUR_CURRENCY_RE.search(item.raw_price):
        return False, f"non-EUR raw price ({item.raw_price})"

    cc = (item.country or "").strip().upper()
    if cc in NON_EU_COUNTRY_CODES:
        return False, f"non-EU country ({cc})"

    if item.location and NON_EU_NAME_RE.search(item.location):
        return False, f"non-EU location ({item.location})"

    blob = f"{item.title} {item.description}"
    if re.search(
        r"\b(from\s+japan|aus\s+japan|japan\s+import|from\s+uk|aus\s+uk|from\s+usa|aus\s+usa)\b",
        blob,
        re.I,
    ):
        return False, "non-EU seller marker"

    # Block Catawiki syndicated auctions & Japanese EMS exporters
    if re.search(
        r"("
        r"\bcatawiki\b|\bems\b|"
        r"balsam\s*separation|balsemscheiding|balsamablösung|séparation\s+du\s+baume|separazione\s+del\s+balsamo|"
        r"\[#\d{3,6}\]"
        r")",
        blob,
        re.I,
    ):
        return False, "Catawiki auction or JP EMS exporter"

    return True, ""
