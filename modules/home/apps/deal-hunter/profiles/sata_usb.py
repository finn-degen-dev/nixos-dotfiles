#!/usr/bin/env python3
"""Temporary profile for finding the cheapest EU-shipped 2.5" SATA-to-USB adapter or enclosure."""
from __future__ import annotations

import re

from common import FREE_PLATFORMS, HuntProfile, Listing, is_eu_listing


THRESHOLDS: dict[str, float] = {
    '2.5" SATA to USB 3.0/C Adapter': 6.00,
    '2.5" SATA USB 3.0/C Enclosure': 6.50,
    '2.5" SATA USB Enclosure': 5.50,
    '2.5" SATA to USB Adapter (Check USB Gen)': 5.00,
    '2.5" SATA to USB 2.0 Adapter (Slower)': 4.50,
}

DEFAULT_SHIPPING_EUR: dict[str, float] = {
    "kleinanzeigen": 2.55,
    "ebay": 2.99,
    "vinted": 4.50,
    "willhaben": 6.00,
    "marktplaats": 6.00,
    "2dehands": 6.00,
}

CHINA_IMPORT_RE = re.compile(
    r"\b("
    r"from\s+china|aus\s+china|china\s+import|shipped\s+from\s+cn|"
    r"from\s+hong\s*kong|aus\s+hong\s*kong|shenzhen"
    r")\b",
    re.IGNORECASE,
)

WANTED_RE = re.compile(
    r"(\bsu+che\b|\bgesucht\b|^\s*kaufe\b|\bwtb\b|\bwanted\b|\bgezocht\b|\bcherche\b|\bcerco\b)",
    re.IGNORECASE,
)

SOLD_OR_RESERVED_RE = re.compile(
    r"\b(reserviert|gereserveerd|reserved|verkauft|verkocht|sold|vendu)\b",
    re.IGNORECASE,
)

BROKEN_RE = re.compile(
    r"\b(defekt\w*|defect\w*|kaputt|kapot|broken|bastler\w*|ungetestet|ongetest|untested)\b",
    re.IGNORECASE,
)

BAIT_MENU_RE = re.compile(
    r"(\bab\s+\d+(?:[.,]\d+)?\s*€|\bje\s+\d+(?:[.,]\d+)?\s*€|\bpro\s+st[üu]ck\b|\bst[üu]ckpreis\b|\bper\s+stuk\b)",
    re.IGNORECASE,
)

JUNK_LOT_RE = re.compile(
    r"\b(usw\.?|diverse[nsr]?|konvolut|sammlung|hifi|satellit|scart|dvi|displayport|hohlstecker|dc[\s-]*stecker)\b",
    re.IGNORECASE,
)

WRONG_INTERFACE_RE = re.compile(
    r"\b("
    r"m\.?2|nvme|ngff|msata|"
    r"slimline|optical|dvd|cd[\s-]*rom|laufwerk|7\s*\+\s*6|13[\s-]*pin|"
    r"esata|sas|u\.?2|"
    r"sd[\s-]*card|kartenleser|card\s*reader|"
    r"pci[\s-]*e|docking\s*station|usb\s*hub"
    r")\b",
    re.IGNORECASE,
)

IDE_RE = re.compile(r"\b(ide|pata|40[\s-]*pin|44[\s-]*pin)\b", re.IGNORECASE)
HAS_SATA_RE = re.compile(r"\bsata\b", re.IGNORECASE)
HAS_USB_RE = re.compile(r"\busb\b", re.IGNORECASE)
ENCLOSURE_RE = re.compile(r"\b(gehäuse|gehaeuse|enclosure|behuizing|bo[îi]tier|festplattengehäuse|hdd[\s-]*case|ssd[\s-]*case)\b", re.IGNORECASE)
USB3_OR_C_RE = re.compile(r"(usb\s*3(?:\.\d)?|usb[\s-]*c|typ[\s-]*c|type[\s-]*c|5\s*gbps|10\s*gbps)", re.IGNORECASE)
USB2_RE = re.compile(r"usb\s*2(?:\.\d)?", re.IGNORECASE)
SIZE_25_RE = re.compile(r"(?:2[.,]5|22[\s-]*pin|7\s*\+\s*15)", re.IGNORECASE)
SIZE_35_ONLY_RE = re.compile(r"\b3[.,]5\b", re.IGNORECASE)

