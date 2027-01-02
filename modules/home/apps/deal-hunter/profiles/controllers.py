#!/usr/bin/env python3
"""EU Sniper for stick-drift / easy-fix controllers (DualSense, DS4, Switch Pro, Joy-Con)."""
from __future__ import annotations

import re

from common import FREE_PLATFORMS, HuntProfile, Listing, is_eu_listing


THRESHOLDS: dict[str, float] = {
    "PS5 DualSense Edge (Drift/Fixer)": 88.0,
    "PS5 DualSense Edge (Working Steal)": 112.0,
    "PS5 DualSense (Drift/Fixer)": 28.0,
    "PS5 DualSense (Working Steal)": 36.0,
    "PS4 DualShock 4 (Drift/Fixer)": 18.0,
    "PS4 DualShock 4 (Working Steal)": 24.0,
    "Switch Pro Controller (Drift/Fixer)": 25.0,
    "Switch Pro Controller (Working Steal)": 34.0,
    "Switch Joy-Con Pair (Drift/Fixer)": 30.0,
    "Switch Joy-Con Pair (Working Steal)": 40.0,
    "Switch Joy-Con Single (Drift/Fixer)": 17.0,
    "Switch Joy-Con Single (Working Steal)": 22.0,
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
    r"("
    r"\breparatur\w*\b|\breparatie\w*\b|\br[ée]paration\w*\b|\briparazion\w*\b|"
    r"\bumbau\w*\b|\btauschaktion\b|\bmodding\b|\bservice\b.{0,20}\b(drift|tmr|hall|stick)\b|"
    r"ich\s+repariere|wir\s+reparieren|startet\s+nicht\s+mehr\?"
    r")",
    re.IGNORECASE,
)

NON_GAMING_APPLIANCE_RE = re.compile(
    r"\b(aeg|waschtrockner|waschmaschine|trockner|washer|dryer|sp[üu]lmaschine|k[üu]hlschrank)\b",
    re.IGNORECASE,
)

BAIT_MENU_RE = re.compile(
    r"("
    r"\bab\s+\d+\s*€|\bje\s+\d+\s*€|\bjeweils\s+\d+\s*€|"
    r"\b(?:pro|je)\s+(?:st[üu]ck|controller|joy[\s-]*con)\b|\bst[üu]ckpreis\b|"
    r"\bpreis\s+(?:pro|je|gilt\s+f[üu]r\s+(?:1|ein\w*))\b|"
    r"\bper\s+stuk\b|\bprijs\s+per\s+stuk\b|\bpar\s+pi[èe]ce\b|"
    r"\b\d+\s*[x×]\s*(?:ps[45]|dualsense|dualshock|controller)\b.*\(\s*\d+\s*€\s*\)"
    r")",
    re.IGNORECASE,
)

THIRD_PARTY_RE = re.compile(
    r"\b("
    r"nachbau|kein\s+original|nicht\s+original|third[\s-]*party|drittanbieter|replica|clone|fake|"
    r"hori|powera|power\s*a|pdp|nacon|bigben|snakebyte|trust|gioteck|speedlink|8bitdo|battletron|"
    r"nedis|sparkfox|subsonic|konix|nyxi|binbok|mobapad|gulikit|gamesir|easysmx|ipega|qrd|dobe|"
    r"split\s*pad|nitro\s*deck|"
    r"wired|kabelgebunden|mit\s+kabel|mini\s+controller|kinder[\s-]*controller|"
    r"kompatibel\s+mit|compatible\s+(?:with|avec|met)|passend\s+f[üu]r"
    r")\b",
    re.IGNORECASE,
)

COMPAT_CLAUSE_RE = re.compile(
    r"\b(?:f[üu]r|for|voor|pour|per|passend(?:\s+f[üu]r)?)\s+(?:ps[45]|playstation|dualsense|dualshock|switch|nintendo|joy[\s-]*con)\b.*$",
    re.IGNORECASE,
)

INCLUDED_EXTRA_RE = re.compile(
    r"("
    r"\b(?:mit|inkl\.?|with|met|avec|\+)\s+(?:original\w*\s+|usb[\s-]*c\s+)?"
    r"(?:ovp|karton|kabel|ladekabel|h[üu]lle|silikon\w*|tasche|case|grip|schlaufe\w*|strap\w*|ladestation)\b|"
    r"\b(?:akku|aku|batterie|battery)\s+(?:defekt\w*|tot|schwach|kaputt|h[äa]lt\s+nicht)\b"
    r")",
    re.IGNORECASE,
)

