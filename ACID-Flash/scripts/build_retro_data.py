#!/usr/bin/env python3
"""Build the bundled offline retro-phone catalogs in src/core/data/.

Curated data lives in this file (no network access, no copied vendor or
GSMArena texts). Model rows are compact ``model,year,platform,display[,type]``
tokens grouped by brand; platform defaults fill connector / battery / Java /
bands / firmware format / tool / risks, and OVERRIDES carry concrete values
for well-known models. ``firmware_latest`` stays empty unless the value is
well established -- it is never invented for obscure models.

Outputs:
- retro_models.json.gz   {"version": 1, "models": [...]}
- retro_codes.json       {"version": 1, "codes": [...]}
- retro_catalogs.json    tools / firmware & content sources / cables &
                         drivers / custom mods / guides / other_os
- retro.meta.json        counts, SHA-256 of each file, generated_by,
                         link verification date

Secret-code policy (enforced by validation below): only read-only codes,
service menus, lock-status display, templates for entering an official
operator code, and factory resets of the owner's own device are listed.
No SIM-unlock calculators, no master-code generators, no IMEI changes and
no unlock patches -- ``lock_effect`` is restricted to an allow-list and the
generated codes file is scanned for forbidden wording.

Usage:
    python scripts/build_retro_data.py
"""
from __future__ import annotations

import gzip
import hashlib
import json
import urllib.parse
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = APP_ROOT / "src" / "core" / "data"
LINKS_VERIFIED_DATE = "2026-12-28"

# ---------------------------------------------------------------------------
# Platform defaults: java, connector, battery, bands, firmware format/tool,
# risks, default display. Per-model tokens and OVERRIDES refine these.
# ---------------------------------------------------------------------------
PLATFORMS = {
    "Nokia DCT3": dict(java="", connector="spodní servisní konektor (DAU-9P / M2BUS kabel)",
        battery="BMC-3 / BLC-2", bands="GSM 900/1800", firmware_format="MCU+PPM (Wintesla balíček)",
        firmware_tool="servisní box / Dejan flasher (externí)", display="84x48",
        risks="Bez USB flashování; špatná PPM jazyková verze, nutný servisní kabel/box."),
    "Nokia DCT4 / S40": dict(java="MIDP 1.0/2.0 (CLDC 1.0/1.1)", connector="Pop-Port (DKU-5/CA-42)",
        battery="BL-5C / BL-4C", bands="GSM 900/1800/1900", firmware_format="MCU+PPM+CNT",
        firmware_tool="Phoenix / JAF (externí)", display="128x128",
        risks="CNT musí sedět k MCU/PPM; záloha PM před flashováním."),
    "Nokia BB5 / S40": dict(java="MIDP 2.0/2.1 (CLDC 1.1)", connector="micro-USB / Pop-Port (CA-53/DKU-2)",
        battery="BL-5C / BL-4C", bands="GSM 850/900/1800/1900", firmware_format="MCU+PPM+CNT (dead USB)",
        firmware_tool="Phoenix / Nokia Care Suite (externí)", display="240x320",
        risks="Zákaz downgrade BB5; ověřit RM typ a product code, záloha certifikátů/PM."),
    "Nokia BB5 / S60": dict(java="MIDP 2.0/2.1 (CLDC 1.1)", connector="micro-USB / Pop-Port (CA-53/DKU-2)",
        battery="BL-5F / BP-4L / BL-4U", bands="GSM 850/900/1800/1900 + UMTS 2100",
        firmware_format="MCU+PPM+CNT (dead USB)", firmware_tool="Phoenix / Nokia Care Suite (externí)",
        display="240x320",
        risks="Zákaz downgrade BB5; Symbian certifikáty, ověřit RM typ, záloha PM/RPL."),
    "Nokia S40 (Asha)": dict(java="MIDP 2.1 (CLDC 1.1)", connector="micro-USB",
        battery="BL-4U / BL-5J", bands="GSM 850/900/1800/1900", firmware_format="MCU+PPM+CNT (dead USB)",
        firmware_tool="Nokia Care Suite / Phoenix (externí)", display="240x320",
        risks="Zákaz downgrade; ověřit RM typ a product code."),
    "Sony Ericsson (před A1)": dict(java="MIDP 1.0/2.0 (CLDC 1.0)", connector="spodní systémový konektor (DCU-11)",
        battery="BST-15 / BST-25", bands="GSM 900/1800/1900", firmware_format="MAIN+FS",
        firmware_tool="servisní kabel / XS++ (externí)", display="128x160",
        risks="Ověřit CID; záloha GDFS před zásahem."),
    "Sony Ericsson A1": dict(java="MIDP 2.0 (CLDC 1.1)", connector="FastPort (DCU-60/65)",
        battery="BST-33 / BST-37", bands="GSM 850/900/1800/1900", firmware_format="MAIN+FS+CUSTOMIZE",
        firmware_tool="XS++ / SETool2 Lite / FAR+jdflasher (externí)", display="176x220",
        risks="Ověřit CID a CDA; záloha GDFS, po flashi nutná finalizace (customize)."),
    "Sony Ericsson A2": dict(java="MIDP 2.0/2.1 (CLDC 1.1)", connector="FastPort (DCU-60/65)",
        battery="BST-33 / BST-38 / BST-41", bands="GSM 850/900/1800/1900 + UMTS 2100",
        firmware_format="MAIN+FS+CDA", firmware_tool="A2Uploader / SETool2 Lite (externí)",
        display="240x320",
        risks="Ověřit CID a CDA region; záloha GDFS/TA, finalizace přes customize.xml."),
    "Sony Ericsson UIQ": dict(java="MIDP 2.0 (CLDC 1.1)", connector="FastPort / spodní konektor (DCU-60)",
        battery="BST-15 / BST-33", bands="GSM 900/1800/1900 + UMTS 2100",
        firmware_format="MAIN+FS (UIQ)", firmware_tool="Sony Ericsson Update Service (historicky) / servisní box",
        display="240x320",
        risks="UIQ firmware je vzácný; ověřit CDA, záloha GDFS."),
    "Sony Ericsson Windows Mobile": dict(java="MIDP 2.0 (CLDC 1.1)", connector="mini-USB / micro-USB",
        battery="BST-41", bands="GSM 850/900/1800/1900 + UMTS 2100",
        firmware_format="ROM image (NBH)", firmware_tool="SEUS / RUU (externí)", display="480x800",
        risks="Ověřit CID a region ROM; záloha před flashováním."),
    "Samsung SGH": dict(java="MIDP 2.0 (CLDC 1.1)", connector="Samsung 20pin / micro-USB (UART jig)",
        battery="AB463446BU / AB553446BU", bands="GSM 900/1800/1900", firmware_format="BIN+TFS (CLA)",
        firmware_tool="OptiFlash / OneNAND Downloader (externí)", display="176x220",
        risks="BIN a TFS musí být ze stejné verze; záloha EEPROM/fullflash, ověřit SGH typ."),
    "Samsung SGH 3G": dict(java="MIDP 2.0 (CLDC 1.1)", connector="Samsung 20pin / micro-USB",
        battery="AB553446BU", bands="GSM 900/1800/1900 + UMTS 2100", firmware_format="BIN+TFS / amss",
        firmware_tool="MultiLoader / OptiFlash (externí)", display="240x320",
        risks="Ověřit SGH typ a region; záloha fullflash/EEPROM."),
    "Samsung GT (feature/bada)": dict(java="MIDP 2.1 (CLDC 1.1)", connector="micro-USB",
        battery="AB463651BU / EB494353VU", bands="GSM 850/900/1800/1900 + UMTS 2100",
        firmware_format="BIN+TFS / bada firmware balíček", firmware_tool="MultiLoader (externí)",
        display="240x320",
        risks="Ověřit GT model a CSC region; záloha před flashováním."),
    "Motorola P2K": dict(java="MIDP 2.0 (CLDC 1.0/1.1)", connector="mini-USB",
        battery="BR50 / BC50 / BT60", bands="GSM 850/900/1800/1900", firmware_format=".shx (monster pack / reflash)",
        firmware_tool="RSD Lite / PST / P2KTools (externí)", display="176x220",
        risks="Ověřit bootloader a SW verzi; záloha PDS/fullflash, seem edity opatrně."),
    "Motorola P2K05": dict(java="MIDP 2.0 (CLDC 1.1)", connector="mini-USB / micro-USB",
        battery="BC50 / BT60 / BX40", bands="GSM 850/900/1800/1900 + UMTS 2100",
        firmware_format=".shx / .sbf", firmware_tool="RSD Lite (externí)", display="240x320",
        risks="Ověřit bootloader (RSA); záloha PDS, downgrade často nemožný."),
    "Motorola Linux (EZX)": dict(java="MIDP 2.0 (CLDC 1.1)", connector="mini-USB",
        battery="BC50 / BT60", bands="GSM 850/900/1800/1900", firmware_format=".shx (Linux AP/BP)",
        firmware_tool="RSD Lite (externí)", display="240x320",
        risks="AP a BP části musí sedět; záloha před flashováním."),
    "Motorola Windows Mobile": dict(java="MIDP 2.0 (CLDC 1.1)", connector="mini-USB",
        battery="BT60 / BC50", bands="GSM 900/1800/1900 + UMTS 2100", firmware_format="ROM image",
        firmware_tool="RSD Lite / RUU (externí)", display="240x320",
        risks="Ověřit CID/region ROM; záloha před flashováním."),
    "LG (feature)": dict(java="MIDP 2.0 (CLDC 1.1)", connector="LG 18pin / micro-USB",
        battery="LGIP-470N / LGIP-531A", bands="GSM 900/1800/1900", firmware_format=".bin / .mot",
        firmware_tool="GSMulti / LGMDP (externí)", display="176x220",
        risks="Ověřit přesný model a region; záloha NV/fullflash."),
    "LG 3G": dict(java="MIDP 2.0 (CLDC 1.1)", connector="LG 18pin / micro-USB",
        battery="LGIP-470N / LGIP-531A", bands="GSM 900/1800/1900 + UMTS 2100",
        firmware_format=".bin / .dz", firmware_tool="LGMDP / GSMulti (externí)", display="240x320",
        risks="Ověřit model a region; záloha NV, po flashi obnova NV položek."),
    "Siemens (EGOLD)": dict(java="MIDP 1.0/2.0 (CLDC 1.0)", connector="Lumberg (DCA-500/510)",
        battery="EBA-510 / EBA-540", bands="GSM 900/1800/1900", firmware_format="WinSwup .exe / fullflash",
        firmware_tool="WinSwup / V_Klay (externí)", display="128x160",
        risks="Záloha fullflash a EEPROM; ověřit variantu (mapování kláves/displeje)."),
    "Siemens x65/x75 (SGOLD)": dict(java="MIDP 2.0 (CLDC 1.1)", connector="Lumberg (DCA-510/512/540)",
        battery="EBA-660 / EBA-670", bands="GSM 900/1800/1900", firmware_format="WinSwup .exe / fullflash (FW89)",
        firmware_tool="WinSwup / x65flasher / PapuaUtils (externí)", display="132x176",
        risks="Záloha fullflash, EEPROM a bootcore; ověřit SW variantu a hash."),
    "BenQ-Siemens": dict(java="MIDP 2.0 (CLDC 1.1)", connector="Lumberg / mini-USB (DCA-540)",
        battery="EBA-660 / EBA-670", bands="GSM 850/900/1800/1900 + UMTS 2100",
        firmware_format="WinSwup .exe / fullflash", firmware_tool="WinSwup / x65flasher (externí)",
        display="240x320",
        risks="Záloha fullflash a EEPROM; ověřit variantu přístroje."),
    "Alcatel One Touch": dict(java="MIDP 2.0 (CLDC 1.1)", connector="micro-USB / Alcatel 10pin",
        battery="CAB31W0000C1 / CAB22B0000C1", bands="GSM 850/900/1800/1900",
        firmware_format="firmware balíček výrobce", firmware_tool="Alcatel OTU / servisní box (externí)",
        display="176x220",
        risks="Ověřit přesný OT model a PID; záloha před zásahem."),
    "Philips": dict(java="MIDP 2.0 (CLDC 1.1)", connector="Philips systémový konektor / mini-USB",
        battery="AB1000DWML / AB2000DWML", bands="GSM 900/1800/1900",
        firmware_format="firmware balíček výrobce", firmware_tool="servisní box (externí)",
        display="176x220",
        risks="Firmware vzácný; záloha fullflash před zásahem."),
    "Panasonic": dict(java="MIDP 2.0 (CLDC 1.1)", connector="Panasonic systémový konektor",
        battery="EB-BSX... / interní Li-Ion", bands="GSM 900/1800/1900",
        firmware_format="firmware balíček výrobce", firmware_tool="servisní box (externí)",
        display="176x220",
        risks="Firmware vzácný; ověřit variantu, záloha fullflash."),
    "Sharp": dict(java="MIDP 2.0 (CLDC 1.1)", connector="Sharp systémový konektor",
        battery="XN-1BT... / interní Li-Ion", bands="GSM 900/1800/1900 + UMTS 2100",
        firmware_format="firmware balíček výrobce", firmware_tool="servisní box (externí)",
        display="240x320",
        risks="Často operátorské varianty (Vodafone); ověřit přesný typ."),
    "Sagem": dict(java="MIDP 2.0 (CLDC 1.1)", connector="Sagem systémový konektor / mini-USB",
        battery="Li-Ion (modelová řada)", bands="GSM 900/1800/1900",
        firmware_format="firmware balíček výrobce", firmware_tool="servisní box (externí)",
        display="176x220",
        risks="Firmware vzácný; záloha fullflash a EEPROM."),
    "Huawei (staré feature)": dict(java="MIDP 2.0 (CLDC 1.1)", connector="mini-USB / micro-USB",
        battery="HB4F1 / HB5A2", bands="GSM 850/900/1800/1900 + UMTS 2100",
        firmware_format="firmware balíček výrobce", firmware_tool="servisní box / výrobní nástroj (externí)",
        display="176x220",
        risks="Ověřit přesný model a region; záloha NV."),
    "ZTE (staré feature)": dict(java="MIDP 2.0 (CLDC 1.1)", connector="mini-USB / micro-USB",
        battery="Li-Ion (modelová řada)", bands="GSM 850/900/1800/1900 + UMTS 2100",
        firmware_format="firmware balíček výrobce", firmware_tool="servisní box / výrobní nástroj (externí)",
        display="176x220",
        risks="Ověřit přesný model a region; záloha NV."),
    "MTK feature": dict(java="MIDP 2.0 (CLDC 1.1)", connector="micro-USB (MTK VCOM) / UART",
        battery="BL-4C / BL-5C klon", bands="GSM 850/900/1800/1900",
        firmware_format="scatter / fullflash .bin", firmware_tool="MTK Flash Tool / Miracle (externí)",
        display="240x320",
        risks="Záloha fullflash a NVRAM; špatný scatter = brick, ověřit čip a flash ID."),
    "Spreadtrum feature": dict(java="MIDP 2.0 (CLDC 1.1)", connector="micro-USB (Spreadtrum USB)",
        battery="BL-4C / BL-5C klon", bands="GSM 850/900/1800/1900",
        firmware_format=".pac balíček", firmware_tool="ResearchDownload / spd_dump (externí)",
        display="240x320",
        risks="Záloha NV a fullflash; .pac musí sedět k přesnému modelu."),
}

# Concrete values for well-known models: (brand, model) -> field overrides.
OVERRIDES = {
    ("Nokia", "3310"): dict(type="NHM-5", battery="BMC-3", connector="spodní servisní konektor (DAU-9P)",
        java="", bands="GSM 900/1800", risks="Klasika DCT3; bez USB, PPM jazyk dle regionu, záloha EEPROM."),
    ("Nokia", "3410"): dict(type="NHM-2", java="MIDP 1.0 (CLDC 1.0)", battery="BLC-2"),
    ("Nokia", "3510i"): dict(type="RH-9", java="MIDP 1.0 (CLDC 1.0)", battery="BLC-2"),
    ("Nokia", "6310i"): dict(type="NPL-1", java="MIDP 1.0 (CLDC 1.0)", battery="BPS-2"),
    ("Nokia", "1100"): dict(type="RH-18", battery="BL-5C", java=""),
    ("Nokia", "1600"): dict(type="RH-64", battery="BL-5C"),
    ("Nokia", "2610"): dict(type="RH-86", battery="BL-5C"),
    ("Nokia", "6230"): dict(type="RH-12", battery="BL-5C", firmware_latest="5.50"),
    ("Nokia", "6230i"): dict(type="RM-72", battery="BL-5C", firmware_latest="3.89"),
    ("Nokia", "6131"): dict(type="RM-115", battery="BL-4C"),
    ("Nokia", "6233"): dict(type="RM-145", battery="BL-5C"),
    ("Nokia", "6280"): dict(type="RM-78", battery="BL-5C"),
    ("Nokia", "6300"): dict(type="RM-217", battery="BL-4C", firmware_latest="07.30",
        connector="mini-USB (CA-53/DKU-2)"),
    ("Nokia", "3110 Classic"): dict(type="RM-237", battery="BL-5C"),
    ("Nokia", "2700 Classic"): dict(type="RM-561", battery="BL-5C"),
    ("Nokia", "2630"): dict(type="RM-298", battery="BL-4B"),
    ("Nokia", "2760"): dict(type="RM-258", battery="BL-4B"),
    ("Nokia", "3500 Classic"): dict(type="RM-272", battery="BL-4C"),
    ("Nokia", "5200"): dict(type="RM-174", battery="BL-5B"),
    ("Nokia", "5300"): dict(type="RM-146", battery="BL-5B"),
    ("Nokia", "5310 XpressMusic"): dict(type="RM-303", battery="BL-4CT"),
    ("Nokia", "5610 XpressMusic"): dict(type="RM-242", battery="BP-5M"),
    ("Nokia", "6120 Classic"): dict(type="RM-243", battery="BL-5B"),
    ("Nokia", "6500 Classic"): dict(type="RM-265", battery="BL-6P"),
    ("Nokia", "6500 Slide"): dict(type="RM-240", battery="BP-5M"),
    ("Nokia", "6700 Classic"): dict(type="RM-470", battery="BL-6Q"),
    ("Nokia", "7370"): dict(type="RM-70", battery="BL-4B"),
    ("Nokia", "8800"): dict(type="RM-13", battery="BL-5X"),
    ("Nokia", "C3-00"): dict(type="RM-614", battery="BL-5J"),
    ("Nokia", "X2-00"): dict(type="RM-618", battery="BL-4C"),
    ("Nokia", "105"): dict(type="RM-908", battery="BL-5CB", java=""),
    ("Nokia", "206"): dict(type="RM-872", battery="BL-4U"),
    ("Nokia", "301"): dict(type="RM-839", battery="BL-4U"),
    ("Nokia", "515"): dict(type="RM-952", battery="BL-4U"),
    ("Nokia", "N73"): dict(type="RM-133", battery="BP-6M", firmware_latest="4.0839.42.2"),
    ("Nokia", "N95"): dict(type="RM-159", battery="BL-5F", firmware_latest="35.0.002"),
    ("Nokia", "N95 8GB"): dict(type="RM-320", battery="BL-6F"),
    ("Nokia", "E71"): dict(type="RM-346", battery="BP-4L", firmware_latest="510.21.009"),
    ("Nokia", "E52"): dict(type="RM-469", battery="BP-4L"),
    ("Sony Ericsson", "K750i"): dict(battery="BST-37", firmware_latest="R1DB001",
        risks="DB2010 CID49/51/52; záloha GDFS, cross-flash na W800i možný po záloze."),
    ("Sony Ericsson", "W800i"): dict(battery="BST-37", firmware_latest="R1BC002"),
    ("Sony Ericsson", "W810i"): dict(battery="BST-37", firmware_latest="R4EA031"),
    ("Sony Ericsson", "K800i"): dict(battery="BST-33", firmware_latest="R8BF003"),
    ("Sony Ericsson", "W850i"): dict(battery="BST-33", firmware_latest="R1KG001"),
    ("Sony Ericsson", "K850i"): dict(battery="BST-38"),
    ("Sony Ericsson", "T610"): dict(battery="BST-25"),
    ("Sony Ericsson", "C905"): dict(battery="BST-38"),
    ("Samsung", "E250"): dict(battery="AB463446BU",
        risks="BIN+TFS ze stejné verze; záloha EEPROM, ověřit SGH-E250 vs E250i/D variantu."),
    ("Samsung", "D900"): dict(battery="AB603443CU"),
    ("Samsung", "U600"): dict(battery="AB553446BU"),
    ("Motorola", "RAZR V3"): dict(battery="BR50",
        risks="Ověřit bootloader (07.D0/08.26 apod.); záloha PDS, monster pack dle operátora."),
    ("Siemens", "S65"): dict(battery="EBA-660"),
    ("Siemens", "CX65"): dict(battery="EBA-660"),
    ("LG", "Chocolate KG800"): dict(battery="LGIP-430N"),
}

# Model tokens: "model,year,platform,display[,type]" separated by ";".
# Display "-" means platform default. Years are launch years (approx. for
# regional variants). This is a curated popular-European selection, not a
# complete vendor list.
MODELS = {}