ACCESSORY_ONLY_RE = re.compile(
    r"("
    r"\b(schutzhülle|silikonhülle|tasche|pouch|sleeve|ersatznetzteil|einbaurahmen|caddy)\b|"
    r"\b(micro[\s-]*b\s+(?:kabel|cable)|ersatzkabel|datenkabel\s+f[üu]r|netzteil\s+f[üu]r)\b|"
    r"^\s*(?:usb[\s-]*(?:3(?:\.\d)?|2(?:\.\d)?|c)?\s+)?(?:strom|power|data|daten)?kabel\s+(?:f[üu]r|for)\b"
    r")",
    re.IGNORECASE,
)

USB_BRIDGE_NOUN_RE = re.compile(
    r"\b(adapter|konverter|converter|adaptateur|adattatore|gehäuse|gehaeuse|enclosure|behuizing|bo[îi]tier|22[\s-]*pin)\b",
    re.IGNORECASE,
)


def classify_sata_usb(item: Listing, *, min_price: float = 1.0) -> tuple[bool, str]:
    ok_eu, eu_reason = is_eu_listing(item)
    if not ok_eu:
        item.reject_reason = eu_reason
        return False, eu_reason

    title = item.title or ""
    desc = item.description or ""
    blob = f"{title} {desc}".strip()
    title_low = title.lower()
    blob_low = blob.lower()

    if CHINA_IMPORT_RE.search(blob):
        item.reject_reason = "direct China/HK import marker"
        return False, item.reject_reason
    if WANTED_RE.search(title):
        item.reject_reason = "wanted ad"
        return False, item.reject_reason
    if SOLD_OR_RESERVED_RE.search(title):
        item.reject_reason = "reserved / sold"
        return False, item.reject_reason
    if BROKEN_RE.search(blob):
        item.reject_reason = "broken / untested"
        return False, item.reject_reason
    if BAIT_MENU_RE.search(blob):
        item.reject_reason = "multi-option bait price"
        return False, item.reject_reason
    if JUNK_LOT_RE.search(title):
        item.reject_reason = "grab-bag lot / DC plug / unrelated cable"
        return False, item.reject_reason

    if not HAS_USB_RE.search(blob_low):
        item.reject_reason = "no USB signal (internal cable?)"
        return False, item.reject_reason

    is_enclosure = bool(ENCLOSURE_RE.search(title_low))
    if not HAS_SATA_RE.search(blob_low) and not (is_enclosure and SIZE_25_RE.search(blob_low)):
        item.reject_reason = "no SATA signal"
        return False, item.reject_reason

    if not USB_BRIDGE_NOUN_RE.search(title_low) and not re.search(r"sata.{0,12}(zu|to|auf|->).{0,12}usb|usb.{0,12}(zu|to|auf|->).{0,12}sata", title_low):
        item.reject_reason = "no adapter/enclosure keyword in title"
        return False, item.reject_reason

    if ACCESSORY_ONLY_RE.search(title_low):
        item.reject_reason = "replacement cable / sleeve / PSU / caddy"
        return False, item.reject_reason

    if WRONG_INTERFACE_RE.search(title_low):
        item.reject_reason = "wrong interface (M.2/NVMe/mSATA/Slimline/dock)"
        return False, item.reject_reason

    if IDE_RE.search(title_low) and not HAS_SATA_RE.search(title_low):
        item.reject_reason = "IDE-only adapter"
        return False, item.reject_reason

    if SIZE_35_ONLY_RE.search(title_low) and not SIZE_25_RE.search(title_low):
        item.reject_reason = "3.5-inch only"
        return False, item.reject_reason

    if item.price_eur is None or item.price_eur < min_price:
        item.reject_reason = "placeholder / VB / <€1"
        return False, item.reject_reason

    if item.shipping_eur is not None:
        ship = item.shipping_eur
        item.shipping_estimated = False
    else:
        ship = DEFAULT_SHIPPING_EUR.get(item.platform, 3.00)
        item.shipping_estimated = True

    item.shipping_eur = ship
    item.total_eur = round(item.price_eur + ship, 2)

    is_usb3_or_c = bool(USB3_OR_C_RE.search(blob_low))
    is_usb2 = bool(USB2_RE.search(blob_low)) and not is_usb3_or_c

    if is_enclosure and is_usb3_or_c:
        cat = '2.5" SATA USB 3.0/C Enclosure'
    elif is_enclosure:
        cat = '2.5" SATA USB Enclosure'
    elif is_usb3_or_c:
        cat = '2.5" SATA to USB 3.0/C Adapter'
    elif is_usb2:
        cat = '2.5" SATA to USB 2.0 Adapter (Slower)'
    else:
        cat = '2.5" SATA to USB Adapter (Check USB Gen)'

    threshold = THRESHOLDS[cat]
    item.matched_category = cat
    item.threshold_eur = threshold
    item.discount_pct = round(((threshold - item.total_eur) / threshold) * 100.0, 1) if threshold > 0 else 0.0

    if not item.shipping_estimated and ship == 0.0:
        item.notes.append("free ship")
    elif item.shipping_estimated:
        item.notes.append(f"est. ship €{ship:.2f}")

    if re.search(r"usb[\s-]*c|typ[\s-]*c|type[\s-]*c", blob_low):
        item.notes.append("USB-C")
    if is_usb2:
        item.notes.append("USB 2.0 (~35 MB/s)")
    if is_enclosure:
        item.notes.append("enclosure")
    if re.search(r"\b(12v|netzteil)\b", blob_low):
        item.notes.append("incl. PSU")

    if item.total_eur > threshold:
        item.reject_reason = f"over threshold (€{item.total_eur:.2f} > €{threshold:.2f})"
        return False, item.reject_reason

    return True, ""


