"""Detection and AT-command management of retro / feature phones.

Three layers, all usable without hardware attached:

1. :func:`identify_usb` -- map a USB VID/PID to a legacy brand, a known
   boot/service mode and a cable/driver recommendation.  Prolific/FTDI
   chips are recognised as *cables*, not phones.
2. Pure response parsers (``parse_cbc``, ``parse_csq``, ``parse_creg``,
   ``parse_cpbr``, ``parse_cmgl``, ...) -- text in, dict/list out.
3. :class:`ATClient` -- speaks AT over any transport object exposing
   ``write(bytes)`` and ``readline() -> bytes`` (a pyserial ``Serial``
   qualifies, as does a test fake).  IMEI is only ever returned masked.

Optional dependencies (pyserial, pyusb, Gammu) are detected at runtime;
their absence yields empty results / clear errors, never import failures.
"""
from __future__ import annotations

import gzip
import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Iterable

# --------------------------------------------------------------------------
# USB identification
# --------------------------------------------------------------------------

#: Legacy phone vendors: VID -> (brand, note).
USB_VENDORS: dict[int, tuple[str, str]] = {
    0x0421: ("Nokia", "Nokia (S40/S60/Symbian, BB5/DCT4)"),
    0x2E04: ("HMD", "HMD Global (Nokia feature phones)"),
    0x0FCE: ("Sony Ericsson / Sony", "Sony Ericsson (SEMC) / Sony"),
    0x04E8: ("Samsung", "Samsung (feature phones i Android)"),
    0x22B8: ("Motorola", "Motorola (P2K i novější)"),
    0x1004: ("LG", "LG (feature phones i Android)"),
    0x0E8D: ("MediaTek", "MediaTek čipset (MTK feature phones)"),
    0x1782: ("Spreadtrum", "Spreadtrum/Unisoc čipset"),
    0x12D1: ("Huawei", "Huawei"),
    0x19D2: ("ZTE", "ZTE"),
    0x1BBB: ("Alcatel / TCL", "Alcatel (TCL)"),
    0x0471: ("Philips", "Philips"),
    0x04DD: ("Sharp", "Sharp"),
}

#: USB-serial cable chips: the phone is *behind* the cable.
USB_CABLE_CHIPS: dict[int, tuple[str, str]] = {
    0x067B: ("Prolific", "Prolific PL2303 USB-serial kabel"),
    0x0403: ("FTDI", "FTDI FT232 USB-serial kabel"),
}

#: Known (VID, PID) service/boot modes: -> (mode, recommendation).
KNOWN_USB_MODES: dict[tuple[int, int], tuple[str, str]] = {
    (0x0E8D, 0x2000): (
        "MTK preloader / bootrom",
        "MediaTek preloader režim: telefon čeká na DA agenta "
        "(SP Flash Tool / mtkclient). Pro běžnou správu (AT) telefon "
        "normálně zapni a připoj v režimu COM portu / PC Suite.",
    ),
    (0x0E8D, 0x0003): (
        "MTK bootrom (BROM)",
        "MediaTek bootrom režim pro servisní flashování; pro AT správu "
        "telefon normálně zapni.",
    ),
    (0x1782, 0x4D00): (
        "Spreadtrum bootrom",
        "Spreadtrum/Unisoc bootrom režim pro servisní flashování "
        "(ResearchDownload apod.); pro AT správu telefon normálně zapni.",
    ),
    (0x0421, 0x0101): (
        "Nokia servisní režim (možný)",
        "Starší Nokia v servisním/FBUS režimu; ověř podle modelu, "
        "běžná správa jede přes PC Suite / COM port.",
    ),
}


def _parse_usb_id(value: Any) -> int | None:
    """Accept int, '0421', '0x0421' or '421' (hex) and return the int."""
    if value is None or value == "":
        return None
    if isinstance(value, int):
        return value
    text = str(value).strip().casefold()
    try:
        return int(text, 16)
    except ValueError:
        return None


