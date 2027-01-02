#!/usr/bin/env python3
"""Pan-European Nikon 1 Deal Hunter profile (EU Customs Union Only, High-Recall)."""
from __future__ import annotations

import re

from common import ALL_PLATFORMS, FREE_PLATFORMS, HuntProfile, Listing, is_eu_listing


THRESHOLDS: dict[str, float] = {
    # Lenses & adapters
    "1 Nikkor VR 70-300mm": 350.0,
    "1 Nikkor VR 70-300mm (Broken / Parts)": 180.0,
    "1 Nikkor 32mm f/1.2": 325.0,
    "1 Nikkor 6.7-13mm / 10-100mm": 135.0,
    "1 Nikkor 18.5mm f/1.8": 125.0,
    "1 Nikkor 10mm f/2.8": 65.0,
    "1 Nikkor 10-30mm PD-Zoom": 50.0,
    "1 Nikkor VR 30-110mm": 50.0,
    "1 Nikkor 11-27.5mm": 45.0,
    "1 Nikkor 10-30mm (Cog-Fix / Spare)": 22.0,
    "Nikon FT1 Adapter": 95.0,
    # Bodies
    "Nikon 1 V3": 240.0,
    "Nikon 1 J5": 175.0,
    "Nikon 1 V2": 150.0,
    "Nikon 1 AW1": 115.0,
    "Nikon 1 V1 / J4 / S2": 70.0,
    # High-recall fixer kits & casual-seller catches
    "Dual-Lens Fixer Bundle": 75.0,
    "Camera + Lens Fixer Kit": 60.0,
    "Cheap Broken/Mystery Kit (Likely Cog!)": 45.0,
    "Nikon 1 J1 / J2 / J3 / S1 (Check Photos)": 45.0,
    "Generic Nikon 1 / Mystery Lot": 40.0,
}

DEFAULT_SHIPPING_EUR: dict[str, float] = {
    "kleinanzeigen": 5.49,
    "ebay": 6.00,
    "vinted": 5.50,
    "willhaben": 10.00,
    "subito": 12.00,
    "leboncoin": 12.00,
    "marktplaats": 10.00,
    "2dehands": 10.00,
}

BROKEN_RE = re.compile(
    r"\b("
    r"defekt\w*|defect\w*|broken|kaputt|bastler\w*|ersatzteil\w*|for\s+parts|parts\s+only|"
    r"spares|hs|hors\s+service|en\s+panne|panne|cassé\w*|non\s+funzionant\w*|rotto|guasto|"
    r"ricambi|kapot|voor\s+onderdelen|averiad\w*|roto|para\s+piezas|"
    r"blenden\w*|aperture\s*(error|gear|issue|broken)|"
    r"schwarze[ns]?\s+bild\w*|black\s+screen|zoom\s*error|objektivfehler|lens\s*error|fehler\w*"
    r")\b",
    re.IGNORECASE,
)

LENS_COG_DEFECT_RE = re.compile(
    r"("
    r"objektiv\w*\s*(ist\s+|wohl\s+|vermutlich\s+)?(defekt|kaputt|klemmt|hängt|fährt\s+nicht|reagiert\s+nicht)|"
    r"defekte[smrn]?\s+objektiv|blendenfehler|blendensteuerung|blende\s*(defekt|klemmt|hängt|zu|geschlossen)|"
    r"zahnrad|bild\s*(bleibt\s*)?(schwarz|dunkel)|schwarze[ns]?\s+bild(er)?|macht\s+(nur\s+)?schwarze|"
    r"zeigt\s+kein\s+bild|kein\s+bild|display\s*(bleibt\s*)?(schwarz|dunkel)|monitor\s*(bleibt\s*)?(schwarz|dunkel)|"
    r"black\s+screen|dunkle[s]?\s+bild\w*|zu\s+dunkel|fokussiert\s+nicht|stellt\s+nicht\s+scharf|unscharf|"
    r"klickt\s+nur|fehlermeldung|bitte\s+objektiv|objektiv\s+prüfen|"
    r"aperture\s*(error|gear|issue|broken|blade)|lens\s*(error|broken|faulty|defekt|stuck)|"
    r"zoom\s*(error|defekt|klemmt|hängt)|objectif\s*(hs|en\s+panne|cassé|défectueux)|"
    r"obiettivo\s*(rotto|guasto|difettoso)|lens\s+kapot|objectief\s+defect|"
    r"[ée]cran\s+noir|schermo\s+nero|zwart\s+beeld"
    r")",
    re.IGNORECASE,
)