ACCESSORY_OR_PART_RE = re.compile(
    r"("
    r"ladestation|charging\s*(?:dock|station|grip)|ladegriff|komfortgriff|\bgrip\b|comfort\s*grip|"
    r"lenkrad|steering\s*wheel|halterung|wandhalterung|st[äa]nder|\bstand\b|supporto|porta\s*(?:joystick|controller)|holder|houder|"
    r"handgelenkschlaufe\w*|handschlaufe\w*|schlaufe\w*|\bstraps?\b|wrist\s*strap|"
    r"silikon\w*|schutzh[üu]lle|\bh[üu]lle\b|\btasche\b|\bcase\b|\betui\b|\bcover\b|\bskin\b|aufkleber|sticker|"
    r"thumb\s*grip|stick[\s-]*kappen|\bkappen\b|\bcaps\b|aufs[äa]tze|paddles?|back\s*button|"
    r"ersatzteil\w*|ersatzakku|geh[äa]use|\bshell\b|faceplate|tasten[\s-]*set|buttons?\s+set|"
    r"\bplatine\b|\bmainboard\b|\bmotherboard\b|flexkabel|leitfolie|conductive|"
    r"\bakku\b|\bbatterie\b|\bbattery\b|stick[\s-]*modul|analog[\s-]*stick|potentiometer|"
    r"\bhall[\s-]*effect\s*(?:modul|stick|kit|sensor)|\btmr\s*(?:modul|stick|kit|sensor)|"
    r"schrauben|screws?|rails?|schiene|"
    r"leerkarton|karton\s+leer|ovp\s+leer|leere\s+ovp|nur\s+(?:ovp|karton|verpackung)|empty\s+box|box\s+only"
    r")",
    re.IGNORECASE,
)

UNREPAIRABLE_RE = re.compile(
    r"\b("
    r"wasserschaden|fl[üu]ssigkeit\w*|cola|bier|kaffee|water\s*damage|liquid\s*damage|"
    r"waterschade|vochtschade|d[ée]g[âa]t\w*\s+des\s+eaux|korrosion|"
    r"ausgeschlachtet|ohne\s+platine|platine\s+(?:defekt|gebrochen|kaputt)|mainboard\s+defekt|"
    r"totalschaden|zerbrochen|in\s+einzelteilen|wand\s+geworfen|gegen\s+die\s+wand"
    r")\b",
    re.IGNORECASE,
)

DRIFT_RE = re.compile(
    r"("
    r"\bdrift\w*\b|stick[\s-]*drift|zieht\s+nach|l[äa]uft\s+nach|bewegt\s+sich\s+(?:von\s+)?allein|"
    r"stick\s*(?:defekt|kaputt|spinnt|h[äa]ngt|klemmt|kapot)|"
    r"joystick\s*(?:defekt|kaputt|drift|spinnt|kapot)|"
    r"analog\s*(?:defekt|kaputt|drift)|"
    r"linke[rn]?\s+stick|rechte[rn]?\s+stick|rechter\s+analog|linker\s+analog"
    r")",
    re.IGNORECASE,
)

EASY_FIX_RE = re.compile(
    r"("
    r"\bdefekt\w*\b|\bdefect\w*\b|\bkaputt\b|\bkapot\b|\bbastler\w*\b|\bbroken\b|"
    r"\bhs\b|hors\s+service|cass[ée]\w*|non\s+funzionant\w*|non\s+funziona|difettos\w*|rotto|guasto|"
    r"klemmt|h[äa]ngt|reagiert\s+nicht|wackelkontakt|knopf|taste|trigger|l[123]|r[123]|bumper|"
    r"l[äa]dt\s+nicht|akku\s+schwach|aku\s+defekt|usb[\s-]*c|ungetestet|untested|ongetest"
    r")",
    re.IGNORECASE,
)

DUALSENSE_EDGE_RE = re.compile(r"\bdualsense\s*edge\b", re.IGNORECASE)
DUALSENSE_RE = re.compile(
    r"(\bdualsense\b|\bps\s*5\b.{0,22}\b(controller|gamepad)\b|\b(controller|gamepad)\b.{0,22}\bps\s*5\b|\bcfi[\s-]*zct1\w*\b)",
    re.IGNORECASE,
)
DUALSHOCK4_RE = re.compile(
    r"(\bdualshock\s*4\b|\bds4\b|\bps\s*4\b.{0,22}\b(controller|gamepad)\b|\b(controller|gamepad)\b.{0,22}\bps\s*4\b|\bcuh[\s-]*zct[12]\w*\b)",
    re.IGNORECASE,
)
SWITCH_PRO_RE = re.compile(
    r"(\bswitch\s*pro\s*controller\b|\bpro\s*controller\b.{0,20}\b(switch|nintendo)\b|\b(switch|nintendo)\b.{0,20}\bpro\s*controller\b|\bhac[\s-]*013\b)",
    re.IGNORECASE,
)
JOYCON_RE = re.compile(r"\bjoy[\s-]*cons?\b", re.IGNORECASE)