def identify_usb(vid: Any, pid: Any = None) -> dict:
    """Identify a USB device by VID/PID.

    Returns a dict: ``vid``/``pid`` (``"0421"`` style or ``""``), ``brand``,
    ``description``, ``mode`` (known service mode or ``""``), ``is_cable``,
    ``known`` and a Czech ``recommendation`` for cable/driver/mode.
    """
    vid_int = _parse_usb_id(vid)
    pid_int = _parse_usb_id(pid)
    result = {
        "vid": f"{vid_int:04X}" if vid_int is not None else "",
        "pid": f"{pid_int:04X}" if pid_int is not None else "",
        "brand": "",
        "description": "",
        "mode": "",
        "is_cable": False,
        "known": False,
        "recommendation": "",
    }
    if vid_int is None:
        result["recommendation"] = "Neplatné VID; zadej hex hodnotu, např. 0421."
        return result
    if vid_int in USB_CABLE_CHIPS:
        brand, description = USB_CABLE_CHIPS[vid_int]
        result.update(
            brand=brand, description=description, is_cable=True, known=True,
            mode="USB-serial kabel",
            recommendation=(
                f"Tohle není telefon, ale {description}. Nainstaluj ovladač "
                f"{brand} pro daný čip, telefon se pak objeví jako COM port "
                "a lze ho řídit AT příkazy. U levných kopií čipů pozor na "
                "nekompatibilní ovladače (žlutý trojúhelník / kód 10)."
            ),
        )
        return result
    if vid_int in USB_VENDORS:
        brand, description = USB_VENDORS[vid_int]
        result.update(brand=brand, description=description, known=True)
        mode = KNOWN_USB_MODES.get((vid_int, pid_int)) if pid_int is not None else None
        if mode:
            result["mode"], result["recommendation"] = mode
        else:
            result["recommendation"] = (
                f"{brand}: nainstaluj ovladače výrobce (PC Suite / USB driver "
                "pack), telefon přepni do režimu PC Suite / COM port a pak "
                "ho spravuj AT příkazy. Servisní/flash režimy mají vlastní "
                "ovladače a nástroje podle platformy."
            )
        return result
    result["description"] = "Neznámý výrobce"
    result["recommendation"] = (
        "VID není v retro mapě. Zkus identifikaci přes obecnou USB databázi "
        "(device_database) nebo podle COM portu a AT příkazu ATI."
    )
    return result


def list_com_ports() -> list[dict]:
    """Serial ports via pyserial when available; ``[]`` otherwise."""
    try:
        from serial.tools import list_ports
    except Exception:
        return []
    ports = []
    try:
        iterator = list_ports.comports()
    except Exception:
        return []
    for port in iterator:
        vid = getattr(port, "vid", None)
        pid = getattr(port, "pid", None)
        ports.append({
            "device": getattr(port, "device", "") or "",
            "description": getattr(port, "description", "") or "",
            "hwid": getattr(port, "hwid", "") or "",
            "manufacturer": getattr(port, "manufacturer", "") or "",
            "vid": f"{vid:04X}" if isinstance(vid, int) else "",
            "pid": f"{pid:04X}" if isinstance(pid, int) else "",
            "usb": identify_usb(vid, pid) if isinstance(vid, int) else {},
        })
    return ports


def list_usb_devices() -> list[dict]:
    """USB devices via pyusb when available; ``[]`` otherwise."""
    try:
        import usb.core
    except Exception:
        return []
    devices = []
    try:
        found = usb.core.find(find_all=True)
    except Exception:
        return []
    for device in found or []:
        vid = getattr(device, "idVendor", None)
        pid = getattr(device, "idProduct", None)
        devices.append({
            "vid": f"{vid:04X}" if isinstance(vid, int) else "",
            "pid": f"{pid:04X}" if isinstance(pid, int) else "",
            "usb": identify_usb(vid, pid),
        })
    return devices


