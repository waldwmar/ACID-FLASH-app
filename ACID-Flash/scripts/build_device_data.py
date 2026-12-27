#!/usr/bin/env python3
"""Build the bundled offline phone database in src/core/data/.

Downloads the public source datasets and writes compressed JSON layers:

- devices.json.gz   Google Play supported devices (~55k Android identity
                    rows) + LineageOS wiki specs (~800, CC BY-SA 3.0)
                    + iOS product types.
- usb_ids.json.gz   usb.ids vendor/product names (GPL-2.0+/BSD-3) +
                    Android USB mode mapping from android-udev-rules
                    (GPL-3.0-or-later) + curated service modes
                    (EDL/BROM/Download/DFU).
- tac.json.gz       IMEI TAC -> brand/model (CC BY-SA data, see docs).
- device_data.meta.json  snapshot date, counts, SHA-256 of each file.

Usage:
    python scripts/build_device_data.py [--source-dir DIR] [--skip tac,...]

With --source-dir, already-downloaded source files in DIR are reused
(supported_devices.csv, lineage_wiki.zip or devices/*.yml, usb.ids,
51-android.rules, tac source) instead of downloading. Requires PyYAML
for the LineageOS layer (build-time only, not an app dependency).
"""
from __future__ import annotations

import argparse
import csv
import datetime
import gzip
import hashlib
import io
import json
import re
import sys
import urllib.request
import zipfile
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = APP_ROOT / "src" / "core" / "data"

GOOGLE_CSV_URL = "https://storage.googleapis.com/play_public/supported_devices.csv"
LINEAGE_ZIP_URL = "https://github.com/LineageOS/lineage_wiki/archive/refs/heads/main.zip"
USB_IDS_URL = "http://www.linux-usb.org/usb.ids"
UDEV_URL = "https://raw.githubusercontent.com/M0Rf30/android-udev-rules/main/51-android.rules"
TAC_URL = "https://raw.githubusercontent.com/MoazEb/tac-database/main/tac_full.csv"
IOS_URL = "https://api.appledb.dev/device/main.json.gz"
ROM_DEVICES_URL = "https://android-rom-compat.peng.ly/api/devices.json"
ROM_SUPPORT_URL = "https://android-rom-compat.peng.ly/api/support.json"

# Curated service-mode USB IDs that udev rules do not cover. These are
# factual hardware identifiers for well-known service interfaces.
CURATED_USB_MODES = {
    "05c6:9008": ["EDL (Qualcomm 9008)"],
    "05c6:9006": ["EDL (Qualcomm)"],
    "05c6:901d": ["EDL (Qualcomm)"],
    "0e8d:0003": ["BROM (MediaTek)"],
    "0e8d:2000": ["Preloader (MediaTek)"],
    "0e8d:2001": ["Preloader (MediaTek)"],
    "0e8d:2002": ["Preloader (MediaTek)"],
    "04e8:685d": ["Download Mode (Samsung)"],
    "04e8:68c3": ["Download Mode (Samsung)"],
    "1782:4d00": ["Download Mode (Unisoc)"],
    "1782:4d01": ["Download Mode (Unisoc)"],
    "05ac:1227": ["DFU (Apple)"],
    "05ac:1281": ["Recovery (Apple)"],
    "05ac:12a8": ["Normal / iTunes (Apple)"],
    "18d1:d00d": ["Fastboot"],
    "18d1:4ee0": ["MTP"],
    "18d1:4ee2": ["MTP + ADB"],
    "18d1:4ee7": ["ADB"],
}


def fetch(url: str, source_dir: Path | None, filename: str) -> bytes:
    if source_dir and (source_dir / filename).is_file():
        return (source_dir / filename).read_bytes()
    print(f"Downloading {url}")
    request = urllib.request.Request(url, headers={"User-Agent": "ACID-FLASH device-data builder"})
    with urllib.request.urlopen(request, timeout=300) as response:
        return response.read()


def write_gz_json(path: Path, payload: dict) -> str:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    with gzip.open(path, "wb", compresslevel=9) as stream:
        stream.write(raw)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build_google(raw: bytes) -> list[list[str]]:
    text = raw.decode("utf-16", errors="replace")
    rows = []
    seen = set()
    for row in csv.DictReader(io.StringIO(text)):
        values = [(row.get(key) or "").strip() for key in
                  ("Retail Branding", "Marketing Name", "Device", "Model")]
        if (values[2] or values[3]) and tuple(values) not in seen:
            seen.add(tuple(values))
            rows.append(values)
    return rows


def _clean(value) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        return ", ".join(_clean(item) for item in value if _clean(item))
    return str(value).strip()