JOYCON_PAIR_RE = re.compile(
    r"(\bjoy[\s-]*cons\b|\bpaar\b|\bset\b|\b2\s*[x×]\b|\bbeide\b|\blinks\s*(?:und|&|\+|/)\s*rechts\b|\bl\s*[+&/]\s*r\b|\bpair\b|\bpaire\b)",
    re.IGNORECASE,
)
JOYCON_SINGLE_RE = re.compile(
    r"(\bnur\s+(?:links|rechts|left|right)\b|\beinzeln\w*\b|\bsingle\b|\b1\s*[x×]\b)",
    re.IGNORECASE,
)


def classify_controller(item: Listing, *, min_price: float = 4.0) -> tuple[bool, str]:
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
    if NON_GAMING_APPLIANCE_RE.search(blob):
        item.reject_reason = "non-gaming appliance (AEG DualSense etc.)"
        return False, item.reject_reason
    if BAIT_MENU_RE.search(blob):
        item.reject_reason = "multi-option bait price"
        return False, item.reject_reason
    if THIRD_PARTY_RE.search(blob):
        item.reject_reason = "third-party / clone / wired controller"
        return False, item.reject_reason
    if UNREPAIRABLE_RE.search(blob):
        item.reject_reason = "liquid damage / smashed / stripped PCB"
        return False, item.reject_reason

    subject = COMPAT_CLAUSE_RE.sub("", title).strip() or title
    cleaned_subject = INCLUDED_EXTRA_RE.sub(" ", subject)
    if ACCESSORY_OR_PART_RE.search(cleaned_subject):
        item.reject_reason = "accessory / stand / grip / strap / spare part"
        return False, item.reject_reason

    if item.price_eur is None or item.price_eur < min_price:
        item.reject_reason = "placeholder / VB / <€4"
        return False, item.reject_reason

    is_drift = bool(DRIFT_RE.search(blob))
    is_broken = is_drift or bool(EASY_FIX_RE.search(blob))

    cat = ""
    if DUALSENSE_EDGE_RE.search(subject):
        cat = "PS5 DualSense Edge (Drift/Fixer)" if is_broken else "PS5 DualSense Edge (Working Steal)"
    elif DUALSENSE_RE.search(subject):
        cat = "PS5 DualSense (Drift/Fixer)" if is_broken else "PS5 DualSense (Working Steal)"
    elif SWITCH_PRO_RE.search(subject):
        cat = "Switch Pro Controller (Drift/Fixer)" if is_broken else "Switch Pro Controller (Working Steal)"
    elif JOYCON_RE.search(subject):
        is_pair = bool(JOYCON_PAIR_RE.search(title)) and not bool(JOYCON_SINGLE_RE.search(title))
        if is_pair:
            cat = "Switch Joy-Con Pair (Drift/Fixer)" if is_broken else "Switch Joy-Con Pair (Working Steal)"
        else:
            cat = "Switch Joy-Con Single (Drift/Fixer)" if is_broken else "Switch Joy-Con Single (Working Steal)"
    elif DUALSHOCK4_RE.search(subject):
        cat = "PS4 DualShock 4 (Drift/Fixer)" if is_broken else "PS4 DualShock 4 (Working Steal)"
    else:
        item.reject_reason = "not a target first-party controller"
        return False, item.reject_reason

    if item.shipping_eur is not None:
        ship = item.shipping_eur
        item.shipping_estimated = False
    else:
        ship = DEFAULT_SHIPPING_EUR.get(item.platform, 5.00)
        item.shipping_eur = ship
        item.shipping_estimated = True

    threshold = THRESHOLDS[cat]
    item.matched_category = cat
    item.threshold_eur = threshold
    item.total_eur = round(item.price_eur + ship, 2)
    item.discount_pct = round(((threshold - item.total_eur) / threshold) * 100.0, 1) if threshold > 0 else 0.0

    if is_drift:
        item.notes.append("🎯 STICK DRIFT (TMR swap!)")
        item.is_fixer_pick = True
    elif is_broken:
        item.notes.append("🔧 fixer/defect (check easy repair)")
        item.is_fixer_pick = True
    else:
        item.notes.append("💎 working steal")

    if "Joy-Con" in cat:
        item.notes.append("⚡ no-solder swap")
    elif "DualSense" in cat or "DualShock 4" in cat:
        item.notes.append("browser WebHID cal")

    if item.shipping_estimated:
        item.notes.append(f"est. ship €{ship:.2f}")

    if item.total_eur > threshold:
        item.reject_reason = f"over threshold (€{item.total_eur:.2f} > €{threshold:.0f})"
        return False, item.reject_reason

    return True, ""