def open_serial(port: str, baudrate: int = 115200, timeout: float = 2.0):
    """Open a pyserial port for :class:`ATClient` (clear error if missing)."""
    try:
        import serial
    except Exception as exc:  # pragma: no cover - depends on environment
        raise RuntimeError(
            "pyserial není nainstalované (pip install pyserial>=3.5)."
        ) from exc
    return serial.Serial(port=port, baudrate=baudrate, timeout=timeout)


# --------------------------------------------------------------------------
# Platform recommendations
# --------------------------------------------------------------------------

_PLATFORM_RECOMMENDATIONS: list[tuple[tuple[str, ...], dict]] = [
    (("nokia", "s40", "s60", "symbian", "bb5", "dct", "series 40", "series 60"),
     {"cable": "USB kabel výrobce (CA-53/CA-101 apod.) nebo FBUS kabel pro starší DCT3/DCT4",
      "driver": "Nokia PC Suite / Nokia Connectivity Cable Driver",
      "mode": "PC Suite režim pro správu; servisní režim pro flash",
      "tool": "Nokia PC Suite / Ovi Suite, Phoenix (servis), JAF/BEST (servisní boxy)",
      "notes": ["Firmware se skládá z MCU/PPM/CNT a musí sedět RM kód modelu.",
                "Java hry/aplikace (.jar/.jad) se instalují přes PC Suite nebo Bluetooth."]}),
    (("sony", "ericsson", "semc", "a2", "db201", "db202", "db31", "db32"),
     {"cable": "USB kabel DCU-60/DCU-65 (fastport) nebo servisní kabel",
      "driver": "Sony Ericsson PC Suite / SEMC USB Flash driver (ggsetup)",
      "mode": "Normální režim pro AT správu; flash režim držením C při připojení",
      "tool": "MyPhoneExplorer, XS++/SETool (servis), A2 uploader",
      "notes": ["Firmware = MAIN (.mbn) + FS (.fbn) + CDA custom pack, musí sedět CID.",
                "Témata jsou .thm (TAR), hry Java MIDP."]}),
    (("samsung",),
     {"cable": "USB kabel výrobce nebo servisní UART kabel (starší modely)",
      "driver": "Samsung USB Driver / PC Studio",
      "mode": "PC Studio / COM režim pro AT; download režim pro flash",
      "tool": "Samsung PC Studio, OptiFlash/OneNAND (servis, dle čipsetu)",
      "notes": ["Starší Samsungy často vyžadují servisní kabel a box; AT sada bývá omezená."]}),
    (("motorola", "p2k"),
     {"cable": "Mini-USB kabel",
      "driver": "Motorola USB Driver (P2K)",
      "mode": "P2K režim / bootloader (* + # + zapnutí)",
      "tool": "P2KTools, RSD Lite (servis), MotoMidMan pro Java",
      "notes": ["Java aplikace se někdy musí povolit v seem úpravách."]}),
    (("lg",),
     {"cable": "USB kabel výrobce nebo servisní UART kabel",
      "driver": "LG USB Driver / PC Suite",
      "mode": "PC Suite režim pro AT; emergency/download režim pro flash",
      "tool": "LG PC Suite, LGMDP (servis, dle platformy)",
      "notes": ["Platformy se hodně liší (Infineon/MTK/Qualcomm) – ověř čipset modelu."]}),
    (("mediatek", "mtk"),
     {"cable": "USB kabel; u starších modelů USB-serial kabel (Prolific/FTDI) s RX/TX",
      "driver": "MTK USB VCOM / preloader driver; ovladač kabelu (PL2303/FTDI)",
      "mode": "COM port (AT) v zapnutém stavu; preloader/BROM pro flash",
      "tool": "SP Flash Tool / FlashTool, mtkclient, Maui META (servis)",
      "notes": ["Před flashováním zálohuj NVRAM/IMEI oblast.",
                "VID 0E8D PID 2000 = preloader, ne běžný režim."]}),
    (("spreadtrum", "unisoc", "sc65", "sc77"),
     {"cable": "USB kabel výrobce",
      "driver": "Spreadtrum/Unisoc USB driver (SCI)",
      "mode": "COM port (AT) v zapnutém stavu; bootrom pro flash",
      "tool": "ResearchDownload / UpgradeDownload (servis)",
      "notes": ["VID 1782 PID 4D00 = bootrom režim."]}),
    (("huawei",),
     {"cable": "USB kabel výrobce",
      "driver": "Huawei USB driver / HiSuite (novější)",
      "mode": "PC Suite / COM režim pro AT",
      "tool": "Huawei PC Suite (starší), servisní nástroje dle čipsetu",
      "notes": ["Mnoho modelů je ve skutečnosti MTK/Spreadtrum – řiď se čipsetem."]}),
    (("zte",),
     {"cable": "USB kabel výrobce",
      "driver": "ZTE USB driver",
      "mode": "COM režim pro AT",
      "tool": "ZTE PC Suite (Join Me), servisní nástroje dle čipsetu",
      "notes": ["Mnoho modelů je MTK/Spreadtrum – řiď se čipsetem."]}),
    (("alcatel", "tcl"),
     {"cable": "USB kabel výrobce",
      "driver": "Alcatel USB driver / PC Suite",
      "mode": "COM režim pro AT",
      "tool": "Alcatel PC Suite, servisní nástroje dle čipsetu (často MTK)",
      "notes": []}),
    (("philips", "sharp"),
     {"cable": "USB kabel výrobce nebo servisní kabel",
      "driver": "Ovladače výrobce / čipsetu",
      "mode": "COM režim pro AT, pokud ho model nabízí",
      "tool": "PC Suite výrobce, Gammu pro AT správu",
      "notes": ["Podpora se liší model od modelu; začni příkazem ATI."]}),
    (("java", "midp", "j2me"),
     {"cable": "USB/Bluetooth dle telefonu",
      "driver": "Ovladače výrobce telefonu",
      "mode": "Přenos souborů / PC Suite",
      "tool": "PC Suite výrobce; .jad+.jar pár pro instalaci",
      "notes": ["Ověř verzi MIDP/CLDC a rozlišení displeje v katalogu modelu."]}),
]


