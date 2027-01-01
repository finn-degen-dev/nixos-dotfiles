#!/usr/bin/env python3
"""Deal Hunter profile for 64GB SDXC UHS-I cards suitable for Nikon 1 S1 RAW shooting (DE/EU)."""
from __future__ import annotations

import re

from common import HuntProfile, Listing, is_eu_listing


THRESHOLDS: dict[str, float] = {
    "64GB SDXC UHS-I U3/V30 (Fast)": 22.00,
    "64GB SDXC UHS-I U3/V30": 19.00,
    "64GB SDXC UHS-I U1/C10": 14.50,
    "64GB microSDXC + Adapter U3/V30": 16.00,
    "64GB microSDXC + Adapter U1/C10": 12.00,
}

DEFAULT_SHIPPING_EUR: dict[str, float] = {
    "amazon": 3.99,
    "ebay": 2.99,
    "kleinanzeigen": 2.55,
    "willhaben": 6.00,
    "marktplaats": 6.00,
    "2dehands": 6.00,
    "vinted": 4.50,
}

HAS_64GB_RE = re.compile(r"(?<![0-9.,])64\s*gb\b", re.IGNORECASE)
OTHER_CAP_RE = re.compile(
    r"(?<![0-9.,])(?:4|8|16|32|128|256|512)\s*gb\b|(?<![0-9.,])[124]\s*tb\b",
    re.IGNORECASE,
)

MICRO_SD_RE = re.compile(r"\b(?:micro\s*sd(?:hc|xc)?|tf[\s-]*karte|tf[\s-]*card)\b", re.IGNORECASE)
HAS_ADAPTER_RE = re.compile(r"\b(?:sd[\s-]*adapter|mit\s+adapter|with\s+adapter|\+\s*adapter|incl\.?\s*adapter|inkl\.?\s*adapter|adapter)\b", re.IGNORECASE)

SD_SIGNAL_RE = re.compile(r"\b(?:sdxc|sdhc|sd[\s-]*karte|sd[\s-]*card|speicherkarte|micro\s*sd(?:hc|xc)?)\b", re.IGNORECASE)

JUNK_RE = re.compile(
    r"("
    r"kartenleser|card\s*reader|lesegerät|lesegeraet|"
    r"aufbewahrungsbox|speicherkarten[\s-]*(?:etui|box|tasche|case|halter|hülle|album|wallet)|"
    r"\bdummy\b|\battrappe\b|usb[\s-]*stick|flash\s*drive|"
    r"\b(?:cfexpress|compactflash|cf[\s-]*card|cfast|xqd|memory\s*stick|nvme|m\.?2|ssd)\b|"
    r"\b(?:nur\s+adapter|adapter\s+only|ohne\s+speicherkarte|leerkarton|empty\s+box)\b"
    r")",
    re.IGNORECASE,
)

WANTED_RE = re.compile(
    r"(\bsu+che\b|\bgesucht\b|^\s*kaufe\b|\bwtb\b|\bwanted\b|\bgezocht\b|\bcherche\b|\bcerco\b)",
    re.IGNORECASE,
)

BAD_CONDITION_RE = re.compile(
    r"\b(defekt\w*|defect\w*|kaputt|kapot|broken|bastler\w*|ungetestet|untested|fake|kopie|clone|reserviert|verkauft|sold)\b",
    re.IGNORECASE,
)

BAIT_MENU_RE = re.compile(
    r"(\bab\s+\d+(?:[.,]\d+)?\s*€|\bje\s+\d+(?:[.,]\d+)?\s*€|\bpro\s+st[üu]ck\b|\bst[üu]ckpreis\b|\b(?:32|64)\s*[-/]\s*(?:128|256|512)\s*gb\b)",
    re.IGNORECASE,
)

SLOW_CLASS_RE = re.compile(r"\b(?:class\s*[246]|c[246])\b", re.IGNORECASE)
U3_V30_RE = re.compile(r"\b(?:u3|v30|v60|v90|u(?:hs[\s-]*i)?\s*3|extreme(?:\s*pro)?|pro\s*plus|pro\s*ultimate|canvas\s*go|silver(?:\s*plus)?|exceria\s*(?:g2|plus|pro)|pro\s*elite|elite[\s-]*x)\b", re.IGNORECASE)
UHS2_RE = re.compile(r"\buhs[\s-]*(?:ii|2)\b", re.IGNORECASE)

TRUSTED_BRAND_RE = re.compile(
    r"\b(sandisk|kioxia|toshiba|samsung|lexar|kingston|transcend|pny|verbatim|integral|sony|prograde|angelbird|sabrent|delkin|gigastone)\b",
    re.IGNORECASE,
)
BUDGET_BRAND_RE = re.compile(
    r"\b(intenso|hama|kodak|agfaphoto|platinum|silicon\s*power|adata|teamgroup|orico|netac)\b",
    re.IGNORECASE,
)