MODELS["Nokia"] = """
3210,1999,Nokia DCT3,84x48,NSE-8; 3310,2000,Nokia DCT3,84x48; 3330,2001,Nokia DCT3,84x48;
3350,2001,Nokia DCT3,96x65; 3410,2002,Nokia DCT3,96x65; 3510,2002,Nokia DCT3,96x65;
3510i,2002,Nokia DCT3,96x65; 3610,2002,Nokia DCT3,96x65; 5210,2001,Nokia DCT3,84x48;
5510,2001,Nokia DCT3,84x48; 6210,2000,Nokia DCT3,96x60; 6250,2000,Nokia DCT3,96x60;
6310,2001,Nokia DCT3,96x65; 6310i,2002,Nokia DCT3,96x65; 6510,2001,Nokia DCT3,96x60;
7110,1999,Nokia DCT3,96x65; 8210,1999,Nokia DCT3,84x48; 8250,2001,Nokia DCT3,84x48;
8310,2001,Nokia DCT3,84x48; 8850,1999,Nokia DCT3,84x48; 8890,2000,Nokia DCT3,84x48;
8910,2002,Nokia DCT3,84x48; 8910i,2003,Nokia DCT3,84x48; 2100,2003,Nokia DCT3,84x48;
1100,2003,Nokia DCT4 / S40,96x68; 1101,2005,Nokia DCT4 / S40,96x68; 1110,2005,Nokia DCT4 / S40,96x68;
1600,2005,Nokia DCT4 / S40,128x128; 2300,2003,Nokia DCT4 / S40,96x68; 2310,2006,Nokia DCT4 / S40,96x68;
2600,2004,Nokia DCT4 / S40,128x128; 2610,2006,Nokia DCT4 / S40,128x128; 2650,2004,Nokia DCT4 / S40,128x128;
3100,2003,Nokia DCT4 / S40,128x128; 3120,2004,Nokia DCT4 / S40,128x128; 3200,2003,Nokia DCT4 / S40,128x128;
3220,2004,Nokia DCT4 / S40,128x128; 5070,2007,Nokia DCT4 / S40,128x160; 5100,2003,Nokia DCT4 / S40,128x128;
5140,2004,Nokia DCT4 / S40,128x128; 5140i,2005,Nokia DCT4 / S40,128x128; 6020,2004,Nokia DCT4 / S40,128x128;
6021,2005,Nokia DCT4 / S40,128x128; 6030,2005,Nokia DCT4 / S40,128x128; 6060,2005,Nokia DCT4 / S40,128x160;
6070,2006,Nokia DCT4 / S40,128x160; 6080,2006,Nokia DCT4 / S40,128x160; 6100,2002,Nokia DCT4 / S40,128x128;
6101,2005,Nokia DCT4 / S40,128x160; 6103,2006,Nokia DCT4 / S40,128x160; 6111,2005,Nokia DCT4 / S40,128x160;
6125,2006,Nokia DCT4 / S40,128x160; 6170,2004,Nokia DCT4 / S40,128x160; 6200,2003,Nokia DCT4 / S40,128x128;
6220,2003,Nokia DCT4 / S40,128x128; 6230,2004,Nokia DCT4 / S40,128x128; 6230i,2005,Nokia DCT4 / S40,208x208;
6610,2002,Nokia DCT4 / S40,128x128; 6610i,2004,Nokia DCT4 / S40,128x128; 6800,2003,Nokia DCT4 / S40,128x128;
6810,2004,Nokia DCT4 / S40,128x128; 6820,2004,Nokia DCT4 / S40,128x128; 6822,2005,Nokia DCT4 / S40,128x128;
7200,2004,Nokia DCT4 / S40,128x128; 7210,2002,Nokia DCT4 / S40,128x128; 7250,2003,Nokia DCT4 / S40,128x128;
7250i,2003,Nokia DCT4 / S40,128x128; 7260,2004,Nokia DCT4 / S40,128x128; 7270,2004,Nokia DCT4 / S40,128x160;
7280,2004,Nokia DCT4 / S40,104x208; 7360,2005,Nokia DCT4 / S40,128x160; 7600,2003,Nokia DCT4 / S40,128x160;
8800 Sirocco,2006,Nokia BB5 / S40,208x208; 1200,2007,Nokia BB5 / S40,96x68; 1208,2007,Nokia BB5 / S40,96x68;
1280,2010,Nokia BB5 / S40,96x68; 1650,2007,Nokia BB5 / S40,128x160; 1680 Classic,2008,Nokia BB5 / S40,128x160;
1800,2010,Nokia BB5 / S40,128x160; 2220 Slide,2010,Nokia BB5 / S40,128x160; 2323 Classic,2009,Nokia BB5 / S40,128x160;
2330 Classic,2009,Nokia BB5 / S40,128x160; 2630,2007,Nokia BB5 / S40,128x160; 2660,2007,Nokia BB5 / S40,128x160;
2680 Slide,2008,Nokia BB5 / S40,128x160; 2690,2009,Nokia BB5 / S40,128x160; 2700 Classic,2009,Nokia BB5 / S40,240x320;
2710 Navigation,2010,Nokia BB5 / S40,240x320; 2720 Fold,2009,Nokia BB5 / S40,128x160; 2730 Classic,2009,Nokia BB5 / S40,240x320;
2760,2007,Nokia BB5 / S40,128x160; 3109 Classic,2007,Nokia BB5 / S40,128x160; 3110 Classic,2007,Nokia BB5 / S40,128x160;
3120 Classic,2008,Nokia BB5 / S40,240x320; 3500 Classic,2007,Nokia BB5 / S40,128x160; 3600 Slide,2008,Nokia BB5 / S40,240x320;
3610 Fold,2008,Nokia BB5 / S40,128x160; 3710 Fold,2009,Nokia BB5 / S40,240x320; 3720 Classic,2009,Nokia BB5 / S40,240x320;
5000,2008,Nokia BB5 / S40,240x320; 5030 XpressRadio,2009,Nokia BB5 / S40,128x160; 5200,2006,Nokia BB5 / S40,128x160;
5220 XpressMusic,2008,Nokia BB5 / S40,240x320; 5300,2006,Nokia BB5 / S40,240x320; 5310 XpressMusic,2007,Nokia BB5 / S40,240x320;
5610 XpressMusic,2007,Nokia BB5 / S40,240x320; 6085,2006,Nokia BB5 / S40,128x160; 6086,2007,Nokia BB5 / S40,128x160;
6131,2006,Nokia BB5 / S40,240x320; 6133,2006,Nokia BB5 / S40,240x320; 6136,2010,Nokia BB5 / S40,240x320;
6151,2006,Nokia BB5 / S40,128x160; 6208 Classic,2009,Nokia BB5 / S40,240x320; 6212 Classic,2008,Nokia BB5 / S40,240x320;
6216 Classic,2009,Nokia BB5 / S40,240x320; 6233,2006,Nokia BB5 / S40,240x320; 6234,2006,Nokia BB5 / S40,240x320;
6267,2007,Nokia BB5 / S40,240x320; 6270,2005,Nokia BB5 / S40,240x320; 6280,2005,Nokia BB5 / S40,240x320;
6300,2007,Nokia BB5 / S40,240x320; 6300i,2008,Nokia BB5 / S40,240x320; 6303 Classic,2009,Nokia BB5 / S40,240x320;
6303i,2010,Nokia BB5 / S40,240x320; 6316 Slide,2009,Nokia BB5 / S40,240x320; 6500 Classic,2007,Nokia BB5 / S40,240x320;
6500 Slide,2007,Nokia BB5 / S40,240x320; 6555,2007,Nokia BB5 / S40,240x320; 6600 Fold,2008,Nokia BB5 / S40,240x320;
6600 Slide,2008,Nokia BB5 / S40,240x320; 6600i Slide,2009,Nokia BB5 / S40,240x320; 6700 Classic,2009,Nokia BB5 / S40,240x320;
6700 Slide,2010,Nokia BB5 / S40,240x320; 7020,2009,Nokia BB5 / S40,240x320; 7070 Prism,2008,Nokia BB5 / S40,128x160;
7100 Supernova,2008,Nokia BB5 / S40,240x320; 7210 Supernova,2008,Nokia BB5 / S40,240x320; 7230,2010,Nokia BB5 / S40,240x320;
7310 Supernova,2008,Nokia BB5 / S40,240x320; 7370,2006,Nokia BB5 / S40,240x320; 7380,2005,Nokia BB5 / S40,208x208;
7390,2006,Nokia BB5 / S40,240x320; 7500 Prism,2007,Nokia BB5 / S40,240x320; 7510 Supernova,2008,Nokia BB5 / S40,240x320;
7610 Supernova,2008,Nokia BB5 / S40,240x320; 7900 Prism,2007,Nokia BB5 / S40,240x320; 7910 Supernova,2008,Nokia BB5 / S40,240x320;
8600 Luna,2007,Nokia BB5 / S40,240x320; 8800,2005,Nokia BB5 / S40,208x208; 8800 Arte,2007,Nokia BB5 / S40,240x320;
8800 Carbon Arte,2008,Nokia BB5 / S40,240x320; 8800 Sapphire Arte,2007,Nokia BB5 / S40,240x320; C1-00,2010,Nokia BB5 / S40,128x160;
C1-01,2010,Nokia BB5 / S40,128x160; C2-00,2010,Nokia BB5 / S40,128x160; C2-01,2010,Nokia BB5 / S40,128x160;
C2-02,2011,Nokia BB5 / S40,240x320; C2-03,2011,Nokia BB5 / S40,240x320; C3-00,2010,Nokia BB5 / S40,320x240;
C3-01,2010,Nokia BB5 / S40,240x320; X1-00,2011,Nokia BB5 / S40,128x160; X2-00,2010,Nokia BB5 / S40,240x320;
X2-01,2011,Nokia BB5 / S40,320x240; X2-02,2012,Nokia BB5 / S40,240x320; X3-00,2009,Nokia BB5 / S40,240x320;
X3-02,2010,Nokia BB5 / S40,240x320; 100,2011,Nokia BB5 / S40,128x160; 101,2011,Nokia BB5 / S40,128x160;
105,2013,Nokia BB5 / S40,128x128; 106,2013,Nokia BB5 / S40,128x128; 112,2012,Nokia BB5 / S40,128x160;
206,2012,Nokia BB5 / S40,240x320; 301,2013,Nokia BB5 / S40,240x320; 515,2013,Nokia BB5 / S40,240x320;
Asha 200,2011,Nokia S40 (Asha),320x240; Asha 201,2011,Nokia S40 (Asha),320x240; Asha 202,2012,Nokia S40 (Asha),240x320;
Asha 203,2012,Nokia S40 (Asha),240x320; Asha 205,2012,Nokia S40 (Asha),320x240; Asha 210,2013,Nokia S40 (Asha),320x240;
Asha 300,2011,Nokia S40 (Asha),240x320; Asha 302,2012,Nokia S40 (Asha),320x240; Asha 303,2011,Nokia S40 (Asha),320x240;
Asha 305,2012,Nokia S40 (Asha),240x400; Asha 306,2012,Nokia S40 (Asha),240x400; Asha 308,2012,Nokia S40 (Asha),240x400;
Asha 309,2012,Nokia S40 (Asha),240x400; Asha 310,2013,Nokia S40 (Asha),240x400; Asha 311,2012,Nokia S40 (Asha),240x400;
Asha 501,2013,Nokia S40 (Asha),240x320; Asha 502,2013,Nokia S40 (Asha),240x320; Asha 503,2013,Nokia S40 (Asha),240x320;
3230,2005,Nokia BB5 / S60,176x208; 3250,2006,Nokia BB5 / S60,176x208; 3650,2003,Nokia DCT4 / S40,176x208;
5320 XpressMusic,2008,Nokia BB5 / S60,240x320; 5500 Sport,2006,Nokia BB5 / S60,208x208; 5700 XpressMusic,2007,Nokia BB5 / S60,240x320;
5730 XpressMusic,2009,Nokia BB5 / S60,240x320; 6110 Navigator,2007,Nokia BB5 / S60,240x320; 6120 Classic,2007,Nokia BB5 / S60,240x320;
6121 Classic,2007,Nokia BB5 / S60,240x320; 6210 Navigator,2008,Nokia BB5 / S60,240x320; 6220 Classic,2008,Nokia BB5 / S60,240x320;
6260,2004,Nokia BB5 / S60,176x208; 6290,2006,Nokia BB5 / S60,240x320; 6600,2003,Nokia DCT4 / S40,176x208;
6630,2004,Nokia BB5 / S60,176x208; 6650,2002,Nokia BB5 / S60,128x160; 6670,2004,Nokia DCT4 / S40,176x208;
6680,2005,Nokia BB5 / S60,176x208; 6681,2005,Nokia BB5 / S60,176x208; 6710 Navigator,2009,Nokia BB5 / S60,240x320;
6720 Classic,2009,Nokia BB5 / S60,240x320; 6730 Classic,2009,Nokia BB5 / S60,240x320; 6760 Slide,2009,Nokia BB5 / S60,320x240;
6790 Surge,2009,Nokia BB5 / S60,240x320; 7610,2004,Nokia DCT4 / S40,176x208; 7650,2002,Nokia DCT4 / S40,176x208;
7710,2004,Nokia DCT4 / S40,640x320; 9210 Communicator,2000,Nokia DCT4 / S40,640x200; 9210i Communicator,2002,Nokia DCT4 / S40,640x200;
9300 Communicator,2004,Nokia BB5 / S60,640x200; 9300i Communicator,2005,Nokia BB5 / S60,640x200; 9500 Communicator,2004,Nokia BB5 / S60,640x200;
E50,2006,Nokia BB5 / S60,240x320; E51,2007,Nokia BB5 / S60,240x320; E52,2009,Nokia BB5 / S60,240x320;
E55,2009,Nokia BB5 / S60,240x320; E60,2005,Nokia BB5 / S60,352x416; E61,2006,Nokia BB5 / S60,320x240;
E61i,2007,Nokia BB5 / S60,320x240; E63,2008,Nokia BB5 / S60,320x240; E65,2007,Nokia BB5 / S60,240x320;
E66,2008,Nokia BB5 / S60,240x320; E70,2006,Nokia BB5 / S60,352x416; E71,2008,Nokia BB5 / S60,320x240;
E72,2009,Nokia BB5 / S60,320x240; E73 Mode,2010,Nokia BB5 / S60,320x240; E75,2009,Nokia BB5 / S60,240x320;
E90 Communicator,2007,Nokia BB5 / S60,800x352; N70,2005,Nokia BB5 / S60,176x208; N71,2006,Nokia BB5 / S60,240x320;
N73,2006,Nokia BB5 / S60,240x320; N76,2007,Nokia BB5 / S60,240x320; N78,2008,Nokia BB5 / S60,240x320;
N79,2008,Nokia BB5 / S60,240x320; N80,2006,Nokia BB5 / S60,352x416; N81,2007,Nokia BB5 / S60,240x320;
N82,2007,Nokia BB5 / S60,240x320; N85,2008,Nokia BB5 / S60,240x320; N86 8MP,2009,Nokia BB5 / S60,240x320;
N90,2005,Nokia BB5 / S60,352x416; N91,2006,Nokia BB5 / S60,176x208; N93,2006,Nokia BB5 / S60,240x320;
N93i,2007,Nokia BB5 / S60,240x320; N95,2007,Nokia BB5 / S60,240x320; N95 8GB,2007,Nokia BB5 / S60,240x320;
N96,2008,Nokia BB5 / S60,240x320; N97,2009,Nokia BB5 / S60,360x640; N97 Mini,2009,Nokia BB5 / S60,360x640;
C5-00,2010,Nokia BB5 / S60,240x320; C5-03,2010,Nokia BB5 / S60,360x640; C6-00,2010,Nokia BB5 / S60,360x640;
C6-01,2010,Nokia BB5 / S60,360x640; C7-00,2010,Nokia BB5 / S60,360x640; X6-00,2009,Nokia BB5 / S60,360x640;
N-Gage,2003,Nokia DCT4 / S40,176x208; N-Gage QD,2004,Nokia DCT4 / S40,176x208;
"""

MODELS["Sony Ericsson"] = """
G502,2008,Sony Ericsson A2,240x320; G700,2008,Sony Ericsson UIQ,240x320; G705,2008,Sony Ericsson A2,240x320;
G900,2008,Sony Ericsson UIQ,240x320; X1,2008,Sony Ericsson Windows Mobile,480x800; X2,2009,Sony Ericsson Windows Mobile,480x800;
T68i,2002,Sony Ericsson (před A1),101x80; T100,2002,Sony Ericsson (před A1),96x64; T105,2003,Sony Ericsson (před A1),96x64;
T200,2002,Sony Ericsson (před A1),101x80; T230,2003,Sony Ericsson (před A1),101x80; T290i,2004,Sony Ericsson (před A1),101x80;
T300,2002,Sony Ericsson (před A1),101x80; T310,2003,Sony Ericsson (před A1),101x80; T600,2002,Sony Ericsson (před A1),96x64;
T610,2003,Sony Ericsson (před A1),128x160; T630,2003,Sony Ericsson (před A1),128x160; T650i,2007,Sony Ericsson A1,240x320;
Z200,2003,Sony Ericsson (před A1),128x128; Z300i,2005,Sony Ericsson (před A1),128x128; Z310i,2007,Sony Ericsson A1,128x160;
Z500,2004,Sony Ericsson (před A1),128x160; Z520i,2005,Sony Ericsson A1,128x160; Z530i,2006,Sony Ericsson A1,128x160;
Z550i,2006,Sony Ericsson A1,176x220; Z555i,2008,Sony Ericsson A1,176x220; Z600,2003,Sony Ericsson (před A1),128x160;
Z610i,2006,Sony Ericsson A1,176x220; Z710i,2006,Sony Ericsson A1,176x220; Z750i,2007,Sony Ericsson A2,240x320;
Z770i,2008,Sony Ericsson A2,240x320; Z780i,2008,Sony Ericsson A2,240x320; K200i,2007,Sony Ericsson A1,128x128;
K220i,2007,Sony Ericsson A1,128x128; K300i,2005,Sony Ericsson A1,128x128; K310i,2006,Sony Ericsson A1,128x160;
K320i,2006,Sony Ericsson A1,128x160; K330,2009,Sony Ericsson A1,128x160; K500i,2004,Sony Ericsson A1,128x160;
K510i,2006,Sony Ericsson A1,128x160; K530i,2007,Sony Ericsson A1,176x220; K550i,2007,Sony Ericsson A1,176x220;
K600i,2005,Sony Ericsson A1,176x220; K608i,2005,Sony Ericsson A1,176x220; K610i,2006,Sony Ericsson A1,176x220;
K618i,2006,Sony Ericsson A1,176x220; K630i,2007,Sony Ericsson A2,176x220; K660i,2008,Sony Ericsson A2,176x220;
K700i,2004,Sony Ericsson A1,176x220; K750i,2005,Sony Ericsson A1,176x220; K770i,2007,Sony Ericsson A1,240x320;
K790i,2006,Sony Ericsson A1,240x320; K800i,2006,Sony Ericsson A1,240x320; K810i,2007,Sony Ericsson A1,240x320;
K850i,2007,Sony Ericsson A2,240x320; K858i,2007,Sony Ericsson A2,240x320; W200i,2007,Sony Ericsson A1,128x160;
W205,2009,Sony Ericsson A1,128x160; W300i,2006,Sony Ericsson A1,128x160; W350i,2008,Sony Ericsson A1,176x220;
W380i,2008,Sony Ericsson A1,176x220; W395,2009,Sony Ericsson A1,176x220; W550i,2005,Sony Ericsson A1,176x220;
W580i,2007,Sony Ericsson A1,240x320; W595,2008,Sony Ericsson A2,240x320; W600i,2005,Sony Ericsson A1,176x220;
W610i,2007,Sony Ericsson A1,176x220; W660i,2007,Sony Ericsson A1,176x220; W700i,2006,Sony Ericsson A1,176x220;
W710i,2006,Sony Ericsson A1,176x220; W760i,2008,Sony Ericsson A2,240x320; W800i,2005,Sony Ericsson A1,176x220;
W810i,2006,Sony Ericsson A1,176x220; W850i,2006,Sony Ericsson A1,240x320; W880i,2007,Sony Ericsson A1,240x320;
W890i,2008,Sony Ericsson A2,240x320; W900i,2005,Sony Ericsson A1,240x320; W902,2008,Sony Ericsson A2,240x320;
W910i,2007,Sony Ericsson A2,240x320; W950i,2006,Sony Ericsson UIQ,240x320; W960i,2007,Sony Ericsson UIQ,240x320;
W980,2008,Sony Ericsson A2,240x320; W995,2009,Sony Ericsson A2,240x320; C510,2009,Sony Ericsson A2,240x320;
C702,2008,Sony Ericsson A2,240x320; C901,2009,Sony Ericsson A2,240x320; C902,2008,Sony Ericsson A2,240x320;
C903,2009,Sony Ericsson A2,240x320; C905,2008,Sony Ericsson A2,240x320; J100i,2006,Sony Ericsson A1,96x64;
J110i,2007,Sony Ericsson A1,96x64; J120i,2007,Sony Ericsson A1,96x64; J132,2008,Sony Ericsson A1,128x128;
J200i,2004,Sony Ericsson (před A1),128x128; J210i,2005,Sony Ericsson A1,128x128; J220i,2005,Sony Ericsson A1,128x128;
J230i,2005,Sony Ericsson A1,128x128; J300i,2005,Sony Ericsson A1,128x128; S302,2008,Sony Ericsson A1,176x220;
S312,2009,Sony Ericsson A1,176x220; S500i,2007,Sony Ericsson A1,240x320; S700i,2004,Sony Ericsson A1,240x320;
F100 Jalou,2009,Sony Ericsson A2,240x320; F305,2008,Sony Ericsson A1,176x220; M600i,2006,Sony Ericsson UIQ,240x320;
P800,2002,Sony Ericsson UIQ,208x320; P900,2003,Sony Ericsson UIQ,208x320; P910i,2004,Sony Ericsson UIQ,208x320;
P990i,2006,Sony Ericsson UIQ,240x320; P1i,2007,Sony Ericsson UIQ,240x320; R300,2008,Sony Ericsson A1,128x160;
W100i Spiro,2010,Sony Ericsson A1,240x320; W20 Zylo,2010,Sony Ericsson A2,240x320; U100i Yari,2009,Sony Ericsson A2,240x320;
U10i Aino,2009,Sony Ericsson A2,240x320; U1i Satio,2009,Sony Ericsson A2,360x640; U5i Vivaz,2010,Sony Ericsson A2,360x640;
J10i Elm,2010,Sony Ericsson A2,240x320; J20i Hazel,2010,Sony Ericsson A2,240x320; J108i Cedar,2010,Sony Ericsson A2,240x320;
J105i Naite,2009,Sony Ericsson A2,240x320; M1i Aspen,2010,Sony Ericsson Windows Mobile,240x320; CK15i txt pro,2011,Sony Ericsson A1,240x400;
WT13i Mix Walkman,2011,Sony Ericsson A1,240x400; CK13i txt,2011,Sony Ericsson A1,240x320; X5 Pureness,2009,Sony Ericsson A2,240x320;
T707,2009,Sony Ericsson A2,240x320; T715,2009,Sony Ericsson A2,240x320; T303,2008,Sony Ericsson A1,128x160;
T280i,2008,Sony Ericsson A1,128x160; T250i,2007,Sony Ericsson A1,128x160; T270i,2008,Sony Ericsson A1,128x160;
T272i,2008,Sony Ericsson A1,128x160; K205i,2007,Sony Ericsson A1,128x128; W302,2008,Sony Ericsson A1,176x220;
W303,2008,Sony Ericsson A1,176x220; W508,2009,Sony Ericsson A2,240x320; W705,2009,Sony Ericsson A2,240x320;
"""