EASY_BODY_FIX_RE = re.compile(
    r"("
    r"akkudeckel|batteriedeckel|batterieklappe|akkuklappe|speicherkartenklappe|"
    r"battery\s*(door|cover|latch|lid)|card\s*(door|cover)|trappe\s+batterie|sportello\s+batteria|batterijklep|"
    r"display\s*(defekt|gebrochen|riss|flackert)|bildschirm\s*(defekt|gebrochen|riss)|"
    r"lcd\s*(broken|cracked|defekt|flex)|screen\s*(cracked|broken)|[ée]cran\s*cass[ée]|schermo\s*rotto|scherm\s*kapot|"
    r"wahlrad|moduswahlrad|mode\s*dial|steuerrad|blitz\s*(klemmt|klappt\s+nicht|defekt)|flash\s*(stuck|broken)|"
    r"gummierung|rubber\s+grip|taste\s+klemmt|button\s+stuck|"
    r"ohne\s+akku|kein\s+akku|ohne\s+ladegerät|kein\s+ladegerät|no\s+battery|no\s+charger|"
    r"sans\s+batterie|senza\s+batteria|zonder\s+accu|"
    r"ungetestet|nicht\s+getestet|konnte\s+nicht\s+getestet|untested|non\s+test[ée]|non\s+testat[oa]|ongetest"
    r")",
    re.IGNORECASE,
)

WATER_DAMAGE_RE = re.compile(
    r"\b("
    r"wasserschaden|water\s*damage|d[ée]g[âa]t\w*\s+des\s+eaux|danno\s+da\s+acqua|"
    r"waterschade|undicht|leaking|korrosion|corrosion|oxid"
    r")\b",
    re.IGNORECASE,
)

DEAD_BODY_RE = re.compile(
    r"("
    r"geht\s+nicht\s+(mehr\s+)?an|lässt\s+sich\s+nicht\s+einschalten|startet\s+nicht|"
    r"doesn'?t\s+turn\s+on|won'?t\s+(power|turn)\s+on|no\s+power|dead\s+body|"
    r"ne\s+s'?allume\s+(plus|pas)|non\s+si\s+accende|gaat\s+niet\s+(meer\s+)?aan|"
    r"no\s+enciende|platine\s+defekt|mainboard|motherboard"
    r")",
    re.IGNORECASE,
)

HARD_NEVER_RE = re.compile(
    r"\b("
    r"leerkarton|karton\s+leer|ovp\s+leer|originalverpackung\s+leer|verpackung\s+leer|empty\s+box|box\s+only|"
    r"schutzfolie\w*|displayschutz\w*|panzerglas|screen\s*protector\w*|film\s+protect\w*|beschermfoli\w*|"
    r"prospekt|broschüre|brochure|katalog|ratgeber|guide\s+book|"
    r"dummy\s+battery|ep[\s-]*5[a-z]|akkufacheinsatz|power\s+connector|"
    r"flex\s+cable|ribbon\s+cable|gear\s+repair|ersatz[\s-]*zahnrad|"
    r"zubehör[\s-]*set|accessory\s*(set|kit)"
    r")\b",
    re.IGNORECASE,
)

PURE_JUNK_RE = re.compile(
    r"\b("
    r"t2[\s-]*adapter|m42[\s-]*adapter|c[\s-]*mount\s+adapter|eos[\s-]*adapter|md[\s-]*adapter|om[\s-]*adapter|"
    r"step[\s-]*up|step[\s-]*down|macro\s+ring|zwischenring|extension\s+tube|"
    r"lens\s+mount\s+ring|bayonet\s+mount\s+ring|"
    r"body\s*cap|rear\s*lens\s*cap|front\s*cap|lens\s*cap|bayonet\s*cap|cap\s+set|"
    r"gehäusedeckel|rückdeckel|objektivdeckel|frontdeckel|"
    r"bouchon|tappo|lensdop|bodydop|dopje|tapa\s+trasera|tapa\s+frontal"
    r")\b",
    re.IGNORECASE,
)

MANUAL_RE = re.compile(
    r"\b(anleitung|bedienungsanleitung|gebrauchsanweisung|handbuch|manual|manuale|handleiding|"
    r"mode\s+d'?emploi|notice\s+d'?utilisation)\b",
    re.IGNORECASE,
)