RW_PAIR_RE = re.compile(r"\bR(\d{2,3})\s*/\s*W(\d{2,3})\b", re.IGNORECASE)
WRITE_SPEED_RE = re.compile(
    r"(?:(\d{2,3})\s*mb/?s\s*(?:schreib\w*|write)|(?:schreib\w*|write)[^\d]{0,16}(\d{2,3})\s*mb/?s)",
    re.IGNORECASE,
)
READ_SPEED_RE = re.compile(
    r"(?:(\d{2,3})\s*mb/?s\s*(?:lese\w*|read)|(?:lese\w*|read|bis\s+zu|up\s+to)[^\d]{0,16}(\d{2,3})\s*mb/?s|\b(\d{2,3})\s*mb/?s\b)",
    re.IGNORECASE,
)


def _extract_speeds(text: str) -> tuple[int | None, int | None]:
    m_pair = RW_PAIR_RE.search(text)
    if m_pair:
        return int(m_pair.group(1)), int(m_pair.group(2))

    write_s: int | None = None
    m_w = WRITE_SPEED_RE.search(text)
    if m_w:
        write_s = int(m_w.group(1) or m_w.group(2))

    read_s: int | None = None
    m_r = READ_SPEED_RE.search(text)
    if m_r:
        read_s = int(m_r.group(1) or m_r.group(2) or m_r.group(3))

    return read_s, write_s


def classify_sd_card(item: Listing, *, min_price: float = 4.0) -> tuple[bool, str]:
    ok_eu, eu_reason = is_eu_listing(item)
    if not ok_eu:
        item.reject_reason = eu_reason
        return False, eu_reason

    title = item.title or ""
    desc = item.description or ""
    blob = f"{title} {desc}".strip()

    if WANTED_RE.search(title):
        item.reject_reason = "wanted ad"
        return False, item.reject_reason
    if BAD_CONDITION_RE.search(blob):
        item.reject_reason = "broken / used-risk / sold / fake marker"
        return False, item.reject_reason
    if BAIT_MENU_RE.search(blob):
        item.reject_reason = "multi-capacity menu listing"
        return False, item.reject_reason
    if JUNK_RE.search(title):
        item.reject_reason = "reader / case / non-SD / adapter only"
        return False, item.reject_reason
    if not SD_SIGNAL_RE.search(title):
        item.reject_reason = "no SD card signal in title"
        return False, item.reject_reason
    if not HAS_64GB_RE.search(title):
        item.reject_reason = "not 64GB"
        return False, item.reject_reason
    if OTHER_CAP_RE.search(title):
        item.reject_reason = "mixed/wrong capacity in title"
        return False, item.reject_reason
    if SLOW_CLASS_RE.search(title):
        item.reject_reason = "too slow (Class 2/4/6)"
        return False, item.reject_reason

    is_micro = bool(MICRO_SD_RE.search(title))
    if is_micro and not HAS_ADAPTER_RE.search(blob):
        item.reject_reason = "bare microSD without SD adapter"
        return False, item.reject_reason

    if item.price_eur is None or item.price_eur < min_price:
        item.reject_reason = "placeholder / VB / <€4"
        return False, item.reject_reason

    if item.shipping_eur is not None:
        ship = item.shipping_eur
        item.shipping_estimated = False
    else:
        ship = DEFAULT_SHIPPING_EUR.get(item.platform, 3.99)
        item.shipping_estimated = True

    item.shipping_eur = ship
    item.total_eur = round(item.price_eur + ship, 2)

    read_s, write_s = _extract_speeds(blob)
    is_u3 = bool(U3_V30_RE.search(blob)) or (write_s is not None and write_s >= 30)
    is_fast = is_u3 and ((write_s is not None and write_s >= 50) or (read_s is not None and read_s >= 150))

    if is_micro:
        cat = "64GB microSDXC + Adapter U3/V30" if is_u3 else "64GB microSDXC + Adapter U1/C10"
    elif is_fast:
        cat = "64GB SDXC UHS-I U3/V30 (Fast)"
    elif is_u3:
        cat = "64GB SDXC UHS-I U3/V30"
    else:
        cat = "64GB SDXC UHS-I U1/C10"

    threshold = THRESHOLDS[cat]
    is_trusted = bool(TRUSTED_BRAND_RE.search(title))
    is_budget = bool(BUDGET_BRAND_RE.search(title))
    if not is_trusted and not is_budget:
        threshold = min(threshold, 10.00)
        item.notes.append("⚠️ unknown brand (fake risk)")
    elif is_budget:
        threshold = min(threshold, 13.00 if not is_u3 else 16.00)
        item.notes.append("budget brand")

    if is_u3:
        item.notes.append("🚀 U3/V30 (fast burst)")
    else:
        item.notes.append("✅ U1/C10 (RAW OK)")

    if read_s and write_s:
        item.notes.append(f"R{read_s}/W{write_s} MB/s")
    elif write_s:
        item.notes.append(f"W{write_s} MB/s")
    elif read_s:
        item.notes.append(f"R{read_s} MB/s")

    if is_micro:
        item.notes.append("microSD+SD adapter")
    if UHS2_RE.search(blob):
        item.notes.append("UHS-II (runs at UHS-I)")
    if "prime" in desc.lower():
        item.notes.append("Prime")
    if "free w/ prime" in desc.lower():
        item.notes.append("free w/ Prime")
    elif not item.shipping_estimated and ship == 0.0:
        item.notes.append("free ship")
    elif item.shipping_estimated:
        item.notes.append(f"est. ship €{ship:.2f}")

    item.matched_category = cat
    item.threshold_eur = threshold
    item.discount_pct = round(((threshold - item.total_eur) / threshold) * 100.0, 1) if threshold > 0 else 0.0

    if item.total_eur > threshold:
        item.reject_reason = f"over threshold (€{item.total_eur:.2f} > €{threshold:.2f})"
        return False, item.reject_reason

    return True, ""


