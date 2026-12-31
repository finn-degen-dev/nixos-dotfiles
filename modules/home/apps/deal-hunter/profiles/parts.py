#!/usr/bin/env python3
"""
Strict High-Precision Sniper for:
  - Cheap 8GB/16GB/32GB DDR4 SO-DIMM laptop RAM (skips 2x4GB kits & multi-option menu ads)
  - Cheap 256GB/512GB/1TB M.2 NVMe SSDs
  - Broken 2018-2022 socketed-RAM business laptops (to harvest DDR4 + NVMe & resell parts)
"""
from __future__ import annotations

import re

from common import HuntProfile, Listing, is_eu_listing


THRESHOLDS: dict[str, float] = {
    "32GB DDR4 SO-DIMM": 65.0,
    "16GB DDR4 SO-DIMM (or 2x8GB)": 35.0,
    "8GB DDR4 SO-DIMM (single stick)": 18.0,
    "1TB M.2 NVMe SSD": 48.0,
    "512GB M.2 NVMe SSD": 30.0,
    "256GB M.2 NVMe SSD": 18.5,
    "Broken Business Laptop (DDR4+NVMe Harvest)": 42.0,
    "Broken High-RAM Business Laptop (16GB+ Harvest!)": 58.0,
    "Broken 8th+ Gen / Ryzen Laptop (Check RAM+NVMe)": 34.0,
    "Working 2018+ Business Laptop (Steal!)": 65.0,
}

SHIPPING_PART_EUR: dict[str, float] = {
    "kleinanzeigen": 2.90,
    "willhaben": 8.00,
    "marktplaats": 8.00,
    "2dehands": 8.00,
    "vinted": 4.50,
    "ebay": 4.50,
}

SHIPPING_LAPTOP_EUR: dict[str, float] = {
    "kleinanzeigen": 5.49,
    "willhaben": 12.00,
    "marktplaats": 12.00,
    "2dehands": 12.00,
    "vinted": 6.50,
    "ebay": 6.99,
}

WANTED_RE = re.compile(
    r"(\bsu+che\b|\bgesucht\b|^\s*kaufe\b|\bwtb\b|\bwanted\b|\bkein\s+verkauf\b|\bankauf\b)",
    re.IGNORECASE,
)

# Multi-option "ab 15 €" menu ads where Kleinanzeigen displays the cheapest item as headline price
MULTI_MENU_RE = re.compile(
    r"("
    r"\bab\s+\d+\s*€|\bje\s+\d+\s*€|\bpro\s+st[üu]ck\b|\bverschiedene\b|\bauswahl\b|"
    r"\b\d+\s*gb\s*/\s*\d+\s*gb\b|\b\d{3}\s*[-–/]\s*\d{3}\s*gb\b|"
    r"\bsata\b.*\bnvme\b|\bnvme\b.*\bsata\b|\bssds\b|\bfestplatten\b"
    r")",
    re.IGNORECASE,
)

TWO_X_FOUR_GB_RE = re.compile(
    r"(\b2\s*[x×]\s*(?:\w+\s+){0,2}4\s*gb\b|\b4\s*gb\b.{0,25}\b(2\s*st[üu]ck|kit|paar|8\s*gb)\b)",
    re.IGNORECASE,
)

STRIPPED_OR_TRASH_RE = re.compile(
    r"\b("
    r"ohne\s*(ssd|festplatte|hdd|nvme|m\.?2|ram|arbeitsspeicher|speicher)|"
    r"kein[e]?\s*(ssd|festplatte|hdd|nvme|ram|arbeitsspeicher)|"
    r"no\s*(ssd|hdd|ram|memory|storage)|"
    r"ausgeschlachtet|ohne\s+innenleben|barebone|leergehäuse|alles\s+außer|"
    r"wasserschaden|flüssigkeit\w*|kaffee|bier|cola|water\s*damage|korrosion|"
    r"brandschaden|kurzschluss|short\s*circuit"
    r")\b",
    re.IGNORECASE,
)

LOOSE_PART_ANYWHERE_RE = re.compile(
    r"\b("
    r"lautsprecher|speaker|lüfter|luefter|kühler|kuehler|heatsink|kühlkörper|"
    r"bodenplatte|unterschale|unterseite|bottom\s*case|palmrest|bezel|displaydeckel|gehäuseteil|"
    r"blickschutz\w*|schutzfoli\w*|panzerglas|touchpad|trackpad|"
    r"docking\w*|usb[\s-]*c\s*dock|netzteil|ladegerät|charger|"
    r"mainboard|motherboard|systemboard|platine|flexkabel|flachbandkabel|dc[\s-]*jack|"
    r"ersatzteil\w*|ersatzspender|ersatzteileträger|schlachtfest|teileträger|"
    r"caddy|einbaurahmen|scharnier|hinge|leerkarton|karton|ovp|tasche|hülle|"
    r"display\s+(für|fuer|14|15|13|fullhd|fhd|hd|ips|led|panel|lcd)|"
    r"tastatur\s*/\s*defekt|tastatur\s+(für|fuer)"
    r")\b",
    re.IGNORECASE,
)