def recommend(platform: str = "") -> dict:
    """Cable/driver/mode/tool recommendation for a platform or brand name.

    Returns a dict with ``platform, cable, driver, mode, tool, notes``
    and a ready-to-show Czech ``text`` summary.
    """
    needle = str(platform or "").casefold()
    chosen = None
    for keywords, advice in _PLATFORM_RECOMMENDATIONS:
        if any(keyword in needle for keyword in keywords):
            chosen = advice
            break
    if chosen is None:
        chosen = {
            "cable": "USB kabel výrobce, případně USB-serial kabel (Prolific/FTDI)",
            "driver": "Ovladače výrobce telefonu, resp. čipu kabelu (PL2303/FTDI)",
            "mode": "Režim PC Suite / COM port pro AT správu",
            "tool": "Gammu nebo AT terminál; PC Suite výrobce",
            "notes": ["Začni identifikací: VID/PID, COM port a AT příkaz ATI.",
                      "Před jakýmkoli flashováním zálohuj data a ověř přesný model."],
        }
    result = {"platform": str(platform or ""), **chosen,
              "notes": list(chosen.get("notes") or [])}
    lines = [
        f"Kabel: {result['cable']}",
        f"Ovladač: {result['driver']}",
        f"Režim: {result['mode']}",
        f"Nástroj: {result['tool']}",
    ]
    lines.extend(f"Pozn.: {note}" for note in result["notes"])
    result["text"] = "\n".join(lines)
    return result


# --------------------------------------------------------------------------
# TAC identification (reuses device_database when possible)
# --------------------------------------------------------------------------

def mask_imei(imei: Any) -> str:
    """Mask an IMEI for display: TAC (8 digits) + ``****`` + last 2."""
    digits = re.sub(r"\D", "", str(imei or ""))
    if len(digits) < 8:
        return "*" * len(digits)
    if len(digits) <= 10:
        return digits[:8] + "*" * (len(digits) - 8)
    return digits[:8] + "*" * (len(digits) - 10) + digits[-2:]


