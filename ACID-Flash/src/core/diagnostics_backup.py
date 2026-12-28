"""Diagnostika, zálohy a dotáhnutí katalogů (balíček 2).

Parsování a plánování je offline a testovatelné; skutečné operace se
zařízením běží přes přibalené nástroje (adb, idevicebackup2, scrcpy)
a bez HW jsou označené jako neověřené.
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

# ---------------------------------------------------------------- HW testy
HW_TESTS = [
    ("display", "Displej – mrtvé pixely a dotyk po celé ploše"),
    ("touch", "Dotyk – multitouch a okraje"),
    ("buttons", "Tlačítka – Power, Volume, Home"),
    ("speaker", "Reproduktor a sluchátko"),
    ("microphone", "Mikrofon a záznam"),
    ("camera_front", "Přední kamera"),
    ("camera_rear", "Zadní kamera a blesk"),
    ("sensors", "Senzory – akcelerometr, gyroskop, proximity, světlo"),
    ("gps", "GPS fix"),
    ("wifi", "Wi-Fi připojení"),
    ("bluetooth", "Bluetooth párování"),
    ("charging", "Nabíjení a konektor"),
    ("battery", "Baterie – zdraví a pokles při zátěži"),
    ("sim", "SIM a mobilní signál"),
    ("fingerprint", "Otisk prstu / Face unlock"),
    ("vibration", "Vibrace"),
]


@dataclass
class HwTestResult:
    test_id: str
    status: str  # pass / fail / skip
    note: str = ""


def hw_test_summary(results: list[HwTestResult]) -> dict:
    counts = {"pass": 0, "fail": 0, "skip": 0}
    for result in results:
        counts[result.status if result.status in counts else "skip"] += 1
    total = len(HW_TESTS)
    return {**counts, "total": total,
            "complete": sum(counts.values()) >= total,
            "passed_all": counts["fail"] == 0 and counts["pass"] > 0}


def battery_graph_svg(samples: list[tuple[float, float]], width: int = 640,
                      height: int = 200) -> str:
    """SVG graf úrovně baterie z (čas, procenta) vzorků."""
    if not samples:
        samples = [(0.0, 0.0)]
    xs = [s[0] for s in samples]
    span = max(xs) - min(xs) or 1.0
    points = " ".join(
        f"{10 + (x - min(xs)) / span * (width - 20):.1f},"
        f"{height - 10 - max(0.0, min(100.0, y)) / 100.0 * (height - 20):.1f}"
        for x, y in samples)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}">'
            f'<rect width="100%" height="100%" fill="#141f25"/>'
            f'<polyline points="{points}" fill="none" stroke="#9be564" stroke-width="2"/>'
            "</svg>")


def parse_storage_df(text: str) -> list[dict]:
    rows = []
    for line in str(text or "").splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 6 and parts[4].endswith("%"):
            rows.append({"filesystem": parts[0], "size": parts[1],
                         "used": parts[2], "available": parts[3],
                         "use_percent": int(parts[4].rstrip("%") or 0),
                         "mount": parts[5]})
    return rows


DANGEROUS_PERMISSIONS = {
    "android.permission.READ_SMS", "android.permission.SEND_SMS",
    "android.permission.RECORD_AUDIO", "android.permission.CAMERA",
    "android.permission.ACCESS_FINE_LOCATION",
    "android.permission.READ_CONTACTS", "android.permission.READ_CALL_LOG",
    "android.permission.BIND_ACCESSIBILITY_SERVICE",
    "android.permission.SYSTEM_ALERT_WINDOW",
    "android.permission.REQUEST_INSTALL_PACKAGES",
    "android.permission.BIND_DEVICE_ADMIN",
}


def permission_audit(packages: dict[str, list[str]]) -> list[dict]:
    findings = []
    for package, permissions in packages.items():
        dangerous = sorted(set(permissions) & DANGEROUS_PERMISSIONS)
        if dangerous:
            findings.append({"package": package, "dangerous": dangerous,
                             "risk": "high" if len(dangerous) >= 3 else "medium"})
    return sorted(findings, key=lambda f: -len(f["dangerous"]))


_ADWARE_MARKERS = ("adware", "spyware", "stalker", "tracker", "miner",
                   "com.metasploit", "rat.", "keylogger")


def adware_indicators(packages: list[str],
                     accessibility_services: list[str] | None = None,
                     device_admins: list[str] | None = None) -> list[dict]:
    findings = []
    for package in packages:
        low = package.casefold()
        if any(marker in low for marker in _ADWARE_MARKERS):
            findings.append({"package": package, "indicator": "podezřelý název balíčku",
                             "severity": "medium"})
    for service in accessibility_services or []:
        findings.append({"package": service,
                         "indicator": "aktivní služba usnadnění (může číst obrazovku)",
                         "severity": "high"})
    for admin in device_admins or []:
        findings.append({"package": admin,
                         "indicator": "správce zařízení (může bránit odinstalaci)",
                         "severity": "high"})
    return findings


def security_posture(facts: dict) -> dict:
    """Audit bezpečnostního stavu z getprop faktů."""
    checks = [
        ("bootloader_locked", facts.get("ro.boot.flash.locked") == "1"),
        ("verified_boot", facts.get("ro.boot.verifiedbootstate") == "green"),
        ("encryption", facts.get("ro.crypto.state") == "encrypted"),
        ("selinux_enforcing", facts.get("ro.boot.selinux", "enforcing") == "enforcing"),
        ("debuggable_off", facts.get("ro.debuggable") == "0"),
    ]
    passed = sum(1 for _, ok in checks if ok)
    return {"checks": dict(checks), "score": passed, "total": len(checks)}


# ------------------------------------------------------------------- iOS
def ios_backup_command(tool: str, destination: Path, udid: str = "",
                       encrypt: bool = False) -> list[str]:
    cmd = [tool]
    if udid:
        cmd += ["-u", udid]
    if encrypt:
        cmd += ["encryption", "on"]
    cmd += ["backup", str(destination)]
    return cmd


def ios_restore_command(tool: str, source: Path, udid: str = "") -> list[str]:
    cmd = [tool]
    if udid:
        cmd += ["-u", udid]
    cmd += ["restore", "--system", "--settings", str(source)]
    return cmd


def run_tool(cmd: list[str], runner=None, timeout: int = 3600) -> dict:
    runner = runner or subprocess.run
    result = runner(cmd, capture_output=True, text=True, timeout=timeout)
    return {"returncode": result.returncode,
            "stdout": (result.stdout or "")[-8000:],
            "stderr": (result.stderr or "")[-8000:],
            "ok": result.returncode == 0}


def ipsw_assistant(product_type: str, ios_version: str = "") -> dict:
    """Odkaz na oficiální IPSW zdroje; stahování řeší uživatel."""
    return {
        "product_type": product_type,
        "ios_version": ios_version,
        "sources": [
            f"https://ipsw.me/product/{product_type}",
            "https://developer.apple.com/download/all/ (beta, Apple ID)",
        ],
        "warnings": [
            "IPSW musí odpovídat přesnému modelu (ProductType).",
            "Apple podepisuje jen aktuální verze; starší IPSW nelze obnovit.",
            "Před obnovou zálohuj; obnova maže zařízení."],
    }


_PANIC_HINTS = [
    (r"watchdog timeout", "Watchdog timeout – často základní deska / napájení."),
    (r"thermalmonitord|thermal", "Tepelný problém – senzor nebo chlazení."),
    (r"SEP|Secure Enclave", "Chyba Secure Enclave – obvykle hardwarová, oprava obtížná."),
    (r"baseband", "Baseband/modem – může souviset s pájením nebo anténou."),
    (r"NAND|storage", "Úložiště NAND – možné poškození paměti."),
    (r"i2c|I2C", "I2C sběrnice – senzor/periferie neodpovídá."),
]


def panic_analyzer(text: str) -> dict:
    hints = [hint for pattern, hint in _PANIC_HINTS
             if re.search(pattern, str(text or ""), re.IGNORECASE)]
    return {"hints": hints or ["Nerozpoznaný panic; ulož celý log pro servis."],
            "lines": len(str(text or "").splitlines())}


# ------------------------------------------------------- Android migrace
MIGRATION_CATEGORIES = ("media", "contacts", "sms", "apk", "documents")


def migration_plan(categories: list[str], encrypt: bool = True) -> dict:
    chosen = [c for c in categories if c in MIGRATION_CATEGORIES]
    steps = []
    if "media" in chosen:
        steps.append("adb pull /sdcard/DCIM, Pictures, Movies, Music, Download")
    if "contacts" in chosen:
        steps.append("Export kontaktů do vCard přes content provider / aplikaci Kontakty")
    if "sms" in chosen:
        steps.append("Export SMS (bez rootu jen přes zálohovací aplikaci uživatele)")
    if "apk" in chosen:
        steps.append("Záloha APK souborů nainstalovaných aplikací (bez dat)")
    if "documents" in chosen:
        steps.append("adb pull /sdcard/Documents")
    if encrypt:
        steps.append("Zabalit do šifrovaného ACID VAULT archivu")
    return {"categories": chosen, "steps": steps, "encrypt": encrypt,
            "note": "Úplná záloha dat aplikací bez rootu není možná; "
                    "aplikace to neslibuje."}


def backup_manifest(root: Path) -> dict:
    root = Path(root)
    files = []
    for path in sorted(root.rglob("*")):
        if path.is_file():
            files.append({"path": str(path.relative_to(root)),
                          "size": path.stat().st_size,
                          "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
    return {"root": str(root), "files": files,
            "total_size": sum(f["size"] for f in files)}


def verify_backup_manifest(manifest: dict) -> list[dict]:
    root = Path(manifest.get("root", ""))
    results = []
    for entry in manifest.get("files", []):
        path = root / entry["path"]
        ok = path.is_file() and hashlib.sha256(
            path.read_bytes()).hexdigest() == entry["sha256"]
        results.append({"path": entry["path"], "ok": ok})
    return results


# ------------------------------------------------------------------ TWRP
TWRP_SOURCES = ["https://twrp.me/Devices/", "https://dl.twrp.me/"]


def twrp_plan(codename: str, image_path: str = "") -> dict:
    return {
        "codename": codename,
        "sources": TWRP_SOURCES,
        "temp_boot_command": (f"fastboot boot {image_path or 'twrp.img'}"
                              if codename else ""),
        "warnings": [
            "Dočasný boot (fastboot boot) nemění recovery oddíl.",
            "TWRP musí odpovídat přesnému codename a verzi Androidu (FBE).",
            "Před zálohou oddílů ověř šifrování a zámek obrazovky."],
        "backup_partitions": ["boot", "vbmeta", "persist", "efs/modemst (dle modelu)"],
    }


# ------------------------------------------------------------ IMEI screen
def imei_screening(imei: str, api_key: str = "", endpoint: str = "",
                   opener=None) -> dict:
    """Screening přes API poskytovatele s klíčem uživatele.

    Bez klíče/endpointu vrací jen evidenci pro Servisní centrum.
    """
    digits = re.sub(r"\D", "", str(imei or ""))
    masked = (digits[:6] + "******" + digits[-3:]) if len(digits) >= 9 else "***"
    if not api_key or not endpoint:
        return {"imei_masked": masked, "status": "evidence_only",
                "detail": "Není nastaven API klíč poskytovatele; výsledek "
                          "externí kontroly zaznamenej ručně do Servisního centra."}
    request = urllib.request.Request(
        endpoint, data=json.dumps({"imei": digits}).encode(),
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {api_key}"})
    open_fn = opener or (lambda req: urllib.request.urlopen(req, timeout=20))
    with open_fn(request) as response:
        payload = json.loads(response.read().decode("utf-8"))
    return {"imei_masked": masked, "status": str(payload.get("status", "unknown")),
            "detail": str(payload.get("detail", ""))[:500]}


# ------------------------------------------------------------- Retro OBEX
def obex_put_packet(name: str, data: bytes) -> bytes:
    """Minimální OBEX PUT paket (bez Connect – pro testy a dokumentaci).

    Skutečný přenos vyžaduje OBEX Connect handshake přes RFCOMM/USB;
    bez HW neověřeno.
    """
    name_bytes = name.encode("utf-16-be") + b"\x00\x00"
    length = 3 + 3 + len(name_bytes) + 5 + len(data)
    packet = bytearray()
    packet.append(0x02)  # PUT, final
    packet += length.to_bytes(2, "big")
    packet.append(0x01)  # Name header
    packet += (3 + len(name_bytes)).to_bytes(2, "big")
    packet += name_bytes
    packet.append(0xC3)  # Length header
    packet += len(data).to_bytes(4, "big")
    packet.append(0x49)  # End-of-Body
    packet += (3 + len(data)).to_bytes(2, "big")
    packet += data
    return bytes(packet)


def gammu_commands() -> dict:
    return {
        "identify": ["gammu", "identify"],
        "backup_contacts": ["gammu", "backup", "contacts.vcf"],
        "get_sms": ["gammu", "getallsms"],
        "note": "Gammu se spouští jako externí subprocess, pokud je nainstalované; "
                "binárka se nepřibaluje (licence).",
    }


def encode_pdu_sms(number: str, text: str) -> str:
    """SMS-SUBMIT PDU (GSM 7-bit, bez SMSC) – pro retro telefony."""
    digits = re.sub(r"\D", "", number)
    if number.strip().startswith("+"):
        toa = "91"
    else:
        toa = "81"
    padded = digits + ("F" if len(digits) % 2 else "")
    swapped = "".join(padded[i + 1] + padded[i] for i in range(0, len(padded), 2))
    # GSM 7-bit balení (základní abeceda, ASCII podmnožina)
    septets = [ord(c) & 0x7F for c in text]
    packed = bytearray()
    acc = 0
    bits = 0
    for septet in septets:
        acc |= septet << bits
        bits += 7
        while bits >= 8:
            packed.append(acc & 0xFF)
            acc >>= 8
            bits -= 8
    if bits:
        packed.append(acc & 0xFF)
    pdu = ("00"  # SMSC délka 0
           "01"  # SMS-SUBMIT
           "00"  # TP-MR
           f"{len(digits):02X}{toa}{swapped}"
           "00"  # TP-PID
           "00"  # TP-DCS GSM 7-bit
           f"{len(septets):02X}"
           + packed.hex().upper())
    return pdu


def decode_pdu_sms(pdu: str) -> dict:
    """Základní dekódování SMS-DELIVER PDU (GSM 7-bit)."""
    raw = bytes.fromhex(re.sub(r"\s", "", pdu))
    pos = 0
    smsc_len = raw[pos]; pos += 1 + smsc_len
    pos += 1  # first octet
    sender_len = raw[pos]; pos += 1
    toa = raw[pos]; pos += 1
    sender_bytes = raw[pos:pos + (sender_len + 1) // 2]
    pos += (sender_len + 1) // 2
    sender = "".join(f"{b & 0x0F:X}{b >> 4:X}" for b in sender_bytes)[:sender_len]
    if toa == 0x91:
        sender = "+" + sender
    pos += 2  # PID + DCS
    pos += 7  # timestamp
    udl = raw[pos]; pos += 1
    data = raw[pos:]
    chars = []
    acc = 0
    bits = 0
    index = 0
    while len(chars) < udl and index < len(data):
        acc |= data[index] << bits
        bits += 8
        index += 1
        while bits >= 7 and len(chars) < udl:
            chars.append(chr(acc & 0x7F))
            acc >>= 7
            bits -= 7
    return {"sender": sender, "text": "".join(chars)}


# ------------------------------------------------------- EU opravitelnost
REPAIR_CATALOG = [
    {"brand": "Fairphone", "score": 9, "parts": "oficiální náhradní díly 5+ let",
     "url": "https://shop.fairphone.com/spare-parts"},
    {"brand": "HMD/Nokia", "score": 7, "parts": "iFixit kity pro vybrané modely",
     "url": "https://www.ifixit.com/Device/HMD"},
    {"brand": "Samsung", "score": 6, "parts": "Self-Repair program (vybrané modely/regiony)",
     "url": "https://www.samsung.com/us/support/self-repair/"},
    {"brand": "Apple", "score": 6, "parts": "Self Service Repair (vybrané modely)",
     "url": "https://support.apple.com/self-service-repair"},
    {"brand": "Google Pixel", "score": 6, "parts": "iFixit díly a návody",
     "url": "https://www.ifixit.com/Device/Google_Pixel_Phone"},
    {"brand": "Xiaomi", "score": 5, "parts": "servisní díly přes autorizované servisy",
     "url": "https://www.mi.com/global/support/"},
]
EU_REPAIR_NOTE = ("EU právo na opravu: výrobci musí poskytovat náhradní díly "
                  "a informace o opravě po stanovenou dobu; konkrétní povinnosti "
                  "závisí na kategorii a datu uvedení na trh. Nejde o právní radu.")


# -------------------------------------------------------------- scrcpy
SCRCPY_PRESETS = {
    "standard": ["--max-size=1280"],
    "audio": ["--audio-source=output"],
    "record": ["--record=acid-flash-record.mp4"],
    "virtual_display": ["--new-display=1280x720"],
    "camera": ["--video-source=camera", "--camera-facing=back"],
    "low_latency": ["--max-size=1024", "--video-bit-rate=4M", "--max-fps=30"],
}


def scrcpy_command(preset: str, serial: str = "") -> list[str]:
    args = ["scrcpy"] + list(SCRCPY_PRESETS.get(preset, []))
    if serial:
        args += ["--serial", serial]
    return args


# ------------------------------------------------------- update tracker
def parse_obtainium_config(text: str) -> list[dict]:
    try:
        payload = json.loads(text)
    except ValueError:
        return []
    apps = payload.get("apps", payload) if isinstance(payload, dict) else payload
    result = []
    for app in apps if isinstance(apps, list) else []:
        if isinstance(app, dict):
            result.append({"id": app.get("id", ""), "name": app.get("name", ""),
                           "url": app.get("url", "")})
    return result


def fdroid_package_url(package: str) -> str:
    return f"https://f-droid.org/packages/{package}/"
