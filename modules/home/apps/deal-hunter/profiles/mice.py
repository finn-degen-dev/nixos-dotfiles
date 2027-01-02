#!/usr/bin/env python3
"""EU Sniper for flagship double-click & scroll-encoder mice (GPX Superlight, MX Master 3/3S, Viper/DAV3 Pro)."""
from __future__ import annotations

import re

from common import FREE_PLATFORMS, HuntProfile, Listing, is_eu_listing


THRESHOLDS: dict[str, float] = {
    "Logitech G Pro X Superlight 2 (Fixer)": 50.0,
    "Logitech G Pro X Superlight 2 (Working Steal)": 58.0,
    "Logitech G Pro X Superlight (Fixer)": 32.0,
    "Logitech G Pro X Superlight (Working Steal)": 38.0,
    "Logitech G Pro Wireless (Fixer)": 20.0,
    "Logitech G Pro Wireless (Working Steal)": 24.0,
    "Logitech MX Master 3S (Fixer)": 34.0,
    "Logitech MX Master 3S (Working Steal)": 42.0,
    "Logitech MX Master 3 (Fixer)": 25.0,
    "Logitech MX Master 3 (Working Steal)": 30.0,
    "Razer Viper V3 Pro (Fixer)": 50.0,
    "Razer Viper V3 Pro (Working Steal)": 58.0,
    "Razer DeathAdder V3 Pro (Fixer)": 38.0,
    "Razer DeathAdder V3 Pro (Working Steal)": 44.0,
}

DEFAULT_SHIPPING_EUR: dict[str, float] = {
    "kleinanzeigen": 4.50,
    "vinted": 4.50,
    "willhaben": 8.00,
    "marktplaats": 8.00,
    "2dehands": 8.00,
    "ebay": 4.99,
    "subito": 10.00,
    "leboncoin": 10.00,
}

WANTED_RE = re.compile(
    r"(\bsu+che\b|\bgesucht\b|^\s*kaufe\b|\bwtb\b|\bwanted\b|\bkein\s+verkauf\b|\bankauf\b|"
    r"\bgezocht\b|\bik\s+zoek\b|\bcherche\b|\brecherche\b|\bcerco\b|\bbusco\b)",
    re.IGNORECASE,
)

RESERVED_OR_SOLD_RE = re.compile(
    r"\b(reserviert|gereserveerd|reserved|verkauft|verkocht|sold|vendu)\b",
    re.IGNORECASE,
)

PICKUP_ONLY_RE = re.compile(
    r"(^\s*nur\s+abholung\b|\bkein\s+versand\b|\balleen\s+ophalen\b|\bonly\s+pickup\b)",
    re.IGNORECASE,
)

REPAIR_SERVICE_RE = re.compile(
    r"\b(reparatur\w*|reparatie\w*|r[ée]paration\w*|riparazion\w*|umbau\w*|ich\s+repariere|wir\s+reparieren)\b",
    re.IGNORECASE,
)

BAIT_MENU_RE = re.compile(
    r"("
    r"\bab\s+\d+\s*€|\bje\s+\d+\s*€|\bjeweils\s+\d+\s*€|"
    r"\b(?:pro|je)\s+(?:st[üu]ck|maus|mouse)\b|\bst[üu]ckpreis\b|"
    r"\bper\s+stuk\b|\bprijs\s+per\s+stuk\b"
    r")",
    re.IGNORECASE,
)

WRONG_PRODUCT_RE = re.compile(
    r"\b("
    r"headset|kopfh[öo]rer|earpads?|ohrmuschel|mikrofon|\bmic\b|"
    r"tastatur|keyboard|toetsenbord|mx\s*keys|mx\s*mechanical|mx\s*vertical|mx\s*ergo|mx\s*anywhere|"
    r"mx\s*master\s*(?:2s?|1|4)\b|"
    r"hyperspeed|wired|kabelgebunden|mini\b|essential\b|v2\s*pro|v2\s*x\b|"
    r"g\s*pro\s*hero\b"
    r")\b",
    re.IGNORECASE,
)

COMPAT_CLAUSE_RE = re.compile(
    r"\b(?:f[üu]r|for|voor|pour|per|passend(?:\s+f[üu]r)?)\s+(?:logitech|razer|g\s*pro|superlight|mx\s*master|viper|deathadder)\b.*$",
    re.IGNORECASE,
)