ACCESSORY_ONLY_RE = re.compile(
    r"\b("
    r"gegenlichtblende|streulichtblende|sonnenblende|lens\s*hood|pare[\s-]*soleil|paraluce|zonnekap|hb[\s-]*n10\d|"
    r"originalverpackung|karton|"
    r"kameragurt|trageriemen|tragegurt|umhängegurt|neck\s*strap|handgelenkschlaufe|courroie|tracolla|"
    r"ladegerät|ladeadapter|netzteil|charger|chargeur|caricabatterie|oplader|mh[\s-]*27|mh[\s-]*28|mh[\s-]*29|mh[\s-]*31|"
    r"ersatzakku|kamera[\s-]*akku|akkupack|battery\s+pack|batterie\s+pour|en[\s-]*el20a?|en[\s-]*el22|en[\s-]*el24|"
    r"kameratasche|schutzhülle|silikonhülle|ledertasche|bereitschaftstasche|camera\s+case|camera\s+bag|housse|étui|custodia|cb[\s-]*n\d+|"
    r"fernbedienung|remote\s+control|ml[\s-]*l3|usb[\s-]*kabel|datenkabel|av[\s-]*kabel|speicherkarte|"
    r"blitzgerät|aufsteckblitz|speedlight|sb[\s-]*n5|sb[\s-]*n7|gp[\s-]*n100|gr[\s-]*n1010|gr[\s-]*n2000|gr[\s-]*n2100|"
    r"\d+[.,]?\d*\s*mm[\s-]*filter|uv[\s-]*filter|polfilter|nd[\s-]*filter|schutzfilter|filterset"
    r")\b",
    re.IGNORECASE,
)

SOFT_ACCESSORY_START_RE = re.compile(
    r"^\s*(akku|battery|batterie|ladegerät|charger|tasche|bag|case|hülle|filter|stativ|tripod|"
    r"grip|handgriff|kabel|cable|deckel|cap|gurt|strap|anleitung|bedienungsanleitung|gebrauchsanweisung|"
    r"manual|handbuch|handleiding|karton|ovp|beschermfoli\w*|schutzfoli\w*|"
    r"gegenlichtblende|sonnenblende|blitz|speedlight|fernbedienung|speicherkarte)\b",
    re.IGNORECASE,
)

CAMERA_OR_LENS_NOUN_RE = re.compile(
    r"\b("
    r"kamera|systemkamera|digitalkamera|fotokamera|camera|systeemcamera|fotocamera|"
    r"gehäuse|body|objektiv\w*|objectief|objectif|obiettivo|lens|lenzen|"
    r"10\s*[-–]\s*30|30\s*[-–]\s*110|11\s*[-–]\s*27[.,]5|18[.,]5|6[.,]7\s*[-–]\s*13|10\s*[-–]\s*100|70\s*[-–]\s*300(?:c|cx)?|32\s*mm"
    r")\b",
    re.IGNORECASE,
)

WANTED_AD_RE = re.compile(
    r"^\s*(su+che|gesucht|kaufe|wtb|wanted|gezocht|ik\s+zoek|cherche|recherche|cerco|busco)\b|\b(su+che\s+nikon|gesucht|kein\s+verkauf)\b",
    re.IGNORECASE,
)

NON_NIKON1_JUNK_RE = re.compile(
    r"\b("
    r"af-s|af-p|af-d|ai-s|nikkor\s*z|z\s*mount|z50|z30|zfc|z5|z6|z7|z8|z9|"
    r"cool\s*pix|d40|d50|d60|d70|d80|d90|d200|d300|d500|d600|d610|d700|d750|d800|d810|d850|"
    r"d3000|d3100|d3200|d3300|d3400|d3500|d5000|d5100|d5200|d5300|d5500|d5600|"
    r"d7000|d7100|d7200|d7500|nikon\s+f[2-6m]\b|nikon\s+f100|nikon\s+fe\d*|nikon\s+fa\b|nikon\s+fg|nikon\s+em\b|"
    r"analog\w*\s+foto|canon|konica|olympus|lumix|panasonic|fujifilm|sony\s+alpha|pentax|"
    r"minolta|tamron|sigma\s+for|tokina|godox"
    r")\b",
    re.IGNORECASE,
)

NIKON1_SIGNAL_RE = re.compile(
    r"("
    r"\b1\s*nikkor\b|\bnikkor\s*1(?!\s*[.,]\s*\d)\b|\bnikon\s*1(?!\s*[.,]\s*\d)\b|\bcx[\s-]*mount\b|"
    r"\bnikon\s*ft[\s-]*1\b|\bft[\s-]*1\b.{0,20}\b(adapter|mount|nikon|bajonett)\b|"
    r"\bnikon\b.{0,30}\b(v1|v2|v3|j1|j2|j3|j4|j5|s1|s2|aw1)\b|"
    r"\b(v1|v2|v3|j1|j2|j3|j4|j5|s1|s2|aw1)\b.{0,25}\bnikon\b|"
    r"\b1\s*(v1|v2|v3|j1|j2|j3|j4|j5|s1|s2|aw1)\b|"
    r"\b(10\s*[-–]\s*30|30\s*[-–]\s*110|18[.,]5|6[.,]7\s*[-–]\s*13|10\s*[-–]\s*100|11\s*[-–]\s*27[.,]5)(?:\s*mm)?\b"
    r")",
    re.IGNORECASE,
)

