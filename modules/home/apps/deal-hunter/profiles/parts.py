#!/usr/bin/env python3
"""
High-Precision EU Sniper for:
  - DDR4 & DDR5 SO-DIMM laptop/iMac RAM (incl. OEM labels, JEDEC PC4/PC5 & flat-price bulk lots)
  - 32GB/64GB DDR4 ECC RDIMM server pulls & bulk lots
  - M.2 NVMe SSDs (OEM pulls, 2230 handheld premium, 256GB-2TB) & Enterprise PLP SSDs
  - Harvestable 1L Mini PCs (esp. PCIe-slot M720q/M920q), broken business laptops & dead gaming laptops
"""
from __future__ import annotations

import re

from common import FREE_PLATFORMS, HuntProfile, Listing, is_eu_listing


THRESHOLDS: dict[str, float] = {
    # DDR4 SO-DIMM
    "64GB DDR4 SO-DIMM (2x32GB)": 115.0,
    "32GB DDR4 SO-DIMM (1x32GB / 2x16GB)": 65.0,
    "16GB DDR4 SO-DIMM (or 2x8GB)": 35.0,
    "8GB DDR4 SO-DIMM (single stick)": 17.0,
    # DDR5 SO-DIMM
    "64GB DDR5 SO-DIMM (2x32GB)": 125.0,
    "32GB DDR5 SO-DIMM (1x32GB / 2x16GB)": 68.0,
    "16GB DDR5 SO-DIMM (single stick)": 34.0,
    "16GB DDR5 SO-DIMM (2x8GB kit)": 26.0,
    # Enterprise DDR4 ECC RDIMM
    "64GB DDR4 ECC RDIMM": 58.0,
    "32GB DDR4 ECC RDIMM": 28.0,
    # M.2 2230 NVMe (Steam Deck / ROG Ally / Surface premium)
    "2TB M.2 2230 NVMe SSD": 115.0,
    "1TB M.2 2230 NVMe SSD": 62.0,
    "512GB M.2 2230 NVMe SSD": 36.0,
    "256GB M.2 2230 NVMe SSD": 20.0,
    # Standard M.2 2280 NVMe
    "2TB M.2 NVMe SSD": 92.0,
    "1TB M.2 NVMe SSD": 48.0,
    "512GB M.2 NVMe SSD": 30.0,
    "256GB M.2 NVMe SSD": 18.5,
    # Enterprise PLP SSDs
    "7.68TB Enterprise PLP SSD": 310.0,
    "3.84TB Enterprise PLP SSD": 165.0,
    "1.92TB Enterprise PLP SSD": 95.0,
    "960GB Enterprise PLP SSD": 52.0,
    "480GB Enterprise PLP SSD": 28.0,
    # Harvestable 1L Mini PCs
    "Mini PC PCIe-Slot Steal (M720q/M920q/P330)": 82.0,
    "Mini PC PCIe-Slot Barebone (M720q/M920q/P330)": 58.0,
    "1L Business Mini PC (DDR4+NVMe Harvest / Flip)": 56.0,
    # Harvestable Gaming Laptops
    "Broken Gaming Laptop (16GB+/NVMe Harvest!)": 85.0,
    "Broken Gaming Laptop (RAM+NVMe+Parts Harvest)": 65.0,
    # Harvestable Business Laptops
    "Broken High-RAM Business Laptop (16GB+ Harvest!)": 58.0,
    "Broken Business Laptop (DDR4+NVMe Harvest)": 42.0,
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
    "subito": 10.00,
    "leboncoin": 10.00,
}