def identify_tac(imei_or_tac: Any, data_dir: Path | str | None = None) -> dict | None:
    """Brand/model for an IMEI/TAC, or ``None`` when unknown.

    Uses :class:`src.core.device_database.DeviceDatabase` (bundled
    ``tac.json.gz``) by default; with ``data_dir`` it reads that
    directory's ``tac.json.gz`` directly (same indexed format, and a
    plain ``{tac: [brand, model]}`` / ``{tac: {brand, model}}`` mapping
    is also understood).  The full IMEI is never stored or returned.
    """
    digits = re.sub(r"\D", "", str(imei_or_tac or ""))
    if len(digits) < 8:
        return None
    tac = digits[:8]
    if data_dir is None:
        try:
            from src.core.device_database import DeviceDatabase
            record = DeviceDatabase().identify_tac(digits)
        except Exception:
            record = None
        if record is not None:
            return {"tac": record.tac, "brand": record.brand,
                    "model": record.model}
        return None
    try:
        with gzip.open(Path(data_dir) / "tac.json.gz", "rt",
                       encoding="utf-8") as stream:
            data = json.load(stream)
    except (OSError, ValueError):
        return None
    entry = (data.get("tac") or {}).get(tac) if isinstance(data, dict) else None
    if entry is None:
        return None
    brands, models = data.get("brands") or [], data.get("models") or []
    if isinstance(entry, dict):
        return {"tac": tac, "brand": str(entry.get("brand") or ""),
                "model": str(entry.get("model") or "")}
    if isinstance(entry, list) and entry and isinstance(entry[0], int):
        brand = brands[entry[0]] if entry[0] < len(brands) else ""
        model = (models[entry[1]]
                 if len(entry) > 1 and isinstance(entry[1], int)
                 and entry[1] < len(models) else "")
        return {"tac": tac, "brand": str(brand), "model": str(model)}
    if isinstance(entry, list):
        return {"tac": tac,
                "brand": str(entry[0]) if entry else "",
                "model": str(entry[1]) if len(entry) > 1 else ""}
    return None


# --------------------------------------------------------------------------
# Pure AT response parsers
# --------------------------------------------------------------------------

def _lines(response: Any) -> list[str]:
    if response is None:
        return []
    if isinstance(response, (list, tuple)):
        raw = [str(item) for item in response]
    else:
        raw = str(response).splitlines()
    return [line.strip() for line in raw if str(line).strip()]


def at_ok(response: Any) -> bool:
    return any(line == "OK" for line in _lines(response))


def at_error(response: Any) -> str:
    """Error line (``ERROR``/``+CME ERROR: ...``) or ``""``."""
    for line in _lines(response):
        if line == "ERROR" or line.startswith(("+CME ERROR", "+CMS ERROR")):
            return line
    return ""


def _value_lines(response: Any, prefix: str = "") -> list[str]:
    """Payload lines: drop echoes, OK/ERROR and optionally keep +XXX:."""
    result = []
    for line in _lines(response):
        if line in ("OK", "ERROR") or line.startswith(("+CME ERROR", "+CMS ERROR")):
            continue
        if prefix and not line.startswith(prefix):
            continue
        result.append(line)
    return result


def parse_ati(response: Any) -> dict:
    """Free-form ATI block -> joined text plus individual lines."""
    lines = [line for line in _value_lines(response)
             if not line.upper().startswith("ATI")]
    return {"lines": lines, "text": "\n".join(lines)}


def parse_cgmi(response: Any) -> str:
    lines = _value_lines(response)
    lines = [re.sub(r"^\+CGMI:\s*", "", line) for line in lines
             if not line.upper().startswith("AT+CGMI")]
    return lines[0].strip(' "') if lines else ""