INCLUDED_EXTRA_RE = re.compile(
    r"("
    r"\b(?:mit|inkl\.?|with|met|avec|\+)\s+(?:original\w*\s+|neu\w*\s+|ersatz\w*\s+|usb[\s-]*c\s+|tiger\s*ice\s+|corepad\s+|glass?\s+)?"
    r"(?:ovp|karton|kabel|ladekabel|dongle|empf[äa]nger|receiver|r[ée]cepteur|ontvanger|skates|glasgleiter|gleitf[üu][ßs]e|grip\s*tape|griptape|grips?|tasche|schutztasche|case|ladestation|dock|bolt|rechnung|zubeh[öo]r)\b|"
    r"\b(?:akku|aku|batterie|battery)\s+(?:defekt\w*|tot|schwach|kaputt)\b"
    r")",
    re.IGNORECASE,
)

ACCESSORY_START_RE = re.compile(
    r"^\s*(?:original\w*\s+|neu\w*\s+|ersatz[\s-]*)?"
    r"(?:skates|gleitf[üu][ßs]e|mausf[üu][ßs]e|mouse\s*feet|tiger\s*ice|corepad|superglide|glasskates|"
    r"grip\s*tape|griptape|anti[\s-]*slip|aufkleber|sticker|skin|"
    r"ladestation|charging\s*dock|powerplay|mauspad|mousepad|tasche|schutztasche|travel\s*case|case|etui|h[üu]lle|custodia|housse|coque|"
    r"dongle|empf[äa]nger|receiver|r[ée]cepteur|ontvanger|usb[\s-]*adapter|lightspeed|bolt|unifying|hyperpolling|"
    r"ladekabel|paracord|kabel|cable|mausrad|scrollrad|geh[äa]use|shell|oberschale|unterschale|baseplate|"
    r"switch\w*|mikroschalter|encoder|platine|pcb|hot[\s-]*swap|akku|batterie|ersatzteil\w*|onderdelen|leerkarton|karton|ovp)\b",
    re.IGNORECASE,
)

ACCESSORY_OR_PART_RE = re.compile(
    r"("
    r"leerkarton|karton\s+leer|ovp\s+leer|leere\s+ovp|nur\s+(?:ovp|karton|verpackung|dongle|empf[äa]nger|kabel|tasche|geh[äa]use|schale)|"
    r"empty\s+box|box\s+only|ohne\s+maus|without\s+mouse|"
    r"ersatzteil\w*|ersatzakku|ersatz[\s-]*(?:mausrad|scrollrad|kabel|dongle|empf[äa]nger|geh[äa]use|skates)|"
    r"\b(?:powerplay|ladestation|charging\s*dock|travel\s*case|schutzh[üu]lle|custodia|housse|coque)\b|"
    r"\b(?:grip\s*tape|griptape|hot[\s-]*swap\s*platine|hot[\s-]*swap\s*pcb|mikroschalter|onderdelen|pcb)\b|"
    r"\b(?:r[ée]cepteur|ontvanger|vervanging\s+shell|shapes\s+von)\b"
    r")",
    re.IGNORECASE,
)

MISSING_DONGLE_RE = re.compile(
    r"\b("
    r"ohne\s*(?:usb[\s-]*)?(?:dongle|empf[äa]nger|receiver|bolt|lightspeed|hyperpolling(?:\s*wireless)?(?:\s*adapter)?|8k\s*(?:dongle|adapter|receiver)|wireless[\s-]*adapter|adapter)|"
    r"kein(?:en)?\s*(?:usb[\s-]*)?(?:dongle|empf[äa]nger|receiver|bolt|lightspeed|hyperpolling|wireless[\s-]*adapter)|"
    r"zonder\s*(?:dongle|ontvanger|receiver|adapter)|"
    r"(?:no|without|missing)\s*(?:usb\s*)?(?:dongle|receiver|hyperpolling|adapter)|"
    r"sans\s*(?:dongle|r[ée]cepteur|adaptateur)"
    r")\b",
    re.IGNORECASE,
)

UNREPAIRABLE_RE = re.compile(
    r"\b("
    r"wasserschaden|fl[üu]ssigkeit\w*|cola|bier|kaffee|water\s*damage|liquid\s*damage|"
    r"waterschade|vochtschade|korrosion|"
    r"ausgeschlachtet|ohne\s+(?:platine|sensor)|platine\s+gebrochen|totalschaden|zerbrochen"
    r")\b",
    re.IGNORECASE,
)