def _build_amazon_jobs() -> dict[str, list[tuple[str, str, str, dict[str, str]]]]:
    compact = [
        ("amazon.de", "DE", "SDXC 64GB U3 V30", {"s": "price-asc-rank"}),
        ("amazon.de", "DE", "SD Karte 64GB UHS-I", {"s": "price-asc-rank"}),
        ("amazon.de", "DE", "SanDisk 64GB SDXC", {"s": "price-asc-rank"}),
    ]
    full = compact + [
        ("amazon.de", "DE", "Kioxia Lexar 64GB SDXC V30", {"s": "price-asc-rank"}),
        ("amazon.de", "DE", "microSDXC 64GB Adapter V30", {"s": "price-asc-rank"}),
    ]
    return {"compact": compact, "full": full}


def _build_ebay_jobs() -> dict[str, list[tuple[str, str, str, dict[str, str]]]]:
    compact = [
        ("ebay.de", "DE", "64GB SDXC U3 V30", {"_sop": "15", "LH_BIN": "1", "LH_ItemCondition": "1000", "LH_PrefLoc": "1"}),
        ("ebay.de", "DE", "SanDisk 64GB SDXC", {"_sop": "15", "LH_BIN": "1", "LH_ItemCondition": "1000", "LH_PrefLoc": "1"}),
    ]
    full = compact + [
        ("ebay.de", "DE", "Kioxia Exceria 64GB SDXC", {"_sop": "15", "LH_BIN": "1", "LH_ItemCondition": "1000", "LH_PrefLoc": "1"}),
        ("ebay.de", "DE", "Lexar 64GB SDXC V30", {"_sop": "15", "LH_BIN": "1", "LH_ItemCondition": "1000", "LH_PrefLoc": "1"}),
    ]
    return {"compact": compact, "full": full}


def _rank_sd_card(d: Listing) -> float:
    score = d.discount_pct
    if "microSDXC" not in d.matched_category:
        score += 10.0
    if "U3/V30" in d.matched_category:
        score += 14.0
    if TRUSTED_BRAND_RE.search(d.title):
        score += 10.0
    if "Prime" in d.notes:
        score += 4.0
    return score


PROFILE = HuntProfile(
    name="sd_card",
    title="64GB SDXC UHS-I Deals (Nikon 1 S1 RAW)",
    description="Find cheap, camera-appropriate 64GB SDXC UHS-I cards on Amazon.de, eBay.de & Kleinanzeigen",
    data_dir_name="sd-card-deals",
    default_platforms=["amazon", "ebay", "kleinanzeigen"],
    free_platforms=["amazon", "kleinanzeigen"],
    classify=classify_sd_card,
    kleinanzeigen_queries=[
        ("64GB SDXC", 22),
        ("SanDisk 64GB SD", 22),
        ("SD Karte 64GB V30", 24),
    ],
    kleinanzeigen_min_price=4,
    amazon_jobs=_build_amazon_jobs(),
    ebay_jobs=_build_ebay_jobs(),
    min_drop_eur=1.0,
    show_fixer_section=False,
    show_near_misses=True,
    near_miss_factor=1.40,
    show_make_offers=False,
    empty_message="_No 64GB SDXC UHS-I cards under threshold right now — check the Near-Misses table below for current street prices._",
    rank_score=_rank_sd_card,
    debug_ignore_reasons={"not 64GB", "no SD card signal in title"},
)