# CGMM/CGMR share the same shape as CGMI.
def parse_cgmm(response: Any) -> str:
    lines = [re.sub(r"^\+CGMM:\s*", "", line) for line in _value_lines(response)
             if not line.upper().startswith("AT+CGMM")]
    return lines[0].strip(' "') if lines else ""


def parse_cgmr(response: Any) -> str:
    lines = [re.sub(r"^\+CGMR:\s*", "", line) for line in _value_lines(response)
             if not line.upper().startswith("AT+CGMR")]
    return lines[0].strip(' "') if lines else ""


def parse_cgsn(response: Any) -> str:
    """IMEI digits from AT+CGSN (caller should mask before display)."""
    for line in _value_lines(response):
        if line.upper().startswith("AT+CGSN"):
            continue
        digits = re.sub(r"\D", "", re.sub(r"^\+CGSN:\s*", "", line))
        if len(digits) >= 14:
            return digits
    return ""


def parse_cbc(response: Any) -> dict:
    """``+CBC: <status>,<percent>[,<voltage mV>]`` -> dict ({} if absent)."""
    for line in _lines(response):
        match = re.match(r"\+CBC:\s*(\d+)\s*,\s*(\d+)(?:\s*,\s*(\d+))?", line)
        if match:
            status, percent = int(match.group(1)), int(match.group(2))
            result = {
                "status": status,
                "charging": status == 1,
                "percent": percent if percent <= 100 else None,
            }
            if match.group(3):
                result["voltage_mv"] = int(match.group(3))
            return result
    return {}


def parse_csq(response: Any) -> dict:
    """``+CSQ: <rssi>,<ber>`` -> dict with dBm estimate and quality label."""
    for line in _lines(response):
        match = re.match(r"\+CSQ:\s*(\d+)\s*,\s*(\d+)", line)
        if match:
            rssi, ber = int(match.group(1)), int(match.group(2))
            if rssi >= 99:
                return {"rssi": rssi, "ber": ber, "dbm": None,
                        "quality": "neznámý"}
            dbm = -113 + 2 * rssi
            quality = ("výborný" if rssi >= 20 else "dobrý" if rssi >= 15
                       else "slabý" if rssi >= 10 else "velmi slabý")
            return {"rssi": rssi, "ber": ber, "dbm": dbm, "quality": quality}
    return {}


_CREG_STAT = {
    0: "neregistrován, nehledá síť",
    1: "registrován (domácí síť)",
    2: "neregistrován, hledá síť",
    3: "registrace zamítnuta",
    4: "neznámý stav",
    5: "registrován (roaming)",
}


def parse_creg(response: Any) -> dict:
    """``+CREG: <n>,<stat>[,<lac>,<ci>]`` -> registration dict."""
    for line in _lines(response):
        match = re.match(
            r'\+CREG:\s*(\d+)(?:\s*,\s*(\d+))?(?:\s*,\s*"?([0-9A-Fa-f]+)"?'
            r'\s*,\s*"?([0-9A-Fa-f]+)"?)?', line)
        if match:
            stat = int(match.group(2)) if match.group(2) else int(match.group(1))
            result = {
                "stat": stat,
                "registered": stat in (1, 5),
                "roaming": stat == 5,
                "description": _CREG_STAT.get(stat, f"stav {stat}"),
            }
            if match.group(3):
                result["lac"] = match.group(3).upper()
                result["cell_id"] = match.group(4).upper()
            return result
    return {}


_CPBR_RE = re.compile(
    r'\+CPBR:\s*(\d+)\s*,\s*"([^"]*)"\s*,\s*(\d+)\s*(?:,\s*"([^"]*)")?')


def parse_cpbr(response: Any) -> list[dict]:
    """``+CPBR: <index>,"<number>",<type>,"<name>"`` lines -> contacts."""
    contacts = []
    for line in _lines(response):
        match = _CPBR_RE.match(line)
        if match:
            contacts.append({
                "index": int(match.group(1)),
                "number": match.group(2),
                "type": int(match.group(3)),
                "name": match.group(4) or "",
            })
    return contacts