COMPAT_CLAUSE_RE = re.compile(
    r"\b("
    r"(?:for|für|fur|pour|per|voor|para)\s+(?:alle\s+|die\s+modelle\s+)?(?:nikon|1\s*nikkor|cx|systemkamera|kamera|camera|fotocamera|j[1-5]|v[1-3]|s[12]|aw1)"
    r"|compatib\w*|passend(?:\s+für)?|suitable(?:\s+for)?|\bfits\b"
    r").*$",
    re.IGNORECASE,
)

MODEL_SPAM_RE = re.compile(
    r"(\b(j[1-5]|v[1-3]|s[12]|aw1)\b[\s,/&+-]*){3,}",
    re.IGNORECASE,
)


def _strip_compatibility_spam(title: str) -> str:
    cleaned = COMPAT_CLAUSE_RE.sub("", title)
    cleaned = MODEL_SPAM_RE.sub("", cleaned)
    return cleaned.strip()


def _is_accessory_only_title(title: str, subject_title: str) -> tuple[bool, str]:
    t_low = title.lower()
    s_low = subject_title.lower()
    has_real_cam_or_lens = bool(CAMERA_OR_LENS_NOUN_RE.search(s_low))

    if HARD_NEVER_RE.search(title):
        return True, "empty box / protector / accessory set / part"

    if SOFT_ACCESSORY_START_RE.search(title) and not re.search(r"\bft[\s-]*1\b", t_low):
        if re.match(r"^\s*(handbuch|anleitung|bedienungsanleitung|gebrauchsanweisung|manual|handleiding|beschermfoli|schutzfoli)", t_low):
            return True, "manual/book/protector"
        if not (re.search(r"(\+|\bmit\b)", t_low) and has_real_cam_or_lens):
            return True, "starts with accessory keyword"

    if MANUAL_RE.search(title):
        bundled_with_manual = bool(
            has_real_cam_or_lens
            and re.search(r"\b(mit|inkl\.?|with|\+|und|&)\b.{0,30}\b(anleitung|bedienungsanleitung|handbuch|manual)\b", t_low)
        )
        if not bundled_with_manual:
            return True, "standalone manual/book"

    if PURE_JUNK_RE.search(title) and not has_real_cam_or_lens:
        return True, "standalone cap/3rd-party adapter"

    if ACCESSORY_ONLY_RE.search(s_low):
        is_included_extra = bool(
            re.search(r"\b(mit|inkl\.?|with|avec|met)\b.{0,35}(" + ACCESSORY_ONLY_RE.pattern + r")", s_low, re.I)
        )
        if not has_real_cam_or_lens and not is_included_extra:
            return True, "standalone accessory (charger/bag/battery/filter/strap)"

    return False, ""