def _build_ebay_jobs() -> dict[str, list[tuple[str, str, str, dict[str, str]]]]:
    compact = [
        ("ebay.de", "DE", "PS5 DualSense Controller drift", {"LH_BIN": "1", "LH_PrefLoc": "1"}),
        ("ebay.de", "DE", "PS5 DualSense defekt", {"LH_ItemCondition": "7000", "LH_BIN": "1", "LH_PrefLoc": "1"}),
        ("ebay.de", "DE", "Nintendo Switch Joy-Con drift", {"LH_BIN": "1", "LH_PrefLoc": "1"}),
        ("ebay.de", "DE", "Switch Pro Controller defekt", {"LH_ItemCondition": "7000", "LH_BIN": "1", "LH_PrefLoc": "1"}),
    ]
    full = compact + [
        ("ebay.de", "DE", "PS4 DualShock 4 defekt", {"LH_ItemCondition": "7000", "LH_BIN": "1", "LH_PrefLoc": "1"}),
        ("ebay.de", "DE", "DualSense Edge defekt", {"LH_BIN": "1", "LH_PrefLoc": "1"}),
        ("ebay.fr", "FR", "manette PS5 DualSense drift", {"LH_BIN": "1", "LH_PrefLoc": "1"}),
        ("ebay.nl", "NL", "PS5 DualSense controller defect", {"LH_BIN": "1", "LH_PrefLoc": "1"}),
    ]
    return {"compact": compact, "full": full}


PROFILE = HuntProfile(
    name="controllers",
    title="Stick-Drift & Easy-Fix Controller Sniper (EU)",
    description="Snipe cheap DualSense, DualShock 4, Switch Pro & Joy-Con drift/fixer controllers for TMR/Hall swaps",
    data_dir_name="controller-deals",
    default_platforms=list(FREE_PLATFORMS),
    free_platforms=list(FREE_PLATFORMS),
    classify=classify_controller,
    kleinanzeigen_queries=[
        ("PS5 Controller drift", 28),
        ("DualSense drift", 28),
        ("PS5 Controller defekt", 26),
        ("DualSense defekt", 26),
        ("DualSense Edge defekt", 90),
        ("PS4 Controller drift", 18),
        ("DualShock 4 defekt", 16),
        ("Switch Pro Controller defekt", 26),
        ("Switch Pro Controller drift", 26),
        ("Joy-Con drift", 30),
        ("Joy-Con defekt", 28),
    ],
    kleinanzeigen_min_price=4,
    willhaben_queries=[
        "DualSense defekt",
        "PS5 Controller drift",
        "Switch Pro Controller defekt",
        "Joy-Con drift",
        "Joy-Con defekt",
        "DualShock 4 defekt",
    ],
    adevinta_queries=[
        "DualSense drift",
        "PS5 controller defect",
        "Switch Pro controller defect",
        "Joy-Con drift",
        "Joy-Con defect",
    ],
    vinted_queries=[
        "DualSense drift",
        "DualSense defekt",
        "Joy-Con drift",
        "Joy-Con defekt",
        "Switch Pro Controller",
    ],
    ebay_jobs=_build_ebay_jobs(),
    min_drop_eur=2.0,
    show_fixer_section=True,
    show_near_misses=True,
    near_miss_factor=1.25,
    show_make_offers=False,
    empty_message="_No cheap stick-drift or fixer controllers under threshold right now._",
    ntfy_title=lambda deals: f"Controller Deals: {len(deals)} TMR-flip bargain(s)!",
    ntfy_tags="video_game,moneybag",
    ntfy_priority=lambda deals: "high" if any(d.total_eur <= 20 for d in deals[:8]) else "default",
    rank_score=lambda d: d.discount_pct + (12.0 if d.is_fixer_pick else 0.0) + (10.0 if d.price_drop_eur > 0 else 0.0),
    debug_ignore_reasons={"not a target first-party controller"},
    ai_context=(
        "Buyer flips genuine first-party controllers by installing €2 TMR sticks (DualSense/DS4/Switch Pro) "
        "or €3 no-solder Hall/TMR sticks (Joy-Con). "
        "GOOD DEALS: Genuine Sony DualSense w/ stick drift or trigger/button issue ≤€25 total (resale €50–€65 after TMR), "
        "genuine DualShock 4 v2 ≤€16 total (resale €35–€45), genuine Switch Pro ≤€24 total (resale €45–€55), "
        "genuine Joy-Con pair w/ drift ≤€28 total (resale €48–€58), single Joy-Con ≤€15. "
        "INSTANT REJECT (confirmed=false, score 1-3): repair/modding services (Reparatur/reparatie/Umbau/Tauschaktion), "
        "third-party/fake/Nachbau/Battletron controllers, silicone covers/stands/grips/straps/docks/batteries/empty boxes/"
        "spare parts, non-gaming appliances (AEG DualSense washer!), pickup-only ('Nur Abholung'), water damage, smashed shell, "
        "dead motherboard/no power with burn damage, per-piece bait prices ('ab 15€'), or listings already reserved/sold."
    ),
)