MODELS["Samsung"] = """
A100,2000,Samsung SGH,128x64; A200,2001,Samsung SGH,128x64; A300,2001,Samsung SGH,128x64;
A400,2001,Samsung SGH,128x64; A500,2002,Samsung SGH,128x128; A800,2002,Samsung SGH,128x128;
G400,2008,Samsung SGH,240x320; G600,2007,Samsung SGH,240x320; G810,2008,Samsung SGH 3G,240x320;
X100,2004,Samsung SGH,128x128; X150,2005,Samsung SGH,128x128; X160,2005,Samsung SGH,128x128;
X200,2005,Samsung SGH,128x128; X300,2005,Samsung SGH,128x128; X400,2003,Samsung SGH,128x128;
X450,2004,Samsung SGH,128x128; X460,2004,Samsung SGH,128x128; X480,2004,Samsung SGH,128x128;
X490,2004,Samsung SGH,128x128; X500,2005,Samsung SGH,128x128; X600,2003,Samsung SGH,128x128;
X660,2005,Samsung SGH,128x128; X700,2005,Samsung SGH,176x220; X800,2005,Samsung SGH,176x220;
X820,2006,Samsung SGH,220x176; X830,2006,Samsung SGH,128x220; X840,2006,Samsung SGH,176x220;
X850,2006,Samsung SGH,176x220; C100,2003,Samsung SGH,128x128; C200,2004,Samsung SGH,128x128;
C250,2006,Samsung SGH,128x128; C300,2006,Samsung SGH,128x160; C400,2007,Samsung SGH,128x160;
D500,2004,Samsung SGH,176x220; D520,2006,Samsung SGH,176x220; D600,2005,Samsung SGH,240x320;
D780,2008,Samsung SGH,220x176; D800,2006,Samsung SGH,240x320; D820,2006,Samsung SGH,240x320;
D830,2006,Samsung SGH,240x320; D840,2006,Samsung SGH,240x320; D880,2007,Samsung SGH,240x320;
D900,2006,Samsung SGH,240x320; D900i,2007,Samsung SGH,240x320; D980,2008,Samsung SGH,240x320;
E100,2004,Samsung SGH,128x160; E110,2005,Samsung SGH,128x128; E120,2005,Samsung SGH,128x128;
E130,2005,Samsung SGH,128x128; E200,2007,Samsung SGH,128x160; E210,2007,Samsung SGH,128x160;
E220,2005,Samsung SGH,128x160; E230,2005,Samsung SGH,128x160; E250,2006,Samsung SGH,128x160;
E300,2004,Samsung SGH,128x160; E310,2004,Samsung SGH,128x160; E330,2004,Samsung SGH,128x160;
E350,2005,Samsung SGH,176x220; E370,2006,Samsung SGH,176x220; E400,2005,Samsung SGH,128x160;
E500,2005,Samsung SGH,176x220; E600,2004,Samsung SGH,128x160; E700,2003,Samsung SGH,128x160;
E710,2004,Samsung SGH,128x160; E720,2005,Samsung SGH,176x220; E730,2005,Samsung SGH,176x220;
E770,2006,Samsung SGH,176x220; E800,2004,Samsung SGH,128x160; E840,2007,Samsung SGH,240x320;
E870,2006,Samsung SGH,240x320; E900,2006,Samsung SGH,240x320; F110,2008,Samsung SGH,128x160;
F210,2007,Samsung SGH,128x220; F250,2007,Samsung SGH,128x160; F270,2008,Samsung SGH,128x160;
F330,2007,Samsung SGH,176x220; F400,2008,Samsung SGH,240x320; F480,2008,Samsung SGH,240x400;
F490,2008,Samsung SGH,240x400; I200,2007,Samsung SGH 3G,176x220; I300,2005,Samsung SGH 3G,240x320;
I320,2006,Samsung SGH 3G,240x320; I400,2007,Samsung SGH 3G,240x320; I450,2007,Samsung SGH 3G,240x320;
I550,2007,Samsung SGH 3G,240x320; I560,2007,Samsung SGH 3G,240x320; I570,2008,Samsung SGH 3G,240x320;
I600,2006,Samsung SGH 3G,320x240; I617,2007,Samsung SGH 3G,320x240; I640,2008,Samsung SGH 3G,240x320;
I7110,2008,Samsung SGH 3G,240x320; I740,2008,Samsung SGH 3G,240x400; I750,2008,Samsung SGH 3G,240x320;
I780,2008,Samsung SGH 3G,320x320; I800,2008,Samsung SGH 3G,240x320; I8510 Innov8,2008,Samsung SGH 3G,240x320;
I8910 Omnia HD,2009,Samsung SGH 3G,360x640; J150,2007,Samsung SGH,128x128; J200,2007,Samsung SGH,128x160;
J210,2007,Samsung SGH,128x160; J400,2007,Samsung SGH,128x160; J600,2006,Samsung SGH,176x220;
J700,2007,Samsung SGH,128x160; J750,2008,Samsung SGH,176x220; J800,2008,Samsung SGH,176x220;
L170,2008,Samsung SGH,176x220; L700,2008,Samsung SGH,176x220; L760,2007,Samsung SGH 3G,240x320;
L770,2007,Samsung SGH 3G,240x320; L811,2008,Samsung SGH 3G,240x320; L870,2008,Samsung SGH 3G,240x320;
M100,2007,Samsung SGH,128x128; M110,2008,Samsung SGH,128x128; M200,2009,Samsung SGH,128x160;
M300,2007,Samsung SGH,128x160; M320,2009,Samsung SGH,176x220; M3510,2009,Samsung SGH,240x320;
M750,2009,Samsung SGH,240x320; M760,2009,Samsung SGH 3G,240x400; M800,2008,Samsung SGH,240x320;
M810,2008,Samsung SGH,240x320; M880 Pixon,2008,Samsung SGH 3G,240x400; M900,2009,Samsung SGH 3G,240x400;
N100,2002,Samsung SGH,128x64; N200,2002,Samsung SGH,128x64; N300,2003,Samsung SGH,128x128;
P100,2002,Samsung SGH,128x128; P300,2006,Samsung SGH,176x220; P310,2006,Samsung SGH,176x220;
P400,2003,Samsung SGH,128x160; P510,2003,Samsung SGH,128x160; P520,2007,Samsung SGH,240x320;
P620,2006,Samsung SGH,176x220; P730,2004,Samsung SGH,176x220; P735,2004,Samsung SGH,176x220;
P850,2005,Samsung SGH,240x320; P900,2008,Samsung SGH 3G,240x400; Q100,2001,Samsung SGH,128x64;
R200,2000,Samsung SGH,128x64; R210,2001,Samsung SGH,128x64; R220,2001,Samsung SGH,128x64;
S100,2002,Samsung SGH,128x128; S200,2003,Samsung SGH,128x128; S300,2003,Samsung SGH,128x128;
S310,2004,Samsung SGH,128x128; S500,2003,Samsung SGH,128x160; S600,2004,Samsung SGH,128x160;
S700,2004,Samsung SGH,128x160; S800,2004,Samsung SGH,176x220; T100,2002,Samsung SGH,128x160;
T200,2002,Samsung SGH,128x160; T300,2002,Samsung SGH,128x160; T400,2003,Samsung SGH,128x160;
T500,2003,Samsung SGH,128x160; U100,2007,Samsung SGH,176x220; U300,2007,Samsung SGH,240x320;
U600,2007,Samsung SGH,240x320; U700,2007,Samsung SGH 3G,240x320; U800,2008,Samsung SGH 3G,240x320;
U900 Soul,2008,Samsung SGH 3G,240x320; U908,2008,Samsung SGH 3G,240x320; V100,2002,Samsung SGH,128x160;
V200,2003,Samsung SGH,128x160; X700,2005,Samsung SGH,176x220; X800,2005,Samsung SGH,176x220;
Z100,2004,Samsung SGH 3G,176x220; Z110,2005,Samsung SGH 3G,176x220; Z140,2005,Samsung SGH 3G,176x220;
Z230,2006,Samsung SGH 3G,176x220; Z300,2005,Samsung SGH 3G,176x220; Z310,2006,Samsung SGH 3G,176x220;
Z360,2006,Samsung SGH 3G,240x320; Z400,2006,Samsung SGH 3G,240x320; Z500,2005,Samsung SGH 3G,176x220;
Z540,2006,Samsung SGH 3G,240x320; Z560,2006,Samsung SGH 3G,240x320; Z630,2007,Samsung SGH 3G,240x320;
Z700,2007,Samsung SGH 3G,240x320; Z720,2007,Samsung SGH 3G,240x320; B100,2008,Samsung SGH,128x128;
B200,2008,Samsung SGH,128x160; B300,2008,Samsung SGH,128x160; B331,2008,Samsung SGH,128x160;
B341,2009,Samsung SGH,240x320; B570,2009,Samsung SGH,176x220; B572,2009,Samsung SGH,176x220;
B730,2009,Samsung SGH,240x320; B733,2009,Samsung SGH,240x320; B735,2009,Samsung SGH,240x320;
GT-C3300 Champ,2010,Samsung GT (feature/bada),240x320; GT-E1200,2012,Samsung GT (feature/bada),128x128; GT-E1270,2013,Samsung GT (feature/bada),128x160;
GT-S5610,2011,Samsung GT (feature/bada),240x320; GT-C3780,2011,Samsung GT (feature/bada),240x320; GT-E2530,2011,Samsung GT (feature/bada),240x320;
GT-S3350 Chat,2011,Samsung GT (feature/bada),320x240; GT-S5220 Star 3,2011,Samsung GT (feature/bada),240x320; GT-S5230 Star,2009,Samsung GT (feature/bada),240x400;
GT-S3650 Corby,2009,Samsung GT (feature/bada),240x320; GT-S5560,2010,Samsung GT (feature/bada),240x400; GT-S5620 Monte,2010,Samsung GT (feature/bada),240x400;
GT-S7070 Diva,2010,Samsung GT (feature/bada),240x400; GT-S8000 Jet,2009,Samsung GT (feature/bada),480x800; GT-S8500 Wave,2010,Samsung GT (feature/bada),480x800;
GT-S8530 Wave II,2010,Samsung GT (feature/bada),480x800; GT-S8600 Wave 3,2011,Samsung GT (feature/bada),480x800; GT-C6712 Star II Duos,2011,Samsung GT (feature/bada),240x320;
E1050,2009,Samsung SGH,128x128; E1070,2009,Samsung SGH,128x128; E1080,2009,Samsung SGH,128x128;
E1100,2009,Samsung SGH,128x128; E1150,2009,Samsung SGH,128x128; E1170,2009,Samsung SGH,128x128;
E1190,2010,Samsung SGH,128x128; E1200,2012,Samsung SGH,128x128; E1250,2009,Samsung SGH,128x128;
E1270,2013,Samsung SGH,128x160; E1310,2009,Samsung SGH,128x128; E1410,2009,Samsung SGH,128x128;
E1500,2010,Samsung SGH,128x160; E1550,2010,Samsung SGH,128x160; E1600,2010,Samsung SGH,128x160;
E1660,2010,Samsung SGH,128x160; E1750,2010,Samsung SGH,128x160; E2000,2010,Samsung SGH,128x160;
E2120,2010,Samsung SGH,128x160; E2150,2010,Samsung SGH,128x160; E2200,2011,Samsung SGH,128x160;
E2220,2011,Samsung SGH,128x160; E2250,2011,Samsung SGH,128x160; E2330,2011,Samsung SGH,176x220;
E2370,2010,Samsung SGH,128x160; E2500,2011,Samsung SGH,128x160; E2550,2011,Samsung SGH,128x160;
E2600,2011,Samsung SGH,128x160; E2650,2011,Samsung SGH,128x160; E3210,2011,Samsung SGH,240x320;
Chat 322,2011,Samsung GT (feature/bada),220x176; Chat 335,2011,Samsung GT (feature/bada),320x240; Chat 357,2011,Samsung GT (feature/bada),320x240;
"""

MODELS["Motorola"] = """
A780,2004,Motorola Linux (EZX),240x320; A910,2006,Motorola Linux (EZX),240x320; A1000,2004,Motorola P2K05,240x320;
Timeport 250,2000,Motorola P2K,96x64; Talkabout T191,2001,Motorola P2K,96x64; V50,2000,Motorola P2K,96x64;
V60,2001,Motorola P2K,96x64; V66,2001,Motorola P2K,96x64; V70,2002,Motorola P2K,96x64;
V80,2004,Motorola P2K,176x220; V100,2001,Motorola P2K,96x64; V150,2003,Motorola P2K,96x64;
V180,2004,Motorola P2K,128x128; V220,2004,Motorola P2K,128x128; V235,2005,Motorola P2K,128x160;
V260,2004,Motorola P2K,128x128; V265,2004,Motorola P2K,128x128; V270,2002,Motorola P2K,96x64;
V300,2003,Motorola P2K,176x220; V360,2005,Motorola P2K,176x220; V400,2003,Motorola P2K,176x220;
V500,2003,Motorola P2K,176x220; V525,2003,Motorola P2K,176x220; V535,2004,Motorola P2K,176x220;
V550,2004,Motorola P2K,176x220; V600,2003,Motorola P2K,176x220; V635,2005,Motorola P2K,176x220;
V750,2008,Motorola P2K05,240x320; V872,2006,Motorola P2K05,240x320; V900,2008,Motorola P2K05,240x320;
RAZR V3,2004,Motorola P2K,176x220; RAZR V3i,2005,Motorola P2K,176x220; RAZR V3x,2005,Motorola P2K05,240x320;
RAZR V3xx,2006,Motorola P2K05,240x320; RAZR V3re,2007,Motorola P2K05,176x220; RAZR V3t,2006,Motorola P2K,176x220;
RAZR V3m,2006,Motorola P2K05,176x220; RAZR V6,2006,Motorola P2K05,240x320; RAZR2 V8,2007,Motorola Linux (EZX),240x320;
RAZR2 V9,2007,Motorola P2K05,240x320; RAZR2 V9m,2007,Motorola P2K05,240x320; ROKR E1,2005,Motorola P2K,176x220;
ROKR E2,2006,Motorola Linux (EZX),240x320; ROKR E6,2006,Motorola Linux (EZX),240x320; ROKR E8,2008,Motorola Linux (EZX),240x320;
E398,2004,Motorola P2K,176x220; E550,2004,Motorola P2K,176x220; E680,2004,Motorola Linux (EZX),240x320;
E770,2005,Motorola P2K05,176x220; E815,2005,Motorola P2K,176x220; E816,2005,Motorola P2K,176x220;
E895,2006,Motorola P2K05,240x320; A1200 Ming,2006,Motorola Linux (EZX),240x320; C115,2004,Motorola P2K,96x64;
C117,2005,Motorola P2K,96x64; C139,2006,Motorola P2K,96x64; C155,2004,Motorola P2K,96x64;
C168,2006,Motorola P2K,96x64; C200,2003,Motorola P2K,96x64; C250,2003,Motorola P2K,96x64;
C261,2005,Motorola P2K,128x128; C290,2006,Motorola P2K,128x128; C300,2003,Motorola P2K,96x64;
C331,2003,Motorola P2K,96x64; C350,2003,Motorola P2K,96x64; C370,2003,Motorola P2K,96x64;
C380,2004,Motorola P2K,96x64; C450,2003,Motorola P2K,96x64; C550,2003,Motorola P2K,128x128;
C650,2004,Motorola P2K,128x128; C975,2004,Motorola P2K05,176x220; C980,2004,Motorola P2K05,176x220;
T190,2001,Motorola P2K,96x64; T191,2001,Motorola P2K,96x64; T192,2001,Motorola P2K,96x64;
T205,2002,Motorola P2K,96x64; T2288,2000,Motorola P2K,96x64; W156,2007,Motorola P2K,96x64;
W175,2007,Motorola P2K,96x64; W180,2007,Motorola P2K,96x64; W205,2006,Motorola P2K,96x64;
W208,2008,Motorola P2K,96x64; W210,2006,Motorola P2K,96x64; W215,2006,Motorola P2K,96x64;
W220,2006,Motorola P2K,96x64; W230,2008,Motorola P2K,96x64; W270,2008,Motorola P2K,96x64;
W375,2007,Motorola P2K,96x64; W388,2008,Motorola P2K,96x64; W450,2007,Motorola P2K,96x64;
W510,2007,Motorola P2K,96x64; W6,2008,Motorola P2K05,240x320; W7,2008,Motorola P2K05,240x320;
Z3,2006,Motorola P2K,176x220; Z6,2007,Motorola Linux (EZX),240x320; Z8,2007,Motorola P2K05,240x320;
Z9,2007,Motorola P2K05,240x320; Z10,2008,Motorola P2K05,240x320; K1,2006,Motorola P2K,176x220;
K1m,2006,Motorola P2K,176x220; K2,2008,Motorola P2K05,240x320; U6,2005,Motorola P2K,176x220;
U9,2007,Motorola P2K05,240x320; F3,2006,Motorola P2K,96x64; F3c,2007,Motorola P2K,96x64;
EM25,2008,Motorola P2K,128x160; EM28,2008,Motorola P2K,128x160; EM30,2008,Motorola P2K,176x220;
EX112,2010,Motorola P2K,176x220; EX122,2010,Motorola P2K,176x220; EX128,2010,Motorola P2K,176x220;
EX212,2010,Motorola P2K,176x220; EX225,2010,Motorola P2K,176x220; EX228,2010,Motorola P2K,176x220;
EX326,2010,Motorola P2K,176x220; Q,2006,Motorola Windows Mobile,320x240; Q8,2007,Motorola Windows Mobile,320x240;
Q9,2007,Motorola Windows Mobile,320x240; MPx200,2003,Motorola Windows Mobile,176x220; MPx220,2004,Motorola Windows Mobile,176x220;
Aura R1,2008,Motorola P2K05,480x480; VE66,2008,Motorola P2K05,240x320; VA76r,2008,Motorola P2K05,240x320;
L6,2005,Motorola P2K,128x160; L7,2005,Motorola P2K,176x220; L9,2007,Motorola P2K,176x220;
"""

MODELS["LG"] = """
B1000,2003,LG (feature),128x128; B2000,2005,LG (feature),128x128; B2100,2005,LG (feature),128x128;
B2200,2005,LG (feature),128x128; C1100,2004,LG (feature),128x128; C1200,2004,LG (feature),128x128;
C1500,2005,LG (feature),128x128; C2000,2005,LG (feature),128x128; C2200,2005,LG (feature),128x128;
F1100,2005,LG (feature),128x160; F2100,2005,LG (feature),128x160; F2300,2005,LG (feature),128x160;
F2400,2005,LG (feature),128x160; F3000,2005,LG (feature),128x160; G1800,2004,LG (feature),128x128;
G2000,2004,LG (feature),128x128; G2200,2004,LG (feature),128x128; G3100,2004,LG (feature),128x128;
G4010,2003,LG (feature),128x128; G5300,2003,LG (feature),128x128; G6000,2003,LG (feature),128x128;
G7000,2004,LG (feature),128x160; G7050,2004,LG (feature),128x160; G7100,2004,LG (feature),128x160;
G7200,2004,LG (feature),128x160; G8000,2004,LG (feature),176x220; Chocolate KG800,2006,LG (feature),176x220;
KG90,2006,LG (feature),176x220; KG110,2006,LG (feature),128x128; KG130,2006,LG (feature),128x128;
KG150,2006,LG (feature),128x128; KG200,2006,LG (feature),128x128; KG220,2006,LG (feature),128x128;
KG270,2007,LG (feature),128x128; KG300,2006,LG (feature),128x160; KG320,2006,LG (feature),128x160;
Shine KE970,2007,LG (feature),240x320; Prada KE850,2007,LG (feature),240x400; KE500,2007,LG (feature),176x220;
KE600,2007,LG (feature),176x220; KE700,2007,LG (feature),176x220; KE800,2007,LG (feature),176x220;
KE900,2007,LG (feature),176x220; Viewty KU990,2007,LG 3G,240x400; Renoir KC910,2008,LG 3G,240x400;
Arena KM900,2009,LG 3G,480x800; Crystal GD900,2009,LG 3G,480x800; Cookie KP500,2008,LG (feature),240x400;
KS360,2008,LG (feature),240x320; GW300,2010,LG (feature),240x320; GW520,2009,LG (feature),240x400;
GT350,2010,LG (feature),240x320; GT400,2010,LG (feature),240x320; GT505,2010,LG 3G,240x400;
GM200,2009,LG (feature),128x160; GM205,2009,LG (feature),128x160; GM310,2009,LG (feature),176x220;
GM360,2010,LG (feature),240x400; GM600,2010,LG (feature),240x320; GB102,2009,LG (feature),128x128;
GB105,2009,LG (feature),128x128; GB110,2009,LG (feature),128x128; GB130,2009,LG (feature),128x128;
GB160,2009,LG (feature),128x128; GB210,2009,LG (feature),128x160; GB230,2009,LG (feature),128x160;
GB280,2009,LG (feature),128x160; GB300,2009,LG (feature),176x220; GB330,2009,LG (feature),176x220;
GB360,2009,LG (feature),176x220; GB400,2009,LG (feature),176x220; GB530,2009,LG (feature),176x220;
GB620,2009,LG (feature),240x320; GB660,2009,LG (feature),240x320; GB700,2009,LG (feature),240x320;
GB760,2009,LG (feature),240x320; GB800,2009,LG (feature),240x320; KF200,2007,LG (feature),176x220;
KF300,2008,LG (feature),176x220; KF500,2008,LG (feature),240x320; KF600,2008,LG (feature),240x320;
KF700,2008,LG (feature),240x320; KF750,2008,LG 3G,240x320; KF900,2008,LG (feature),240x320;
KP100,2008,LG (feature),128x128; KP200,2008,LG (feature),128x160; KP300,2008,LG (feature),128x160;
KP400,2008,LG (feature),176x220; KP990,2008,LG (feature),240x400;
"""

MODELS["Siemens"] = """
A35,2000,Siemens (EGOLD),101x64; A40,2001,Siemens (EGOLD),101x64; A50,2002,Siemens (EGOLD),101x64;
A55,2003,Siemens (EGOLD),101x64; A60,2003,Siemens (EGOLD),101x80; A65,2004,Siemens (EGOLD),130x130;
A70,2005,Siemens (EGOLD),101x80; A75,2005,Siemens (EGOLD),130x130; A80,2005,Siemens (EGOLD),101x80;
A85,2005,Siemens (EGOLD),130x130; AX72,2005,Siemens (EGOLD),101x80; AX75,2005,Siemens (EGOLD),130x130;
C25,1999,Siemens (EGOLD),101x64; C35,2000,Siemens (EGOLD),101x64; C35i,2000,Siemens (EGOLD),101x64;
C45,2001,Siemens (EGOLD),101x64; C55,2002,Siemens (EGOLD),101x80; C60,2003,Siemens (EGOLD),101x80;
C62,2003,Siemens (EGOLD),128x128; C65,2004,Siemens x65/x75 (SGOLD),130x130; C70,2005,Siemens x65/x75 (SGOLD),130x130;
C72,2005,Siemens x65/x75 (SGOLD),130x130; C75,2005,Siemens x65/x75 (SGOLD),132x176; C81,2006,BenQ-Siemens,132x176;
C82,2006,BenQ-Siemens,132x176; CF62,2004,Siemens (EGOLD),130x130; CF75,2005,Siemens x65/x75 (SGOLD),132x176;
CF110,2005,Siemens x65/x75 (SGOLD),132x176; CL50,2003,Siemens (EGOLD),128x128; CL75,2005,Siemens x65/x75 (SGOLD),132x176;
CX65,2004,Siemens x65/x75 (SGOLD),132x176; CX70,2005,Siemens x65/x75 (SGOLD),132x176; CX75,2005,Siemens x65/x75 (SGOLD),132x176;
EF51,2006,BenQ-Siemens,128x160; EF71,2006,BenQ-Siemens,240x320; EF81,2006,BenQ-Siemens,240x320;
EL71,2006,BenQ-Siemens,240x320; M35,2000,Siemens (EGOLD),101x64; M35i,2000,Siemens (EGOLD),101x64;
M50,2002,Siemens (EGOLD),101x64; M55,2003,Siemens (EGOLD),101x80; M65,2004,Siemens x65/x75 (SGOLD),132x176;
M75,2005,Siemens x65/x75 (SGOLD),132x176; M81,2006,BenQ-Siemens,132x176; ME45,2001,Siemens (EGOLD),101x64;
ME75,2005,Siemens x65/x75 (SGOLD),132x176; MT50,2002,Siemens (EGOLD),101x64; S25,1999,Siemens (EGOLD),101x64;
S35,2000,Siemens (EGOLD),101x64; S35i,2000,Siemens (EGOLD),101x64; S40,2000,Siemens (EGOLD),101x64;
S45,2001,Siemens (EGOLD),101x64; S45i,2002,Siemens (EGOLD),101x64; S55,2002,Siemens (EGOLD),101x80;
S65,2004,Siemens x65/x75 (SGOLD),132x176; S68,2006,BenQ-Siemens,132x176; S75,2005,Siemens x65/x75 (SGOLD),132x176;
S81,2006,BenQ-Siemens,132x176; SL10,1999,Siemens (EGOLD),101x64; SL45,2001,Siemens (EGOLD),101x64;
SL45i,2002,Siemens (EGOLD),101x64; SL55,2003,Siemens (EGOLD),101x80; SL65,2004,Siemens x65/x75 (SGOLD),130x130;
SL75,2005,Siemens x65/x75 (SGOLD),132x176; SL91,2006,BenQ-Siemens,240x320; SK65,2004,Siemens x65/x75 (SGOLD),132x176;
SP65,2004,Siemens x65/x75 (SGOLD),132x176; ST55,2003,Siemens (EGOLD),128x128; SX1,2003,Siemens (EGOLD),176x220;
SX45,2001,Siemens (EGOLD),240x320; SX66,2004,Siemens (EGOLD),240x320; Xelibri 1,2003,Siemens (EGOLD),96x64;
Xelibri 4,2003,Siemens (EGOLD),96x64;
"""