def classify_nikon(item: Listing, *, min_price: float = 5.0) -> tuple[bool, str]:
    ok_eu, eu_reason = is_eu_listing(item)
    if not ok_eu:
        item.reject_reason = eu_reason
        return False, eu_reason

    title = item.title or ""
    text = f"{title} {item.description}".strip()
    title_low = title.lower()
    low = text.lower()

    if NON_NIKON1_JUNK_RE.search(title) and not re.search(r"\b(nikon\s*1(?!\s*[.,]\s*\d)|1\s*nikkor|ft[\s-]*1)\b", title, re.I):
        item.reject_reason = "non-Nikon-1 mount/camera"
        return False, item.reject_reason
    if not NIKON1_SIGNAL_RE.search(text):
        item.reject_reason = "no Nikon 1 signal"
        return False, item.reject_reason

    if WANTED_AD_RE.search(title):
        item.reject_reason = "wanted/WTB ad"
        return False, item.reject_reason

    subject_title = _strip_compatibility_spam(title)
    subject_low = subject_title.lower()

    is_acc, acc_reason = _is_accessory_only_title(title, subject_title)
    if is_acc:
        item.reject_reason = acc_reason
        return False, acc_reason

    is_broken = bool(BROKEN_RE.search(text))
    is_lens_defect = bool(LENS_COG_DEFECT_RE.search(text))
    is_easy_body_fix = bool(EASY_BODY_FIX_RE.search(text))
    is_water_damaged = bool(WATER_DAMAGE_RE.search(text))
    is_dead_body = bool(DEAD_BODY_RE.search(text))

    is_lens_headline = bool(
        re.match(
            r"^\s*(objektiv|obiettivo|objectif|objectief|objetivo|lens|1\s*nikkor|nikkor\s*1|"
            r"meike|7artisans|ttartisan|samyang|kamlan|fujian|fisheye|fischauge)\b",
            title_low,
        )
    )
    lens_headline_has_bundle = is_lens_headline and bool(
        re.search(r"(\+|\bmit\b|\bund\b|\bwith\b|\bkamera\b|\bcamera\b|\bgehäuse\b|\bbody\b|\bkit\b|\bset\b)", subject_low)
    )

    has_70_300 = bool(re.search(r"\b70\s*[-–]\s*300(?:c|cx|\s*mm)?\b", low))
    has_32 = bool(re.search(r"\b32(?:\s*mm)\b", low) and re.search(r"(1[.,]2|nikkor|nikon\s*1)", low))
    has_6_7_13 = bool(re.search(r"\b6[.,]7\s*[-–]\s*13(?:\s*mm)?\b", low))
    has_10_100 = bool(re.search(r"\b10\s*[-–]\s*100(?:\s*mm)?\b", low))
    has_18_5 = bool(re.search(r"\b18[.,]5(?:\s*mm)?\b", low))
    has_10_prime = bool(re.search(r"\b10(?:\s*mm)\b", low) and re.search(r"(2[.,]8|pancake|festbrennweite|prime)", low))
    has_30_110 = bool(re.search(r"\b30\s*[-–]\s*110(?:\s*mm)?\b", low))
    has_11_27_5 = bool(re.search(r"\b11\s*[-–]\s*27[.,]5(?:\s*mm)?\b", low))
    has_10_30 = bool(re.search(r"\b10\s*[-–]\s*30(?:\s*mm)?\b", low))
    has_pd_zoom = bool(
        has_10_30 and re.search(r"(pd[\s-]*zoom|\bpd\b|power\s*drive|motoriz|vr\s*pd)", low)
    )
    has_manual_10_30 = has_10_30 and not has_pd_zoom
    has_ft1 = bool(re.search(r"\bft[\s-]*1\b", subject_low) and re.search(r"(nikon|nikkor|adapter|mount|bajonett|cx)", low))

    body_text = "" if (is_lens_headline and not lens_headline_has_bundle) else subject_low
    has_v3 = bool(re.search(r"\b(nikon\s*1\s*v3|1\s*v3|\bv3\b)", body_text))
    has_v2 = bool(re.search(r"\b(nikon\s*1\s*v2|1\s*v2|\bv2\b)", body_text))
    has_j5 = bool(re.search(r"\b(nikon\s*1\s*j5|1\s*j5|\bj5\b)", body_text))
    has_aw1 = bool(re.search(r"\b(nikon\s*1\s*aw1|1\s*aw1|\baw1\b)", body_text))
    has_mid_body = bool(re.search(r"\b(nikon\s*1\s*(v1|j4|s2)|1\s*(v1|j4|s2)|\b(v1|j4|s2)\b)", body_text))
    has_low_body = bool(re.search(r"\b(nikon\s*1\s*(j1|j2|j3|s1)|1\s*(j1|j2|j3|s1)|\b(j1|j2|j3|s1)\b)", body_text))
    has_generic_body = bool(
        not (has_v3 or has_v2 or has_j5 or has_aw1 or has_mid_body or has_low_body)
        and re.search(r"\bnikon\s*1(?!\s*[.,]\s*\d)\b", body_text)
        and re.search(r"\b(kamera|systemkamera|digitalkamera|camera|gehäuse|body|kit|set|defekt|bastler)\b", low)
    )
    has_any_body = has_v3 or has_v2 or has_j5 or has_aw1 or has_mid_body or has_low_body or has_generic_body

    explicit_no_lens = bool(re.search(r"\b(ohne|zonder|without|sans|senza)\s+(objektiv\w*|lens|objectief|objectif|obiettivo)\b", low))
    has_valuable_lens = (
        has_70_300 or has_32 or has_6_7_13 or has_10_100 or has_18_5 or has_10_prime
        or has_30_110 or has_pd_zoom or has_ft1
    )
    has_any_lens = has_valuable_lens or has_11_27_5 or has_10_30 or (
        not explicit_no_lens
        and bool(re.search(r"\b(objektiv\w*|obiettiv\w*|objectif\w*|objectie\w*|lens|lenzen|kit|set)\b", low))
    )

    is_mystery_broken_body = is_broken and has_any_body and not is_lens_defect and not is_easy_body_fix

    matched: list[tuple[str, float]] = []
    if has_70_300:
        if is_broken or is_lens_defect:
            matched.append(("1 Nikkor VR 70-300mm (Broken / Parts)", THRESHOLDS["1 Nikkor VR 70-300mm (Broken / Parts)"]))
        else:
            matched.append(("1 Nikkor VR 70-300mm", THRESHOLDS["1 Nikkor VR 70-300mm"]))
    if has_32:
        matched.append(("1 Nikkor 32mm f/1.2", THRESHOLDS["1 Nikkor 32mm f/1.2"]))
    if has_6_7_13 or has_10_100:
        matched.append(("1 Nikkor 6.7-13mm / 10-100mm", THRESHOLDS["1 Nikkor 6.7-13mm / 10-100mm"]))
    if has_18_5:
        matched.append(("1 Nikkor 18.5mm f/1.8", THRESHOLDS["1 Nikkor 18.5mm f/1.8"]))
    if has_10_prime:
        matched.append(("1 Nikkor 10mm f/2.8", THRESHOLDS["1 Nikkor 10mm f/2.8"]))
    if has_pd_zoom:
        matched.append(("1 Nikkor 10-30mm PD-Zoom", THRESHOLDS["1 Nikkor 10-30mm PD-Zoom"]))
    if has_30_110:
        matched.append(("1 Nikkor VR 30-110mm", THRESHOLDS["1 Nikkor VR 30-110mm"]))
    if has_11_27_5:
        matched.append(("1 Nikkor 11-27.5mm", THRESHOLDS["1 Nikkor 11-27.5mm"]))
    if has_ft1:
        matched.append(("Nikon FT1 Adapter", THRESHOLDS["Nikon FT1 Adapter"]))

    body_mult = 1.0
    if is_water_damaged:
        body_mult = 0.25
    elif is_dead_body:
        body_mult = 0.35
    elif is_easy_body_fix and not is_lens_defect:
        body_mult = 0.80
    elif is_mystery_broken_body:
        body_mult = 0.70

    if has_v3:
        matched.append(("Nikon 1 V3", round(THRESHOLDS["Nikon 1 V3"] * body_mult, 2)))
    if has_j5:
        matched.append(("Nikon 1 J5", round(THRESHOLDS["Nikon 1 J5"] * body_mult, 2)))
    if has_v2:
        matched.append(("Nikon 1 V2", round(THRESHOLDS["Nikon 1 V2"] * body_mult, 2)))
    if has_aw1:
        matched.append(("Nikon 1 AW1", round(THRESHOLDS["Nikon 1 AW1"] * body_mult, 2)))
    if has_mid_body and not (has_v3 or has_v2 or has_j5 or has_aw1):
        matched.append(("Nikon 1 V1 / J4 / S2", round(THRESHOLDS["Nikon 1 V1 / J4 / S2"] * body_mult, 2)))

    if has_low_body and matched and not (has_v3 or has_v2 or has_j5 or has_aw1 or has_mid_body):
        matched.append(("J1/J2/J3/S1 Body", round(22.0 * body_mult, 2)))

    if has_10_30 and has_30_110 and has_any_body:
        if not matched or (len(matched) <= 2 and any(m[0] == "1 Nikkor VR 30-110mm" for m in matched)):
            matched = [("Dual-Lens Fixer Bundle", THRESHOLDS["Dual-Lens Fixer Bundle"])]

    if not matched:
        if has_any_body and has_any_lens:
            if is_dead_body or is_water_damaged:
                matched.append(("Cheap Broken/Mystery Kit (Likely Cog!)", 30.0))
            elif is_broken or is_lens_defect:
                matched.append(("Cheap Broken/Mystery Kit (Likely Cog!)", THRESHOLDS["Cheap Broken/Mystery Kit (Likely Cog!)"]))
            else:
                matched.append(("Camera + Lens Fixer Kit", THRESHOLDS["Camera + Lens Fixer Kit"]))
        elif has_low_body:
            if is_dead_body or is_water_damaged:
                matched.append(("Cheap Broken/Mystery Kit (Likely Cog!)", 25.0))
            elif is_broken or is_lens_defect:
                matched.append(("Cheap Broken/Mystery Kit (Likely Cog!)", THRESHOLDS["Cheap Broken/Mystery Kit (Likely Cog!)"]))
            else:
                matched.append(("Nikon 1 J1 / J2 / J3 / S1 (Check Photos)", THRESHOLDS["Nikon 1 J1 / J2 / J3 / S1 (Check Photos)"]))
        elif has_generic_body:
            limit = 25.0 if (is_dead_body or is_water_damaged) else THRESHOLDS["Generic Nikon 1 / Mystery Lot"]
            matched.append(("Generic Nikon 1 / Mystery Lot", limit))
        elif has_manual_10_30:
            matched.append(("1 Nikkor 10-30mm (Cog-Fix / Spare)", THRESHOLDS["1 Nikkor 10-30mm (Cog-Fix / Spare)"]))

    if not matched:
        item.reject_reason = "not a target Nikon 1 item"
        return False, item.reject_reason

    if len(matched) == 1:
        category, threshold = matched[0]
    else:
        names = [m[0].replace("1 Nikkor ", "").replace("Nikon 1 ", "") for m in matched]
        category = "Bundle: " + " + ".join(names)
        threshold = round(sum(m[1] for m in matched) * 0.92, 2)

    item.matched_category = category
    item.threshold_eur = threshold

    if item.price_eur is None or item.price_eur < min_price:
        item.is_make_offer = True
        if item.price_eur == 0.0 and re.search(r"\b(verschenken|gratis|kostenlos|free)\b", f"{item.raw_price} {title}", re.I):
            item.notes.append("🎁 FREE / ZU VERSCHENKEN!")
        elif item.price_eur is not None and item.price_eur > 0:
            item.notes.append(f"placeholder €{item.price_eur:.0f} (check text)")
        item.reject_reason = "make-an-offer / VB / Bieden / placeholder"
        return False, item.reject_reason

    if item.shipping_eur is not None:
        total = item.price_eur + item.shipping_eur
        item.shipping_estimated = False
    else:
        est = DEFAULT_SHIPPING_EUR.get(item.platform, 8.0)
        item.shipping_eur = est
        total = item.price_eur + est
        item.shipping_estimated = True
    item.total_eur = round(total, 2)

    if is_lens_defect:
        item.notes.append("⚙️ COG-FIX LIKELY!")
        item.is_fixer_pick = True
    elif is_broken and (has_any_body or has_manual_10_30 or has_30_110 or has_10_100 or has_70_300):
        item.notes.append("⚙️ fixer/broken (check if lens cog!)")
        item.is_fixer_pick = True
    elif is_easy_body_fix and has_any_body:
        item.notes.append("🔧 easy fix / untested")
        item.is_fixer_pick = True

    if is_dead_body:
        item.notes.append("⚠️ seller says no power")
    if is_water_damaged:
        item.notes.append("⚠️ water mention")
    if item.shipping_estimated:
        item.notes.append(f"est. ship €{item.shipping_eur:.0f}")

    item.discount_pct = round(((threshold - item.total_eur) / threshold) * 100.0, 1) if threshold > 0 else 0.0

    if item.total_eur > threshold:
        item.reject_reason = f"over threshold (€{item.total_eur:.0f} > €{threshold:.0f} for {category})"
        return False, item.reject_reason

    return True, ""