SOLDERED_OR_ANCIENT_RE = re.compile(
    r"\b("
    r"macbook|apple|surface|chromebook|ipad|tablet|"
    r"x1\s*carbon|x1\s*yoga|x1\s*nano|x280|x390|x13\b|t490s|t495s|t14s|l13\b|"
    r"xps\s*13|zenbook|swift\s*[357]|spectre|envy\s*13|gram\s*1[3456]|yoga\s*slim|"
    r"celeron|pentium|atom|core\s*2|duo|amd\s*e[12]|amd\s*a[4689]|a10|a12|"
    r"ddr2|ddr3|ddr3l|pc3|emmc|"
    r"t4[0-5]0[ps]?|t5[0-5]0|x2[0-5]0|l4[0-5]0|w5[0-4]0|"
    r"e[4567][245][0245]0|840\s*g[12]|820\s*g[12]|850\s*g[12]|4[35]0\s*g[123]|"
    r"i[357][\s-]*[2-6]\d{3}[a-z]?"
    r")\b",
    re.IGNORECASE,
)

SOCKETED_BUSINESS_LAPTOP_RE = re.compile(
    r"\b("
    r"thinkpad\s*(t480|t490|t580|t590|t14|t15|l480|l490|l580|l590|l14|l15|e480|e490|e580|e590|e14|e15|p52|p53|p14s|p15s)\b|"
    r"\b(t480|t490|t14\s*gen\s*[12]|l480|l490|l14|e480|e490|e14)\b|"
    r"latitude\s*(5490|5590|5400|5500|5410|5510|5420|5520|7490|7390|3400|3410|3500|3510)\b|"
    r"elitebook\s*(830|840|850|835|845|855)\s*g[5-8]\b|"
    r"probook\s*(430|440|450|640|650|445|455)\s*g[5-8]\b|"
    r"lifebook\s*(u748|u749|u758|u759|e548|e549|e5410|e559|e5510)\b"
    r")",
    re.IGNORECASE,
)

MODERN_CPU_LAPTOP_RE = re.compile(
    r"("
    r"\bi[357][\s-]*(8\d{3}|10\d{3}|11\d{3}|12\d{3})[a-z]*\b|"
    r"\bryzen\s*[357]\s*(2\d{3}|3\d{3}|4\d{3}|5\d{3})[a-z]*\b"
    r")",
    re.IGNORECASE,
)

LAPTOP_DEFECT_RE = re.compile(
    r"\b("
    r"defekt\w*|kaputt|bastler\w*|display\w*(schaden|riss|gebrochen|defekt|kaputt)|"
    r"bildschirm\s*(defekt|gebrochen|riss)|akku\s*(defekt|tot|schwach)|"
    r"bios[\s-]*(passwort|lock|gesperrt)|ungetestet"
    r")\b",
    re.IGNORECASE,
)

WHOLE_LAPTOP_WORD_RE = re.compile(
    r"\b(laptop|notebook|thinkpad|latitude|elitebook|probook|lifebook)\b",
    re.IGNORECASE,
)

DESKTOP_OR_SERVER_RAM_RE = re.compile(
    r"\b(udimm|rdimm|lrdimm|ecc|registered|server|workstation|desktop|pc[\s-]*ram|288[\s-]*pin|ddr5)\b",
    re.IGNORECASE,
)

SODIMM_SIGNAL_RE = re.compile(
    r"(\bso[\s-]*dimm\b|\bsodimm\b|\b260[\s-]*pin\b|\blaptop[\s-]*ram\b|\bnotebook[\s-]*ram\b|\bpc4-\d{4}[a-z]*s\b)",
    re.IGNORECASE,
)

NVME_SIGNAL_RE = re.compile(
    r"\b(nvme|pcie|pm961|pm981\w*|pm991\w*|pm9a1\w*|sn520|sn530|sn550|sn570|sn720|sn730|sn740|sn810|bc501|bc511|bc711|mzvl\w*|kbg[345]0\w*|kxg[56]\w*|xg[56])\b",
    re.IGNORECASE,
)

BARE_PART_BROKEN_RE = re.compile(
    r"\b(defekt\w*|kaputt|bastler\w*|broken|ungetestet|nicht\s+erkannt|fehler\w*|wird\s+nicht\s+erkannt)\b",
    re.IGNORECASE,
)