MODELS["BenQ-Siemens"] = """
A31,2006,BenQ-Siemens,101x80; A38,2006,BenQ-Siemens,101x80;
AF51,2006,BenQ-Siemens,128x160;
AL21,2006,BenQ-Siemens,128x160; AP75,2006,BenQ-Siemens,128x160; C31,2006,BenQ-Siemens,101x80;
CF61,2006,BenQ-Siemens,132x176; CL71,2006,BenQ-Siemens,132x176; E61,2006,BenQ-Siemens,132x176;
E71,2006,BenQ-Siemens,240x320; T33,2006,BenQ-Siemens,101x80;
M100,2004,BenQ-Siemens,128x128; M300,2004,BenQ-Siemens,128x128; M350,2004,BenQ-Siemens,128x128;
M580,2005,BenQ-Siemens,176x220; M770,2005,BenQ-Siemens,176x220; M780,2005,BenQ-Siemens,176x220;
M880,2005,BenQ-Siemens,176x220; P50,2005,BenQ-Siemens,240x320;
S660,2005,BenQ-Siemens,176x220; S700,2005,BenQ-Siemens,176x220;
S880,2005,BenQ-Siemens,240x320; T60,2004,BenQ-Siemens,128x128; Z2,2004,BenQ-Siemens,128x128
"""

MODELS["Alcatel"] = """
One Touch 301,2000,Alcatel One Touch,96x64; One Touch 302,2000,Alcatel One Touch,96x64;
One Touch 303,2000,Alcatel One Touch,96x64; One Touch 310,2001,Alcatel One Touch,96x64;
One Touch 311,2001,Alcatel One Touch,96x64; One Touch 320,2001,Alcatel One Touch,96x64;
One Touch 331,2001,Alcatel One Touch,96x64; One Touch 332,2001,Alcatel One Touch,96x64;
One Touch 501,2000,Alcatel One Touch,96x64; One Touch 511,2001,Alcatel One Touch,96x64;
One Touch 512,2002,Alcatel One Touch,96x64; One Touch 515,2002,Alcatel One Touch,96x64;
One Touch 520,2002,Alcatel One Touch,96x64; One Touch 521,2002,Alcatel One Touch,96x64;
One Touch 525,2002,Alcatel One Touch,96x64; One Touch 530,2003,Alcatel One Touch,128x128; One Touch 535,2003,Alcatel One Touch,128x128;
One Touch 550,2004,Alcatel One Touch,128x128; One Touch 556,2004,Alcatel One Touch,128x160;
One Touch 557,2004,Alcatel One Touch,128x160; One Touch 560,2005,Alcatel One Touch,128x160;
One Touch 565,2005,Alcatel One Touch,128x160; One Touch 570,2005,Alcatel One Touch,128x160;
One Touch 575,2005,Alcatel One Touch,128x160; One Touch 580,2005,Alcatel One Touch,128x160;
One Touch 585,2006,Alcatel One Touch,128x160; One Touch 600,2006,Alcatel One Touch,128x160;
One Touch 605,2006,Alcatel One Touch,128x160; One Touch 610,2006,Alcatel One Touch,128x160; One Touch 615,2006,Alcatel One Touch,128x160; One Touch 620,2006,Alcatel One Touch,176x220;
One Touch 625,2006,Alcatel One Touch,176x220; One Touch 630,2006,Alcatel One Touch,176x220;
One Touch 635,2006,Alcatel One Touch,176x220; One Touch 650,2007,Alcatel One Touch,176x220; One Touch 660,2007,Alcatel One Touch,176x220;
One Touch 670,2007,Alcatel One Touch,176x220; One Touch 680,2007,Alcatel One Touch,176x220;
One Touch 690,2007,Alcatel One Touch,176x220; OT-105,2009,Alcatel One Touch,128x128; OT-108,2009,Alcatel One Touch,128x128;
OT-217,2010,Alcatel One Touch,128x128; OT-222,2010,Alcatel One Touch,128x128; OT-255,2010,Alcatel One Touch,128x128;
OT-305,2010,Alcatel One Touch,128x160;
OT-355,2010,Alcatel One Touch,128x160;
OT-358,2010,Alcatel One Touch,128x160;
OT-363,2010,Alcatel One Touch,128x160;
OT-380,2010,Alcatel One Touch,128x160; OT-385,2010,Alcatel One Touch,128x160; OT-400,2010,Alcatel One Touch,128x160; OT-403,2010,Alcatel One Touch,128x160;
OT-405,2010,Alcatel One Touch,128x160; OT-502,2010,Alcatel One Touch,128x160; OT-505,2010,Alcatel One Touch,128x160;
OT-508,2010,Alcatel One Touch,128x160; OT-510,2010,Alcatel One Touch,128x160;
OT-512,2010,Alcatel One Touch,128x160; OT-520,2010,Alcatel One Touch,128x160;
OT-525,2010,Alcatel One Touch,128x160;
OT-530,2010,Alcatel One Touch,128x160; OT-535,2010,Alcatel One Touch,128x160; OT-550,2010,Alcatel One Touch,128x160;
OT-555,2010,Alcatel One Touch,128x160;
OT-560,2010,Alcatel One Touch,128x160; OT-565,2010,Alcatel One Touch,128x160;
OT-570,2010,Alcatel One Touch,128x160; OT-575,2010,Alcatel One Touch,128x160;
OT-580,2010,Alcatel One Touch,128x160;
OT-585,2010,Alcatel One Touch,128x160; OT-588,2010,Alcatel One Touch,128x160; OT-998,2010,Alcatel One Touch,240x320
"""

MODELS["Philips"] = """
Savvy,1999,Philips,96x64; Ozeo,2000,Philips,96x64; Xenium 9@9,2001,Philips,96x64;
Fisio 311,2002,Philips,96x64; Fisio 620,2002,Philips,112x112; Fisio 625,2002,Philips,112x112;
Fisio 820,2003,Philips,128x160; Fisio 825,2003,Philips,128x160; Fisio 826,2003,Philips,128x160;
Fisio 830,2003,Philips,128x160; Fisio 835,2003,Philips,128x160; Fisio 840,2003,Philips,128x160;
355,2004,Philips,128x128; 362,2004,Philips,128x128; 535,2004,Philips,128x160;
568,2005,Philips,176x220; 588,2005,Philips,176x220; 650,2005,Philips,176x220;
655,2005,Philips,176x220; 660,2005,Philips,176x220; 760,2005,Philips,176x220;
855,2005,Philips,176x220; 960,2005,Philips,176x220;
160,2006,Philips,128x128; 180,2006,Philips,128x128;
190,2006,Philips,128x128; 290,2007,Philips,128x160; Xenium X100,2008,Philips,128x160; Xenium X300,2008,Philips,176x220; Xenium X500,2008,Philips,240x320;
Xenium X600,2008,Philips,240x320; Xenium X800,2008,Philips,240x320;
Xenium X990,2009,Philips,240x320
"""

MODELS["Panasonic"] = """
GD35,2000,Panasonic,96x64; GD52,2000,Panasonic,96x64; GD75,2001,Panasonic,96x64;
GD76,2001,Panasonic,96x64; GD77,2001,Panasonic,96x64; GD87,2002,Panasonic,132x176;
GD88,2002,Panasonic,132x176; GD90,2000,Panasonic,96x64; GD92,2000,Panasonic,96x64;
GD93,2000,Panasonic,96x64; GD95,2001,Panasonic,96x64; GD96,2001,Panasonic,96x64;
GD55,2002,Panasonic,96x64; GD67,2002,Panasonic,101x80; GD68,2002,Panasonic,101x80;
G50,2003,Panasonic,101x80; G51,2003,Panasonic,101x80; G60,2003,Panasonic,128x128; G70,2004,Panasonic,128x128; X60,2003,Panasonic,128x128; X70,2004,Panasonic,132x176; X700,2004,Panasonic,176x208; X800,2005,Panasonic,176x208;
VS2,2005,Panasonic,176x220; VS3,2005,Panasonic,240x320; VS6,2005,Panasonic,240x320;
VS7,2005,Panasonic,240x320; SA6,2005,Panasonic,176x220; MX6,2005,Panasonic,176x220; SC3,2005,Panasonic,128x160;
SC7,2005,Panasonic,128x160
"""

MODELS["Sharp"] = """
GX10,2002,Sharp,120x160; GX10i,2003,Sharp,120x160; GX15,2004,Sharp,120x160;
GX20,2003,Sharp,240x320; GX25,2004,Sharp,240x320; GX30,2004,Sharp,240x320;
TM100,2004,Sharp,240x320; 902,2004,Sharp,240x320; 903,2005,Sharp,240x320;
770SH,2006,Sharp,240x320; 802SH,2004,Sharp,240x320; 803SH,2005,Sharp,240x320; GX17,2004,Sharp,120x160; GX22,2003,Sharp,240x320; GX27,2004,Sharp,240x320; GX29,2005,Sharp,240x320; TM150,2004,Sharp,240x320; 705SH,2006,Sharp,240x320; 904SH,2006,Sharp,240x320; 910SH,2006,Sharp,240x320;
"""

MODELS["Sagem"] = """
MC820,1999,Sagem,96x64; MC830,1999,Sagem,96x64; MC850,2000,Sagem,96x64;
MC920,2000,Sagem,96x64; MC930,2000,Sagem,96x64; MC935,2000,Sagem,96x64;
MC940,2000,Sagem,96x64; MC950,2001,Sagem,96x64; MW3020,2001,Sagem,96x64; MW3026,2002,Sagem,96x64; MYX1,2003,Sagem,96x64; MYX2,2003,Sagem,101x80; MYX3,2003,Sagem,101x80;
MYX4,2004,Sagem,101x80; MYX5,2003,Sagem,101x80; MYX6,2003,Sagem,128x128;
MYX7,2004,Sagem,128x160; MYX8,2004,Sagem,128x160;
MYC1,2004,Sagem,101x80; MYC2,2004,Sagem,101x80; MYC3,2004,Sagem,101x80;
MYC4,2005,Sagem,101x80; MYC5,2005,Sagem,128x160;
MYV55,2004,Sagem,128x160; MYV65,2004,Sagem,128x160; MYV75,2004,Sagem,128x160;
MY401C,2006,Sagem,128x160; MY401X,2006,Sagem,128x160; MY501C,2006,Sagem,176x220; MY501X,2006,Sagem,176x220; MY511X,2006,Sagem,176x220; MY601X,2006,Sagem,176x220; MY991X,2006,Sagem,176x220
"""

MODELS["Huawei"] = """
U1250,2008,Huawei (staré feature),176x220; U1270,2009,Huawei (staré feature),176x220;
U7310,2009,Huawei (staré feature),176x220; U7510,2009,Huawei (staré feature),240x320;
U7519,2009,Huawei (staré feature),240x320; U8100,2009,Huawei (staré feature),240x320;
U8110,2009,Huawei (staré feature),240x320; U8120,2009,Huawei (staré feature),240x320;
U8130,2009,Huawei (staré feature),240x320; U8150,2010,Huawei (staré feature),240x320;
U8220,2010,Huawei (staré feature),240x320; U8230,2010,Huawei (staré feature),240x320;
U8300,2010,Huawei (staré feature),240x320; U8500,2010,Huawei (staré feature),240x320;
G6600,2010,Huawei (staré feature),128x160; G6620,2010,Huawei (staré feature),128x160;
G7002,2009,Huawei (staré feature),128x160; G7010,2009,Huawei (staré feature),128x160;
G7100,2009,Huawei (staré feature),128x160; G7200,2009,Huawei (staré feature),128x160;
G7210,2009,Huawei (staré feature),128x160; G7300,2009,Huawei (staré feature),128x160;
G7500,2009,Huawei (staré feature),128x160;
T201,2009,Huawei (staré feature),128x128; T208,2009,Huawei (staré feature),128x128;
T211,2009,Huawei (staré feature),128x128; T221,2009,Huawei (staré feature),128x128;
T228,2009,Huawei (staré feature),128x128; T261,2010,Huawei (staré feature),128x160;
T330,2010,Huawei (staré feature),128x160
"""

MODELS["ZTE"] = """
F102,2008,ZTE (staré feature),128x128; F103,2008,ZTE (staré feature),128x128;
F104,2008,ZTE (staré feature),128x128; F105,2008,ZTE (staré feature),128x128;
F106,2008,ZTE (staré feature),128x128; F107,2008,ZTE (staré feature),128x128;
F108,2008,ZTE (staré feature),128x128; F109,2008,ZTE (staré feature),128x128;
F110,2008,ZTE (staré feature),128x128; F111,2008,ZTE (staré feature),128x128;
F112,2008,ZTE (staré feature),128x128; F113,2008,ZTE (staré feature),128x128;
F114,2008,ZTE (staré feature),128x128; F115,2008,ZTE (staré feature),128x128;
F116,2008,ZTE (staré feature),128x128; F117,2008,ZTE (staré feature),128x128;
F118,2008,ZTE (staré feature),128x128; F119,2008,ZTE (staré feature),128x128;
F120,2008,ZTE (staré feature),128x128;
GX770,2008,ZTE (staré feature),176x220
"""

# MTK / Spreadtrum feature phones sold in Europe (senior and budget brands).
MODELS["Doro"] = """
PhoneEasy 508,2012,MTK feature,176x220; PhoneEasy 509,2012,MTK feature,176x220; PhoneEasy 510,2012,MTK feature,176x220;
PhoneEasy 515,2012,MTK feature,176x220; PhoneEasy 530,2012,MTK feature,176x220; PhoneEasy 605,2011,MTK feature,176x220;
PhoneEasy 610,2011,MTK feature,176x220; PhoneEasy 612,2012,MTK feature,176x220; PhoneEasy 615,2012,MTK feature,176x220;
PhoneEasy 622,2013,MTK feature,176x220; PhoneEasy 632,2013,MTK feature,176x220; PhoneEasy 640,2013,MTK feature,176x220;
PhoneEasy 652,2014,MTK feature,176x220; PhoneEasy 653,2014,MTK feature,176x220; PhoneEasy 680,2014,MTK feature,176x220;
PhoneEasy 682,2014,MTK feature,176x220; PhoneEasy 715,2011,MTK feature,176x220; PhoneEasy 740,2013,MTK feature,240x320;
PhoneEasy 780,2013,MTK feature,240x320; Primo 366,2015,Spreadtrum feature,128x160; Primo 406,2015,Spreadtrum feature,128x160;
Primo 413,2016,Spreadtrum feature,176x220; Primo 414,2016,Spreadtrum feature,176x220; Primo 415,2016,Spreadtrum feature,176x220;
Primo 416,2016,Spreadtrum feature,176x220;
"""
MODELS["Emporia"] = """
emporiaTALK,2010,MTK feature,128x160; emporiaCLICK,2011,MTK feature,176x220;
emporiaSOLID,2012,MTK feature,176x220; emporiaPURE,2013,MTK feature,176x220;
emporiaLIFE,2010,MTK feature,176x220; emporiaELEGANCE,2011,MTK feature,176x220;
emporiaFLIP,2012,MTK feature,176x220; emporiaECO,2011,MTK feature,128x160;
emporiaONE,2013,MTK feature,176x220; emporiaSELECT,2014,MTK feature,176x220;
emporiaSIMPLICITY,2014,MTK feature,128x160; emporiaCOMFORT,2014,MTK feature,176x220;
emporiaJOY,2015,Spreadtrum feature,128x160; emporiaACTIVE,2015,Spreadtrum feature,176x220;
emporiaESSENCE,2015,Spreadtrum feature,176x220
"""
MODELS["Bea-fon"] = """
SL140,2013,MTK feature,128x160; SL205,2013,MTK feature,176x220; SL215,2013,MTK feature,176x220;
SL230,2014,MTK feature,176x220; SL240,2014,MTK feature,176x220; SL250,2014,MTK feature,176x220;
SL260,2014,MTK feature,176x220; SL270,2014,MTK feature,176x220; SL280,2014,MTK feature,176x220;
SL320,2015,Spreadtrum feature,176x220; SL330,2015,Spreadtrum feature,176x220; SL340,2015,Spreadtrum feature,176x220;
SL350,2015,Spreadtrum feature,176x220; SL360,2015,Spreadtrum feature,176x220; SL370,2015,Spreadtrum feature,176x220;
SL380,2015,Spreadtrum feature,176x220; SL390,2015,Spreadtrum feature,176x220; SL400,2015,Spreadtrum feature,176x220;
C30,2012,MTK feature,128x160; C50,2012,MTK feature,128x160; C70,2012,MTK feature,128x160;
C90,2012,MTK feature,128x160;
"""
MODELS["MaxCom"] = """
MM120,2012,MTK feature,128x160; MM130,2012,MTK feature,128x160; MM135,2012,MTK feature,128x160;
MM140,2012,MTK feature,128x160; MM150,2012,MTK feature,128x160; MM160,2012,MTK feature,128x160;
MM180,2012,MTK feature,128x160; MM200,2012,MTK feature,128x160; MM220,2012,MTK feature,128x160;
MM240,2012,MTK feature,128x160; MM260,2012,MTK feature,128x160; MM280,2012,MTK feature,128x160;
MM300,2012,MTK feature,128x160; MM310,2013,Spreadtrum feature,176x220; MM320,2013,Spreadtrum feature,176x220;
MM330,2013,Spreadtrum feature,176x220; MM340,2013,Spreadtrum feature,176x220; MM350,2013,Spreadtrum feature,176x220;
MM360,2013,Spreadtrum feature,176x220; MM370,2013,Spreadtrum feature,176x220; MM380,2013,Spreadtrum feature,176x220;
MM390,2013,Spreadtrum feature,176x220; MM400,2013,Spreadtrum feature,176x220;
"""
MODELS["myPhone"] = """
1080,2012,MTK feature,128x160; 1100,2012,MTK feature,128x160; 1120,2012,MTK feature,128x160;
1140,2012,MTK feature,128x160; 1160,2012,MTK feature,128x160; 1180,2012,MTK feature,128x160;
1200,2012,MTK feature,128x160; 1220,2013,Spreadtrum feature,176x220; 1240,2013,Spreadtrum feature,176x220;
1260,2013,Spreadtrum feature,176x220; 1280,2013,Spreadtrum feature,176x220; 1300,2013,Spreadtrum feature,176x220;
"""
MODELS["Evolveo"] = """
EasyPhone,2012,MTK feature,128x160; EasyPhone D2,2013,MTK feature,128x160; EasyPhone EB,2013,MTK feature,176x220;
EasyPhone EL,2013,MTK feature,176x220; EasyPhone EN,2013,MTK feature,176x220; EasyPhone EP,2013,MTK feature,176x220;
StrongPhone,2012,MTK feature,176x220; StrongPhone D2,2013,MTK feature,176x220; StrongPhone E1,2013,MTK feature,176x220;
StrongPhone F1,2013,MTK feature,176x220; StrongPhone G1,2014,Spreadtrum feature,240x320; StrongPhone H1,2014,Spreadtrum feature,240x320;
"""
MODELS["Prestigio"] = """
Muze A1,2014,MTK feature,128x160; Muze A5,2014,MTK feature,128x160; Muze B1,2014,MTK feature,176x220;
Muze B5,2014,MTK feature,176x220; Muze C1,2015,Spreadtrum feature,176x220; Muze C5,2015,Spreadtrum feature,176x220;
Muze D1,2015,Spreadtrum feature,240x320; Muze D5,2015,Spreadtrum feature,240x320;
"""
MODELS["Blaupunkt"] = """
FL-01,2014,MTK feature,128x160; FL-02,2014,MTK feature,128x160;
FL-03,2014,MTK feature,128x160; FL-04,2014,MTK feature,128x160;
FL-05,2014,MTK feature,128x160; FL-06,2014,MTK feature,128x160;
FL-07,2014,MTK feature,128x160; FL-08,2014,MTK feature,128x160;
FL-09,2014,MTK feature,128x160; FL-10,2014,MTK feature,128x160
"""
MODELS["Gigaset"] = """
GL100,2015,Spreadtrum feature,128x160; GL120,2015,Spreadtrum feature,128x160; GL140,2015,Spreadtrum feature,128x160;
GL160,2015,Spreadtrum feature,128x160; GL180,2015,Spreadtrum feature,128x160; GL200,2015,Spreadtrum feature,176x220;
GL220,2015,Spreadtrum feature,176x220; GL240,2015,Spreadtrum feature,176x220; GL260,2015,Spreadtrum feature,176x220;
GL280,2015,Spreadtrum feature,176x220; GL300,2016,Spreadtrum feature,240x320;
"""
MODELS["Wiko"] = """
Lubi,2013,MTK feature,128x160; Lubi 2,2013,MTK feature,128x160; Lubi 3,2013,MTK feature,128x160;
Lubi 4,2013,MTK feature,128x160; Lubi 5,2014,MTK feature,128x160; Lubi 6,2014,MTK feature,128x160;
Lubi 7,2014,MTK feature,128x160; Lubi 8,2014,MTK feature,128x160; Lubi 9,2014,MTK feature,128x160;
Lubi 10,2014,MTK feature,128x160; Lubi 12,2015,Spreadtrum feature,176x220; Lubi 14,2015,Spreadtrum feature,176x220;
Lubi 16,2015,Spreadtrum feature,176x220; Lubi 18,2015,Spreadtrum feature,176x220; Lubi 20,2015,Spreadtrum feature,176x220;
"""