SWITCH_DEFECT_RE = re.compile(
    r"("
    r"doppel[\s-]*klick\w*|double[\s-]*click\w*|dubbel[\s-]*klik|"
    r"klick[\s-]*problem\w*|klick[\s-]*fehler\w*|"
    r"(?:links|rechts|linke|rechte|maus)[\s-]*(?:klick|taste)\s*(?:defekt|kaputt|spinnt|klemmt|reagiert\s+nicht|h[äa]ngt|schlecht|aussetzer|schwerg[äa]ngig)|"
    r"klick\w*\s*(?:manchmal\s+)?(?:defekt|kaputt|spinnt|aussetzer|reagiert\s+nicht|manchmal\s+nicht|schwerg[äa]ngig)|"
    r"taste\w*\s*(?:mit\s+aussetzern|defekt|kaputt|klemmt|spinnt|schwerg[äa]ngig)|"
    r"lichte\s+schade\s+aan\s+knop|button\s*(?:broken|issue|double|stuck)"
    r")",
    re.IGNORECASE,
)

SCROLL_DEFECT_RE = re.compile(
    r"("
    r"(?:mausrad|scrollrad|scroll[\s-]*wheel|wheel)[\s-]*(?:defekt|kaputt|spinnt|springt|h[üu]pft|fehler\w*|problem\w*|reagiert\s+nicht|scrollt\s+falsch|kapot|broken|jumping)|"
    r"scroll\w*\s*(?:defekt|spinnt|springt|falsch|kaputt|issue|problem)"
    r")",
    re.IGNORECASE,
)

OTHER_DEFECT_RE = re.compile(
    r"("
    r"\b(?:defekt\w*|defect\w*|kaputt|kapot|bastler\w*|broken|difettos\w*|rotto|guasto|ungetestet|ongetest|untested|hs|cass[ée]\w*)\b|"
    r"kleine[mnr]?\s+fehler|mit\s+fehler"
    r")",
    re.IGNORECASE,
)

NO_POWER_RE = re.compile(
    r"(geht\s+nicht\s+(?:mehr\s+)?an|l[äa]dt\s+nicht|l[äa]sst\s+sich\s+nicht\s+laden|no\s+power|won'?t\s+(?:turn|power)\s+on|gaat\s+niet\s+aan)",
    re.IGNORECASE,
)

GPX2_RE = re.compile(r"\b(?:g\s*pro\s*x\s*)?superlight\s*2(?:\s*dex)?\b|\bgpx\s*2\b", re.IGNORECASE)
GPX1_RE = re.compile(r"\b(?:g\s*pro\s*x\s*)?superlight\b|\bgpx\b", re.IGNORECASE)
GPW_RE = re.compile(r"\bg\s*pro\s*wireless\b|\bgpw\b", re.IGNORECASE)
MX3S_RE = re.compile(r"\bmx\s*master\s*3s\b", re.IGNORECASE)
MX3_RE = re.compile(r"\bmx\s*master\s*3\b", re.IGNORECASE)
VIPER_V3_PRO_RE = re.compile(r"\bviper\s*v3\s*pro\b", re.IGNORECASE)
DAV3_PRO_RE = re.compile(r"\b(?:deathadder|dav3)\s*(?:v3\s*)?pro\b", re.IGNORECASE)