_CMGL_RE = re.compile(
    r'\+CMGL:\s*(\d+)\s*,\s*"([^"]*)"\s*,\s*"([^"]*)"'
    r'(?:\s*,\s*"[^"]*")?(?:\s*,\s*"([^"]*)")?')


def parse_cmgl(response: Any) -> list[dict]:
    """Text-mode ``+CMGL:`` listing -> SMS dicts (body may span lines)."""
    messages: list[dict] = []
    current: dict | None = None
    for line in _lines(response):
        match = _CMGL_RE.match(line)
        if match:
            current = {
                "index": int(match.group(1)),
                "status": match.group(2),
                "number": match.group(3),
                "timestamp": match.group(4) or "",
                "text": "",
            }
            messages.append(current)
            continue
        if line in ("OK", "ERROR") or line.startswith(("+CME ERROR", "+CMS ERROR")):
            current = None
            continue
        if current is not None and not line.upper().startswith("AT+CMGL"):
            current["text"] = (current["text"] + "\n" + line).strip("\n")
    return messages


def parse_cmgs(response: Any) -> dict:
    """``+CMGS: <mr>`` -> {"reference": mr} ({} when not confirmed)."""
    for line in _lines(response):
        match = re.match(r"\+CMGS:\s*(\d+)", line)
        if match:
            return {"reference": int(match.group(1))}
    return {}


# --------------------------------------------------------------------------
# AT client
# --------------------------------------------------------------------------

class ATError(RuntimeError):
    """The phone answered ERROR / +CME ERROR / +CMS ERROR."""