# ---------------------------------------------------------------------------
# Secret / service codes. Tuple: (code, title, function, category, risk,
# data_loss, lock_effect, policy, confidence). Only read-only codes, service
# menus, lock-status display, templates for entering an official operator
# code and factory resets of the owner's own device are listed.
# ---------------------------------------------------------------------------
CODE_SOURCES = {
    "Obecný GSM": ["3GPP TS 22.030 (GSM MMI kódy)"],
    "default": ["veřejné servisní souhrny a manuály výrobce"],
}
CODES = {}

CODES["Obecný GSM"] = (["GSM"], [
    ("*#06#", "Zobrazení IMEI", "Zobrazí IMEI přístroje (jen čtení).", "informace", 0, False, "none", "allow", "high"),
    ("*#21#", "Stav přesměrování (vše)", "Dotaz na stav bezpodmínečného přesměrování hovorů.", "síťové přesměrování", 0, False, "none", "allow", "high"),
    ("**21*<číslo>#", "Zapnout přesměrování (vše)", "Nastaví bezpodmínečné přesměrování na zadané číslo.", "síťové přesměrování", 1, False, "none", "allow", "high"),
    ("##21#", "Zrušit přesměrování (vše)", "Zruší bezpodmínečné přesměrování hovorů.", "síťové přesměrování", 1, False, "none", "allow", "high"),
    ("*#61#", "Stav přesměrování (bez odpovědi)", "Dotaz na přesměrování při nepřijetí hovoru.", "síťové přesměrování", 0, False, "none", "allow", "high"),
    ("**61*<číslo>**<sekundy>#", "Zapnout přesměrování (bez odpovědi)", "Nastaví přesměrování po zadaném počtu sekund zvonění.", "síťové přesměrování", 1, False, "none", "allow", "high"),
    ("##61#", "Zrušit přesměrování (bez odpovědi)", "Zruší přesměrování při nepřijetí hovoru.", "síťové přesměrování", 1, False, "none", "allow", "high"),
    ("*#62#", "Stav přesměrování (nedostupný)", "Dotaz na přesměrování při nedostupnosti.", "síťové přesměrování", 0, False, "none", "allow", "high"),
    ("**62*<číslo>#", "Zapnout přesměrování (nedostupný)", "Nastaví přesměrování při nedostupnosti přístroje.", "síťové přesměrování", 1, False, "none", "allow", "high"),
    ("##62#", "Zrušit přesměrování (nedostupný)", "Zruší přesměrování při nedostupnosti.", "síťové přesměrování", 1, False, "none", "allow", "high"),
    ("*#67#", "Stav přesměrování (obsazeno)", "Dotaz na přesměrování při obsazené lince.", "síťové přesměrování", 0, False, "none", "allow", "high"),
    ("**67*<číslo>#", "Zapnout přesměrování (obsazeno)", "Nastaví přesměrování při obsazené lince.", "síťové přesměrování", 1, False, "none", "allow", "high"),
    ("##67#", "Zrušit přesměrování (obsazeno)", "Zruší přesměrování při obsazené lince.", "síťové přesměrování", 1, False, "none", "allow", "high"),
    ("*#002#", "Stav všech přesměrování", "Dotaz na stav všech typů přesměrování.", "síťové přesměrování", 0, False, "none", "allow", "high"),
    ("##002#", "Zrušit všechna přesměrování", "Zruší všechny typy přesměrování hovorů.", "síťové přesměrování", 1, False, "none", "allow", "high"),
    ("*#43#", "Stav čekajícího hovoru", "Dotaz na stav služby čekajícího hovoru.", "volání", 0, False, "none", "allow", "high"),
    ("*43#", "Zapnout čekající hovor", "Aktivuje službu čekajícího hovoru.", "volání", 1, False, "none", "allow", "high"),
    ("#43#", "Vypnout čekající hovor", "Deaktivuje službu čekajícího hovoru.", "volání", 1, False, "none", "allow", "high"),
    ("*#30#", "Stav zobrazení čísla volajícího", "Dotaz na CLIP (zobrazení čísla příchozího hovoru).", "volání", 0, False, "none", "allow", "high"),
    ("*#31#", "Stav skrytí vlastního čísla", "Dotaz na CLIR (skrytí vlastního čísla).", "volání", 0, False, "none", "allow", "high"),
    ("#31#<číslo>", "Volání se skrytým číslem", "Jednorázově skryje vlastní číslo pro tento hovor.", "volání", 0, False, "none", "allow", "high"),
    ("*31#<číslo>", "Volání se zobrazeným číslem", "Jednorázově zobrazí vlastní číslo pro tento hovor.", "volání", 0, False, "none", "allow", "high"),
    ("*#76#", "Stav zobrazení čísla připojeného", "Dotaz na COLP (číslo, ke kterému byl hovor spojen).", "volání", 0, False, "none", "allow", "high"),
    ("*#77#", "Stav skrytí čísla připojeného", "Dotaz na COLR.", "volání", 0, False, "none", "allow", "high"),
    ("*#87#", "Stav uživatelské signalizace", "Dotaz na UUS (uživatelská signalizace).", "volání", 0, False, "none", "allow", "medium"),
    ("*#33#", "Stav zákazu odchozích hovorů", "Dotaz na zákaz odchozích hovorů (barring).", "zabezpečení SIM", 0, False, "none", "allow", "high"),
    ("**33*<heslo sítě>#", "Zapnout zákaz odchozích hovorů", "Aktivuje zákaz odchozích hovorů heslem sítě od operátora.", "zabezpečení SIM", 2, False, "none", "allow_with_warning", "high"),
    ("##33*<heslo sítě>#", "Zrušit zákaz odchozích hovorů", "Zruší zákaz odchozích hovorů heslem sítě od operátora.", "zabezpečení SIM", 1, False, "none", "allow", "high"),
    ("*#35#", "Stav zákazu příchozích hovorů", "Dotaz na zákaz příchozích hovorů.", "zabezpečení SIM", 0, False, "none", "allow", "high"),
    ("**35*<heslo sítě>#", "Zapnout zákaz příchozích hovorů", "Aktivuje zákaz příchozích hovorů heslem sítě od operátora.", "zabezpečení SIM", 2, False, "none", "allow_with_warning", "high"),
    ("##35*<heslo sítě>#", "Zrušit zákaz příchozích hovorů", "Zruší zákaz příchozích hovorů heslem sítě od operátora.", "zabezpečení SIM", 1, False, "none", "allow", "high"),
    ("*#330#", "Stav zákazu mezinárodních hovorů", "Dotaz na zákaz mezinárodních odchozích hovorů.", "zabezpečení SIM", 0, False, "none", "allow", "high"),
    ("**330*<heslo sítě>#", "Zapnout zákaz mezinárodních hovorů", "Aktivuje zákaz mezinárodních hovorů heslem sítě.", "zabezpečení SIM", 2, False, "none", "allow_with_warning", "high"),
    ("##330*<heslo sítě>#", "Zrušit zákaz mezinárodních hovorů", "Zruší zákaz mezinárodních hovorů heslem sítě.", "zabezpečení SIM", 1, False, "none", "allow", "high"),
    ("*#351#", "Stav zákazu příchozích v roamingu", "Dotaz na zákaz příchozích hovorů v roamingu.", "zabezpečení SIM", 0, False, "none", "allow", "high"),
    ("**351*<heslo sítě>#", "Zapnout zákaz příchozích v roamingu", "Aktivuje zákaz příchozích hovorů v roamingu heslem sítě.", "zabezpečení SIM", 2, False, "none", "allow_with_warning", "high"),
    ("##351*<heslo sítě>#", "Zrušit zákaz příchozích v roamingu", "Zruší zákaz příchozích hovorů v roamingu heslem sítě.", "zabezpečení SIM", 1, False, "none", "allow", "high"),
    ("*#353#", "Stav zákazu mezinárodních kromě domovské", "Dotaz na zákaz mezinárodních hovorů kromě do domovské země.", "zabezpečení SIM", 0, False, "none", "allow", "high"),
    ("**353*<heslo sítě>#", "Zapnout zákaz mezinárodních kromě domovské", "Aktivuje tento zákaz heslem sítě od operátora.", "zabezpečení SIM", 2, False, "none", "allow_with_warning", "high"),
    ("##353*<heslo sítě>#", "Zrušit zákaz mezinárodních kromě domovské", "Zruší tento zákaz heslem sítě od operátora.", "zabezpečení SIM", 1, False, "none", "allow", "high"),
    ("*#04#", "Stav PIN zámku SIM", "Dotaz na stav požadavku PIN kódu SIM.", "zabezpečení SIM", 0, False, "shows_status", "allow", "high"),
    ("**04*<starý PIN>*<nový PIN>*<nový PIN>#", "Změna PIN kódu SIM", "Změní PIN kód vlastní SIM karty.", "zabezpečení SIM", 2, False, "none", "allow_with_warning", "high"),
    ("**042*<starý PIN2>*<nový PIN2>*<nový PIN2>#", "Změna PIN2 kódu SIM", "Změní PIN2 kód vlastní SIM karty.", "zabezpečení SIM", 2, False, "none", "allow_with_warning", "high"),
    ("*#05#", "Stav PUK zámku SIM", "Dotaz na stav odblokování SIM přes PUK.", "zabezpečení SIM", 0, False, "shows_status", "allow", "high"),
    ("**05*<PUK>*<nový PIN>*<nový PIN>#", "Odblokování SIM přes PUK", "Odblokuje vlastní SIM kódem PUK od operátora a nastaví nový PIN.", "zabezpečení SIM", 2, False, "official_code_entry", "allow_with_warning", "high"),
    ("**052*<PUK2>*<nový PIN2>*<nový PIN2>#", "Odblokování PIN2 přes PUK2", "Odblokuje PIN2 kódem PUK2 od operátora.", "zabezpečení SIM", 2, False, "official_code_entry", "allow_with_warning", "high"),
    ("*#147#", "Poslední hovor / zůstatek (někteří operátoři)", "U některých operátorů zobrazí informace o posledním hovoru.", "informace", 0, False, "none", "allow", "low"),
])

CODES["Nokia"] = (["Nokia DCT3", "Nokia DCT4 / S40", "Nokia BB5 / S40", "Nokia BB5 / S60"], [
    ("*#0000#", "Verze firmwaru", "Zobrazí verzi firmwaru, datum a typ přístroje.", "informace", 0, False, "none", "allow", "high"),
    ("*#92702689#", "Servisní informace (warranty)", "Zobrazí sériové číslo, datum výroby a servisní údaje.", "informace", 0, False, "none", "allow", "high"),
    ("*#2820#", "Bluetooth adresa", "Zobrazí Bluetooth adresu přístroje.", "informace", 0, False, "none", "allow", "high"),
    ("*#62209526#", "WLAN MAC adresa", "Zobrazí MAC adresu WLAN rozhraní (modely s Wi-Fi).", "informace", 0, False, "none", "allow", "high"),
    ("*#7370#", "Tovární reset (S60)", "Kompletní reset vlastního přístroje do továrního stavu, smaže uživatelská data.", "tovární reset", 3, True, "factory_reset", "allow_with_warning", "high"),
    ("*#7780#", "Obnovení továrního nastavení", "Obnoví tovární nastavení; u S60 bez smazání většiny dat, přesto zálohovat.", "tovární reset", 2, True, "factory_reset", "allow_with_warning", "high"),
    ("*#7370925538#", "Reset peněženky (Wallet)", "Resetuje aplikaci Peněženka a její data na vlastním přístroji.", "tovární reset", 2, True, "factory_reset", "allow_with_warning", "medium"),
    ("*#335738#", "Smazání MMS nastavení", "Smaže uložená MMS nastavení a zprávy ve schránce k odeslání.", "nastavení", 2, True, "none", "allow_with_warning", "medium"),
    ("*#7760#", "Výrobní číslo (ESN)", "Zobrazí výrobní číslo přístroje u vybraných modelů.", "informace", 0, False, "none", "allow", "medium"),
    ("*#67705646#", "Vymazání LCD zobrazení", "Smaže operátorské logo / LCD text u starších modelů.", "nastavení", 1, False, "none", "allow", "medium"),
    ("*#147#", "Informace o posledním hovoru", "U vybraných modelů zobrazí údaje o posledním hovoru.", "informace", 0, False, "none", "allow", "low"),
    ("#pw+<kód od operátora>+1#", "Vstup oficiálního kódu operátora (zámek 1)", "Šablona pro zadání kódu, který majiteli vydal operátor; písmena p/w/+ se zadávají opakovaným stiskem *.", "oficiální kód operátora", 2, False, "official_code_entry", "allow_with_warning", "high"),
    ("#pw+<kód od operátora>+2#", "Vstup oficiálního kódu operátora (zámek 2)", "Šablona pro zadání kódu od operátora pro druhý zámek.", "oficiální kód operátora", 2, False, "official_code_entry", "allow_with_warning", "high"),
    ("#pw+<kód od operátora>+3#", "Vstup oficiálního kódu operátora (zámek 3)", "Šablona pro zadání kódu od operátora pro třetí zámek.", "oficiální kód operátora", 2, False, "official_code_entry", "allow_with_warning", "medium"),
    ("#pw+<kód od operátora>+4#", "Vstup oficiálního kódu operátora (zámek 4)", "Šablona pro zadání kódu od operátora pro čtvrtý zámek.", "oficiální kód operátora", 2, False, "official_code_entry", "allow_with_warning", "medium"),
    ("#pw+<kód od operátora>+5#", "Vstup oficiálního kódu operátora (zámek 5)", "Šablona pro zadání kódu od operátora pro pátý zámek.", "oficiální kód operátora", 2, False, "official_code_entry", "allow_with_warning", "medium"),
    ("#pw+<kód od operátora>+6#", "Vstup oficiálního kódu operátora (zámek 6)", "Šablona pro zadání kódu od operátora pro šestý zámek.", "oficiální kód operátora", 2, False, "official_code_entry", "allow_with_warning", "medium"),
    ("#pw+<kód od operátora>+7#", "Vstup oficiálního kódu operátora (zámek 7)", "Šablona pro zadání kódu od operátora pro sedmý zámek.", "oficiální kód operátora", 2, False, "official_code_entry", "allow_with_warning", "high"),
    ("*#5511#", "Servisní informace DCT3 (1)", "Zobrazí servisní údaje u vybraných DCT3 modelů.", "servisní menu", 1, False, "none", "allow", "low"),
    ("*#5512#", "Servisní informace DCT3 (2)", "Zobrazí servisní údaje u vybraných DCT3 modelů.", "servisní menu", 1, False, "none", "allow", "low"),
    ("*#5513#", "Servisní informace DCT3 (3)", "Zobrazí servisní údaje u vybraných DCT3 modelů.", "servisní menu", 1, False, "none", "allow", "low"),
    ("*#5514#", "Servisní informace DCT3 (4)", "Zobrazí servisní údaje u vybraných DCT3 modelů.", "servisní menu", 1, False, "none", "allow", "low"),
    ("*#5515#", "Servisní informace DCT3 (5)", "Zobrazí servisní údaje u vybraných DCT3 modelů.", "servisní menu", 1, False, "none", "allow", "low"),
])

CODES["Sony Ericsson"] = (["Sony Ericsson A1", "Sony Ericsson A2", "Sony Ericsson UIQ"], [
    (">*<<*<*", "Servisní menu", "Otevře servisní menu: informace o SW, testy displeje/klávesnice/zvuku. Šipky jsou směr joysticku/ovladače.", "servisní menu", 1, False, "none", "allow", "high"),
    ("<**<", "Stav zámků SIM", "Zobrazí stav zámků sítě/SIM (jen čtení).", "stav zámku", 0, False, "shows_status", "allow", "high"),
    ("*#06#", "Zobrazení IMEI", "Zobrazí IMEI přístroje.", "informace", 0, False, "none", "allow", "high"),
    (">*<<*<*>*<<*<*", "Servisní menu (dlouhá varianta)", "Alternativní sekvence servisního menu u některých modelů.", "servisní menu", 1, False, "none", "allow", "medium"),
    ("*#0000#", "Jazyk / verze (některé modely)", "U některých modelů zobrazí verzi nebo nastaví jazyk.", "informace", 0, False, "none", "allow", "low"),
    ("904059", "Servisní informace (starší modely)", "U starších modelů vstup do servisních informací přes nabídku.", "servisní menu", 1, False, "none", "allow", "low"),
    ("<**<*<kód od operátora>", "Vstup oficiálního kódu operátora", "Po zobrazení zámků lze zadat kód, který majiteli vydal operátor.", "oficiální kód operátora", 2, False, "official_code_entry", "allow_with_warning", "medium"),
    ("*#43#", "Stav čekajícího hovoru", "Dotaz na stav čekajícího hovoru.", "volání", 0, False, "none", "allow", "high"),
    ("*#21#", "Stav přesměrování", "Dotaz na stav přesměrování hovorů.", "síťové přesměrování", 0, False, "none", "allow", "high"),
    ("##002#", "Zrušit všechna přesměrování", "Zruší všechny typy přesměrování.", "síťové přesměrování", 1, False, "none", "allow", "high"),
    ("**04*<starý PIN>*<nový PIN>*<nový PIN>#", "Změna PIN kódu SIM", "Změní PIN kód vlastní SIM.", "zabezpečení SIM", 2, False, "none", "allow_with_warning", "high"),
    ("**05*<PUK>*<nový PIN>*<nový PIN>#", "Odblokování SIM přes PUK", "Odblokuje vlastní SIM kódem PUK od operátora.", "zabezpečení SIM", 2, False, "official_code_entry", "allow_with_warning", "high"),
    ("*#05#", "Stav PUK zámku SIM", "Dotaz na stav odblokování SIM přes PUK.", "zabezpečení SIM", 0, False, "shows_status", "allow", "high"),
    ("*#04#", "Stav PIN zámku SIM", "Dotaz na stav požadavku PIN kódu SIM.", "zabezpečení SIM", 0, False, "shows_status", "allow", "high"),
])

CODES["Samsung"] = (["Samsung SGH", "Samsung SGH 3G", "Samsung GT (feature/bada)"], [
    ("*#06#", "Zobrazení IMEI", "Zobrazí IMEI přístroje.", "informace", 0, False, "none", "allow", "high"),
    ("*#1234#", "Verze firmwaru", "Zobrazí verzi firmwaru (SW verze).", "informace", 0, False, "none", "allow", "high"),
    ("*#12345#", "Verze firmwaru (rozšířená)", "Zobrazí verzi firmwaru u vybraných modelů.", "informace", 0, False, "none", "allow", "medium"),
    ("*#2222#", "Verze hardwaru", "Zobrazí verzi hardwaru / FTA SW.", "informace", 0, False, "none", "allow", "medium"),
    ("*#1111#", "FTA SW verze", "Zobrazí FTA software verzi.", "informace", 0, False, "none", "allow", "medium"),
    ("*#0000#", "Verze / reset jazyka", "U některých modelů zobrazí verzi nebo resetuje jazyk.", "informace", 1, False, "none", "allow", "medium"),
    ("*#8999*8378#", "Servisní menu (starší SGH)", "Otevře servisní menu starších SGH modelů.", "servisní menu", 2, False, "none", "allow_with_warning", "high"),
    ("*#0206*8378#", "Servisní menu (novější SGH)", "Otevře servisní menu novějších SGH modelů.", "servisní menu", 2, False, "none", "allow_with_warning", "high"),
    ("*#8999*377#", "Chybový protokol EEPROM", "Zobrazí chybový protokol EEPROM.", "servisní menu", 1, False, "none", "allow", "medium"),
    ("*#0206*377#", "Chybový protokol EEPROM (novější)", "Zobrazí chybový protokol EEPROM u novějších modelů.", "servisní menu", 1, False, "none", "allow", "medium"),
    ("*#8999*523#", "Kontrast displeje", "Nastavení kontrastu displeje v servisním režimu.", "test hardwaru", 2, False, "none", "allow_with_warning", "medium"),
    ("*#0206*523#", "Kontrast displeje (novější)", "Nastavení kontrastu displeje u novějších modelů.", "test hardwaru", 2, False, "none", "allow_with_warning", "medium"),
    ("*#8999*636#", "Stav paměti", "Zobrazí stav paměti přístroje.", "informace", 0, False, "none", "allow", "medium"),
    ("*#0206*636#", "Stav paměti (novější)", "Zobrazí stav paměti u novějších modelů.", "informace", 0, False, "none", "allow", "medium"),
    ("*#8999*842#", "Test vibrací", "Test vibračního motorku.", "test hardwaru", 1, False, "none", "allow", "medium"),
    ("*#0206*842#", "Test vibrací (novější)", "Test vibračního motorku u novějších modelů.", "test hardwaru", 1, False, "none", "allow", "medium"),
    ("*#8999*926#", "Informace o baterii", "Zobrazí informace o baterii / debug údaje.", "informace", 0, False, "none", "allow", "medium"),
    ("*#0206*926#", "Informace o baterii (novější)", "Zobrazí informace o baterii u novějších modelů.", "informace", 0, False, "none", "allow", "medium"),
    ("*#8999*289#", "Frekvence zvonění", "Nastavení frekvence zvonění v servisním režimu.", "test hardwaru", 2, False, "none", "allow_with_warning", "low"),
    ("*#0206*289#", "Frekvence zvonění (novější)", "Nastavení frekvence zvonění u novějších modelů.", "test hardwaru", 2, False, "none", "allow_with_warning", "low"),
    ("*#8999*778#", "Servisní tabulka SIM", "Zobrazí servisní tabulku SIM.", "servisní menu", 1, False, "none", "allow", "low"),
    ("*#0206*778#", "Servisní tabulka SIM (novější)", "Zobrazí servisní tabulku SIM u novějších modelů.", "servisní menu", 1, False, "none", "allow", "low"),
    ("*#8999*782#", "Datum / čas RTC", "Zobrazí datum a čas reálných hodin.", "informace", 0, False, "none", "allow", "low"),
    ("*#0206*782#", "Datum / čas RTC (novější)", "Zobrazí datum a čas u novějších modelů.", "informace", 0, False, "none", "allow", "low"),
    ("*#8999*364#", "Watchdog informace", "Zobrazí watchdog / debug informace.", "servisní menu", 1, False, "none", "allow", "low"),
    ("*#0206*364#", "Watchdog informace (novější)", "Zobrazí watchdog informace u novějších modelů.", "servisní menu", 1, False, "none", "allow", "low"),
    ("*#8999*667#", "Debug režim", "Přepne debug režim u vybraných modelů.", "servisní menu", 2, False, "none", "allow_with_warning", "low"),
    ("*#0206*667#", "Debug režim (novější)", "Přepne debug režim u novějších modelů.", "servisní menu", 2, False, "none", "allow_with_warning", "low"),
    ("*#8999*228#", "Stav baterie", "Zobrazí stav a napětí baterie.", "informace", 0, False, "none", "allow", "medium"),
    ("*#0289#", "Test zvonění", "Test vyzváněcího tónu.", "test hardwaru", 1, False, "none", "allow", "medium"),
    ("*#0228#", "Stav baterie (krátký kód)", "Zobrazí stav baterie.", "informace", 0, False, "none", "allow", "medium"),
    ("*#0523#", "Kontrast displeje (krátký kód)", "Nastavení kontrastu displeje.", "test hardwaru", 2, False, "none", "allow_with_warning", "medium"),
    ("*#0636#", "Stav paměti (krátký kód)", "Zobrazí stav paměti.", "informace", 0, False, "none", "allow", "medium"),
    ("*#0842#", "Test vibrací (krátký kód)", "Test vibračního motorku.", "test hardwaru", 1, False, "none", "allow", "medium"),
    ("*#0926#", "Debug informace (krátký kód)", "Zobrazí debug informace.", "servisní menu", 1, False, "none", "allow", "low"),
    ("*#0778#", "Servisní tabulka SIM (krátký kód)", "Zobrazí servisní tabulku SIM.", "servisní menu", 1, False, "none", "allow", "low"),
    ("*#0782#", "Datum / čas RTC (krátký kód)", "Zobrazí datum a čas reálných hodin.", "informace", 0, False, "none", "allow", "low"),
    ("*#0364#", "Watchdog informace (krátký kód)", "Zobrazí watchdog informace.", "servisní menu", 1, False, "none", "allow", "low"),
    ("*#0667#", "Debug režim (krátký kód)", "Přepne debug režim.", "servisní menu", 2, False, "none", "allow_with_warning", "low"),
    ("*#7465625#", "Stav zámků", "Zobrazí stav zámků sítě/SIM (jen čtení).", "stav zámku", 0, False, "shows_status", "allow", "high"),
    ("#7465625*638*<kód od operátora>#", "Vstup oficiálního kódu operátora", "Šablona pro zadání kódu, který majiteli vydal operátor.", "oficiální kód operátora", 2, False, "official_code_entry", "allow_with_warning", "high"),
    ("*2767*3855#", "Plný tovární reset", "Okamžitý kompletní reset vlastního přístroje bez potvrzení; smaže všechna uživatelská data.", "tovární reset", 4, True, "factory_reset", "warning_only", "high"),
    ("*2767*2878#", "Vlastní reset (custom)", "Reset uživatelských nastavení vlastního přístroje; zálohovat data.", "tovární reset", 3, True, "factory_reset", "allow_with_warning", "high"),
    ("*2767*927#", "Reset WAP nastavení", "Resetuje WAP nastavení do továrních hodnot.", "nastavení", 2, True, "none", "allow_with_warning", "medium"),
    ("*2767*226372#", "Reset nastavení kamery", "Resetuje nastavení kamery.", "nastavení", 1, False, "none", "allow", "low"),
    ("*2767*688#", "Reset mobilního TV nastavení", "Resetuje nastavení mobilní TV u vybraných modelů.", "nastavení", 1, False, "none", "allow", "low"),
])