def classify_mouse(item: Listing, *, min_price: float = 5.0) -> tuple[bool, str]:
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
    if RESERVED_OR_SOLD_RE.search(title):
        item.reject_reason = "reserved / sold"
        return False, item.reject_reason
    if PICKUP_ONLY_RE.search(title):
        item.reject_reason = "pickup only"
        return False, item.reject_reason
    if REPAIR_SERVICE_RE.search(title):
        item.reject_reason = "repair / mod service ad"
        return False, item.reject_reason
    if BAIT_MENU_RE.search(blob):
        item.reject_reason = "multi-option bait price"
        return False, item.reject_reason
    if UNREPAIRABLE_RE.search(blob):
        item.reject_reason = "liquid damage / stripped PCB"
        return False, item.reject_reason
    if WRONG_PRODUCT_RE.search(title):
        item.reject_reason = "wrong model / headset / keyboard / wired / HyperSpeed"
        return False, item.reject_reason

    subject = COMPAT_CLAUSE_RE.sub("", title).strip() or title
    cleaned_subject = INCLUDED_EXTRA_RE.sub(" ", subject)
    if ACCESSORY_START_RE.search(title) or ACCESSORY_OR_PART_RE.search(cleaned_subject):
        item.reject_reason = "accessory / skates / dongle / shell / spare part"
        return False, item.reject_reason

    if item.price_eur is None or item.price_eur < min_price:
        item.reject_reason = "placeholder / VB / <€5"
        return False, item.reject_reason

    has_switch_defect = bool(SWITCH_DEFECT_RE.search(blob))
    has_scroll_defect = bool(SCROLL_DEFECT_RE.search(blob))
    has_other_defect = bool(OTHER_DEFECT_RE.search(blob))
    is_no_power = bool(NO_POWER_RE.search(blob))
    is_broken = has_switch_defect or has_scroll_defect or has_other_defect or is_no_power
    missing_dongle = bool(MISSING_DONGLE_RE.search(blob))

    is_mx = False
    is_gpx1 = False
    if GPX2_RE.search(subject):
        cat = "Logitech G Pro X Superlight 2 (Fixer)" if is_broken else "Logitech G Pro X Superlight 2 (Working Steal)"
    elif GPX1_RE.search(subject):
        is_gpx1 = True
        cat = "Logitech G Pro X Superlight (Fixer)" if is_broken else "Logitech G Pro X Superlight (Working Steal)"
    elif GPW_RE.search(subject):
        cat = "Logitech G Pro Wireless (Fixer)" if is_broken else "Logitech G Pro Wireless (Working Steal)"
    elif MX3S_RE.search(subject):
        is_mx = True
        cat = "Logitech MX Master 3S (Fixer)" if is_broken else "Logitech MX Master 3S (Working Steal)"
    elif MX3_RE.search(subject):
        is_mx = True
        cat = "Logitech MX Master 3 (Fixer)" if is_broken else "Logitech MX Master 3 (Working Steal)"
    elif VIPER_V3_PRO_RE.search(subject):
        cat = "Razer Viper V3 Pro (Fixer)" if is_broken else "Razer Viper V3 Pro (Working Steal)"
    elif DAV3_PRO_RE.search(subject):
        cat = "Razer DeathAdder V3 Pro (Fixer)" if is_broken else "Razer DeathAdder V3 Pro (Working Steal)"
    else:
        item.reject_reason = "not a target flagship mouse"
        return False, item.reject_reason

    if missing_dongle and not is_mx:
        item.reject_reason = "missing Lightspeed/HyperSpeed dongle"
        return False, item.reject_reason

    if item.shipping_eur is not None:
        ship = item.shipping_eur
        item.shipping_estimated = False
    else:
        ship = DEFAULT_SHIPPING_EUR.get(item.platform, 5.00)
        item.shipping_eur = ship
        item.shipping_estimated = True

    threshold = THRESHOLDS[cat]
    if is_no_power and not (has_switch_defect or has_scroll_defect):
        threshold = round(threshold * 0.72, 2)
        item.notes.append("check battery/power")
    if missing_dongle and is_mx:
        threshold = round(threshold * 0.90, 2)
        item.notes.append("no Bolt/Unifying (BT ok)")

    item.matched_category = cat
    item.threshold_eur = threshold
    item.total_eur = round(item.price_eur + ship, 2)
    item.discount_pct = round(((threshold - item.total_eur) / threshold) * 100.0, 1) if threshold > 0 else 0.0

    if has_switch_defect:
        item.notes.append("switch fix (~1 EUR)")
        item.is_fixer_pick = True
    if has_scroll_defect:
        item.notes.append("encoder fix (~1.50 EUR)")
        item.is_fixer_pick = True
    if is_broken and not (has_switch_defect or has_scroll_defect):
        item.notes.append("fixer/defect")
        item.is_fixer_pick = True
    if not is_broken:
        item.notes.append("working steal")

    if is_gpx1 and is_broken:
        item.notes.append("5 EUR hot-swap PCB")
    elif "MX Master 3S" in cat and is_broken:
        item.notes.append("2-pin Kailh silent")

    if item.shipping_estimated:
        item.notes.append(f"est. ship €{ship:.2f}")

    if item.total_eur > threshold:
        item.reject_reason = f"over threshold (€{item.total_eur:.2f} > €{threshold:.0f})"
        return False, item.reject_reason

    return True, ""


def _build_ebay_jobs() -> dict[str, list[tuple[str, str, str, dict[str, str]]]]:
    compact = [
        ("ebay.de", "DE", "Logitech G Pro X Superlight defekt", {"LH_BIN": "1", "LH_PrefLoc": "1"}),
        ("ebay.de", "DE", "Logitech MX Master 3S defekt", {"LH_BIN": "1", "LH_PrefLoc": "1"}),
        ("ebay.de", "DE", "Razer Viper V3 Pro defekt", {"LH_BIN": "1", "LH_PrefLoc": "1"}),
        ("ebay.de", "DE", "Razer DeathAdder V3 Pro defekt", {"LH_BIN": "1", "LH_PrefLoc": "1"}),
    ]
    full = compact + [
        ("ebay.de", "DE", "Logitech MX Master 3 defekt", {"LH_BIN": "1", "LH_PrefLoc": "1"}),
        ("ebay.de", "DE", "G Pro X Superlight Doppelklick", {"LH_BIN": "1", "LH_PrefLoc": "1"}),
        ("ebay.nl", "NL", "Logitech Superlight defect", {"LH_BIN": "1", "LH_PrefLoc": "1"}),
        ("ebay.fr", "FR", "Logitech MX Master 3S HS", {"LH_BIN": "1", "LH_PrefLoc": "1"}),
    ]
    return {"compact": compact, "full": full}