def build_lineage(raw_zip: bytes) -> list[dict]:
    import yaml  # build-time only

    records = []
    with zipfile.ZipFile(io.BytesIO(raw_zip)) as archive:
        names = [n for n in archive.namelist()
                 if "_data/devices/" in n and n.endswith(".yml")]
        for name in sorted(names):
            data = yaml.safe_load(archive.read(name)) or {}
            codename = _clean(data.get("codename"))
            model = _clean(data.get("name"))
            if not codename or not model:
                continue
            screen = data.get("screen") if isinstance(data.get("screen"), dict) else {}
            display = " ".join(part for part in (
                f"{screen.get('size')}″" if screen.get("size") else "",
                _clean(screen.get("resolution")), _clean(screen.get("technology")),
            ) if part)
            battery = data.get("battery") if isinstance(data.get("battery"), dict) else {}
            battery_text = " ".join(part for part in (
                f"{battery.get('capacity')} mAh" if battery.get("capacity") else "",
                _clean(battery.get("tech")),
            ) if part)
            models = []
            for entry in data.get("models") or []:
                if isinstance(entry, dict):
                    models.extend(_clean(m) for m in entry.get("models") or [])
                else:
                    models.append(_clean(entry))
            release = _clean(data.get("release"))
            records.append({
                "vendor": _clean(data.get("vendor")), "name": model,
                "codename": codename, "type": _clean(data.get("type")),
                "soc": _clean(data.get("soc")), "ram": _clean(data.get("ram")),
                "storage": _clean(data.get("storage")), "display": display,
                "battery": battery_text, "release": release[:10],
                "models": [m for m in dict.fromkeys(models) if m],
                "versions": [_clean(v) for v in data.get("versions") or []],
                "rom_note": ("LineageOS " + ", ".join(_clean(v) for v in data.get("versions") or [])
                             if data.get("versions") else ""),
            })
    return records


def build_usb_ids(raw: bytes) -> tuple[dict, dict]:
    vendors: dict[str, str] = {}
    products: dict[str, str] = {}
    current = ""
    for line in raw.decode("utf-8", errors="replace").splitlines():
        if not line or line.startswith("#"):
            continue
        match = re.match(r"^([0-9a-f]{4})  (.+)$", line)
        if match:
            current = match.group(1)
            vendors[current] = match.group(2).strip()
            continue
        match = re.match(r"^\t([0-9a-f]{4})  (.+)$", line)
        if match and current:
            products[f"{current}:{match.group(1)}"] = match.group(2).strip()
        elif not line.startswith("\t"):
            current = ""
    return vendors, products


_MODE_LABELS = {
    "adb": "ADB", "adbfast": "ADB / Fastboot", "mtp": "MTP",
    "adbmtp": "MTP + ADB", "adbptp": "PTP + ADB", "ptp": "PTP",
    "adbrndis": "RNDIS + ADB", "rndis": "RNDIS", "adbmass": "Mass Storage + ADB",
    "mass": "Mass Storage", "adbmidi": "MIDI + ADB", "midi": "MIDI",
    "adbcdc": "CDC + ADB", "adbaud": "Audio + ADB", "odin": "Download Mode (Odin)",
    "amlogic": "Amlogic USB Burning", "user": "Android USB",
}


def build_udev_modes(raw: bytes) -> dict[str, list[str]]:
    modes: dict[str, list[str]] = {}
    vendor = ""
    for line in raw.decode("utf-8", errors="replace").splitlines():
        line = line.strip()
        match = re.search(r'ATTR\{idVendor\}!="([0-9a-f]{4})"', line)
        if match:
            vendor = match.group(1)
            continue
        match = re.search(r'ATTR\{idVendor\}=="([0-9a-fA-F]{4})".*ATTR\{idProduct\}=="([0-9a-fA-F]{4})".*GOTO="(\w+)"', line)
        if match:
            vid, pid, label = (g.casefold() if i < 2 else g for i, g in enumerate(match.groups()))
        else:
            match = re.search(r'ATTR\{idProduct\}=="([0-9a-fA-F]{4})".*(?:GOTO="(\w+)"|SYMLINK\+="android_(adb|fastboot)")', line)
            if not match or not vendor:
                continue
            vid = vendor
            pid = match.group(1).casefold()
            label = match.group(2) or ("adb" if match.group(3) == "adb" else "adbfast")
        if label in _MODE_LABELS:
            modes.setdefault(f"{vid}:{pid}", [])
            if _MODE_LABELS[label] not in modes[f"{vid}:{pid}"]:
                modes[f"{vid}:{pid}"].append(_MODE_LABELS[label])
    for key, labels in CURATED_USB_MODES.items():
        modes[key] = labels + [m for m in modes.get(key, []) if m not in labels and not any(m in label for label in labels)]
    return modes


def build_tac(raw: bytes) -> dict:
    """TAC CSV (Brand,TAC,SPECS) -> interned brand/model indexes."""
    brands: list[str] = []
    models: list[str] = []
    brand_index: dict[str, int] = {}
    model_index: dict[str, int] = {}
    tac: dict[str, list[int]] = {}
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8", errors="replace")))
    for row in reader:
        code = re.sub(r"\D", "", row.get("TAC") or "").zfill(8)
        brand = (row.get("Brand") or "").strip()
        model = (row.get("SPECS") or "").strip()
        if len(code) != 8 or not model:
            continue
        if brand not in brand_index:
            brand_index[brand] = len(brands)
            brands.append(brand)
        if model not in model_index:
            model_index[model] = len(models)
            models.append(model)
        tac[code] = [brand_index[brand], model_index[model]]
    return {"brands": brands, "models": models, "tac": tac}