CODES["LG"] = (["LG (feature)", "LG 3G"], [
    ("*#06#", "Zobrazení IMEI", "Zobrazí IMEI přístroje.", "informace", 0, False, "none", "allow", "high"),
    ("2945#*#", "Servisní menu", "Otevře servisní menu vybraných LG modelů.", "servisní menu", 2, False, "none", "allow_with_warning", "high"),
    ("2945#*7101#", "Menu zámku SIM", "Otevře nabídku zámku SIM; zde se zadává kód vydaný operátorem majiteli.", "stav zámku", 1, False, "shows_status", "allow", "high"),
    ("1809#*990#", "Servisní menu (KU990 a příbuzné)", "Otevře servisní menu modelů řady KU990.", "servisní menu", 2, False, "none", "allow_with_warning", "high"),
    ("2945#*990#", "Servisní menu (varianta 990)", "Alternativní vstup do servisního menu řady 990.", "servisní menu", 2, False, "none", "allow_with_warning", "medium"),
    ("3845#*990#", "Testovací menu (990)", "Otevře testovací menu řady 990.", "test hardwaru", 2, False, "none", "allow_with_warning", "medium"),
    ("3845#*7101#", "Testovací menu (7101)", "Otevře testovací menu vybraných modelů.", "test hardwaru", 2, False, "none", "allow_with_warning", "medium"),
    ("277634#*#", "Servisní menu (starší modely)", "Otevře servisní menu starších LG modelů.", "servisní menu", 2, False, "none", "allow_with_warning", "medium"),
    ("2945#*20001#", "Tovární reset (vybrané modely)", "Reset vlastního přístroje do továrního stavu; smaže uživatelská data.", "tovární reset", 3, True, "factory_reset", "allow_with_warning", "medium"),
    ("2945#*20002#", "Reset nastavení (vybrané modely)", "Reset nastavení vlastního přístroje.", "tovární reset", 2, True, "factory_reset", "allow_with_warning", "low"),
    ("*#43#", "Stav čekajícího hovoru", "Dotaz na stav čekajícího hovoru.", "volání", 0, False, "none", "allow", "high"),
    ("##002#", "Zrušit všechna přesměrování", "Zruší všechny typy přesměrování.", "síťové přesměrování", 1, False, "none", "allow", "high"),
])

CODES["Motorola"] = (["Motorola P2K", "Motorola P2K05", "Motorola Linux (EZX)"], [
    ("*#06#", "Zobrazení IMEI", "Zobrazí IMEI přístroje.", "informace", 0, False, "none", "allow", "high"),
    ("##33284#", "Testovací režim (DEBUG)", "Zapne testovací / debug zobrazení u vybraných P2K modelů.", "servisní menu", 2, False, "none", "allow_with_warning", "medium"),
    ("##786#", "Informace o přístroji (RUN)", "Zobrazí informace o přístroji a době používání.", "informace", 0, False, "none", "allow", "medium"),
    ("*#9999#", "Verze softwaru", "Zobrazí verzi softwaru u vybraných modelů.", "informace", 0, False, "none", "allow", "medium"),
    ("073887*", "Servisní nabídka (starší modely)", "Vstup do servisní nabídky starších modelů po zadání bezpečnostního kódu majitele.", "servisní menu", 2, False, "none", "allow_with_warning", "medium"),
    ("048263*", "Servisní nabídka (varianta)", "Alternativní vstup do servisní nabídky starších modelů.", "servisní menu", 2, False, "none", "allow_with_warning", "low"),
    ("##7764726", "Programovací nabídka (PROGRM)", "Otevře programovací nabídku; měnit jen hodnoty, kterým rozumíte, po záloze.", "servisní menu", 3, False, "none", "warning_only", "medium"),
    ("*#307#", "Servisní informace", "Zobrazí servisní informace u vybraných modelů.", "informace", 0, False, "none", "allow", "low"),
    ("#073887*<kód od operátora>", "Vstup oficiálního kódu operátora", "Šablona pro zadání kódu, který majiteli vydal operátor, u vybraných modelů.", "oficiální kód operátora", 2, False, "official_code_entry", "allow_with_warning", "medium"),
    ("*#43#", "Stav čekajícího hovoru", "Dotaz na stav čekajícího hovoru.", "volání", 0, False, "none", "allow", "high"),
    ("##002#", "Zrušit všechna přesměrování", "Zruší všechny typy přesměrování.", "síťové přesměrování", 1, False, "none", "allow", "high"),
    ("**04*<starý PIN>*<nový PIN>*<nový PIN>#", "Změna PIN kódu SIM", "Změní PIN kód vlastní SIM.", "zabezpečení SIM", 2, False, "none", "allow_with_warning", "high"),
])

CODES["Siemens"] = (["Siemens (EGOLD)", "Siemens x65/x75 (SGOLD)", "BenQ-Siemens"], [
    ("*#06#", "Zobrazení IMEI a verze", "Zobrazí IMEI; další stisk zobrazí verzi SW a variantu.", "informace", 0, False, "none", "allow", "high"),
    ("*#0606#", "Stav zámků", "Zobrazí stav zámků sítě/SIM (jen čtení).", "stav zámku", 0, False, "shows_status", "allow", "high"),
    ("*#0607#", "Stav zámků (varianta)", "Zobrazí stav zámků u vybraných modelů.", "stav zámku", 0, False, "shows_status", "allow", "medium"),
    ("*#0000#", "Verze / jazyk", "U některých modelů zobrazí verzi nebo nastaví jazyk.", "informace", 0, False, "none", "allow", "low"),
    ("*#0055#", "Nastavení jazyka", "Nastaví jazyk nabídky u vybraných modelů.", "nastavení", 1, False, "none", "allow", "low"),
    ("*#0081#", "Servisní informace (1)", "Zobrazí servisní informace u vybraných modelů.", "servisní menu", 1, False, "none", "allow", "low"),
    ("*#0082#", "Servisní informace (2)", "Zobrazí servisní informace u vybraných modelů.", "servisní menu", 1, False, "none", "allow", "low"),
    ("*#0083#", "Servisní informace (3)", "Zobrazí servisní informace u vybraných modelů.", "servisní menu", 1, False, "none", "allow", "low"),
    ("*#0084#", "Servisní informace (4)", "Zobrazí servisní informace u vybraných modelů.", "servisní menu", 1, False, "none", "allow", "low"),
    ("*#0085#", "Servisní informace (5)", "Zobrazí servisní informace u vybraných modelů.", "servisní menu", 1, False, "none", "allow", "low"),
    ("*#0086#", "Servisní informace (6)", "Zobrazí servisní informace u vybraných modelů.", "servisní menu", 1, False, "none", "allow", "low"),
    ("*#0087#", "Servisní informace (7)", "Zobrazí servisní informace u vybraných modelů.", "servisní menu", 1, False, "none", "allow", "low"),
    ("*#0088#", "Servisní informace (8)", "Zobrazí servisní informace u vybraných modelů.", "servisní menu", 1, False, "none", "allow", "low"),
    ("*#0003*<kód od operátora>#", "Vstup oficiálního kódu operátora", "Šablona pro zadání kódu, který majiteli vydal operátor.", "oficiální kód operátora", 2, False, "official_code_entry", "allow_with_warning", "medium"),
])

CODES["Alcatel"] = (["Alcatel One Touch"], [
    ("*#06#", "Zobrazení IMEI", "Zobrazí IMEI přístroje.", "informace", 0, False, "none", "allow", "high"),
    ("###337*07#", "Tovární reset", "Reset vlastního přístroje do továrního stavu; smaže uživatelská data.", "tovární reset", 3, True, "factory_reset", "allow_with_warning", "high"),
    ("###847#", "Verze firmwaru", "Zobrazí verzi firmwaru u vybraných modelů.", "informace", 0, False, "none", "allow", "medium"),
    ("###765#", "Servisní informace", "Zobrazí servisní informace u vybraných modelů.", "servisní menu", 1, False, "none", "allow", "low"),
    ("*#837#", "Verze softwaru", "Zobrazí verzi softwaru u vybraných modelů.", "informace", 0, False, "none", "allow", "medium"),
    ("*#3228#", "Servisní informace (varianta)", "Zobrazí servisní informace u vybraných modelů.", "servisní menu", 1, False, "none", "allow", "low"),
    ("*#0000#", "Verze / jazyk", "U některých modelů zobrazí verzi nebo nastaví jazyk.", "informace", 0, False, "none", "allow", "low"),
    ("###765*05#<kód od operátora>", "Vstup oficiálního kódu operátora", "Šablona pro zadání kódu, který majiteli vydal operátor, u vybraných modelů.", "oficiální kód operátora", 2, False, "official_code_entry", "allow_with_warning", "low"),
    ("*#43#", "Stav čekajícího hovoru", "Dotaz na stav čekajícího hovoru.", "volání", 0, False, "none", "allow", "high"),
    ("##002#", "Zrušit všechna přesměrování", "Zruší všechny typy přesměrování.", "síťové přesměrování", 1, False, "none", "allow", "high"),
])

CODES["Philips"] = (["Philips"], [
    ("*#06#", "Zobrazení IMEI", "Zobrazí IMEI přístroje.", "informace", 0, False, "none", "allow", "high"),
    ("*#900#", "Verze softwaru", "Zobrazí verzi softwaru u vybraných modelů.", "informace", 0, False, "none", "allow", "medium"),
    ("*#9000#", "Servisní informace", "Zobrazí servisní informace u vybraných modelů.", "servisní menu", 1, False, "none", "allow", "low"),
    ("*#337#", "Servisní menu", "Otevře servisní menu u vybraných modelů.", "servisní menu", 2, False, "none", "allow_with_warning", "low"),
    ("*#3377#", "Stav zámků", "Zobrazí stav zámků sítě/SIM u vybraných modelů (jen čtení).", "stav zámku", 0, False, "shows_status", "allow", "medium"),
    ("*#7489#", "Servisní informace (varianta)", "Zobrazí servisní informace u vybraných modelů.", "servisní menu", 1, False, "none", "allow", "low"),
    ("*#7489*337#", "Tovární reset (vybrané modely)", "Reset vlastního přístroje do továrního stavu; smaže uživatelská data.", "tovární reset", 3, True, "factory_reset", "allow_with_warning", "low"),
    ("*#43#", "Stav čekajícího hovoru", "Dotaz na stav čekajícího hovoru.", "volání", 0, False, "none", "allow", "high"),
])

CODES["Panasonic"] = (["Panasonic"], [
    ("*#06#", "Zobrazení IMEI", "Zobrazí IMEI přístroje.", "informace", 0, False, "none", "allow", "high"),
    ("*#9999#", "Verze softwaru", "Zobrazí verzi softwaru u vybraných modelů.", "informace", 0, False, "none", "allow", "high"),
    ("*#369#", "Servisní menu", "Otevře servisní / engineering menu u vybraných modelů.", "servisní menu", 2, False, "none", "allow_with_warning", "medium"),
    ("52824**", "Tovární reset (vybrané modely)", "Reset vlastního přístroje do továrního stavu; smaže uživatelská data.", "tovární reset", 3, True, "factory_reset", "allow_with_warning", "low"),
    ("*#43#", "Stav čekajícího hovoru", "Dotaz na stav čekajícího hovoru.", "volání", 0, False, "none", "allow", "high"),
    ("##002#", "Zrušit všechna přesměrování", "Zruší všechny typy přesměrování.", "síťové přesměrování", 1, False, "none", "allow", "high"),
    ("**04*<starý PIN>*<nový PIN>*<nový PIN>#", "Změna PIN kódu SIM", "Změní PIN kód vlastní SIM.", "zabezpečení SIM", 2, False, "none", "allow_with_warning", "high"),
    ("**05*<PUK>*<nový PIN>*<nový PIN>#", "Odblokování SIM přes PUK", "Odblokuje vlastní SIM kódem PUK od operátora.", "zabezpečení SIM", 2, False, "official_code_entry", "allow_with_warning", "high"),
])

CODES["Sharp"] = (["Sharp"], [
    ("*#06#", "Zobrazení IMEI", "Zobrazí IMEI přístroje.", "informace", 0, False, "none", "allow", "high"),
    ("*01763*6371#", "Servisní menu / reset nabídka", "Otevře servisní nabídku u řady GX; reset vlastního přístroje jen po záloze.", "servisní menu", 3, True, "factory_reset", "allow_with_warning", "medium"),
    ("*01763*3640#", "Stav zámků (GX řada)", "Zobrazí stav zámků u vybraných GX modelů (jen čtení).", "stav zámku", 0, False, "shows_status", "allow", "low"),
    ("*01763*3641#", "Servisní informace (GX řada)", "Zobrazí servisní informace u vybraných GX modelů.", "servisní menu", 1, False, "none", "allow", "low"),
    ("*01763*3642#", "Servisní informace (GX řada, varianta)", "Zobrazí servisní informace u vybraných GX modelů.", "servisní menu", 1, False, "none", "allow", "low"),
    ("*#43#", "Stav čekajícího hovoru", "Dotaz na stav čekajícího hovoru.", "volání", 0, False, "none", "allow", "high"),
])

CODES["Sagem"] = (["Sagem"], [
    ("*#06#", "Zobrazení IMEI", "Zobrazí IMEI přístroje.", "informace", 0, False, "none", "allow", "high"),
    ("22663262326", "Servisní menu", "Vstup do servisního menu u vybraných modelů (hotline menu).", "servisní menu", 2, False, "none", "allow_with_warning", "medium"),
    ("*#0000#", "Verze / jazyk", "U některých modelů zobrazí verzi nebo nastaví jazyk.", "informace", 0, False, "none", "allow", "low"),
    ("*#43#", "Stav čekajícího hovoru", "Dotaz na stav čekajícího hovoru.", "volání", 0, False, "none", "allow", "high"),
    ("##002#", "Zrušit všechna přesměrování", "Zruší všechny typy přesměrování.", "síťové přesměrování", 1, False, "none", "allow", "high"),
    ("**05*<PUK>*<nový PIN>*<nový PIN>#", "Odblokování SIM přes PUK", "Odblokuje vlastní SIM kódem PUK od operátora.", "zabezpečení SIM", 2, False, "official_code_entry", "allow_with_warning", "high"),
])

CODES["MTK"] = (["MTK feature"], [
    ("*#06#", "Zobrazení IMEI", "Zobrazí IMEI přístroje.", "informace", 0, False, "none", "allow", "high"),
    ("*#3646633#", "Engineer menu (MTK)", "Otevře engineer menu; některé položky (RF/audio kalibrace, NVRAM) mohou přístroj znefunkčnit.", "servisní menu", 3, False, "none", "warning_only", "high"),
    ("*#66*#", "Tovární test / reset nabídka", "Otevře tovární testovací nabídku; reset vlastního přístroje smaže uživatelská data.", "tovární reset", 3, True, "factory_reset", "allow_with_warning", "high"),
    ("*#8375#", "Verze softwaru", "Zobrazí verzi softwaru a build.", "informace", 0, False, "none", "allow", "high"),
    ("*#87#", "Test hardwaru", "Otevře automatický test hardwaru u vybraných modelů.", "test hardwaru", 1, False, "none", "allow", "medium"),
    ("*#8002#", "Servisní informace (varianta)", "Zobrazí servisní informace u vybraných MTK modelů.", "servisní menu", 1, False, "none", "allow", "low"),
    ("*#8003#", "Servisní informace (varianta 2)", "Zobrazí servisní informace u vybraných MTK modelů.", "servisní menu", 1, False, "none", "allow", "low"),
    ("*#1234#", "Verze softwaru (varianta)", "Zobrazí verzi softwaru u vybraných modelů.", "informace", 0, False, "none", "allow", "low"),
    ("*#1111#", "Servisní informace (varianta 3)", "Zobrazí servisní informace u vybraných modelů.", "servisní menu", 1, False, "none", "allow", "low"),
    ("*#2222#", "Servisní informace (varianta 4)", "Zobrazí servisní informace u vybraných modelů.", "servisní menu", 1, False, "none", "allow", "low"),
    ("*#3333#", "Servisní informace (varianta 5)", "Zobrazí servisní informace u vybraných modelů.", "servisní menu", 1, False, "none", "allow", "low"),
    ("*#4444#", "Servisní informace (varianta 6)", "Zobrazí servisní informace u vybraných modelů.", "servisní menu", 1, False, "none", "allow", "low"),
    ("*#5555#", "Servisní informace (varianta 7)", "Zobrazí servisní informace u vybraných modelů.", "servisní menu", 1, False, "none", "allow", "low"),
    ("*#6666#", "Servisní informace (varianta 8)", "Zobrazí servisní informace u vybraných modelů.", "servisní menu", 1, False, "none", "allow", "low"),
    ("*#7777#", "Servisní informace (varianta 9)", "Zobrazí servisní informace u vybraných modelů.", "servisní menu", 1, False, "none", "allow", "low"),
    ("*#8888#", "Servisní informace (varianta 10)", "Zobrazí servisní informace u vybraných modelů.", "servisní menu", 1, False, "none", "allow", "low"),
    ("*#9999#", "Verze softwaru (varianta 2)", "Zobrazí verzi softwaru u vybraných modelů.", "informace", 0, False, "none", "allow", "low"),
    ("*#3646633# (položky RF/NVRAM)", "Engineer menu – rizikové položky", "Položky RF kalibrace a NVRAM v engineer menu mohou přístroj znefunkčnit; jen číst, neměnit bez zálohy NVRAM.", "servisní menu", 4, False, "none", "warning_only", "high"),
])

CODES["Spreadtrum"] = (["Spreadtrum feature"], [
    ("*#06#", "Zobrazení IMEI", "Zobrazí IMEI přístroje.", "informace", 0, False, "none", "allow", "high"),
    ("*#83781#", "Engineer menu (Spreadtrum)", "Otevře engineer menu; rizikové položky mohou přístroj znefunkčnit.", "servisní menu", 3, False, "none", "warning_only", "medium"),
    ("*#*#83781#*#*", "Engineer menu (varianta)", "Alternativní vstup do engineer menu.", "servisní menu", 3, False, "none", "warning_only", "medium"),
    ("*#8375#", "Verze softwaru", "Zobrazí verzi softwaru u vybraných modelů.", "informace", 0, False, "none", "allow", "low"),
    ("*#87#", "Test hardwaru", "Otevře test hardwaru u vybraných modelů.", "test hardwaru", 1, False, "none", "allow", "low"),
    ("*#66*#", "Tovární test / reset nabídka", "Otevře tovární testovací nabídku; reset smaže uživatelská data.", "tovární reset", 3, True, "factory_reset", "allow_with_warning", "medium"),
    ("*#43#", "Stav čekajícího hovoru", "Dotaz na stav čekajícího hovoru.", "volání", 0, False, "none", "allow", "high"),
    ("##002#", "Zrušit všechna přesměrování", "Zruší všechny typy přesměrování.", "síťové přesměrování", 1, False, "none", "allow", "high"),
])

CODES["Huawei"] = (["Huawei (staré feature)"], [
    ("*#06#", "Zobrazení IMEI", "Zobrazí IMEI přístroje.", "informace", 0, False, "none", "allow", "high"),
    ("*#*#2846579#*#*", "Servisní menu (novější modely)", "Otevře servisní menu u novějších Huawei modelů.", "servisní menu", 2, False, "none", "allow_with_warning", "medium"),
    ("*#*#4636#*#*", "Informace o přístroji (novější modely)", "Zobrazí informace o přístroji a baterii u novějších modelů.", "informace", 0, False, "none", "allow", "medium"),
    ("*#43#", "Stav čekajícího hovoru", "Dotaz na stav čekajícího hovoru.", "volání", 0, False, "none", "allow", "high"),
    ("##002#", "Zrušit všechna přesměrování", "Zruší všechny typy přesměrování.", "síťové přesměrování", 1, False, "none", "allow", "high"),
    ("**04*<starý PIN>*<nový PIN>*<nový PIN>#", "Změna PIN kódu SIM", "Změní PIN kód vlastní SIM.", "zabezpečení SIM", 2, False, "none", "allow_with_warning", "high"),
    ("**05*<PUK>*<nový PIN>*<nový PIN>#", "Odblokování SIM přes PUK", "Odblokuje vlastní SIM kódem PUK od operátora.", "zabezpečení SIM", 2, False, "official_code_entry", "allow_with_warning", "high"),
    ("*#0000#", "Verze / jazyk", "U některých modelů zobrazí verzi nebo nastaví jazyk.", "informace", 0, False, "none", "allow", "low"),
])