class ATClient:
    """Minimal AT client over a ``write``/``readline`` transport.

    ``transport`` may be a pyserial ``Serial`` or any object with
    ``write(bytes)`` and ``readline() -> bytes | str``.  Reads stop at
    ``OK``/``ERROR`` or when the transport returns an empty line
    (timeout), so a silent phone cannot hang the caller forever.
    """

    def __init__(self, transport: Any, max_lines: int = 500) -> None:
        self.transport = transport
        self.max_lines = max_lines

    # -- transport plumbing ------------------------------------------------
    def _write(self, data: bytes) -> None:
        self.transport.write(data)
        flush = getattr(self.transport, "flush", None)
        if callable(flush):
            flush()

    def _readline(self) -> str:
        raw = self.transport.readline()
        if raw is None:
            return ""
        if isinstance(raw, bytes):
            return raw.decode("utf-8", errors="replace").strip("\r\n")
        return str(raw).strip("\r\n")

    def _read_response(self, stop_at_prompt: bool = False) -> list[str]:
        lines: list[str] = []
        for _ in range(self.max_lines):
            line = self._readline()
            if line == "":
                break  # timeout / end of fake stream
            stripped = line.strip()
            if stop_at_prompt and stripped.startswith(">"):
                lines.append(">")
                break
            if stripped:
                lines.append(stripped)
            if stripped in ("OK", "ERROR") or stripped.startswith(
                    ("+CME ERROR", "+CMS ERROR")):
                break
        return lines

    def raw(self, command: str, *, check: bool = True) -> list[str]:
        """Send one AT command, return response lines (echo included)."""
        self._write((command.strip() + "\r").encode("utf-8", errors="replace"))
        lines = self._read_response()
        error = at_error(lines)
        if check and error:
            raise ATError(f"{command.strip()}: {error}")
        return lines

    # -- high level ----------------------------------------------------------
    def ping(self) -> bool:
        try:
            return at_ok(self.raw("AT"))
        except ATError:
            return False

    def identify(self) -> dict:
        """ATI + manufacturer/model/revision + masked IMEI + TAC guess."""
        result: dict[str, Any] = {
            "ati": "", "manufacturer": "", "model": "", "revision": "",
            "imei_masked": "", "tac": None,
        }
        probes = (
            ("ATI", lambda lines: result.__setitem__(
                "ati", parse_ati(lines)["text"])),
            ("AT+CGMI", lambda lines: result.__setitem__(
                "manufacturer", parse_cgmi(lines))),
            ("AT+CGMM", lambda lines: result.__setitem__(
                "model", parse_cgmm(lines))),
            ("AT+CGMR", lambda lines: result.__setitem__(
                "revision", parse_cgmr(lines))),
        )
        for command, store in probes:
            try:
                store(self.raw(command))
            except ATError:
                pass
        try:
            imei = parse_cgsn(self.raw("AT+CGSN"))
        except ATError:
            imei = ""
        if imei:
            result["imei_masked"] = mask_imei(imei)
            result["tac"] = identify_tac(imei)
        return result

    def battery(self) -> dict:
        return parse_cbc(self.raw("AT+CBC"))

    def signal(self) -> dict:
        return parse_csq(self.raw("AT+CSQ"))

    def network(self) -> dict:
        return parse_creg(self.raw("AT+CREG?"))

    def contacts(self, start: int = 1, end: int = 250) -> list[dict]:
        """Read phonebook entries ``start..end`` (AT+CPBR)."""
        return parse_cpbr(self.raw(f"AT+CPBR={int(start)},{int(end)}"))

    read_contacts = contacts

    def add_contact(self, number: str, name: str = "",
                    index: int | None = None) -> bool:
        """Write a phonebook entry (AT+CPBW); type 145 for ``+`` numbers."""
        number = str(number).strip()
        if not re.fullmatch(r"\+?[0-9*# ]+", number):
            raise ValueError(f"Neplatné telefonní číslo: {number!r}")
        safe_name = str(name).replace('"', "'").strip()
        number_type = 145 if number.startswith("+") else 129
        position = "" if index is None else str(int(index))
        command = f'AT+CPBW={position},"{number}",{number_type},"{safe_name}"'
        return at_ok(self.raw(command))

    def sms_list(self, status: str = "ALL") -> list[dict]:
        """List SMS in text mode (AT+CMGF=1, AT+CMGL)."""
        self.raw("AT+CMGF=1")
        return parse_cmgl(self.raw(f'AT+CMGL="{status}"'))

    list_sms = sms_list

    def send_sms(self, number: str, text: str) -> dict:
        """Send a text-mode SMS (AT+CMGS + Ctrl-Z); returns reference."""
        number = str(number).strip()
        if not re.fullmatch(r"\+?[0-9 ]+", number):
            raise ValueError(f"Neplatné telefonní číslo: {number!r}")
        self.raw("AT+CMGF=1")
        self._write(f'AT+CMGS="{number}"\r'.encode("utf-8"))
        prompt = self._read_response(stop_at_prompt=True)
        error = at_error(prompt)
        if error:
            raise ATError(f"AT+CMGS: {error}")
        self._write(str(text).encode("utf-8", errors="replace") + b"\x1a")
        lines = self._read_response()
        error = at_error(lines)
        if error:
            raise ATError(f"AT+CMGS: {error}")
        return parse_cmgs(lines)

    sms_send = send_sms


# --------------------------------------------------------------------------
# Gammu (optional external tool)
# --------------------------------------------------------------------------

def detect_gammu() -> str | None:
    """Path to the ``gammu`` binary, or ``None`` when not installed."""
    return shutil.which("gammu")


def run_gammu(args: Iterable[str], timeout: float = 60.0) -> dict:
    """Run gammu with an argument list (never a shell).

    Raises :class:`FileNotFoundError` when gammu is not installed.
    """
    binary = detect_gammu()
    if not binary:
        raise FileNotFoundError(
            "Gammu není nainstalované (nenalezeno v PATH).")
    argv = [binary, *[str(arg) for arg in args]]
    completed = subprocess.run(argv, capture_output=True, text=True,
                               timeout=timeout, check=False)
    return {
        "command": argv,
        "returncode": completed.returncode,
        "stdout": completed.stdout,
        "stderr": completed.stderr,
    }