def build_ios(raw: bytes) -> dict[str, str]:
    """AppleDB device list -> product type (iPhone14,2) -> marketing name."""
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    result: dict[str, str] = {}
    for device in json.loads(raw.decode("utf-8")):
        for identifier in device.get("identifier") or []:
            if str(identifier).startswith(("iPhone", "iPad", "iPod")):
                result[str(identifier)] = str(device.get("name") or identifier)
    return result


def build_rom(raw_devices: bytes, raw_support: bytes) -> dict[str, dict]:
    """Android ROM Compat -> per-codename bootloader/ROM summary."""
    roms_by_device: dict[str, list[str]] = {}
    for entry in json.loads(raw_support.decode("utf-8")):
        if entry.get("status") == "active" and entry.get("device") and entry.get("rom"):
            roms_by_device.setdefault(str(entry["device"]), [])
            if entry["rom"] not in roms_by_device[str(entry["device"])]:
                roms_by_device[str(entry["device"])].append(str(entry["rom"]))
    result: dict[str, dict] = {}
    for device in json.loads(raw_devices.decode("utf-8")):
        codenames = [str(c) for c in device.get("codenames") or [] if c]
        if not codenames:
            continue
        unlock = (device.get("bootloader") or {}).get("unlock", "")
        note_parts = []
        if unlock:
            note_parts.append(f"Bootloader unlock: {unlock}")
        roms = sorted({rom for code in codenames for rom in roms_by_device.get(code, [])})
        if roms:
            note_parts.append("ROM: " + ", ".join(roms[:12]))
        for codename in codenames:
            result[codename] = {
                "brand": str(device.get("brand") or ""), "name": str(device.get("name") or ""),
                "soc": str(device.get("soc") or ""), "released": str(device.get("released") or ""),
                "aliases": [str(a) for a in device.get("aliases") or []],
                "note": "; ".join(note_parts),
            }
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-dir", type=Path, default=None,
                        help="reuse already-downloaded source files from this directory")
    parser.add_argument("--skip", default="", help="comma-separated layers to skip: google,lineage,usb,tac,ios")
    args = parser.parse_args()
    skip = {part.strip() for part in args.skip.split(",") if part.strip()}
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}
    hashes: dict[str, str] = {}

    devices: dict = {}
    if "google" not in skip:
        devices["google"] = build_google(fetch(GOOGLE_CSV_URL, args.source_dir, "supported_devices.csv"))
        counts["google"] = len(devices["google"])
    if "lineage" not in skip:
        devices["lineage"] = build_lineage(fetch(LINEAGE_ZIP_URL, args.source_dir, "lineage_wiki.zip"))
        counts["lineage"] = len(devices["lineage"])
    if "ios" not in skip:
        devices["ios"] = build_ios(fetch(IOS_URL, args.source_dir, "appledb_device_main.json.gz"))
        counts["ios"] = len(devices["ios"])
    if "rom" not in skip:
        devices["rom"] = build_rom(
            fetch(ROM_DEVICES_URL, args.source_dir, "arc_devices.json"),
            fetch(ROM_SUPPORT_URL, args.source_dir, "arc_support.json"))
        counts["rom"] = len(devices["rom"])
    hashes["devices.json.gz"] = write_gz_json(DATA_DIR / "devices.json.gz", devices)

    if "usb" not in skip:
        vendors, products = build_usb_ids(fetch(USB_IDS_URL, args.source_dir, "usb.ids"))
        modes = build_udev_modes(fetch(UDEV_URL, args.source_dir, "51-android.rules"))
        counts.update({"usb_vendors": len(vendors), "usb_products": len(products),
                       "usb_android_modes": len(modes)})
        hashes["usb_ids.json.gz"] = write_gz_json(
            DATA_DIR / "usb_ids.json.gz",
            {"vendors": vendors, "products": products, "android_modes": modes})

    if "tac" not in skip:
        tac = build_tac(fetch(TAC_URL, args.source_dir, "tac_full.csv"))
        counts["tac"] = len(tac.get("tac") or {})
        hashes["tac.json.gz"] = write_gz_json(DATA_DIR / "tac.json.gz", tac)

    meta = {
        "format": "acid-flash-device-data-v1",
        "snapshot_date": datetime.date.today().isoformat(),
        "counts": counts,
        "sha256": hashes,
        "sources": {
            "google": GOOGLE_CSV_URL, "lineage": LINEAGE_ZIP_URL,
            "usb_ids": USB_IDS_URL, "udev": UDEV_URL, "tac": TAC_URL, "ios": IOS_URL,
            "rom_devices": ROM_DEVICES_URL, "rom_support": ROM_SUPPORT_URL,
        },
    }
    (DATA_DIR / "device_data.meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    for name in sorted(hashes):
        print(f"{name}: {(DATA_DIR / name).stat().st_size} B sha256={hashes[name]}")
    print("counts:", counts)
    return 0


if __name__ == "__main__":
    sys.exit(main())
