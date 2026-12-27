"""USB driver catalogue and mode-based decision logic.

The governing principle: the *mode* (VID/PID + interface) decides which
driver is correct, not the phone brand.  The same Xiaomi needs the inbox
WinUSB binding in ADB, the Google driver in fastboot, Qualcomm QUD in EDL
and MediaTek VCOM in BROM.  Proprietary drivers are never bundled; the
catalogue records how each driver is obtained legally (inbox, bundled
offline, official online download, official link, or user import).
"""
from __future__ import annotations

import json
import re
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path

from src.core.usb_diagnostics import UsbDevice

CATALOG_PATH = Path(__file__).resolve().parent / "data" / "driver_catalog.json"
CATALOG_UPDATE_URL = (
    "https://raw.githubusercontent.com/waldwmar/ACID-FLASH-app/main/"
    "ACID-Flash/src/core/data/driver_catalog.json"
)
ACQUISITIONS = {"inbox", "offline", "online", "link", "import", "expert"}
INSTALL_KINDS = {
    "none", "inf_dir", "exe_silent", "exe_interactive", "winget", "store",
    "sdkmanager", "windows_update", "link", "import", "zadig",
}

# Problem codes (CM_PROB_*) that change the recommended action.
PROBLEM_MISSING = 28       # drivers not installed
PROBLEM_DISABLED = 22      # device disabled
PROBLEM_SIGNATURE = 52     # driver signature cannot be verified
PROBLEM_START = {10, 43}   # device cannot start / reported problems


class DriverCatalogError(RuntimeError):
    """Raised when the driver catalogue is missing or invalid."""


@dataclass(frozen=True)
class DriverEntry:
    id: str
    name: str
    vendor: str = ""
    version: str = ""
    license: str = ""
    acquisition: str = "link"
    install_kind: str = "link"
    source_url: str = ""
    download_url: str = ""
    expected_publisher: str = ""
    sha256: str = ""
    size_bytes: int = 0
    architectures: tuple[str, ...] = ("x64",)
    modes: tuple[str, ...] = ()
    vid_pids: tuple[str, ...] = ()
    winget_id: str = ""
    silent_args: tuple[str, ...] = ()
    filename: str = ""
    notes: str = ""

    @property
    def size_label(self) -> str:
        if not self.size_bytes:
            return "velikost neuvedena"
        return f"{self.size_bytes / 1_000_000:.1f} MB".replace(".", ",")

    def describe(self) -> str:
        parts = [self.name]
        if self.version:
            parts.append(f"verze {self.version}")
        parts.append(self.size_label)
        source = self.download_url or self.source_url
        if source:
            parts.append(f"zdroj: {source}")
        if self.license:
            parts.append(f"licence: {self.license}")
        return " | ".join(parts)


@dataclass(frozen=True)
class DriverRecommendation:
    device: UsbDevice
    entry: DriverEntry
    mode: str
    state: str          # ok | missing | conflict | start_error | signature | disabled | unknown
    action: str         # none | install | open_link | import | restart | reinstall | expert
    headline: str
    detail: str
    needs_admin: bool = False

    @property
    def actionable(self) -> bool:
        return self.action in {"install", "open_link", "import", "restart", "reinstall", "expert"}


def _entry_from_dict(raw: dict) -> DriverEntry:
    if not isinstance(raw, dict):
        raise DriverCatalogError("Záznam katalogu ovladačů není objekt.")
    entry_id = str(raw.get("id") or "").strip()
    name = str(raw.get("name") or "").strip()
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,60}", entry_id) or not name:
        raise DriverCatalogError(f"Neplatný záznam katalogu ovladačů: {entry_id!r}")
    acquisition = str(raw.get("acquisition") or "link")
    install_kind = str(raw.get("install_kind") or "link")
    if acquisition not in ACQUISITIONS or install_kind not in INSTALL_KINDS:
        raise DriverCatalogError(f"Neznámý způsob získání/instalace u {entry_id}.")
    for key in ("source_url", "download_url"):
        url = str(raw.get(key) or "")
        if url and urllib.parse.urlparse(url).scheme != "https":
            raise DriverCatalogError(f"URL u {entry_id} musí být HTTPS.")
    sha = str(raw.get("sha256") or "").casefold()
    if sha and not re.fullmatch(r"[0-9a-f]{64}", sha):
        raise DriverCatalogError(f"Neplatný SHA-256 u {entry_id}.")
    return DriverEntry(
        id=entry_id, name=name,
        vendor=str(raw.get("vendor") or ""), version=str(raw.get("version") or ""),
        license=str(raw.get("license") or ""), acquisition=acquisition,
        install_kind=install_kind, source_url=str(raw.get("source_url") or ""),
        download_url=str(raw.get("download_url") or ""),
        expected_publisher=str(raw.get("expected_publisher") or ""),
        sha256=sha, size_bytes=int(raw.get("size_bytes") or 0),
        architectures=tuple(raw.get("architectures") or ("x64",)),
        modes=tuple(raw.get("modes") or ()), vid_pids=tuple(raw.get("vid_pids") or ()),
        winget_id=str(raw.get("winget_id") or ""),
        silent_args=tuple(raw.get("silent_args") or ()),
        filename=str(raw.get("filename") or ""), notes=str(raw.get("notes") or ""),
    )