CODES["ZTE"] = (["ZTE (staré feature)"], [
    ("*#06#", "Zobrazení IMEI", "Zobrazí IMEI přístroje.", "informace", 0, False, "none", "allow", "high"),
    ("*983*3640#", "Engineer menu (ZTE)", "Otevře engineer menu; rizikové položky mohou přístroj znefunkčnit.", "servisní menu", 3, False, "none", "warning_only", "medium"),
    ("*983*378#", "Servisní informace (ZTE)", "Zobrazí servisní informace u vybraných modelů.", "servisní menu", 1, False, "none", "allow", "low"),
    ("*983*1275#", "Verze softwaru (ZTE)", "Zobrazí verzi softwaru u vybraných modelů.", "informace", 0, False, "none", "allow", "low"),
    ("*983*837#", "Servisní informace (ZTE, varianta)", "Zobrazí servisní informace u vybraných modelů.", "servisní menu", 1, False, "none", "allow", "low"),
    ("*983*3641#", "Engineer menu (ZTE, varianta)", "Alternativní vstup do engineer menu.", "servisní menu", 3, False, "none", "warning_only", "low"),
    ("*983*3642#", "Engineer menu (ZTE, varianta 2)", "Alternativní vstup do engineer menu.", "servisní menu", 3, False, "none", "warning_only", "low"),
    ("*#43#", "Stav čekajícího hovoru", "Dotaz na stav čekajícího hovoru.", "volání", 0, False, "none", "allow", "high"),
    ("##002#", "Zrušit všechna přesměrování", "Zruší všechny typy přesměrování.", "síťové přesměrování", 1, False, "none", "allow", "high"),
    ("**05*<PUK>*<nový PIN>*<nový PIN>#", "Odblokování SIM přes PUK", "Odblokuje vlastní SIM kódem PUK od operátora.", "zabezpečení SIM", 2, False, "official_code_entry", "allow_with_warning", "high"),
])

# ---------------------------------------------------------------------------
# Catalogs: external tools, firmware/content sources, cables & drivers,
# custom mods, step-by-step guides, other_os explanation.
# bundled=True only for Zadig (already bundled by the app); everything else
# is an external link / user-supplied tool.
# ---------------------------------------------------------------------------
def _tool(name, platforms, purpose, license_type, url, warning, bundled=False):
    return dict(name=name, platforms=platforms, purpose=purpose,
                license_type=license_type, bundled=bundled, url=url,
                warning=warning, verified_date=LINKS_VERIFIED_DATE)

TOOLS = [
    _tool("Phoenix Service Software", ["Nokia DCT4 / S40", "Nokia BB5 / S40", "Nokia BB5 / S60"],
          "Servisní flashování a testy Nokia (dead USB, product code).", "proprietary", "",
          "Proprietární servisní software; používat jen legálně získanou kopii, ověřit RM typ."),
    _tool("Nokia Care Suite", ["Nokia BB5 / S40", "Nokia BB5 / S60", "Nokia S40 (Asha)"],
          "Servisní flashování Nokia BB5/Asha, obnova mrtvého přístroje.", "proprietary", "",
          "Proprietární; zákaz downgrade BB5, záloha PM/certifikátů."),
    _tool("JAF (Just Another Flasher)", ["Nokia DCT4 / S40", "Nokia BB5 / S40"],
          "Flashování Nokia DCT4/BB5 přes servisní box.", "proprietary", "",
          "Vyžaduje box/dongle; ověřit MCU/PPM/CNT kombinaci."),
    _tool("ATF (Advance Turbo Flasher)", ["Nokia BB5 / S40", "Nokia BB5 / S60"],
          "Flashování a servis Nokia BB5 přes box.", "proprietary", "",
          "Vyžaduje box; záloha RPL/PM před zásahem."),
    _tool("BEST (BB5 Easy Service Tool)", ["Nokia BB5 / S40", "Nokia BB5 / S60"],
          "Servis a flashování Nokia BB5 (Infinity).", "proprietary", "",
          "Vyžaduje dongle; zákaz downgrade BB5."),
    _tool("XS++", ["Sony Ericsson A1"], "Flashování SE A1 (MAIN/FS), GDFS záloha, customize.",
          "proprietary", "", "Ověřit CID; záloha GDFS, po flashi finalizace."),
    _tool("SETool2 Lite", ["Sony Ericsson A1", "Sony Ericsson A2"],
          "Flashování SE A1/A2, VKP patche, GDFS záloha.", "proprietary", "",
          "Ověřit CID/CDA; záloha GDFS/TA."),
    _tool("A2Uploader", ["Sony Ericsson A2"], "Flashování a souborový přístup SE A2 (DB3150+).",
          "proprietary", "", "Ověřit CID a CDA region; záloha TA/GDFS."),
    _tool("FAR Manager + jdflasher/SEFP2", ["Sony Ericsson A1", "Sony Ericsson A2"],
          "Souborový přístup do FS, VKP patche, customize.", "proprietary", "",
          "Pluginy třetích stran; záloha GDFS před patchem."),
    _tool("seftool", ["Sony Ericsson A1", "Sony Ericsson A2"],
          "Otevřený nástroj pro práci se SE firmware balíčky.", "open", "",
          "Ověřit kompatibilitu s CID; záloha GDFS."),
    _tool("OptiFlash", ["Samsung SGH"], "Flashování Samsung SGH BIN/TFS přes UART/USB.",
          "proprietary", "", "BIN a TFS ze stejné verze; záloha EEPROM."),
    _tool("OneNAND Downloader", ["Samsung SGH", "Samsung SGH 3G"],
          "Flashování Samsung OneNAND modelů.", "proprietary", "",
          "Ověřit SGH typ; záloha fullflash/EEPROM."),
    _tool("RSD Lite", ["Motorola P2K", "Motorola P2K05", "Motorola Linux (EZX)"],
          "Flashování Motorola .shx/.sbf balíčků.", "proprietary", "",
          "Ověřit bootloader; záloha PDS/fullflash."),
    _tool("PST (Product Support Tool)", ["Motorola P2K"],
          "Servisní nástroj Motorola P2K (seem, flex).", "proprietary", "",
          "Seem edity jen po záloze PDS."),
    _tool("P2KTools", ["Motorola P2K", "Motorola P2K05"],
          "Souborový přístup, seem editor, zálohy P2K.", "proprietary", "",
          "Záloha seem/PDS před úpravou."),
    _tool("GSMulti", ["LG (feature)", "LG 3G"], "Flashování LG .bin/.mot firmware.",
          "proprietary", "", "Ověřit model a region; záloha NV."),
    _tool("LGMDP", ["LG (feature)", "LG 3G"], "Flashování a NV záloha/obnova LG.",
          "proprietary", "", "Po flashi obnovit NV položky ze zálohy."),
    _tool("x65flasher", ["Siemens x65/x75 (SGOLD)", "BenQ-Siemens"],
          "Fullflash záloha/obnova Siemens x65/x75.", "proprietary", "",
          "Záloha fullflash, EEPROM a bootcore před zásahem."),
    _tool("PapuaUtils", ["Siemens x65/x75 (SGOLD)", "BenQ-Siemens"],
          "Servis Siemens SGOLD (hash, EEPROM, bootcore).", "proprietary", "",
          "Chyba v bootcore/EEPROM může přístroj znefunkčnit; zálohovat."),
    _tool("V_Klay", ["Siemens (EGOLD)", "Siemens x65/x75 (SGOLD)"],
          "Aplikace VKP patchů a fullflash práce Siemens.", "proprietary", "",
          "Patch musí sedět k přesné SW verzi; záloha fullflash."),
    _tool("WinSwup", ["Siemens (EGOLD)", "Siemens x65/x75 (SGOLD)", "BenQ-Siemens"],
          "Oficiální aktualizace Siemens firmware (.exe balíčky).", "proprietary", "",
          "Ověřit variantu přístroje a SW verzi; nabít baterii."),
    _tool("MTK Flash Tool (SP Flash Tool / feature varianty)", ["MTK feature"],
          "Flashování MTK feature přes scatter/fullflash.", "proprietary", "",
          "Špatný scatter = brick; záloha fullflash a NVRAM."),
    _tool("ResearchDownload", ["Spreadtrum feature"], "Flashování Spreadtrum .pac balíčků.",
          "proprietary", "", ".pac musí sedět k přesnému modelu; záloha NV."),
    _tool("spd_dump", ["Spreadtrum feature"],
          "Otevřený nástroj pro dump/flash Spreadtrum zařízení.", "open",
          "https://github.com/ilyakurdyukov/spreadtrum_flash",
          "Experimentální; záloha fullflash/NV před zápisem."),
    _tool("Miracle Box / Infinity Box", ["MTK feature", "Spreadtrum feature"],
          "Servisní boxy pro MTK/Spreadtrum feature telefony.", "proprietary", "",
          "Vyžaduje box/dongle; záloha fullflash/NVRAM."),
    _tool("Gammu / Wammu", ["Nokia DCT3", "Nokia DCT4 / S40", "Sony Ericsson A1", "Samsung SGH"],
          "Otevřená správa kontaktů/SMS/záloh přes AT a proprietární protokoly.", "open",
          "https://wammu.eu/gammu/", "Podpora závisí na modelu a kabelu; jen čtení/záloha je bezpečné."),
    _tool("gnokii", ["Nokia DCT3", "Nokia DCT4 / S40"],
          "Otevřený nástroj pro Nokia telefony (kontakty, SMS, logo).", "open",
          "https://www.gnokii.org/", "Starší projekt; ověřit podporu modelu a kabelu."),
    _tool("obexftp / OpenOBEX", ["Sony Ericsson A1", "Sony Ericsson A2", "Nokia BB5 / S40"],
          "Přenos souborů přes OBEX (Bluetooth/USB).", "open",
          "https://dev.zuckschwerdt.org/openobex/", "Jen přenos souborů; neflashuje firmware."),
    _tool("Zadig", ["MTK feature", "Spreadtrum feature", "Nokia BB5 / S40"],
          "Instalace WinUSB/libusb ovladače pro servisní režimy.", "open",
          "https://zadig.akeo.ie/",
          "Přepsání ovladače může rozbít běžné připojení; použít jen pro servisní režim a mít bod obnovení.",
          bundled=True),
    _tool("Dejan flasher / Wintesla (historické)", ["Nokia DCT3"],
          "Historické flashování DCT3 přes servisní kabel/box.", "proprietary", "",
          "Jen pro DCT3; ověřit MCU/PPM kombinaci a jazykovou verzi."),
    _tool("MultiLoader", ["Samsung SGH 3G", "Samsung GT (feature/bada)"],
          "Flashování Samsung 3G/bada firmware balíčků.", "proprietary", "",
          "Ověřit GT/SGH model a CSC region; záloha před flashováním."),
    _tool("Alcatel OTU (One Touch Upgrade)", ["Alcatel One Touch"],
          "Oficiální aktualizace Alcatel One Touch.", "proprietary", "",
          "Ověřit přesný OT model a PID; nabít baterii."),
]

FIRMWARE_SOURCES = [
    dict(name="Internet Archive (archive.org)", url="https://archive.org/",
         platforms=["Nokia BB5 / S40", "Sony Ericsson A1", "Sony Ericsson A2", "Samsung SGH", "Motorola P2K", "Siemens x65/x75 (SGOLD)"],
         warning="Archivní kopie firmware; ověřit hash a přesný model/RM/CID před použitím.", verified_date=LINKS_VERIFIED_DATE),
    dict(name="mrcrab.net", url="https://mrcrab.net/",
         platforms=["Nokia BB5 / S40", "Nokia BB5 / S60", "Samsung GT (feature/bada)"],
         warning="Nedůvěryhodný zdroj: stahované balíčky mohou obsahovat malware nebo špatné verze; ověřit hash a skenovat.", verified_date=LINKS_VERIFIED_DATE),
    dict(name="TopSony / TopSE", url="https://www.topsony.com/",
         platforms=["Sony Ericsson A1", "Sony Ericsson A2"],
         warning="Komunitní archiv SE firmware; ověřit CID/CDA a hash, pozor na reklamy a falešná tlačítka stažení.", verified_date=LINKS_VERIFIED_DATE),
    dict(name="firmware.center", url="https://firmware.center/",
         platforms=["Samsung GT (feature/bada)", "MTK feature", "Spreadtrum feature"],
         warning="Agregátor firmware; ověřit přesný model a hash, skenovat stažené soubory.", verified_date=LINKS_VERIFIED_DATE),
    dict(name="service-gsm (servisní archivy)", url="",
         platforms=["Nokia DCT4 / S40", "Samsung SGH", "LG (feature)", "Motorola P2K"],
         warning="Servisní archivy různého původu; ověřit model, verzi a hash před flashováním.", verified_date=LINKS_VERIFIED_DATE),
    dict(name="Hovatek", url="https://www.hovatek.com/",
         platforms=["MTK feature", "Spreadtrum feature"],
         warning="Komunitní firmware a návody pro MTK/Spreadtrum; ověřit přesný model a build, záloha NVRAM/NV.", verified_date=LINKS_VERIFIED_DATE),
    dict(name="GSM Hosting Forum", url="https://forum.gsmhosting.com/",
         platforms=["Nokia BB5 / S40", "Sony Ericsson A1", "Samsung SGH", "LG (feature)", "Motorola P2K", "MTK feature"],
         warning="Fórum servisních techniků; soubory od uživatelů ověřit hashem a antivirem, respektovat pravidla fóra.", verified_date=LINKS_VERIFIED_DATE),
    dict(name="Nokia firmware archivy (product code balíčky)", url="https://archive.org/",
         platforms=["Nokia BB5 / S40", "Nokia BB5 / S60", "Nokia S40 (Asha)"],
         warning="Balíček musí sedět k RM typu a product code; zákaz downgrade BB5.", verified_date=LINKS_VERIFIED_DATE),
]

CONTENT_SOURCES = [
    dict(name="Internet Archive – Java ME kolekce", url="https://archive.org/",
         kind="Java ME hry a aplikace (JAR/JAD)",
         note="Hledat podle rozlišení displeje a MIDP verze modelu (např. 240x320 MIDP 2.0).",
         warning="Ověřit zdroj a hash; staré JAR mohou obsahovat škodlivý kód.", verified_date=LINKS_VERIFIED_DATE),
    dict(name="JARchive / Java archive kolekce", url="https://archive.org/",
         kind="Java ME archiv",
         note="Kolekce JAR her tříděné podle rozlišení a MIDP/CLDC.",
         warning="Stahovat jen z ověřených kolekcí; skenovat soubory.", verified_date=LINKS_VERIFIED_DATE),
    dict(name="dedomil.net", url="https://dedomil.net/",
         kind="Java ME hry",
         note="Hry tříděné podle rozlišení displeje; vybrat přesné rozlišení modelu.",
         warning="Pozor na SMS malware a placené SMS v některých hrách; nikdy nezadávat číslo.", verified_date=LINKS_VERIFIED_DATE),
    dict(name="phoneky.com", url="https://phoneky.com/",
         kind="Java ME hry a aplikace",
         note="Filtrovat podle modelu/rozlišení a MIDP verze.",
         warning="Pozor na SMS malware, falešná tlačítka stažení a placené SMS.", verified_date=LINKS_VERIFIED_DATE),
    dict(name="mobiles24", url="https://www.mobiles24.co/",
         kind="Java ME hry, tapety, zvonění",
         note="Obsah podle rozlišení displeje modelu.",
         warning="Pozor na reklamy, SMS malware a placené SMS.", verified_date=LINKS_VERIFIED_DATE),
    dict(name="rugame.mobi", url="https://rugame.mobi/",
         kind="Java ME hry",
         note="Hry podle rozlišení; ověřit MIDP verzi modelu.",
         warning="Pozor na SMS malware a placené SMS; skenovat JAR.", verified_date=LINKS_VERIFIED_DATE),
    dict(name="My Abandonware", url="https://www.myabandonware.com/",
         kind="Abandonware hry (včetně mobilních portů)",
         note="Historické hry; mobilní verze ověřit podle platformy a rozlišení.",
         warning="Respektovat autorská práva; stahovat jen legálně dostupný obsah.", verified_date=LINKS_VERIFIED_DATE),
    dict(name="Internet Archive – Symbian kolekce", url="https://archive.org/",
         kind="Symbian S60 aplikace a hry (SIS/SISX)",
         note="Rozlišit S60 1st/2nd/3rd/5th edition a rozlišení (176x208, 240x320, 360x640).",
         warning="Nepodepsané SIS vyžadují úpravu certifikátů; ověřit zdroj a hash.", verified_date=LINKS_VERIFIED_DATE),
    dict(name="All About Symbian", url="https://www.allaboutsymbian.com/",
         kind="Symbian novinky, recenze a archiv aplikací",
         note="Historický zdroj informací o S60 modelech a aplikacích.",
         warning="Starší obsah; ověřit kompatibilitu s edicí S60 a rozlišením.", verified_date=LINKS_VERIFIED_DATE),
    dict(name="Internet Archive – Sony Ericsson / Siemens modding kolekce", url="https://archive.org/",
         kind="VKP patche, ELF, menu.ml, camdriver, sysgfx",
         note="Patche musí sedět k přesnému modelu a verzi firmwaru.",
         warning="Záloha GDFS/fullflash před aplikací patche; ověřit hash.", verified_date=LINKS_VERIFIED_DATE),
]

def _cable(name, platforms, bundled, url, warning):
    return dict(name=name, platforms=platforms, bundled=bundled, url=url,
                warning=warning, verified_date=LINKS_VERIFIED_DATE)

CABLES_DRIVERS = [
    _cable("Nokia DKU-2", ["Nokia BB5 / S40", "Nokia BB5 / S60"], False, "",
           "Datový kabel Pop-Port/USB; pro flashování ověřit režim dead USB."),
    _cable("Nokia CA-53", ["Nokia BB5 / S40", "Nokia BB5 / S60"], False, "",
           "Nástupce DKU-2; vhodný pro flashování BB5."),
    _cable("Nokia DKU-5", ["Nokia DCT4 / S40"], False, "",
           "Sériový převodník v kabelu; vyžaduje ovladač USB-serial."),
    _cable("Nokia CA-42", ["Nokia DCT4 / S40"], False, "",
           "Nástupce DKU-5; klony mohou mít problémy s ovladači."),
    _cable("Nokia DKE-2", ["Nokia BB5 / S60"], False, "",
           "USB kabel pro vybrané S60 modely (např. N95)."),
    _cable("Sony Ericsson DCU-60 FastPort", ["Sony Ericsson A1", "Sony Ericsson A2"], False, "",
           "Standardní FastPort USB kabel pro flashování A1/A2."),
    _cable("Sony Ericsson DCU-65 FastPort", ["Sony Ericsson A2"], False, "",
           "FastPort kabel pro novější A2 modely."),
    _cable("Siemens DCA-510", ["Siemens x65/x75 (SGOLD)"], False, "",
           "USB servisní kabel Lumberg s převodníkem; vhodný pro x65flasher."),
    _cable("Siemens DCA-512", ["Siemens x65/x75 (SGOLD)", "BenQ-Siemens"], False, "",
           "USB kabel Lumberg; ověřit režim pro flashování."),
    _cable("Siemens DCA-540", ["Siemens x65/x75 (SGOLD)", "BenQ-Siemens"], False, "",
           "Přímý USB kabel Lumberg pro přenos dat a WinSwup."),
    _cable("Samsung UART jig / 20pin kabel", ["Samsung SGH", "Samsung SGH 3G"], False, "",
           "Servisní UART kabel/jig pro OptiFlash/OneNAND; ověřit zapojení."),
    _cable("Motorola mini-USB kabel", ["Motorola P2K", "Motorola P2K05"], False, "",
           "Standardní mini-USB; pro RSD Lite ověřit ovladače P2K."),
    _cable("MTK UART / VCOM kabel", ["MTK feature"], False, "",
           "UART kabel nebo USB VCOM režim; ověřit COM port a rychlost."),
    _cable("Spreadtrum USB kabel (micro-USB)", ["Spreadtrum feature"], False, "",
           "Standardní micro-USB; servisní režim přes kombinaci kláves."),
    _cable("Zadig / WinUSB ovladač", ["MTK feature", "Spreadtrum feature", "Nokia BB5 / S40"], True,
           "https://zadig.akeo.ie/",
           "Přibalený nástroj; přepsání ovladače jen pro servisní režim, mít bod obnovení."),
    _cable("USBSer (Windows inbox)", ["MTK feature", "Spreadtrum feature", "Nokia DCT4 / S40"], False, "",
           "Systémový sériový ovladač Windows pro VCOM/UART převodníky."),
    _cable("pyserial", ["MTK feature", "Spreadtrum feature", "Siemens x65/x75 (SGOLD)"], False,
           "https://pypi.org/project/pyserial/",
           "Python knihovna pro sériovou komunikaci; není ovladač."),
    _cable("Nokia Connectivity Cable Driver", ["Nokia BB5 / S40", "Nokia BB5 / S60"], False, "",
           "Proprietární ovladač Nokia; instalovat jen legálně získanou kopii."),
    _cable("SEMC / Gordon's Gate ovladače", ["Sony Ericsson A1", "Sony Ericsson A2"], False, "",
           "Flash ovladače Sony Ericsson; ověřit podpis a verzi pro Windows."),
    _cable("MTK VCOM ovladač (Windows Update)", ["MTK feature"], False, "",
           "Získávat přes Windows Update; ověřit vydavatele a podpis."),
    _cable("Prolific PL2303 ovladač", ["Nokia DCT4 / S40", "Siemens x65/x75 (SGOLD)", "MTK feature"], False, "",
           "Neredistribuovat; staré čipy HXA nefungují na Windows 10/11, ověřit revizi čipu."),
    _cable("FTDI / CP210x USB-UART převodník", ["MTK feature", "Samsung SGH", "Siemens x65/x75 (SGOLD)"], False, "",
           "Univerzální UART převodník pro servisní kabely; ověřit napěťové úrovně (3,3 V)."),
]