PROFILE = HuntProfile(
    name="mice",
    title="Flagship Double-Click & Scroll-Encoder Mouse Sniper (EU)",
    description="Snipe cheap GPX Superlight, MX Master 3/3S, Viper V3 Pro & DeathAdder V3 Pro for €1–€5 switch/encoder flips",
    data_dir_name="mouse-deals",
    default_platforms=list(FREE_PLATFORMS),
    free_platforms=list(FREE_PLATFORMS),
    classify=classify_mouse,
    kleinanzeigen_queries=[
        ("G Pro X Superlight", 36),
        ("G Pro X Superlight defekt", 34),
        ("G Pro X Superlight doppelklick", 34),
        ("G Pro X Superlight mausrad", 34),
        ("Superlight 2", 56),
        ("G Pro Wireless defekt", 22),
        ("MX Master 3S", 40),
        ("MX Master 3S defekt", 36),
        ("MX Master 3", 28),
        ("MX Master 3 defekt", 26),
        ("Viper V3 Pro", 56),
        ("DeathAdder V3 Pro", 42),
    ],
    kleinanzeigen_min_price=5,
    willhaben_queries=[
        "G Pro X Superlight",
        "MX Master 3S",
        "MX Master 3",
        "Viper V3 Pro",
        "DeathAdder V3 Pro",
    ],
    adevinta_queries=[
        "G Pro X Superlight",
        "MX Master 3S",
        "MX Master 3",
        "Viper V3 Pro",
        "DeathAdder V3 Pro",
    ],
    vinted_queries=[
        "G Pro X Superlight",
        "MX Master 3S",
        "MX Master 3",
        "Viper V3 Pro",
        "DeathAdder V3 Pro",
    ],
    ebay_jobs=_build_ebay_jobs(),
    min_drop_eur=2.0,
    show_fixer_section=True,
    show_near_misses=True,
    near_miss_factor=1.25,
    show_make_offers=False,
    empty_message="_No cheap flagship fixer mice under threshold right now._",
    ntfy_title=lambda deals: f"Mouse Deals: {len(deals)} switch/encoder flip(s)!",
    ntfy_tags="computer_mouse,moneybag",
    ntfy_priority=lambda deals: "high" if any(d.total_eur <= 25 for d in deals[:8]) else "default",
    rank_score=lambda d: d.discount_pct + (12.0 if d.is_fixer_pick else 0.0) + (10.0 if d.price_drop_eur > 0 else 0.0),
    debug_ignore_reasons={"not a target flagship mouse"},
    ai_context=(
        "Buyer repairs and flips flagship wireless mice with €1 switches, €1.50 TTC Gold encoders, or €5 GPX hot-swap PCBs + €2 PTFE skates. "
        "GOOD DEALS: GPX Superlight v1 w/ double-click or jumping scroll ≤€32 total (flips €55–€70), GPX Superlight 2 ≤€50 fixer / ≤€58 working, "
        "MX Master 3S w/ bad left click ≤€34 total (2-pin Kailh silent fix, flips €65–€75), MX Master 3 ≤€25 fixer / ≤€30 working, "
        "Razer Viper V3 Pro ≤€50 fixer / ≤€58 working, DeathAdder V3 Pro ≤€38 fixer / ≤€44 working. "
        "INSTANT REJECT (confirmed=false, score 1-3): repair services, loose skates/grip tape/cases (custodia)/dongle-only (récepteur/ontvanger)/"
        "cable-only/shell-only/PCB-only (hot-swap platine/onderdelen)/shapes/box-only, headsets or keyboards (G Pro X Headset!), "
        "wired DeathAdder V3 or Viper V3 HyperSpeed (non-Pro), pickup-only ('Nur Abholung'), "
        "gaming mice missing their proprietary Lightspeed/Hyperpolling/8K USB dongle (MX Master missing Bolt is OK since Bluetooth works), "
        "water damage, stripped PCBs, or listings already reserved/sold."
    ),
)