def parse_catalog(payload: dict) -> tuple[str, tuple[DriverEntry, ...]]:
    if not isinstance(payload, dict) or payload.get("schema") != 1:
        raise DriverCatalogError("Katalog ovladačů má nepodporované schéma.")
    entries = tuple(_entry_from_dict(item) for item in payload.get("entries") or [])
    ids = [entry.id for entry in entries]
    if len(ids) != len(set(ids)) or not entries:
        raise DriverCatalogError("Katalog ovladačů je prázdný nebo má duplicitní ID.")
    return str(payload.get("catalog_version") or ""), entries


class DriverCatalog:
    """Bundled catalogue, optionally replaced by a newer cached update."""

    def __init__(self, path: str | Path | None = None,
                 cached_path: str | Path | None = None) -> None:
        self.path = Path(path) if path else CATALOG_PATH
        self.cached_path = Path(cached_path) if cached_path else None
        self.version, self.entries = self._load()

    def _load(self) -> tuple[str, tuple[DriverEntry, ...]]:
        version, entries = self._load_file(self.path)
        if self.cached_path and self.cached_path.is_file():
            try:
                cached_version, cached_entries = self._load_file(self.cached_path)
            except (DriverCatalogError, OSError, ValueError):
                return version, entries
            if cached_version > version:
                return cached_version, cached_entries
        return version, entries

    @staticmethod
    def _load_file(path: Path) -> tuple[str, tuple[DriverEntry, ...]]:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except OSError as exc:
            raise DriverCatalogError(f"Katalog ovladačů nelze načíst: {exc}") from exc
        except ValueError as exc:
            raise DriverCatalogError(f"Katalog ovladačů není platný JSON: {exc}") from exc
        return parse_catalog(payload)

    def get(self, entry_id: str) -> DriverEntry:
        for entry in self.entries:
            if entry.id == entry_id:
                return entry
        raise DriverCatalogError(f"Ovladač {entry_id!r} není v katalogu.")

    # -- decision logic ----------------------------------------------------
    @staticmethod
    def detect_mode(device: UsbDevice) -> str:
        vid, pid = device.vid.casefold(), device.pid.casefold()
        text = f"{device.name} {device.service_mode} {device.vendor} {device.product}".casefold()
        if (vid, pid) == ("05c6", "9008") or "edl" in text or "qdloader" in text:
            return "edl"
        if vid == "0e8d" or "mediatek" in text or "preloader" in text or "brom" in text:
            return "brom"
        if (vid, pid) == ("1782", "4d00") or "unisoc" in text or "spreadtrum" in text or "sprd" in text:
            return "unisoc-download"
        if vid == "04e8" and (pid == "685d" or "download" in text or "odin" in text):
            return "samsung-download"
        if vid == "05ac" or "apple" in text or "dfu" in text:
            return "apple"
        if vid == "0fce" or "sony" in text or "flashmode" in text or "s1boot" in text:
            return "sony"
        if vid == "12d1" or "huawei" in text or "honor" in text or "hdb" in text:
            return "huawei"
        if vid == "1004" or re.search(r"\blg\b", text):
            return "lg"
        if "fastboot" in text or "bootloader" in text:
            return "fastboot"
        if "recovery" in text or "sideload" in text:
            return "recovery"
        if "mtp" in text or "ptp" in text:
            return "mtp"
        if "rndis" in text:
            return "rndis"
        if "adb" in text or vid == "18d1":
            return "adb"
        if vid == "04e8":
            return "samsung"
        if vid == "22b8":
            return "motorola"
        return "unknown"

    def expected_entry(self, device: UsbDevice, mode: str | None = None) -> DriverEntry:
        mode = mode or self.detect_mode(device)
        mapping = {
            "edl": "qualcomm-qud",
            "brom": "mediatek-vcom",
            "unisoc-download": "unisoc-spd",
            "samsung-download": "samsung-usb",
            "samsung": "samsung-usb",
            "apple": "apple-devices",
            "sony": "sony-xperia",
            "huawei": "huawei-hisuite",
            "lg": "lg-mobile",
            "motorola": "motorola-mobile",
            "fastboot": "google-usb",
            "recovery": "google-usb",
            "adb": "google-usb",
            "mtp": "windows-inbox",
            "rndis": "windows-inbox",
        }
        return self.get(mapping.get(mode, "google-usb"))

    @staticmethod
    def _bound_text(device: UsbDevice) -> str:
        return f"{device.driver_inf} {device.driver_provider} {device.name}".casefold()

    def _has_conflict(self, device: UsbDevice, entry: DriverEntry, mode: str) -> bool:
        bound = self._bound_text(device)
        generic = any(token in bound for token in (
            "winusb.inf", "libusb", "zadig", "heimdall", "usbdk"))
        # Service modes need a vendor COM/CDC binding; a generic WinUSB
        # binding (often left by Zadig/Heimdall) breaks flashing tools.
        if generic and entry.id in {
                "samsung-usb", "qualcomm-qud", "mediatek-vcom", "unisoc-spd",
                "apple-devices", "sony-xperia"}:
            return True
        if mode == "samsung-download" and "samsung" not in bound and device.driver_inf:
            return True
        if mode == "edl" and device.driver_inf and "qualcomm" not in bound and "qcom" not in bound:
            return True
        return False

    def assess(self, device: UsbDevice) -> DriverRecommendation:
        mode = self.detect_mode(device)
        entry = self.expected_entry(device, mode)
        code = device.problem_code
        bound = device.driver_inf or "žádný navázaný ovladač"
        if code == PROBLEM_SIGNATURE:
            return DriverRecommendation(
                device, entry, mode, "signature", "reinstall",
                "Ovladač má neplatný podpis (kód 52)",
                f"Navázáno: {bound}. Nainstaluj podepsaný balíček {entry.name}. "
                "ACID FLASH nikdy nenabízí vypnutí ověřování podpisu ovladačů.",
                needs_admin=True)
        if code == PROBLEM_DISABLED:
            return DriverRecommendation(
                device, entry, mode, "disabled", "restart",
                "Zařízení je zakázané (kód 22)",
                "Povol zařízení v PnP seznamu; instalace ovladače není potřeba.")
        if code in PROBLEM_START:
            return DriverRecommendation(
                device, entry, mode, "start_error", "restart",
                f"Zařízení nelze spustit (kód {code})",
                f"Navázáno: {bound}. Nejdřív restartuj zařízení a zkontroluj kabel/port; "
                f"teprve pak přeinstaluj {entry.name}. Další ovladač navíc problém obvykle neřeší.",
                needs_admin=True)
        if code == PROBLEM_MISSING or (not device.healthy and not device.driver_inf):
            action = {"link": "open_link", "import": "import"}.get(entry.acquisition, "install")
            return DriverRecommendation(
                device, entry, mode, "missing", action,
                f"Chybí ovladač pro režim {mode}",
                f"Správná volba: {entry.describe()}. {entry.notes}",
                needs_admin=entry.install_kind not in {"none", "link", "import"})
        if self._has_conflict(device, entry, mode):
            return DriverRecommendation(
                device, entry, mode, "conflict", "reinstall",
                "Špatná vazba ovladače pro tento režim",
                f"Navázáno: {bound} ({device.driver_provider or 'neznámý poskytovatel'}). "
                f"Pro režim {mode} je potřeba {entry.name}; generická WinUSB/libusb vazba "
                "servisní nástroje obvykle rozbije. Před opravou se zálohuje současný balíček.",
                needs_admin=True)
        if device.healthy:
            if entry.id == "windows-inbox":
                detail = "Funguje přes inbox ovladač Windows; nic neinstaluj."
            elif mode == "adb":
                detail = ("ADB rozhraní funguje (inbox WinUSB nebo navázaný ovladač); "
                          "Google ovladač instaluj, jen když ADB/fastboot zařízení nevidí.")
            else:
                detail = f"Zařízení je funkční, navázáno: {bound}."
            return DriverRecommendation(
                device, entry, mode, "ok", "none",
                "Ovladač je v pořádku", detail)
        return DriverRecommendation(
            device, entry, mode, "unknown", "install",
            "Stav ovladače není jistý",
            f"Stav {device.status}, navázáno: {bound}. Doporučený ovladač pro režim {mode}: {entry.name}.",
            needs_admin=True)

    def assess_all(self, devices) -> tuple[DriverRecommendation, ...]:
        return tuple(self.assess(device) for device in devices)

    def service_kit(self, include_huawei: bool = False,
                    include_expert: bool = False) -> tuple[DriverEntry, ...]:
        """Driver set for preparing a service PC in one batch.

        Order matters: chip/service drivers first, then ADB/fastboot.
        Zadig is expert-only and excluded unless explicitly requested.
        """
        ids = ["qualcomm-qud", "samsung-usb", "mediatek-vcom", "google-usb",
               "motorola-mobile", "apple-devices"]
        if include_huawei:
            ids.append("huawei-hisuite")
        if include_expert:
            ids.append("zadig-winusb")
        return tuple(self.get(entry_id) for entry_id in ids)


def sony_model_link(model: str = "") -> str:
    """Per-model Sony driver search link (official developer site)."""
    query = urllib.parse.quote_plus(f"Sony Xperia {model} USB driver flashmode".strip())
    return f"https://developer.sony.com/search/?q={query}"