def _build_ebay_jobs() -> dict[str, list[tuple[str, str, str, dict[str, str]]]]:
    compact = [
        ("ebay.de", "DE", "SATA USB 3.0 Adapter 2,5", {"_sop": "15", "buying_format": "BIN", "LH_PrefLoc": "1"}),
        ("ebay.de", "DE", "SATA USB Adapter 2,5", {"_sop": "15", "buying_format": "BIN", "LH_PrefLoc": "1"}),
        ("ebay.de", "DE", "2,5 SATA Festplattengehäuse USB 3.0", {"_sop": "15", "buying_format": "BIN", "LH_PrefLoc": "1"}),
    ]
    full = compact + [
        ("ebay.de", "DE", "SATA USB C Adapter 2,5", {"_sop": "15", "buying_format": "BIN", "LH_PrefLoc": "1"}),
        ("ebay.nl", "NL", "SATA USB 3.0 adapter 2.5", {"_sop": "15", "buying_format": "BIN", "LH_PrefLoc": "1"}),
        ("ebay.fr", "FR", "adaptateur SATA USB 3.0 2.5", {"_sop": "15", "buying_format": "BIN", "LH_PrefLoc": "1"}),
        ("ebay.it", "IT", "adattatore SATA USB 3.0 2.5", {"_sop": "15", "buying_format": "BIN", "LH_PrefLoc": "1"}),
    ]
    return {"compact": compact, "full": full}


PROFILE = HuntProfile(
    name="sata_usb",
    title='Cheapest 2.5" SATA-to-USB Adapter (DE/EU)',
    description='Temporary hunt for the cheapest EU-shipped 2.5" SATA HDD to USB adapter or enclosure',
    data_dir_name="sata-usb-deals",
    default_platforms=["ebay", *FREE_PLATFORMS],
    free_platforms=list(FREE_PLATFORMS),
    classify=classify_sata_usb,
    kleinanzeigen_queries=[
        ("SATA USB Adapter", 7),
        ("SATA USB 3.0 Adapter", 7),
        ("Festplattengehäuse 2,5", 7),
        ("2,5 SATA Gehäuse", 7),
    ],
    kleinanzeigen_min_price=1,
    willhaben_queries=[
        "SATA USB Adapter",
        "Festplattengehäuse 2,5",
    ],
    adevinta_queries=[
        "SATA USB adapter",
        "2.5 SATA behuizing",
    ],
    vinted_queries=[
        "SATA USB Adapter",
        "Festplattengehäuse 2,5",
    ],
    ebay_jobs=_build_ebay_jobs(),
    min_drop_eur=0.5,
    show_fixer_section=False,
    show_near_misses=True,
    near_miss_factor=1.35,
    show_make_offers=False,
    empty_message='_No 2.5" SATA-to-USB adapters under threshold right now._',
    rank_score=lambda d: -d.total_eur,
)