def _build_ebay_jobs() -> dict[str, list[tuple[str, str, str, dict[str, str]]]]:
    domains = [
        ("ebay.de", "DE"),
        ("ebay.fr", "FR"),
        ("ebay.it", "IT"),
        ("ebay.nl", "NL"),
        ("ebay.es", "ES"),
    ]
    all_queries = ["1 Nikkor", "Nikon 1 V2", "Nikon 1 V3", "Nikon 1 J5", "Nikon 1 AW1", "Nikon FT1"]

    full_jobs: list[tuple[str, str, str, dict[str, str]]] = []
    for dom, cc in domains:
        for q in all_queries:
            full_jobs.append((dom, cc, q, {}))
    for dom, cc, q_def in (
        ("ebay.de", "DE", "Nikon 1"),
        ("ebay.fr", "FR", "Nikon 1"),
        ("ebay.it", "IT", "Nikon 1"),
    ):
        full_jobs.append((dom, cc, q_def, {"LH_ItemCondition": "7000"}))
    full_jobs.append(("ebay.de", "DE", "Nikon (J1,J2,J3,S1,V1) defekt", {}))
    full_jobs.append(("ebay.de", "DE", "Nikon 1", {"LH_Auction": "1", "_sop": "1"}))

    compact_jobs: list[tuple[str, str, str, dict[str, str]]] = []
    for dom, cc in domains:
        compact_jobs.append((dom, cc, "1 Nikkor", {}))
    for q in all_queries[1:]:
        compact_jobs.append(("ebay.de", "DE", q, {}))
    compact_jobs.append(("ebay.de", "DE", "Nikon 1", {"LH_ItemCondition": "7000"}))
    compact_jobs.append(("ebay.de", "DE", "Nikon (J1,J2,J3,S1,V1) defekt", {}))
    compact_jobs.append(("ebay.de", "DE", "Nikon 1", {"LH_Auction": "1", "_sop": "1"}))

    return {"compact": compact_jobs, "full": full_jobs}