SHIPPING_HOST_EUR: dict[str, float] = {
    "kleinanzeigen": 5.49,
    "willhaben": 12.00,
    "marktplaats": 12.00,
    "2dehands": 12.00,
    "vinted": 6.50,
    "ebay": 6.99,
    "subito": 14.00,
    "leboncoin": 14.00,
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

# Bait "ab 15 €" / per-unit / multi-capacity menu ads
BAIT_MENU_RE = re.compile(
    r"("
    r"\bab\s+\d+\s*€|\bje\s+\d+\s*€|\bjeweils\s+\d+\s*€|"
    r"\b(?:pro|je)\s+(?:st[üu]ck|riegel|modul|stick|ssd|festplatte)\b|\bst[üu]ckpreis\b|"
    r"\bpreis\s+(?:pro|je|gilt\s+f[üu]r\s+(?:1|ein\w*)|f[üu]r\s+(?:1|ein\w*))\b|"
    r"\bper\s+stuk\b|\bprijs\s+per\s+stuk\b|\bpar\s+pi[èe]ce\b|\bverschiedene\b|\bauswahl\b|"
    r"\b\d+\s*gb\s*/\s*\d+\s*gb\b|\b\d{3}\s*[-–/]\s*\d{3}\s*gb\b|"
    r"\b(?:4|8|16|32|64)\s*/\s*(?:8|16|32|64)(?:\s*/\s*(?:16|32|64))?\s*gb\b|"
    r"\b(?:128|256|512)\s*/\s*(?:256|512|1000|1024)\s*gb\b|"
    r"\bsata\b.*\bnvme\b|\bnvme\b.*\bsata\b"
    r")",
    re.IGNORECASE,
)

SSD_BRAND_RE = re.compile(
    r"\b(samsung|crucial|sandisk|kingston|kioxia|toshiba|wd|western\s+digital|"
    r"sk\s*hynix|hynix|micron|intel|solidigm|sabrent|lexar|corsair|patriot|adata|transcend|verbatim)\b",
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
    r"zonder\s*(ssd|hdd|ram|geheugen|opslag)|"
    r"sans\s*(ssd|hdd|ram|m[ée]moire|disque)|"
    r"ausgeschlachtet|ohne\s+innenleben|barebone|leergehäuse|alles\s+außer|"
    r"wasserschaden|flüssigkeit\w*|kaffee|bier|cola|water\s*damage|liquid\s*damage|"
    r"waterschade|vochtschade|d[ée]g[âa]t\w*\s+des\s+eaux|korrosion|"
    r"brandschaden|kurzschluss|short\s*circuit"
    r")\b",
    re.IGNORECASE,
)

WATER_OR_FIRE_RE = re.compile(
    r"\b(wasserschaden|flüssigkeit\w*|water\s*damage|liquid\s*damage|waterschade|vochtschade|"
    r"d[ée]g[âa]t\w*\s+des\s+eaux|korrosion|brandschaden|kurzschluss|short\s*circuit)\b",
    re.IGNORECASE,
)

# Strip whole-system accessory/defect clauses before testing loose-part filters
SYSTEM_ACCESSORY_PHRASE_RE = re.compile(
    r"("
    r"\b(?:ohne|kein\w*|zonder|without|no|sans|mit|inkl\.?|met|with|\+)\s+"
    r"(?:original\w*\s+|neu\w*\s+|beleuchtet\w*\s+|deutsch\w*\s+)?"
    r"(?:netzteil|ladegerät|charger|lader|voeding|adapter|akku|batterie|battery|"
    r"tastatur|keyboard|ovp|karton|tasche|hülle|docking\w*|vesa\w*|halterung)\b|"
    r"\b(?:akku|batterie|battery|tastatur|keyboard)\s+(?:defekt\w*|tot|schwach|kaputt|fehlt|klemmt)\b"
    r")",
    re.IGNORECASE,
)

COMPAT_OR_PULL_CLAUSE_RE = re.compile(
    r"\b(?:für|fuer|for|voor|pour|aus|from|uit|passend(?:\s+für)?|compatib\w*|gezogen\s+aus|pulled\s+from)\b.*$",
    re.IGNORECASE,
)

# Intentionally omits leading \b on compound-prone German/Dutch roots (Ersatznetzteil, Koelventilator, Montagehalterung)
LOOSE_PART_ANYWHERE_RE = re.compile(
    r"("
    r"\blautsprecher\b|\bspeaker\b|l[üu]fter|k[üu]hler|ventilator|koeler|\bheatsink\b|k[üu]hlk[öo]rper|"
    r"bodenplatte|unterschale|unterseite|\bbottom\s*case\b|\bpalmrest\b|\bbezel\b|displaydeckel|geh[äa]useteil|behuizing|"
    r"blickschutz\w*|schutzfoli\w*|panzerglas|\btouchpad\b|\btrackpad\b|"
    r"docking\w*|\busb[\s-]*c\s*dock\b|netzteil|ladeger[äa]t|\bcharger\b|\bvoeding\b|\boplader\b|"
    r"\bmainboard\b|\bmotherboard\b|\bsystemboard\b|\bplatine\b|flexkabel|flachbandkabel|\bdc[\s-]*jack\b|"
    r"ersatzteil\w*|ersatzspender|ersatzteiletr[äa]ger|schlachtfest|teiletr[äa]ger|\bonderdelen\b|"
    r"\bcaddy\b|einbaurahmen|\bscharnier\b|\bhinge\b|leerkarton|\bkarton\b|\bovp\b|\btasche\b|\bh[üu]lle\b|"
    r"\bvesa\b|halterung|muurbeugel|\bbeugel\b|ophangsysteem|\bmount\b|\bbracket\b|standfu[ßs]|standaard|"
    r"\briser\b|\bkaart\b|\bfru\s+[0-9a-z]{5,}\b|slotblende|\bbaffle\b|\bantenne\b|\bantenna\b|"
    r"\bakku\b|\bbatterie\b|\bbattery\b|\btastatur\b|\bkeyboard\b|\btoetsenbord\b|"
    r"\bdisplay\s+(?:f[üu]r|14|15|13|16|17|fullhd|fhd|hd|ips|led|panel|lcd)\b|\bscherm\s+voor\b"
    r")",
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

GAMING_ANCIENT_RE = re.compile(
    r"\b(ddr3|ddr3l|pc3|gtx\s*(?:7\d0|8\d0|9\d0)m?|i[357][\s-]*[2-7]\d{3}[a-z]?)\b",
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

PCIE_TINY_RE = re.compile(
    r"\b("
    r"thinkcentre\s*(?:m720q|m920q|m920x|p330\s*tiny|p340\s*tiny)|"
    r"m720q|m920q|m920x|p330\s*tiny|p340\s*tiny"
    r")\b",
    re.IGNORECASE,
)

OTHER_MINI_PC_RE = re.compile(
    r"\b("
    r"thinkcentre\s*(?:m710q|m910q|m75q|m70q|m80q|m90q)|m710q|m910q|m75q|"
    r"(?:prodesk|elitedesk)\s*(?:400|600|705|800)\s*g[3-6]\s*(?:mini|dm)|"
    r"optiplex\s*(?:3050|3060|3070|3080|3090|5060|5070|5080|7050|7060|7070|7080)\s*(?:micro|mff)|"
    r"esprimo\s*q(?:556|558|956|958)|"
    r"intel\s*nuc\s*(?:[6-9]|1[0-2])\b|nuc(?:[6-9]|1[0-2])[a-z]{2,}"
    r")\b",
    re.IGNORECASE,
)

GAMING_LAPTOP_RE = re.compile(
    r"\b("
    r"(?:acer\s*)?nitro\s*5|an51[57]|"
    r"(?:lenovo\s*)?legion\s*[57]|ideapad\s*gaming\s*3|"
    r"(?:asus\s*)?tuf\s*(?:gaming|dash)|fx50[56]|fa50[67]|"
    r"(?:asus\s*)?rog\s*(?:strix|zephyrus)|g51[23]|g531|g713|"
    r"(?:hp\s*)?victus|(?:hp\s*)?omen\s*1[567]|"
    r"msi\s*(?:gf6[35]|katana|pulse|thin|cyborg|bravo|alpha)|"
    r"dell\s*g(?:15|5\s*5590|3\s*3590)|gigabyte\s*g5|xmg\s*(?:core|neo)|"
    r"erazer\s*(?:crawler|deputy|defender|beast)"
    r")\b",
    re.IGNORECASE,
)

MODERN_CPU_LAPTOP_RE = re.compile(
    r"("
    r"\bi[357][\s-]*(8\d{3}|9\d{3}|10\d{3}|11\d{3}|12\d{3}|13\d{3})[a-z]*\b|"
    r"\bryzen\s*[357]\s*(2\d{3}|3\d{3}|4\d{3}|5\d{3}|6\d{3}|7\d{3})[a-z]*\b"
    r")",
    re.IGNORECASE,
)

LAPTOP_DEFECT_RE = re.compile(
    r"\b("
    r"defekt\w*|defect\w*|kaputt|kapot|bastler\w*|broken|cracked|for\s*parts|"
    r"hors\s*service|hs|cass[ée]\w*|geht\s+nicht\s+(?:mehr\s+)?an|"
    r"display\w*(schaden|riss|gebrochen|defekt|kaputt)|"
    r"bildschirm\s*(defekt|gebrochen|riss)|scherm\s*(kapot|gebroken|barst)|[ée]cran\s*cass[ée]|"
    r"akku\s*(defekt|tot|schwach)|bios[\s-]*(passwort|lock|gesperrt)|"
    r"ungetestet|ongetest|untested|ohne\s*netzteil|zonder\s*(?:lader|voeding|adapter)|no\s*(?:charger|psu)"
    r")\b",
    re.IGNORECASE,
)

WHOLE_LAPTOP_WORD_RE = re.compile(
    r"\b(laptop|notebook|thinkpad|latitude|elitebook|probook|lifebook|gaming[\s-]*laptop)\b",
    re.IGNORECASE,
)

# RAM detection (DDR4 SO-DIMM, DDR5 SO-DIMM, DDR4 ECC RDIMM)
DESKTOP_RAM_RE = re.compile(
    r"\b("
    r"udimm|u-dimm|desktop[\s-]*ram|pc[\s-]*ram|288[\s-]*pin|pc[45]-\d{4}[a-z]*-?u[a-z0-9]*|"
    r"vengeance\s*(?:lpx|rgb|pro)|ripjaws\s*[vx5]|trident\s*z|fury\s*(?:beast|renegade)|"
    r"hyperx\s*fury\s*(?:black|rgb)|dominator|ballistix\s*(?:sport|max|rgb)|aegis|flare\s*x"
    r")\b",
    re.IGNORECASE,
)

ECC_RDIMM_SIGNAL_RE = re.compile(
    r"\b("
    r"rdimm|lrdimm|r-dimm|lr-dimm|ecc|registered|server[\s-]*ram|"
    r"pc4-\d{4}[a-z]*-[rl]\w*|m393a[48]\w*|hma(?:84|a8)gr7\w*|mta36asf[48]g72\w*"
    r")\b",
    re.IGNORECASE,
)

DDR4_SIGNAL_RE = re.compile(
    r"\b(ddr4|pc4-\d{4}\w*|m471a\w*|hma(?:81|82|a4)gs6\w*|mta(?:8|16)atf\w+hz\w*|ct\d+g4sf\w*|m393a\w*|hma(?:84|a8)gr7\w*|mta36asf\w*)\b",
    re.IGNORECASE,
)

DDR5_SIGNAL_RE = re.compile(
    r"\b(ddr5|pc5-\d{4}\w*|m425r\w*|hmcg(?:66|78|88)\w*|mtc\d+c\w+s1sc\w*|ct\d+g(?:48|56)c\d+s5\w*)\b",
    re.IGNORECASE,
)

SODIMM_EXPLICIT_RE = re.compile(
    r"("
    r"\bso[\s-]*dimm\b|\bsodimm\b|\b260[\s-]*pin\b|\b262[\s-]*pin\b|"
    r"\blaptop[\s-]*(?:ram|arbeitsspeicher|speicher)\b|\bnotebook[\s-]*(?:ram|arbeitsspeicher|speicher)\b|"
    r"\b(?:ram|arbeitsspeicher|speicher)\s+(?:aus|für|fuer)\s+(?:laptop|notebook|thinkpad|imac|mac\s*mini|mini\s*pc|nitro|legion)\b|"
    r"\bimac\s*(?:ram|arbeitsspeicher|speicher)\b|\bpc[45]-\d{4}[a-z]*-?s[a-z0-9]*\b|"
    r"\bm471a\w*\b|\bm425r\w*\b|\bhma(?:81|82|a4)gs6\w*\b|\bhmcg(?:66|78|88)\w*\b|"
    r"\bmta(?:8|16)atf\w+hz\w*\b|\bmtc\d+c\w+s1sc\w*\b|\bct\d+g(?:4sf|48c\d+s5|56c\d+s5)\w*\b|"
    r"\bfury\s*impact\b|\bvengeance\s*sodimm\b|\bkvr\d+s\w*\b|\bkcp[45]\d+s\w*\b"
    r")",
    re.IGNORECASE,
)

JEDEC_AMBIGUOUS_RE = re.compile(
    r"\bpc[45]-(?:2133|2400|2666|2933|3200|4800|5600|6400)[a-z]*\b",
    re.IGNORECASE,
)

UPGRADE_CLAUSE_RE = re.compile(
    r"\b(?:aufger[üu]stet|geupgradet|erweitert|getauscht|ersetzt|upgraded|replaced|verbaut)\s+"
    r"(?:auf|mit|durch|gegen|to|with)\s+(?:ein\w*\s+)?(?:\d+\s*[x×]\s*)?\d+\s*(?:gb|tb)\b",
    re.IGNORECASE,
)

TBW_WRITTEN_RE = re.compile(
    r"(?:\b\d+[.,]?\d*\s*tbw\b|\bnur\s+\d+[.,]?\d*\s*tb\b|\b\d+[.,]?\d*\s*tb\s+(?:geschrieben|written|geschr)\w*\b)",
    re.IGNORECASE,
)

WHOLE_APPLE_DESKTOP_RE = re.compile(
    r"^\s*(?:apple\s+)?(?:imac|mac\s*mini)\b",
    re.IGNORECASE,
)

# SSD detection (Enterprise PLP, OEM NVMe, 2230 handheld, standard 2280 NVMe)
ENTERPRISE_SSD_MODEL_RE = re.compile(
    r"\b("
    r"pm883|pm893|pm897|pm983|pm9a3|mz7lh\w*|mz7l3\w*|mzqlb\w*|mzql2\w*|"
    r"(?:intel\s*|d3[\s-]*)?s3520|(?:intel\s*|d3[\s-]*)?s4510|(?:intel\s*|d3[\s-]*)?s4610|(?:intel\s*|d3[\s-]*)?s4520|"
    r"(?:intel\s*|d7[\s-]*)?p4510|(?:intel\s*|d7[\s-]*)?p4610|(?:intel\s*|d7[\s-]*)?p5510|(?:intel\s*|d7[\s-]*)?p5520|"
    r"micron\s*(?:5200|5300|5400|7300|7400|7450)\w*|"
    r"kioxia\s*(?:cd[678]|cm[67]|hk6)\w*|solidigm\s*(?:d3|d7)\w*|ultrastar\s*dc\s*sn\w*"
    r")\b",
    re.IGNORECASE,
)

ODD_ENTERPRISE_CAP_RE = re.compile(
    r"(?<![0-9.,])(480\s*gb|960\s*gb|1[.,]92\s*tb|1920\s*gb|3[.,]84\s*tb|3840\s*gb|7[.,]68\s*tb|7680\s*gb)\b",
    re.IGNORECASE,
)

ENTERPRISE_CONTEXT_RE = re.compile(
    r"\b(enterprise|datacenter|data\s*center|server[\s-]*ssd|plp|power\s*loss|u\.?2|22110|thinksystem|dell\s*emc|hpe\s*(?:vk|mu|ri))\b",
    re.IGNORECASE,
)

OEM_NVME_RE = re.compile(
    r"\b("
    r"pm961|pm981a?|pm991a?|pm9a1|pm9b1|mzvl[qb24]\w*|mz9lq\w*|"
    r"bc501|bc511|bc711|pc601|pc611|pc711|pc801|"
    r"sn520|sn530|sn720|sn730|sn740|sn810|"
    r"kbg[345]0\w*|kxg[5678]0\w*|mtfd(?:hba|kba|kcd)\w*|micron\s*(?:2200|2300|2400|2450|3400)\w*"
    r")\b",
    re.IGNORECASE,
)

NVME_SIGNAL_RE = re.compile(
    r"("
    r"\bnvme\b|\bpcie\b|" + OEM_NVME_RE.pattern + r"|"
    r"\bsn(?:550|570|580|770|850x?)\b|\b9[789]0\s*(?:evo|pro)\b|\bkc3000\b|\bp5\s*plus\b|"
    r"\bm\.?2\s*(?:festplatte|ssd|speicher)\b|\b(?:steam\s*deck|rog\s*ally|legion\s*go|ps5)\s*(?:m\.?2\s*)?ssd\b"
    r")",
    re.IGNORECASE,
)

NVME_2230_RE = re.compile(
    r"\b(2230|steam\s*deck|rog\s*ally|legion\s*go|surface\s*(?:pro|laptop)\s*ssd|sn530|sn740|kbg[45]0zns\w*|micron\s*2400)\b",
    re.IGNORECASE,
)

WHOLE_CONSOLE_START_RE = re.compile(
    r"^\s*(?:steam\s*deck|rog\s*ally|legion\s*go|playstation\s*5|ps5)\b",
    re.IGNORECASE,
)

BARE_PART_BROKEN_RE = re.compile(
    r"\b(defekt\w*|defect\w*|kaputt|kapot|bastler\w*|broken|ungetestet|ongetest|untested|nicht\s+erkannt|fehler\w*|wird\s+nicht\s+erkannt)\b",
    re.IGNORECASE,
)


def _finalize_price(
    item: Listing,
    cat: str,
    shipping_map: dict[str, float],
    threshold_override: float | None = None,
) -> tuple[bool, str]:
    threshold = round(threshold_override, 2) if threshold_override is not None else THRESHOLDS[cat]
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


def _infer_ram_stick_gb_from_oem(text: str) -> int | None:
    if re.search(r"\b(m393a8g|hmaa8gr7|mta36asf8g72)\w*\b", text, re.I):
        return 64
    if re.search(r"\b(m471a4g|hmaa4gs6|mta16atf4g64hz|m425r4g|hmcg88|m393a4k|hma84gr7|mta36asf4g72)\w*\b", text, re.I):
        return 32
    if re.search(r"\b(m471a2[kg]|hma82gs6|mta16atf2g64hz|m425r2g|hmcg78)\w*\b", text, re.I):
        return 16
    if re.search(r"\b(m471a1[kg]|hma81gs6|mta8atf1g64hz|m425r1g|hmcg66)\w*\b", text, re.I):
        return 8
    return None


def _extract_ram_lot(text: str) -> tuple[int, int] | None:
    m = re.search(r"\b(\d+)\s*[x×]\s*(?:(?:ddr[45]|so[\s-]*dimm|ecc|rdimm|samsung|hynix|micron|crucial)\s+){0,2}(8|16|32|64)\s*gb\b", text, re.I)
    if m:
        cnt, size = int(m.group(1)), int(m.group(2))
        if 2 <= cnt <= 24:
            return cnt, size
    m2 = re.search(r"\b(\d+)\s*(?:st[üu]ck|pcs|sticks|riegel)\b.{0,24}\b(8|16|32|64)\s*gb\b", text, re.I)
    if m2:
        cnt, size = int(m2.group(1)), int(m2.group(2))
        if 2 <= cnt <= 24:
            return cnt, size
    return None


def _parse_ram_capacity_gb(source: str) -> tuple[int | None, bool]:
    """Return (total_gb, is_2x8_kit) from a single text scope without cross-contaminating title/description."""
    if re.search(r"\b2\s*[x×]\s*(?:\w+\s+){0,1}32\s*gb\b|(?<![0-9.,])64\s*gb\b", source, re.I):
        return 64, False
    if re.search(r"\b2\s*[x×]\s*(?:\w+\s+){0,1}16\s*gb\b|(?<![0-9.,])32\s*gb\b", source, re.I):
        return 32, False
    if re.search(r"\b2\s*[x×]\s*(?:\w+\s+){0,1}8\s*gb\b", source, re.I):
        return 16, True
    if re.search(r"(?<![0-9.,])16\s*gb\b", source, re.I):
        return 16, False
    if re.search(r"(?<![0-9.,])8\s*gb\b", source, re.I):
        return 8, False
    oem_gb = _infer_ram_stick_gb_from_oem(source)
    return oem_gb, False


def _infer_ssd_gb_from_scope(source: str) -> int | None:
    cleaned = TBW_WRITTEN_RE.sub(" ", source)
    if re.search(r"(?<![0-9.,])(7[.,]68\s*tb|7680\s*gb|7t68)\b", cleaned, re.I):
        return 7680
    if re.search(r"(?<![0-9.,])(3[.,]84\s*tb|3840\s*gb|3t84|3t8)\b", cleaned, re.I):
        return 3840
    if re.search(r"(?<![0-9.,])(1[.,]92\s*tb|1920\s*gb|1t92|1t9)\b", cleaned, re.I):
        return 1920
    if re.search(r"(?<![0-9.,])(2\s*tb|2000\s*gb|2048\s*gb|2t0)\b", cleaned, re.I):
        return 2000
    if re.search(r"(?<![0-9.,])(1\s*tb|1000\s*gb|1024\s*gb|1t0)\b", cleaned, re.I):
        return 1000
    if re.search(r"(?<![0-9.,])960\s*gb\b|mz7l[h3]960", cleaned, re.I):
        return 960
    if re.search(r"(?<![0-9.,])(500\s*gb|512\s*gb)\b|(?:mzvl[qb24]|mz9lq)512", cleaned, re.I):
        return 512
    if re.search(r"(?<![0-9.,])480\s*gb\b|mz7l[h3]480", cleaned, re.I):
        return 480
    if re.search(r"(?<![0-9.,])(250\s*gb|256\s*gb)\b|(?:mzvl[qb24]|mz9lq)256", cleaned, re.I):
        return 256
    return None


def _extract_ssd_lot_count(text: str) -> int:
    m = re.search(r"\b(\d+)\s*[x×]\s*(?:(?:m\.?2|nvme|ssd|samsung|wd|hynix|kioxia|intel|micron)\s+){0,2}(?:256|512|480|960|1|2|1[.,]92|3[.,]84)\s*(?:gb|tb)\b", text, re.I)
    if m:
        cnt = int(m.group(1))
        if 2 <= cnt <= 16:
            return cnt
    return 1


def _is_multi_brand_ssd_menu(title: str) -> bool:
    brands = {m.group(1).lower().replace("western digital", "wd").replace("sk hynix", "hynix") for m in SSD_BRAND_RE.finditer(title)}
    if len(brands) >= 2:
        return True
    if len(re.findall(r"(?<![0-9.,])(?:256|512|480|960)\s*gb|(?<![0-9.,])[12]\s*tb\b", title, re.I)) >= 2 and "," in title:
        return True
    return False


def classify_parts(item: Listing) -> tuple[bool, str]:
    ok_eu, eu_reason = is_eu_listing(item)
    if not ok_eu:
        item.reject_reason = eu_reason
        return False, eu_reason

    title = item.title or ""
    desc = item.description or ""
    text = f"{title} {desc}".strip()
    text_with_url = f"{text} {item.url}"

    if WANTED_RE.search(title):
        item.reject_reason = "wanted ad"
        return False, item.reject_reason
    if RESERVED_OR_SOLD_RE.search(title):
        item.reject_reason = "reserved / sold"
        return False, item.reject_reason
    if item.price_eur is None or item.price_eur < 5.0:
        item.reject_reason = "VB / placeholder (<€5)"
        return False, item.reject_reason

    subject_title = COMPAT_OR_PULL_CLAUSE_RE.sub("", title).strip() or title
    cleaned_host_title = SYSTEM_ACCESSORY_PHRASE_RE.sub(" ", subject_title)
    desc_clean = UPGRADE_CLAUSE_RE.sub(" ", desc)

    has_host_in_subject = bool(
        SOCKETED_BUSINESS_LAPTOP_RE.search(subject_title)
        or PCIE_TINY_RE.search(subject_title)
        or OTHER_MINI_PC_RE.search(subject_title)
        or GAMING_LAPTOP_RE.search(subject_title)
        or MODERN_CPU_LAPTOP_RE.search(subject_title)
    )

    is_whole_apple_desktop = bool(
        WHOLE_APPLE_DESKTOP_RE.search(title)
        and not re.search(r"\b(ram|arbeitsspeicher|speicher|so[\s-]*dimm|ddr4|pc4)\b", title[:40], re.I)
    )

    # ------------------------------------------------------------------
    # 1. Bare DDR4 ECC RDIMM/LRDIMM (32GB / 64GB sticks & bulk lots)
    # ------------------------------------------------------------------
    if (
        not has_host_in_subject
        and not is_whole_apple_desktop
        and ECC_RDIMM_SIGNAL_RE.search(text)
        and DDR4_SIGNAL_RE.search(text)
        and not re.search(r"\b(ddr3|ddr3l|pc3|ddr5|pc5|udimm|u-dimm|so[\s-]*dimm|sodimm)\b", text_with_url, re.I)
    ):
        if BARE_PART_BROKEN_RE.search(text):
            item.reject_reason = "broken bare ECC RAM"
            return False, item.reject_reason
        if BAIT_MENU_RE.search(text):
            item.reject_reason = "multi-option ECC menu listing (ab/je €)"
            return False, item.reject_reason

        lot = _extract_ram_lot(title)
        if lot:
            cnt, stick_gb = lot
            total_gb = cnt * stick_gb
            if total_gb >= 64:
                item.notes.append(f"📦 BULK LOT ({cnt}x {stick_gb}GB ECC RDIMM)")
                limit = min(280.0, total_gb * 0.75)
                return _finalize_price(item, f"Bulk DDR4 ECC RDIMM Lot ({total_gb}GB)", SHIPPING_PART_EUR, limit)
            item.reject_reason = "small ECC lot (<64GB)"
            return False, item.reject_reason

        cap_gb, _ = _parse_ram_capacity_gb(title)
        if cap_gb is None:
            cap_gb, _ = _parse_ram_capacity_gb(desc_clean)

        if cap_gb == 64:
            item.notes.append("🖥️ 64GB ECC RDIMM")
            return _finalize_price(item, "64GB DDR4 ECC RDIMM", SHIPPING_PART_EUR)
        if cap_gb == 32:
            item.notes.append("🖥️ 32GB ECC RDIMM")
            return _finalize_price(item, "32GB DDR4 ECC RDIMM", SHIPPING_PART_EUR)

        item.reject_reason = "ECC stick <32GB"
        return False, item.reject_reason

    # ------------------------------------------------------------------
    # 2. Bare DDR5 SO-DIMM (16GB / 32GB / 64GB & bulk lots)
    # ------------------------------------------------------------------
    is_ddr5_sodimm = bool(
        DDR5_SIGNAL_RE.search(text)
        and (SODIMM_EXPLICIT_RE.search(text) or JEDEC_AMBIGUOUS_RE.search(text))
        and not DESKTOP_RAM_RE.search(text_with_url)
        and not ECC_RDIMM_SIGNAL_RE.search(text)
    )
    if is_ddr5_sodimm and not has_host_in_subject and not is_whole_apple_desktop:
        if BARE_PART_BROKEN_RE.search(text):
            item.reject_reason = "broken bare DDR5 RAM"
            return False, item.reject_reason
        if BAIT_MENU_RE.search(text):
            item.reject_reason = "multi-option DDR5 menu listing (ab/je €)"
            return False, item.reject_reason

        if not SODIMM_EXPLICIT_RE.search(text):
            item.notes.append("⚠️ verify SO-DIMM in photo")
        elif not re.search(r"\bso[\s-]*dimm\b|\bsodimm\b", text, re.I):
            item.notes.append("🏷️ OEM DDR5 SO-DIMM")

        lot = _extract_ram_lot(title)
        if lot and lot[0] >= 3:
            cnt, stick_gb = lot
            total_gb = cnt * stick_gb
            if total_gb >= 32:
                item.notes.append(f"📦 BULK LOT ({cnt}x {stick_gb}GB DDR5)")
                limit = min(220.0, total_gb * 1.70)
                return _finalize_price(item, f"Bulk DDR5 SO-DIMM Lot ({total_gb}GB)", SHIPPING_PART_EUR, limit)

        cap_gb, is_2x8 = _parse_ram_capacity_gb(title)
        if cap_gb is None:
            cap_gb, is_2x8 = _parse_ram_capacity_gb(desc_clean)

        if cap_gb == 64:
            cat = "64GB DDR5 SO-DIMM (2x32GB)"
        elif cap_gb == 32:
            cat = "32GB DDR5 SO-DIMM (1x32GB / 2x16GB)"
        elif cap_gb == 16 and is_2x8:
            cat = "16GB DDR5 SO-DIMM (2x8GB kit)"
        elif cap_gb == 16:
            cat = "16GB DDR5 SO-DIMM (single stick)"
        else:
            item.reject_reason = "DDR5 SO-DIMM <16GB or unclear capacity"
            return False, item.reject_reason

        item.notes.append("DDR5 SO-DIMM")
        return _finalize_price(item, cat, SHIPPING_PART_EUR)

    # ------------------------------------------------------------------
    # 3. Bare DDR4 SO-DIMM (incl. OEM labels, JEDEC PC4-, iMac pulls & bulk lots)
    # ------------------------------------------------------------------
    is_imac_ddr4 = bool(
        re.search(r"\b(imac|mac\s*mini\s*2018)\b", text, re.I)
        and re.search(r"\b(ram|arbeitsspeicher|speicher|ddr4|2400|2666|pc4)\b", text, re.I)
        and not re.search(r"\b(ddr3|ddr3l|pc3|1333|1600|1867|201[0-5])\b", text, re.I)
    )
    is_ddr4_sodimm = bool(
        (DDR4_SIGNAL_RE.search(text) or is_imac_ddr4)
        and (SODIMM_EXPLICIT_RE.search(text) or JEDEC_AMBIGUOUS_RE.search(text) or is_imac_ddr4)
        and not DESKTOP_RAM_RE.search(text_with_url)
        and not ECC_RDIMM_SIGNAL_RE.search(text)
        and not DDR5_SIGNAL_RE.search(text)
    )
    if is_ddr4_sodimm and not has_host_in_subject and not is_whole_apple_desktop:
        if BARE_PART_BROKEN_RE.search(text):
            item.reject_reason = "broken bare RAM"
            return False, item.reject_reason
        if TWO_X_FOUR_GB_RE.search(text):
            item.reject_reason = "2x4GB kit (low margin)"
            return False, item.reject_reason

        is_4_and_bigger = bool(re.search(r"\b4\s*gb\b", title, re.I) and re.search(r"\b(8|16|32)\s*gb\b", title, re.I))
        is_8_and_16_menu = bool(
            re.search(r"\b8\s*gb\b", title, re.I)
            and re.search(r"\b16\s*gb\b", title, re.I)
            and not re.search(r"\b2\s*[x×]\s*(?:\w+\s+){0,2}8\s*gb\b", title, re.I)
        )
        if BAIT_MENU_RE.search(text) or is_4_and_bigger or is_8_and_16_menu:
            item.reject_reason = "multi-option menu listing (ab/je €)"
            return False, item.reject_reason

        if is_imac_ddr4:
            item.notes.append("🍎 iMac/Mac pull (DDR4 SO-DIMM)")
        elif not SODIMM_EXPLICIT_RE.search(text):
            item.notes.append("⚠️ verify SO-DIMM in photo")
        elif not re.search(r"\bso[\s-]*dimm\b|\bsodimm\b", text, re.I):
            item.notes.append("🏷️ OEM label match")

        lot = _extract_ram_lot(title)
        if lot and lot[0] >= 3:
            cnt, stick_gb = lot
            total_gb = cnt * stick_gb
            if total_gb >= 24:
                item.notes.append(f"📦 BULK LOT ({cnt}x {stick_gb}GB DDR4)")
                limit = min(200.0, total_gb * 1.65)
                return _finalize_price(item, f"Bulk DDR4 SO-DIMM Lot ({total_gb}GB)", SHIPPING_PART_EUR, limit)

        cap_gb, _ = _parse_ram_capacity_gb(title)
        if cap_gb is None:
            cap_gb, _ = _parse_ram_capacity_gb(desc_clean)

        if cap_gb == 64:
            cat = "64GB DDR4 SO-DIMM (2x32GB)"
        elif cap_gb == 32:
            cat = "32GB DDR4 SO-DIMM (1x32GB / 2x16GB)"
        elif cap_gb == 16:
            cat = "16GB DDR4 SO-DIMM (or 2x8GB)"
        elif cap_gb == 8:
            cat = "8GB DDR4 SO-DIMM (single stick)"
        else:
            item.reject_reason = "RAM <8GB or unclear capacity"
            return False, item.reject_reason

        item.notes.append("DDR4 SO-DIMM")
        return _finalize_price(item, cat, SHIPPING_PART_EUR)

    # ------------------------------------------------------------------
    # 4. Enterprise PLP SSDs (SATA / U.2 / M.2 22110)
    # ------------------------------------------------------------------
    is_ent_ssd = bool(
        ENTERPRISE_SSD_MODEL_RE.search(subject_title)
        or (ODD_ENTERPRISE_CAP_RE.search(subject_title) and ENTERPRISE_CONTEXT_RE.search(text))
    )
    if is_ent_ssd and not has_host_in_subject and not LOOSE_PART_ANYWHERE_RE.search(cleaned_host_title):
        if BARE_PART_BROKEN_RE.search(text):
            item.reject_reason = "broken enterprise SSD"
            return False, item.reject_reason
        if BAIT_MENU_RE.search(text) or _is_multi_brand_ssd_menu(title):
            item.reject_reason = "multi-option enterprise SSD menu"
            return False, item.reject_reason
        if re.search(r"\b(gehäuse|enclosure|adapter|kühlkörper|heatsink|caddy|rahmen)\b", title, re.I):
            item.reject_reason = "SSD enclosure/adapter/caddy"
            return False, item.reject_reason

        cap_gb = _infer_ssd_gb_from_scope(title) or _infer_ssd_gb_from_scope(desc_clean)
        ent_map = {
            7680: "7.68TB Enterprise PLP SSD",
            3840: "3.84TB Enterprise PLP SSD",
            1920: "1.92TB Enterprise PLP SSD",
            960: "960GB Enterprise PLP SSD",
            480: "480GB Enterprise PLP SSD",
        }
        cat = ent_map.get(cap_gb or 0)
        if not cat:
            item.reject_reason = "enterprise SSD capacity unclear"
            return False, item.reject_reason

        item.notes.append("🏢 Enterprise PLP SSD")
        lot_cnt = _extract_ssd_lot_count(title)
        if lot_cnt >= 2:
            item.notes.append(f"📦 BULK LOT ({lot_cnt}x)")
            return _finalize_price(item, f"Bulk {cat} ({lot_cnt}x)", SHIPPING_PART_EUR, min(320.0, THRESHOLDS[cat] * lot_cnt * 0.85))
        return _finalize_price(item, cat, SHIPPING_PART_EUR)

    # ------------------------------------------------------------------
    # 5. Bare M.2 NVMe SSDs (OEM pulls, 2230 handheld premium, 256GB-2TB)
    # ------------------------------------------------------------------
    is_whole_console = bool(
        WHOLE_CONSOLE_START_RE.search(title)
        and not re.search(r"\b(ssd|nvme|2230|m\.?2|festplatte|speicher)\b", title, re.I)
    )
    if (
        NVME_SIGNAL_RE.search(title)
        and not has_host_in_subject
        and not is_whole_console
        and not LOOSE_PART_ANYWHERE_RE.search(cleaned_host_title)
    ):
        if re.search(r"\b(m\.?2\s*sata|ngff\s*sata|sata\s*iii|sata\s*3|b\+m\s*key)\b", text, re.I) and not re.search(r"\bnvme\b|\bpcie\b", text, re.I):
            item.reject_reason = "M.2 SATA (not NVMe)"
            return False, item.reject_reason
        if BARE_PART_BROKEN_RE.search(text):
            item.reject_reason = "broken bare SSD"
            return False, item.reject_reason
        if BAIT_MENU_RE.search(text) or _is_multi_brand_ssd_menu(title):
            item.reject_reason = "multi-option SSD menu listing (ab/je/multi-brand)"
            return False, item.reject_reason
        if re.search(r"\b(gehäuse|enclosure|adapter|usb[\s-]*c|kühlkörper|heatsink|caddy|dock)\b", title, re.I):
            item.reject_reason = "SSD enclosure/adapter"
            return False, item.reject_reason

        cap_gb = _infer_ssd_gb_from_scope(title) or _infer_ssd_gb_from_scope(desc_clean)
        is_2230 = bool(NVME_2230_RE.search(text)) and not bool(re.search(r"\b(2242|2280|22110)\b", text, re.I))
        if is_2230:
            ssd_map = {
                2000: "2TB M.2 2230 NVMe SSD",
                1000: "1TB M.2 2230 NVMe SSD",
                512: "512GB M.2 2230 NVMe SSD",
                256: "256GB M.2 2230 NVMe SSD",
            }
        else:
            ssd_map = {
                2000: "2TB M.2 NVMe SSD",
                1000: "1TB M.2 NVMe SSD",
                512: "512GB M.2 NVMe SSD",
                256: "256GB M.2 NVMe SSD",
            }

        cat = ssd_map.get(cap_gb or 0)
        if not cat:
            item.reject_reason = "NVMe capacity <256GB or unclear"
            return False, item.reject_reason

        if is_2230:
            item.notes.append("🎮 2230 premium (Steam Deck/Ally/Surface)")
        if OEM_NVME_RE.search(text):
            item.notes.append("✅ OEM pull")
        elif re.search(r"\b9[89]0\s*pro\b", text, re.I):
            item.notes.append("⚠️ verify genuine Samsung")

        lot_cnt = _extract_ssd_lot_count(title)
        if lot_cnt >= 2:
            item.notes.append(f"📦 BULK LOT ({lot_cnt}x)")
            return _finalize_price(item, f"Bulk {cat} ({lot_cnt}x)", SHIPPING_PART_EUR, min(240.0, THRESHOLDS[cat] * lot_cnt * 0.85))
        return _finalize_price(item, cat, SHIPPING_PART_EUR)

    # ------------------------------------------------------------------
    # 6. Harvestable Hosts: 1L Mini PCs, Dead Gaming Laptops & Business Laptops
    #    All host model checks run against subject_title (before für/voor/for/aus)
    # ------------------------------------------------------------------
    if LOOSE_PART_ANYWHERE_RE.search(cleaned_host_title):
        item.reject_reason = "loose spare part / mount / fan / battery / keyboard / PSU"
        return False, item.reject_reason

    missing_psu = bool(re.search(r"\b(ohne\s*netzteil|zonder\s*(?:lader|voeding|adapter)|no\s*(?:charger|psu))\b", text, re.I))

    # 6A. 1L Business Mini PCs (PCIe-slot M720q/M920q/P330 & standard DDR4+NVMe Minis)
    if PCIE_TINY_RE.search(subject_title) or OTHER_MINI_PC_RE.search(subject_title):
        if WATER_OR_FIRE_RE.search(text):
            item.reject_reason = "liquid/fire damaged Mini PC"
            return False, item.reject_reason

        is_pcie_tiny = bool(PCIE_TINY_RE.search(subject_title))
        is_stripped = bool(STRIPPED_OR_TRASH_RE.search(text))

        if is_pcie_tiny:
            if is_stripped:
                cat = "Mini PC PCIe-Slot Barebone (M720q/M920q/P330)"
                item.notes.append("🔥 PCIe x8 Tiny barebone (OPNsense flip)")
            else:
                cat = "Mini PC PCIe-Slot Steal (M720q/M920q/P330)"
                item.notes.append("🔥 PCIe x8 slot + DDR4/NVMe!")
            if missing_psu:
                item.notes.append("🔌 missing PSU (cheap fix)")
            item.is_fixer_pick = True
            return _finalize_price(item, cat, SHIPPING_HOST_EUR)

        if is_stripped:
            item.reject_reason = "stripped Mini PC (no RAM/SSD)"
            return False, item.reject_reason
        if re.search(r"\bnuc\b.*\bkit\b", subject_title, re.I) and not re.search(r"\b(8\s*gb|16\s*gb|32\s*gb|ssd|nvme|m\.?2|ram)\b", text, re.I):
            item.reject_reason = "Intel NUC barebone kit (no RAM/SSD mentioned)"
            return False, item.reject_reason
        if re.search(r"\b(ddr3|pc3|i[357][\s-]*[2-5]\d{3})\b", text, re.I):
            item.reject_reason = "pre-DDR4 Mini PC"
            return False, item.reject_reason

        cat = "1L Business Mini PC (DDR4+NVMe Harvest / Flip)"
        item.notes.append("🖥️ 1L Mini PC (2x DDR4 + NVMe)")
        if missing_psu:
            item.notes.append("🔌 missing PSU (cheap fix)")
        item.is_fixer_pick = True
        return _finalize_price(item, cat, SHIPPING_HOST_EUR)

    # 6B. Dead / Broken 2019-2023 Gaming Laptops (high-value RAM + NVMe + panel + brick harvest)
    if GAMING_LAPTOP_RE.search(subject_title):
        if STRIPPED_OR_TRASH_RE.search(text):
            item.reject_reason = "stripped or liquid-damaged gaming laptop"
            return False, item.reject_reason
        if GAMING_ANCIENT_RE.search(text):
            item.reject_reason = "older pre-DDR4/GTX9xx gaming laptop"
            return False, item.reject_reason

        has_high_spec = bool(re.search(r"\b(16\s*gb|32\s*gb|1\s*tb|rtx\s*[234]\d{3}|ddr5)\b", text, re.I))
        if has_high_spec:
            cat = "Broken Gaming Laptop (16GB+/NVMe Harvest!)"
            item.notes.append("🔥 16GB+/1TB/RTX gaming harvest")
        else:
            cat = "Broken Gaming Laptop (RAM+NVMe+Parts Harvest)"
            item.notes.append("🎮 gaming laptop RAM+NVMe+brick harvest")
        if missing_psu:
            item.notes.append("no PSU")
        item.is_fixer_pick = True
        return _finalize_price(item, cat, SHIPPING_HOST_EUR)

    # 6C. Socketed 2018-2022 Business Laptops & Generic Modern Broken Laptops
    if STRIPPED_OR_TRASH_RE.search(text):
        item.reject_reason = "stripped (no SSD/RAM) or liquid/board-fried"
        return False, item.reject_reason
    if SOLDERED_OR_ANCIENT_RE.search(text):
        item.reject_reason = "soldered RAM or pre-DDR4 generation"
        return False, item.reject_reason

    is_biz = bool(SOCKETED_BUSINESS_LAPTOP_RE.search(subject_title))
    is_mod_cpu = bool(MODERN_CPU_LAPTOP_RE.search(subject_title))
    is_broken = bool(LAPTOP_DEFECT_RE.search(text))
    has_high_ram = bool(re.search(r"\b(16|20|24|32)\s*gb\b", text, re.I))

    if not (is_biz or (is_mod_cpu and WHOLE_LAPTOP_WORD_RE.search(subject_title))):
        item.reject_reason = "not a verified DDR4/DDR5+NVMe host"
        return False, item.reject_reason

    if is_biz and is_broken:
        if has_high_ram:
            cat = "Broken High-RAM Business Laptop (16GB+ Harvest!)"
            item.notes.append("🔥 16GB+ RAM mentioned!")
        else:
            cat = "Broken Business Laptop (DDR4+NVMe Harvest)"
        if re.search(r"(display\w*|bildschirm|scherm|akku|bios|ohne\s*netzteil)", text, re.I):
            item.notes.append("🎯 screen/battery/BIOS/PSU (RAM+SSD intact!)")
        else:
            item.notes.append("🔧 check description for intact RAM+SSD")
        item.is_fixer_pick = True
    elif is_biz and not is_broken:
        cat = "Working 2018+ Business Laptop (Steal!)"
        item.notes.append("💎 working business laptop")
    elif is_mod_cpu and is_broken:
        if not re.search(r"\b(8\s*gb|16\s*gb|24\s*gb|32\s*gb|ssd|nvme)\b", text, re.I):
            item.reject_reason = "generic broken laptop doesn't mention RAM/SSD"
            return False, item.reject_reason
        cat = "Broken 8th+ Gen / Ryzen Laptop (Check RAM+NVMe)"
        item.notes.append("check RAM isn't soldered")
        item.is_fixer_pick = True
    else:
        item.reject_reason = "working non-business laptop over scope"
        return False, item.reject_reason

    return _finalize_price(item, cat, SHIPPING_HOST_EUR)


def _build_ebay_jobs() -> dict[str, list[tuple[str, str, str, dict[str, str]]]]:
    compact = [
        ("ebay.de", "DE", "32GB DDR4 SO-DIMM", {}),
        ("ebay.de", "DE", "DDR5 SO-DIMM 16GB", {}),
        ("ebay.de", "DE", "32GB DDR4 ECC RDIMM", {}),
        ("ebay.de", "DE", "Samsung PM9A1", {}),
        ("ebay.de", "DE", "M.2 2230 NVMe 1TB", {}),
        ("ebay.de", "DE", "1.92TB Enterprise SSD", {}),
        ("ebay.de", "DE", "ThinkCentre M720q", {}),
        ("ebay.de", "DE", "ThinkCentre M920q", {}),
    ]
    full = compact + [
        ("ebay.nl", "NL", "ThinkCentre M720q", {}),
        ("ebay.de", "DE", "PC4-3200AA 16GB", {}),
        ("ebay.de", "DE", "Nitro 5 defekt", {"LH_ItemCondition": "7000"}),
        ("ebay.de", "DE", "Legion 5 defekt", {"LH_ItemCondition": "7000"}),
    ]
    return {"compact": compact, "full": full}


PROFILE = HuntProfile(
    name="parts",
    title="Parts, SSDs, Mini PCs & Harvestable Laptop Steals",
    description="High-precision EU sniper for DDR4/DDR5/ECC RAM, OEM/2230/PLP SSDs, 1L Mini PCs & harvestable laptops",
    data_dir_name="parts-deals",
    default_platforms=list(FREE_PLATFORMS),
    free_platforms=list(FREE_PLATFORMS),
    classify=classify_parts,
    kleinanzeigen_queries=[
        # RAM: SO-DIMM, OEM labels, JEDEC PC4/PC5, casual German, iMac, ECC
        ("16GB DDR4 SO-DIMM", 42),
        ("32GB DDR4 SO-DIMM", 80),
        ("DDR5 SO-DIMM", 90),
        ("PC4-2666V", 55),
        ("PC4-3200AA", 60),
        ("PC5-4800B", 80),
        ("PC5-5600B", 85),
        ("M471A", 75),
        ("Laptop Arbeitsspeicher 16GB", 42),
        ("iMac Arbeitsspeicher", 75),
        ("32GB DDR4 ECC", 85),
        # SSDs: Consumer, OEM pulls, 2230 handheld, Enterprise PLP
        ("512GB NVMe", 35),
        ("1TB NVMe", 55),
        ("2TB NVMe", 105),
        ("PM9A1", 75),
        ("SN740", 75),
        ("2230 SSD", 75),
        ("Steam Deck SSD", 75),
        ("1.92TB SSD", 115),
        ("960GB Enterprise SSD", 65),
        # Harvest hosts: PCIe Tiny Mini PCs, Business Laptops, Dead Gaming Laptops
        ("ThinkCentre M720q", 95),
        ("ThinkCentre M920q", 95),
        ("Mini PC ohne Netzteil", 65),
        ("ThinkPad T480 defekt", 58),
        ("ThinkPad T490 defekt", 58),
        ("ThinkPad T14 defekt", 65),
        ("Latitude 5400 defekt", 58),
        ("EliteBook 840 G5 defekt", 58),
        ("Nitro 5 defekt", 90),
        ("Legion 5 defekt", 95),
        ("Laptop Displaybruch", 65),
    ],
    kleinanzeigen_min_price=5,
    willhaben_queries=[
        "16GB DDR4 SO-DIMM",
        "32GB DDR4 SO-DIMM",
        "DDR5 SO-DIMM",
        "PC4-3200AA",
        "1TB NVMe",
        "2230 SSD",
        "PM9A1",
        "ThinkCentre M720q",
        "ThinkCentre M920q",
        "ThinkPad T480 defekt",
        "Latitude 5400 defekt",
        "Nitro 5 defekt",
    ],
    adevinta_queries=[
        "16GB DDR4 SODIMM",
        "32GB DDR4 SODIMM",
        "DDR5 SODIMM",
        "1TB NVMe",
        "2TB NVMe",
        "2230 SSD",
        "ThinkCentre M720q",
        "ThinkCentre M920q",
        "ThinkPad T480 defect",
        "Nitro 5 defect",
    ],
    vinted_queries=[
        "DDR4 SO-DIMM",
        "DDR5 SO-DIMM",
        "1TB NVMe",
        "512GB NVMe",
        "2230 SSD",
        "Steam Deck SSD",
        "ThinkPad defekt",
        "Nitro 5 defekt",
    ],
    ebay_jobs=_build_ebay_jobs(),
    min_drop_eur=2.0,
    show_fixer_section=False,
    show_near_misses=True,
    near_miss_factor=1.20,
    show_make_offers=False,
    empty_message="_No ultra-cheap RAM/SSD/Mini-PC/harvest deals right now._",
    ntfy_title=lambda deals: f"Parts/Laptop Steals: {len(deals)} deal(s)!",
    ntfy_tags="computer,moneybag",
    ntfy_priority=lambda _: "high",
    rank_score=lambda d: d.discount_pct + (12.0 if d.price_drop_eur > 0 else 0.0) + (6.0 if d.is_fixer_pick else 0.0),
    ai_context=(
        "Buyer flips DDR4/DDR5 SO-DIMM laptop RAM, 32/64GB DDR4 ECC RDIMM, NVMe SSDs (especially 2230 & enterprise PLP), "
        "PCIe-slot 1L Mini PCs (M720q/M920q/P330), and broken business/gaming laptops with INTACT RAM & NVMe SSD. "
        "INSTANT REJECT (confirmed=false, score 1-3): desktop UDIMM RAM (when targeting SO-DIMM), stripped laptops/minis "
        "('ohne RAM/SSD'), soldered-RAM ultrabooks, loose spare parts (fans/mounts/PSUs/shells), water-damaged machines, "
        "multi-option 'ab X €' bait menus, or listings already reserved/sold."
    ),
)