def _finalize_price(item: Listing, cat: str, shipping_map: dict[str, float]) -> tuple[bool, str]:
    threshold = THRESHOLDS[cat]
    if item.shipping_eur is not None:
        ship = item.shipping_eur
        item.shipping_estimated = False
    else:
        ship = shipping_map.get(item.platform, 5.49)
        item.shipping_eur = ship
        item.shipping_estimated = True

    item.matched_category = cat
    item.threshold_eur = threshold
    item.total_eur = round((item.price_eur or 0.0) + ship, 2)
    item.discount_pct = round(((threshold - item.total_eur) / threshold) * 100.0, 1) if threshold > 0 else 0.0

    if item.total_eur > threshold:
        item.reject_reason = f"over limit (€{item.total_eur:.0f} > €{threshold:.0f})"
        return False, item.reject_reason
    return True, ""


def classify_parts(item: Listing) -> tuple[bool, str]:
    ok_eu, eu_reason = is_eu_listing(item)
    if not ok_eu:
        item.reject_reason = eu_reason
        return False, eu_reason

    title = item.title or ""
    text = f"{title} {item.description}".strip()

    if WANTED_RE.search(title):
        item.reject_reason = "wanted ad"
        return False, item.reject_reason
    if item.price_eur is None or item.price_eur < 5.0:
        item.reject_reason = "VB / placeholder (<€5)"
        return False, item.reject_reason

    has_laptop_model_or_cpu = bool(SOCKETED_BUSINESS_LAPTOP_RE.search(title) or MODERN_CPU_LAPTOP_RE.search(title))

    # 1. Bare DDR4 SO-DIMM RAM
    if re.search(r"\bddr4\b", text, re.I) and SODIMM_SIGNAL_RE.search(text) and not has_laptop_model_or_cpu:
        if DESKTOP_OR_SERVER_RAM_RE.search(text):
            item.reject_reason = "desktop/server/DDR5 RAM"
            return False, item.reject_reason
        if BARE_PART_BROKEN_RE.search(text):
            item.reject_reason = "broken bare RAM"
            return False, item.reject_reason
        if TWO_X_FOUR_GB_RE.search(text):
            item.reject_reason = "2x4GB kit (already have 2x4GB)"
            return False, item.reject_reason

        is_4_and_bigger = bool(re.search(r"\b4\s*gb\b", title, re.I) and re.search(r"\b(8|16|32)\s*gb\b", title, re.I))
        is_8_and_16_menu = bool(
            re.search(r"\b8\s*gb\b", title, re.I)
            and re.search(r"\b16\s*gb\b", title, re.I)
            and not re.search(r"\b2\s*[x×]\s*(?:\w+\s+){0,2}8\s*gb\b", title, re.I)
        )
        if MULTI_MENU_RE.search(title) or is_4_and_bigger or is_8_and_16_menu:
            item.reject_reason = "multi-option menu listing (ab €)"
            return False, item.reject_reason

        if re.search(r"\b32\s*gb\b|\b2\s*[x×]\s*16\s*gb\b", text, re.I):
            cat = "32GB DDR4 SO-DIMM"
        elif re.search(r"\b16\s*gb\b|\b2\s*[x×]\s*8\s*gb\b", text, re.I):
            cat = "16GB DDR4 SO-DIMM (or 2x8GB)"
        elif re.search(r"\b8\s*gb\b", text, re.I):
            cat = "8GB DDR4 SO-DIMM (single stick)"
        else:
            item.reject_reason = "RAM <8GB or unclear capacity"
            return False, item.reject_reason

        item.notes.append("RAM stick")
        return _finalize_price(item, cat, SHIPPING_PART_EUR)

    # 2. Bare M.2 NVMe SSD
    if NVME_SIGNAL_RE.search(text) and not has_laptop_model_or_cpu and not LOOSE_PART_ANYWHERE_RE.search(title):
        if BARE_PART_BROKEN_RE.search(text):
            item.reject_reason = "broken bare SSD"
            return False, item.reject_reason
        if MULTI_MENU_RE.search(title):
            item.reject_reason = "multi-option SSD menu listing (ab €)"
            return False, item.reject_reason
        if re.search(r"\b(gehäuse|enclosure|adapter|usb\s*c|kühlkörper|heatsink|caddy)\b", title, re.I):
            item.reject_reason = "SSD enclosure/adapter"
            return False, item.reject_reason

        if re.search(r"\b(1\s*tb|1000\s*gb|1024\s*gb)\b", text, re.I):
            cat = "1TB M.2 NVMe SSD"
        elif re.search(r"\b(500\s*gb|512\s*gb)\b", text, re.I):
            cat = "512GB M.2 NVMe SSD"
        elif re.search(r"\b(250\s*gb|256\s*gb)\b", text, re.I):
            cat = "256GB M.2 NVMe SSD"
        else:
            item.reject_reason = "NVMe capacity <256GB or unclear"
            return False, item.reject_reason

        item.notes.append("NVMe SSD")
        if re.search(r"\b2230\b", text, re.I):
            item.notes.append("📏 2230 (needs extender)")
        return _finalize_price(item, cat, SHIPPING_PART_EUR)

    # 3. Harvestable 2018-2022 Business Laptops
    if LOOSE_PART_ANYWHERE_RE.search(title):
        item.reject_reason = "loose spare part / shell"
        return False, item.reject_reason
    if STRIPPED_OR_TRASH_RE.search(text):
        item.reject_reason = "stripped (no SSD/RAM) or liquid/board-fried"
        return False, item.reject_reason
    if SOLDERED_OR_ANCIENT_RE.search(text):
        item.reject_reason = "soldered RAM or pre-DDR4 generation"
        return False, item.reject_reason

    is_biz = bool(SOCKETED_BUSINESS_LAPTOP_RE.search(text))
    is_mod_cpu = bool(MODERN_CPU_LAPTOP_RE.search(text))
    is_broken = bool(LAPTOP_DEFECT_RE.search(text))
    has_high_ram = bool(re.search(r"\b(16|20|24|32)\s*gb\b", text, re.I))

    if not (is_biz or (is_mod_cpu and WHOLE_LAPTOP_WORD_RE.search(text))):
        item.reject_reason = "not a verified DDR4+NVMe laptop"
        return False, item.reject_reason

    if is_biz and is_broken:
        if has_high_ram:
            cat = "Broken High-RAM Business Laptop (16GB+ Harvest!)"
            item.notes.append("🔥 16GB+ RAM mentioned!")
        else:
            cat = "Broken Business Laptop (DDR4+NVMe Harvest)"
        if re.search(r"(display\w*|bildschirm|akku|bios)", text, re.I):
            item.notes.append("🎯 screen/battery/BIOS (RAM+SSD intact!)")
        else:
            item.notes.append("🔧 check description for intact RAM+SSD")
        item.is_fixer_pick = True
    elif is_biz and not is_broken:
        cat = "Working 2018+ Business Laptop (Steal!)"
        item.notes.append("💎 working business laptop")
    elif is_mod_cpu and is_broken:
        if not re.search(r"\b(8\s*gb|16\s*gb|24\s*gb|ssd|nvme)\b", text, re.I):
            item.reject_reason = "generic broken laptop doesn't mention RAM/SSD"
            return False, item.reject_reason
        cat = "Broken 8th+ Gen / Ryzen Laptop (Check RAM+NVMe)"
        item.notes.append("check RAM isn't soldered")
        item.is_fixer_pick = True
    else:
        item.reject_reason = "working non-business laptop over scope"
        return False, item.reject_reason

    return _finalize_price(item, cat, SHIPPING_LAPTOP_EUR)