CUSTOM_MODS = [
    dict(name="NokiX", platforms=["Nokia DCT3"],
         description="Modding DCT3 firmwaru (skripty, úpravy menu a funkcí) pro modely jako 3310/3410.",
         warning="Záloha fullflash/EEPROM; patch musí sedět k přesné verzi MCU/PPM.", verified_date=LINKS_VERIFIED_DATE),
    dict(name="PPM modding", platforms=["Nokia DCT3", "Nokia DCT4 / S40", "Nokia BB5 / S40"],
         description="Úpravy PPM jazykového balíčku (texty, fonty, grafika).",
         warning="PPM musí sedět k MCU verzi; záloha před flashováním.", verified_date=LINKS_VERIFIED_DATE),
    dict(name="Symbian CFW (custom firmware)", platforms=["Nokia BB5 / S60"],
         description="Upravené S60 firmware balíčky (odlehčení, hack certifikátů, čeština).",
         warning="Zákaz downgrade BB5; ověřit RM typ, záloha PM/RPL.", verified_date=LINKS_VERIFIED_DATE),
    dict(name="Sony Ericsson VKP patche", platforms=["Sony Ericsson A1", "Sony Ericsson A2"],
         description="Binární patche MAIN firmwaru (grafika, funkce, odstranění omezení).",
         warning="Patch musí sedět k modelu a verzi MAIN; záloha GDFS.", verified_date=LINKS_VERIFIED_DATE),
    dict(name="Sony Ericsson ELF pack", platforms=["Sony Ericsson A1", "Sony Ericsson A2"],
         description="ELF aplikace a knihovny pro SE A1/A2 (rozšíření funkcí).",
         warning="Vyžaduje příslušný VKP patch; ověřit verzi firmwaru.", verified_date=LINKS_VERIFIED_DATE),
    dict(name="Sony Ericsson sysgfx", platforms=["Sony Ericsson A1", "Sony Ericsson A2"],
         description="Nahrazení systémové grafiky přes sysgfx složku.",
         warning="Záloha původní grafiky; ověřit rozlišení modelu.", verified_date=LINKS_VERIFIED_DATE),
    dict(name="Sony Ericsson menu.ml", platforms=["Sony Ericsson A1", "Sony Ericsson A2"],
         description="Úprava hlavního menu přes menu.ml a ikony.",
         warning="Záloha původního menu.ml; chyba může rozbít menu.", verified_date=LINKS_VERIFIED_DATE),
    dict(name="Sony Ericsson camdriver", platforms=["Sony Ericsson A1", "Sony Ericsson A2"],
         description="Upravené ovladače kamery (kvalita JPEG, funkce).",
         warning="Camdriver musí sedět k modelu a verzi firmwaru; záloha původního.", verified_date=LINKS_VERIFIED_DATE),
    dict(name="Cross-flash K750i ↔ W800i", platforms=["Sony Ericsson A1"],
         description="Flashování firmwaru W800i do K750i (Walkman funkce) a zpět; stejný hardware DB2010.",
         warning="Záloha GDFS; ověřit CID, po flashi finalizace customize.", verified_date=LINKS_VERIFIED_DATE),
    dict(name="Siemens V_Klay patche", platforms=["Siemens (EGOLD)", "Siemens x65/x75 (SGOLD)"],
         description="VKP patche pro Siemens (grafika, funkce, ELF).",
         warning="Patch musí sedět k přesné SW verzi; záloha fullflash.", verified_date=LINKS_VERIFIED_DATE),
    dict(name="Siemens FW89 / ELF", platforms=["Siemens x65/x75 (SGOLD)", "BenQ-Siemens"],
         description="Upravený firmware FW89 s ELF podporou pro x65/x75 řadu.",
         warning="Záloha fullflash, EEPROM a bootcore; ověřit variantu přístroje.", verified_date=LINKS_VERIFIED_DATE),
    dict(name="Motorola seem edit", platforms=["Motorola P2K", "Motorola P2K05"],
         description="Úpravy seem záznamů (funkce menu, limity, zobrazení).",
         warning="Záloha seem a PDS; měnit jen zdokumentované bity.", verified_date=LINKS_VERIFIED_DATE),
    dict(name="Motorola skins / DRM grafika", platforms=["Motorola P2K", "Motorola P2K05"],
         description="Motivy (skins) a úprava DRM grafiky P2K modelů.",
         warning="Záloha původních souborů; ověřit rozlišení modelu.", verified_date=LINKS_VERIFIED_DATE),
    dict(name="MTK resource edit", platforms=["MTK feature"],
         description="Úpravy zdrojů MTK firmwaru (grafika, texty, zvonění) v fullflash obrazu.",
         warning="Záloha fullflash a NVRAM; špatný obraz = brick.", verified_date=LINKS_VERIFIED_DATE),
    dict(name="Samsung TFS / grafické patche", platforms=["Samsung SGH"],
         description="Úpravy TFS souborového systému a grafiky SGH modelů.",
         warning="BIN a TFS ze stejné verze; záloha EEPROM/fullflash.", verified_date=LINKS_VERIFIED_DATE),
    dict(name="LG NV / grafické úpravy", platforms=["LG (feature)", "LG 3G"],
         description="Úpravy NV položek a grafiky LG feature modelů.",
         warning="Záloha NV před úpravou; ověřit model a region.", verified_date=LINKS_VERIFIED_DATE),
]

GUIDES = [
    dict(name="Nokia BB5 USB flash (dead USB)", platforms=["Nokia BB5 / S40", "Nokia BB5 / S60", "Nokia S40 (Asha)"],
         steps=["Nabij baterii alespoň na 50 % a zálohuj kontakty/data, pokud přístroj žije.",
                "Ověř RM typ na štítku pod baterií a product code; stáhni balíček MCU+PPM+CNT přesně pro tento RM typ.",
                "Zálohuj PM a certifikáty (RPL), pokud to nástroj umožňuje.",
                "V Phoenix/Nokia Care Suite zvol dead USB režim, připoj vypnutý přístroj kabelem CA-53/micro-USB a krátce stiskni zapínání.",
                "Spusť flashování a během něj neodpojuj kabel ani baterii.",
                "Po dokončení nech přístroj poprvé nastartovat bez SIM a ověř verzi kódem *#0000#."],
         warnings=["Zákaz downgrade BB5: nižší verze než nainstalovaná může přístroj trvale znefunkčnit.",
                   "Balíček pro jiný RM typ neflashovat.", "Záloha PM/certifikátů před zásahem."],
         verified_date=LINKS_VERIFIED_DATE),
    dict(name="Nokia DCT3/DCT4 flash", platforms=["Nokia DCT3", "Nokia DCT4 / S40"],
         steps=["Nabij baterii a zálohuj data; u DCT3 počítej se servisním kabelem/boxem (bez USB).",
                "Ověř typ přístroje (např. NHM-5, RH-12) a zvol MCU+PPM (+CNT u DCT4) stejné verze a jazykové PPM.",
                "Zálohuj EEPROM/PM, pokud to nástroj umožňuje.",
                "Připoj servisní kabel (DAU-9P/DKU-5/CA-42) a spusť flashování v servisním nástroji.",
                "Po flashi ověř verzi kódem *#0000# a funkčnost sítě."],
         warnings=["PPM jazyková verze musí odpovídat regionu.", "Záloha EEPROM/PM před zásahem."],
         verified_date=LINKS_VERIFIED_DATE),
    dict(name="Sony Ericsson A1 flash", platforms=["Sony Ericsson A1"],
         steps=["Nabij baterii a zálohuj kontakty/data.",
                "Zjisti CID a CDA přístroje (servisní menu >*<<*<* nebo identifikační funkce nástroje).",
                "Zálohuj GDFS v XS++/SETool2 Lite.",
                "Zvol MAIN+FS stejné verze pro přesný model a CID; připoj vypnutý přístroj s držením C kabelem DCU-60.",
                "Flashuj MAIN a FS, poté proveď finalizaci (customize) pro správný CDA region.",
                "Po prvním startu ověř verzi v servisním menu."],
         warnings=["Bez finalizace může přístroj hlásit chybu konfigurace.",
                   "Záloha GDFS je nutná pro případnou obnovu.", "Ověřit CID a CDA před flashováním."],
         verified_date=LINKS_VERIFIED_DATE),
    dict(name="Sony Ericsson A2 flash", platforms=["Sony Ericsson A2"],
         steps=["Nabij baterii a zálohuj data.",
                "Zjisti CID a CDA; zálohuj GDFS/TA v A2Uploaderu.",
                "Zvol MAIN+FS+CDA balíček pro přesný model a region.",
                "Připoj vypnutý přístroj s držením C (nebo 2+5 dle modelu) kabelem DCU-60/65.",
                "Flashuj a proveď finalizaci přes customize.xml pro daný CDA.",
                "Ověř verzi v servisním menu >*<<*<*."],
         warnings=["CDA region musí odpovídat FS balíčku.", "Záloha GDFS/TA před zásahem."],
         verified_date=LINKS_VERIFIED_DATE),
    dict(name="Samsung SGH flash", platforms=["Samsung SGH", "Samsung SGH 3G"],
         steps=["Nabij baterii a zálohuj data.",
                "Ověř přesný SGH typ včetně přípony varianty (např. E250 vs E250i).",
                "Zálohuj EEPROM/fullflash, pokud to nástroj umožňuje.",
                "Zvol BIN+TFS ze stejné verze firmwaru pro daný typ.",
                "Připoj UART jig/USB kabel a flashuj v OptiFlash/OneNAND Downloaderu.",
                "Po flashi ověř verzi kódem *#1234#."],
         warnings=["BIN a TFS z různých verzí způsobí nestabilitu nebo nefunkčnost.",
                   "Záloha EEPROM/fullflash před zásahem."],
         verified_date=LINKS_VERIFIED_DATE),
    dict(name="Motorola P2K flash", platforms=["Motorola P2K", "Motorola P2K05"],
         steps=["Nabij baterii a zálohuj data, seem a PDS (P2KTools).",
                "Zjisti bootloader a SW verzi přístroje.",
                "Zvol .shx monster pack/reflash pro přesný model a bootloader.",
                "Připoj mini-USB kabel, přepni do flash režimu (* + # + zapínání) a flashuj v RSD Lite.",
                "Po flashi ověř verzi a funkčnost sítě."],
         warnings=["Balíček pro jiný bootloader může přístroj znefunkčnit.",
                   "Záloha PDS/fullflash před zásahem."],
         verified_date=LINKS_VERIFIED_DATE),
    dict(name="Siemens x65/x75 flash a záloha", platforms=["Siemens x65/x75 (SGOLD)", "BenQ-Siemens"],
         steps=["Nabij baterii a zálohuj data.",
                "Připoj DCA-510/512 kabel a v x65flasheru zálohuj fullflash, EEPROM a bootcore.",
                "Ověř SW variantu přístroje kódem *#06# (další stisk).",
                "Pro aktualizaci použij WinSwup balíček pro přesnou variantu; pro obnovu zapiš zálohu fullflash.",
                "Po flashi ověř verzi a funkčnost."],
         warnings=["Záloha fullflash/EEPROM/bootcore je nutná před jakýmkoli zápisem.",
                   "Špatná varianta WinSwup může rozbít mapování kláves/displeje."],
         verified_date=LINKS_VERIFIED_DATE),
    dict(name="MTK feature flash", platforms=["MTK feature"],
         steps=["Nabij baterii a zálohuj data.",
                "Zjisti přesný model, čip a flash ID; zálohuj fullflash a NVRAM.",
                "Zvol scatter/fullflash obraz přesně pro tento model a čip.",
                "Připoj micro-USB/UART kabel do VCOM režimu a flashuj v MTK Flash Toolu.",
                "Po flashi obnov NVRAM ze zálohy, pokud je to potřeba, a ověř funkčnost."],
         warnings=["Špatný scatter nebo obraz pro jiný model = brick.",
                   "Záloha fullflash a NVRAM před zásahem."],
         verified_date=LINKS_VERIFIED_DATE),
    dict(name="Spreadtrum feature flash", platforms=["Spreadtrum feature"],
         steps=["Nabij baterii a zálohuj data.",
                "Zjisti přesný model a build; zálohuj NV a fullflash (spd_dump).",
                "Zvol .pac balíček přesně pro tento model a build.",
                "Připoj micro-USB kabel do servisního režimu a flashuj v ResearchDownloadu.",
                "Po flashi ověř verzi a funkčnost sítě."],
         warnings=[".pac pro jiný model/build může přístroj znefunkčnit.",
                   "Záloha NV a fullflash před zásahem."],
         verified_date=LINKS_VERIFIED_DATE),
]

OTHER_OS = [
    dict(name="Proč jiný OS na retro telefonu obecně nejde",
         platforms=["Nokia DCT3", "Sony Ericsson A1", "Samsung SGH", "MTK feature"],
         description="Retro telefony mají uzavřený firmware vázaný na konkrétní čipset, displej, klávesnici a RF část; chybí otevřený bootloader, ovladače i dokumentace, takže portace jiného OS není prakticky možná.",
         warning="Pokus o zápis cizího firmwaru obvykle skončí brickem; vždy zálohovat fullflash/GDFS/CRT.",
         verified_date=LINKS_VERIFIED_DATE),
    dict(name="OpenEZX (Motorola Linux)", platforms=["Motorola Linux (EZX)"],
         description="Komunitní Linux pro Motorola EZX modely (A780, E680, ROKR E2/E6, RAZR2 V8, Z6) navazující na tovární Linux platformu.",
         warning="Jen pro podporované EZX modely; záloha PDS/fullflash, ověřit bootloader.",
         verified_date=LINKS_VERIFIED_DATE),
    dict(name="Siemens FW89 + ELF", platforms=["Siemens x65/x75 (SGOLD)", "BenQ-Siemens"],
         description="Upravený Siemens firmware s ELF podporou; nejblíže k rozšířitelnému systému na x65/x75 řadě.",
         warning="Záloha fullflash, EEPROM a bootcore; ověřit variantu přístroje.",
         verified_date=LINKS_VERIFIED_DATE),
    dict(name="Symbian CFW", platforms=["Nokia BB5 / S60"],
         description="Upravené S60 balíčky (odlehčení, čeština, hack certifikátů); stále Symbian, ne jiný OS.",
         warning="Zákaz downgrade BB5; ověřit RM typ, záloha PM/RPL.",
         verified_date=LINKS_VERIFIED_DATE),
    dict(name="Cross-flash příbuzných modelů", platforms=["Sony Ericsson A1", "Nokia BB5 / S40"],
         description="Firmware hardwarově shodného modelu (např. K750i ↔ W800i) může přidat funkce; nejde o jiný OS, jen o jinou variantu téhož systému.",
         warning="Jen u ověřeně shodného hardwaru; záloha GDFS/fullflash, ověřit CID/RM.",
         verified_date=LINKS_VERIFIED_DATE),
    dict(name="Java ME / ELF jako rozšíření", platforms=["Sony Ericsson A1", "Sony Ericsson A2", "Siemens x65/x75 (SGOLD)", "MTK feature"],
         description="Místo jiného OS lze funkce rozšířit Java ME aplikacemi a ELF programy tam, kde je platforma podporuje.",
         warning="Ověřit MIDP verzi a rozlišení; pozor na SMS malware v JAR souborech.",
         verified_date=LINKS_VERIFIED_DATE),
]

# ---------------------------------------------------------------------------
# Builders + validation + writer
# ---------------------------------------------------------------------------
ALLOWED_LOCK_EFFECTS = {"none", "shows_status", "official_code_entry", "factory_reset"}
ALLOWED_POLICIES = {"allow", "allow_with_warning", "warning_only"}
# Wording that must never appear in the codes catalog.
FORBIDDEN_CODE_PHRASES = [
    "master code", "mastercode", "unlock kalkula", "kalkulačka pro odemknutí",
    "generování odemykacích", "generátor odemykacích", "imei změna",
    "změna imei", "unlock patch", "odemykací patch",
]


def build_models():
    models = []
    seen = set()
    for brand, blob in MODELS.items():
        for token in blob.replace("\n", " ").split(";"):
            token = token.strip()
            if not token:
                continue
            parts = [p.strip() for p in token.split(",")]
            if len(parts) not in (4, 5):
                raise ValueError(f"bad model token {brand}: {token!r}")
            model, year, platform, display = parts[:4]
            type_ = parts[4] if len(parts) == 5 else ""
            if platform not in PLATFORMS:
                raise ValueError(f"unknown platform {platform!r} for {brand} {model}")
            key = (brand, model)
            if key in seen:
                continue  # systematic series may repeat a model; keep first
            seen.add(key)
            d = PLATFORMS[platform]
            if not type_ and brand == "Samsung" and not model.startswith("GT-"):
                type_ = "SGH-" + model.split()[0]
            record = dict(
                brand=brand, model=model, type=type_, year=int(year),
                platform=platform,
                display=display if display != "-" else d["display"],
                java=d["java"], connector=d["connector"], battery=d["battery"],
                bands=d["bands"], firmware_latest="",
                firmware_format=d["firmware_format"],
                firmware_tool=d["firmware_tool"], risks=d["risks"],
                links=dict(
                    gsmarena="https://www.gsmarena.com/results.php3?sQuickSearch=yes&sName="
                             + urllib.parse.quote_plus(f"{brand} {model}"),
                    phonedb="https://phonedb.net/index.php?m=search&s="
                            + urllib.parse.quote_plus(f"{brand} {model}"),
                ),
            )
            record.update(OVERRIDES.get(key, {}))
            models.append(record)
    models.sort(key=lambda r: (r["brand"], r["year"], r["model"]))
    return models


def build_codes():
    codes = []
    for brand, (platforms, rows) in CODES.items():
        sources = CODE_SOURCES.get(brand, CODE_SOURCES["default"])
        for code, title, function, category, risk, data_loss, lock, policy, conf in rows:
            codes.append(dict(
                brand=brand, platforms=list(platforms), code=code, title=title,
                function=function, category=category, risk=risk,
                data_loss=bool(data_loss), lock_effect=lock, policy=policy,
                confidence=conf, sources=list(sources),
            ))
    return codes


def build_catalogs():
    return dict(
        version=1, tools=TOOLS, firmware_sources=FIRMWARE_SOURCES,
        content_sources=CONTENT_SOURCES, cables_drivers=CABLES_DRIVERS,
        custom_mods=CUSTOM_MODS, guides=GUIDES, other_os=OTHER_OS,
    )


def validate(models, codes, catalogs):
    assert 600 <= len(models) <= 1500, f"model count {len(models)}"
    brands = {m["brand"] for m in models}
    for required in ("Nokia", "Sony Ericsson", "Samsung", "Motorola", "LG",
                     "Siemens", "Alcatel", "Philips", "Panasonic", "Sharp",
                     "Sagem", "Huawei", "ZTE"):
        assert required in brands, f"missing brand {required}"
    fields = {"brand", "model", "type", "year", "platform", "display", "java",
               "connector", "battery", "bands", "firmware_latest",
               "firmware_format", "firmware_tool", "risks", "links"}
    for m in models:
        assert set(m) == fields, m
        assert set(m["links"]) == {"gsmarena", "phonedb"}, m
        assert 1995 <= m["year"] <= 2020, m
    assert 180 <= len(codes) <= 400, f"code count {len(codes)}"
    for c in codes:
        assert c["lock_effect"] in ALLOWED_LOCK_EFFECTS, c
        assert c["policy"] in ALLOWED_POLICIES, c
        assert 0 <= c["risk"] <= 4, c
        assert isinstance(c["data_loss"], bool), c
        if c["lock_effect"] == "factory_reset" and c["code"] != "*2767*3855#":
            assert c["policy"] == "allow_with_warning", c
    samsung_full = [c for c in codes if c["code"] == "*2767*3855#"]
    assert len(samsung_full) == 1 and samsung_full[0]["risk"] == 4 \
        and samsung_full[0]["policy"] == "warning_only", samsung_full
    for c in codes:
        if c["brand"] == "MTK" and "engineer" in c["title"].lower():
            assert c["policy"] == "warning_only", c
    blob = json.dumps(codes, ensure_ascii=False).lower()
    for phrase in FORBIDDEN_CODE_PHRASES:
        assert phrase not in blob, f"forbidden phrase in codes: {phrase}"
    bundled_tools = [t["name"] for t in catalogs["tools"] if t["bundled"]]
    assert bundled_tools == ["Zadig"], bundled_tools
    for t in catalogs["tools"]:
        assert t["license_type"] in ("open", "proprietary"), t
        assert t["verified_date"] == LINKS_VERIFIED_DATE, t
    for key in ("firmware_sources", "content_sources", "cables_drivers",
                "custom_mods", "guides", "other_os"):
        assert catalogs[key], key
    for g in catalogs["guides"]:
        assert g["steps"] and g["warnings"], g


def _write_json(path, payload):
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    path.write_text(text, encoding="utf-8")
    return path.read_bytes()


def main():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    models = build_models()
    codes = build_codes()
    catalogs = build_catalogs()
    validate(models, codes, catalogs)

    models_payload = json.dumps(
        {"version": 1, "models": models}, ensure_ascii=False,
        separators=(",", ":")).encode("utf-8")
    models_path = DATA_DIR / "retro_models.json.gz"
    with open(models_path, "wb") as fh:
        with gzip.GzipFile(filename="", mode="wb", fileobj=fh, mtime=0,
                           compresslevel=9) as gz:
            gz.write(models_payload)
    codes_bytes = _write_json(DATA_DIR / "retro_codes.json",
                              {"version": 1, "codes": codes})
    catalogs_bytes = _write_json(DATA_DIR / "retro_catalogs.json", catalogs)

    counts = {
        "models": len(models),
        "codes": len(codes),
        "tools": len(catalogs["tools"]),
        "firmware_sources": len(catalogs["firmware_sources"]),
        "content_sources": len(catalogs["content_sources"]),
        "cables_drivers": len(catalogs["cables_drivers"]),
        "custom_mods": len(catalogs["custom_mods"]),
        "guides": len(catalogs["guides"]),
        "other_os": len(catalogs["other_os"]),
    }
    by_brand = {}
    for m in models:
        by_brand[m["brand"]] = by_brand.get(m["brand"], 0) + 1
    meta = {
        "format": "acid-flash-retro-data-v1",
        "version": 1,
        "generated_by": "scripts/build_retro_data.py",
        "links_verified_date": LINKS_VERIFIED_DATE,
        "counts": counts,
        "models_by_brand": dict(sorted(by_brand.items())),
        "sha256": {
            "retro_models.json.gz": hashlib.sha256(models_path.read_bytes()).hexdigest(),
            "retro_codes.json": hashlib.sha256(codes_bytes).hexdigest(),
            "retro_catalogs.json": hashlib.sha256(catalogs_bytes).hexdigest(),
        },
        "notes": (
            "Kurátorovaná offline data retro větve; firmware_latest je vyplněné "
            "jen u dobře známých modelů. Tajné kódy: jen read-only, servisní "
            "menu, stav zámku, šablony oficiálního kódu operátora a tovární "
            "reset vlastního zařízení."
        ),
    }
    _write_json(DATA_DIR / "retro.meta.json", meta)
    for name in ("retro_models.json.gz", "retro_codes.json",
                 "retro_catalogs.json", "retro.meta.json"):
        p = DATA_DIR / name
        print(f"{name}: {p.stat().st_size} bytes")
    print("counts:", json.dumps(counts, ensure_ascii=False))
    print("models_by_brand:", json.dumps(meta["models_by_brand"], ensure_ascii=False))


if __name__ == "__main__":
    main()