PROFILE = HuntProfile(
    name="nikon",
    title="Nikon 1 EU Deal Report",
    description="Pan-European Nikon 1 camera, lens & fixer-kit sniper (EU customs union only)",
    data_dir_name="nikon-deals",
    default_platforms=[*ALL_PLATFORMS, "ebay_email"],
    free_platforms=[*FREE_PLATFORMS, "ebay_email"],
    classify=classify_nikon,
    kleinanzeigen_queries=[
        (q, 350)
        for q in (
            "Nikon 1",
            "Nikon 1 defekt",
            "Nikon J1",
            "Nikon J2",
            "Nikon J3",
            "Nikon J4",
            "Nikon J5",
            "Nikon S1",
            "Nikon S2",
            "Nikon V1",
            "Nikon V2",
            "Nikon V3",
            "Nikon AW1",
            "Nikon FT1",
            "Nikon 10-30",
            "Nikkor 30-110",
            "Nikkor 18,5",
            "Nikkor 11-27",
            "Nikon Systemkamera defekt",
        )
    ] + [("Nikkor 70-300", 360)],
    kleinanzeigen_min_price=0,
    willhaben_queries=[
        "Nikon 1",
        "Nikon 1 defekt",
        "Nikon J1",
        "Nikon J2",
        "Nikon J3",
        "Nikon S1",
        "Nikon V1",
        "1 Nikkor",
        "Nikon FT1",
        "Nikkor 30-110",
        "Nikkor 70-300",
        "Nikon 10-30",
    ],
    adevinta_queries=[
        "Nikon 1",
        "Nikon J1",
        "Nikon J2",
        "Nikon J3",
        "Nikon S1",
        "Nikon V1",
        "1 Nikkor",
        "Nikon FT1",
        "Nikkor 30-110",
        "Nikkor 70-300",
        "Nikon 10-30",
    ],
    vinted_queries=["Nikon 1", "Nikon J1", "Nikon J2", "Nikon J3", "Nikon S1", "1 Nikkor"],
    vinted_apify_queries=["Nikon 1", "Nikkor"],
    ebay_jobs=_build_ebay_jobs(),
    subito_urls=[
        "https://www.subito.it/annunci-italia/vendita/fotografia/?q=Nikon+1",
        "https://www.subito.it/annunci-italia/vendita/fotografia/?q=Nikkor+1",
    ],
    leboncoin_urls=[
        "https://www.leboncoin.fr/recherche?text=Nikon%201&sort=time",
        "https://www.leboncoin.fr/recherche?text=1%20Nikkor&sort=time",
    ],
    min_drop_eur=3.0,
    show_fixer_section=True,
    show_near_misses=True,
    near_miss_factor=1.45,
    show_make_offers=True,
    ntfy_title=lambda deals: f"Nikon 1 Deals: {len(deals)} new EU bargain(s)!",
    ntfy_tags="camera,moneybag",
    ntfy_priority=lambda deals: "high" if any(d.total_eur <= 35 for d in deals[:8]) else "default",
    rank_score=lambda d: d.discount_pct + (15.0 if d.is_fixer_pick else 0.0) + (12.0 if d.price_drop_eur > 0 else 0.0),
    debug_ignore_reasons={"no Nikon 1 signal", "non-Nikon-1 mount/camera"},
    ai_context=(
        "Buyer hunts Nikon 1 CX-mount cameras, 1 Nikkor lenses, FT1 adapters, and cheap 'broken' kits across EU. "
        "HIGH VALUE: Kits with 'black screen / dark photo / aperture error / Objektiv defekt' are almost always the €1 plastic "
        "aperture cog defect inside the 10-30mm lens (easy fix!). Rare primes and zooms (70-300mm, 32mm f/1.2, 18.5mm f/1.8, "
        "10mm f/2.8, 6.7-13mm, 30-110mm, PD-Zoom, FT1) and V2/V3/J5/AW1 bodies are especially valuable. "
        "INSTANT REJECT (confirmed=false, score 1-3): standalone bags/chargers/batteries/straps/caps/manuals/empty boxes, "
        "wrong mounts (F-mount DSLR / Z-mount / Coolpix), dead water-damaged bodies, wanted ads, or reserved/sold listings."
    ),
)