PROFILE = HuntProfile(
    name="parts",
    title="Parts & Harvestable Laptop Steals",
    description="Strict sniper for cheap DDR4 SO-DIMM, M.2 NVMe SSDs, and broken 2018-2022 business laptops",
    data_dir_name="parts-deals",
    default_platforms=["kleinanzeigen"],
    free_platforms=["kleinanzeigen"],
    classify=classify_parts,
    kleinanzeigen_queries=[
        ("16GB DDR4 SO-DIMM", 35),
        ("8GB DDR4 SO-DIMM", 17),
        ("256GB NVMe", 18),
        ("512GB NVMe", 30),
        ("ThinkPad T480 defekt", 55),
        ("ThinkPad T490 defekt", 55),
        ("ThinkPad L480 defekt", 55),
        ("ThinkPad L490 defekt", 55),
        ("ThinkPad E480 defekt", 55),
        ("ThinkPad T14 defekt", 60),
        ("Latitude 5490 defekt", 55),
        ("Latitude 5400 defekt", 55),
        ("EliteBook 840 G5 defekt", 55),
        ("EliteBook 840 G6 defekt", 55),
        ("Laptop Displaybruch", 55),
        ("Notebook Displaybruch", 55),
    ],
    kleinanzeigen_min_price=5,
    willhaben_queries=[
        "16GB DDR4 SO-DIMM",
        "256GB NVMe",
        "512GB NVMe",
        "ThinkPad T480 defekt",
        "ThinkPad L480 defekt",
        "Latitude 5400 defekt",
        "EliteBook 840 G5 defekt",
    ],
    min_drop_eur=2.0,
    show_fixer_section=False,
    show_near_misses=False,
    show_make_offers=False,
    empty_message="_No ultra-cheap DDR4/NVMe/harvest deals right now._",
    ntfy_title=lambda deals: f"Parts/Laptop Steals: {len(deals)} deal(s)!",
    ntfy_tags="computer,moneybag",
    ntfy_priority=lambda _: "high",
    rank_score=lambda d: d.discount_pct + (10.0 if d.price_drop_eur > 0 else 0.0),
)
