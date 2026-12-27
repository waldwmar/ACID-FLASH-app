"""Read-only Windows Plug-and-Play USB diagnostics."""
from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass

from src.service_core.usb_inventory import parse_pnp_instance


@dataclass(frozen=True)
class UsbDevice:
    name: str
    status: str
    device_class: str
    instance_id: str
    service_mode: str = "Neznámé USB rozhraní"
    vid: str = ""
    pid: str = ""
    vendor: str = ""
    product: str = ""
    problem_code: int | None = None
    driver_inf: str = ""
    driver_version: str = ""
    driver_provider: str = ""
    driver_date: str = ""

    @property
    def healthy(self) -> bool:
        if self.problem_code not in (None, 0):
            return False
        return self.status.casefold() in {"ok", "started", "unknown"}


@dataclass(frozen=True)
class UsbDiagnosticReport:
    supported: bool
    devices: tuple[UsbDevice, ...]
    message: str

    @property
    def problem_count(self) -> int:
        return sum(not device.healthy for device in self.devices)


class UsbDiagnostics:
    """Queries present Plug-and-Play USB devices without changing drivers."""

    # Problem code + bound driver come from DEVPKEY properties; without them
    # the app cannot tell "driver missing" (28) from "wrong binding".
    POWERSHELL_QUERY = (
        "$ErrorActionPreference='SilentlyContinue'; "
        "$keys = @('DEVPKEY_Device_ProblemCode','DEVPKEY_Device_DriverInfPath',"
        "'DEVPKEY_Device_DriverVersion','DEVPKEY_Device_DriverProvider','DEVPKEY_Device_DriverDate'); "
        "$devs = Get-PnpDevice -PresentOnly | Where-Object { "
        "$_.InstanceId -match '^(USB|USBSTOR)\\\\' -or "
        "$_.FriendlyName -match 'Android|ADB|MTP|Fastboot|WinUSB' } | Select-Object -First 300; "
        "$out = foreach ($x in $devs) { $props = @{}; "
        "foreach ($k in $keys) { try { $props[$k] = (Get-PnpDeviceProperty -InstanceId $x.InstanceId -KeyName $k -ErrorAction Stop).Data } catch { $props[$k] = $null } }; "
        "[pscustomobject]@{ Name=$x.FriendlyName; Status=[string]$x.Status; DeviceClass=$x.Class; InstanceId=$x.InstanceId; "
        "ProblemCode=$props['DEVPKEY_Device_ProblemCode']; DriverInf=$props['DEVPKEY_Device_DriverInfPath']; "
        "DriverVersion=$props['DEVPKEY_Device_DriverVersion']; DriverProvider=$props['DEVPKEY_Device_DriverProvider']; "
        "DriverDate=[string]$props['DEVPKEY_Device_DriverDate'] } }; "
        "if ($out) { @($out) | ConvertTo-Json -Compress -Depth 3 } else { '[]' }"
    )

    # Labels for modes classified by src.service_core from exact USB VID/PID.
    _SERVICE_CORE_LABELS = {
        "qualcomm_edl": "Qualcomm EDL / 9008",
        "mediatek_brom": "MediaTek Preloader / BROM",
        "mediatek_preloader": "MediaTek Preloader / BROM",
    }

    _database = None

    @classmethod
    def _device_database(cls):
        if cls._database is None:
            from src.core.device_database import DeviceDatabase
            cls._database = DeviceDatabase()
        return cls._database

    @staticmethod
    def parse_vid_pid(instance_id: str) -> tuple[str, str]:
        match = re.search(r"VID_([0-9A-Fa-f]{4})&PID_([0-9A-Fa-f]{4})", instance_id or "")
        if match:
            return match.group(1).casefold(), match.group(2).casefold()
        match = re.search(r"VID_([0-9A-Fa-f]{4})", instance_id or "")
        return (match.group(1).casefold(), "") if match else ("", "")

    @classmethod
    def usb_identity(cls, instance_id: str):
        vid, pid = cls.parse_vid_pid(instance_id)
        if not vid:
            return None
        try:
            return cls._device_database().identify_usb(vid, pid)
        except Exception:
            return None

    @classmethod
    def classify_service_mode(cls, name: str, instance_id: str) -> str:
        # Exact VID/PID classification from the service core wins over the
        # name heuristics below; unknown IDs fall through to them.
        parsed = parse_pnp_instance(instance_id, name)
        label = UsbDiagnostics._SERVICE_CORE_LABELS.get(parsed.mode)
        if label:
            return label
        identity = cls.usb_identity(instance_id)
        if identity and identity.modes:
            modes = " / ".join(identity.modes)
            if "(" in modes:
                return modes
            vendor = identity.vendor.split(" ")[0] if identity.vendor else ""
            return f"{vendor} {modes}".strip()
        text = f"{name} {instance_id}".casefold()
        compact = text.replace(" ", "")
        if any(token in text for token in ("qdloader", "qualcomm hs-usb", "9008")) or "vid_05c6&pid_9008" in compact:
            return "Qualcomm EDL / 9008"
        if any(token in text for token in ("mediatek", "mtk", "preloader", "brom", "usb vcom")) or "vid_0e8d" in compact:
            return "MediaTek Preloader / BROM"
        if "samsung" in text or "vid_04e8" in compact:
            return "Samsung USB / Download Mode"
        if any(token in text for token in ("apple mobile device", "dfu", "iphone recovery")) or "vid_05ac" in compact:
            return "Apple Recovery / DFU"
        if any(token in text for token in ("unisoc", "spreadtrum", "sprd")) or "vid_1782" in compact:
            return "Unisoc / Spreadtrum USB"
        if "fastboot" in text:
            return "Android Fastboot"
        if "adb" in text:
            return "Android ADB"
        if "mtp" in text:
            return "Android MTP"
        if "android" in text or "vid_18d1" in compact:
            return "Android USB (režim neurčen)"
        return "Ostatní USB zařízení"

    @classmethod
    def parse_pnp_items(cls, raw) -> list[UsbDevice]:
        """Build UsbDevice records from decoded PnP JSON (unit-testable)."""
        if isinstance(raw, dict):
            raw = [raw]
        built = []
        for item in raw or []:
            if not isinstance(item, dict):
                continue
            name = str(item.get("Name") or "Neznámé USB zařízení")
            instance_id = str(item.get("InstanceId") or "")
            vid, pid = cls.parse_vid_pid(instance_id)
            identity = cls.usb_identity(instance_id)
            problem = item.get("ProblemCode")
            try:
                problem_code = int(problem) if problem is not None and str(problem) != "" else None
            except (TypeError, ValueError):
                problem_code = None
            built.append(UsbDevice(
                name=name,
                status=str(item.get("Status") or "Unknown"),
                device_class=str(item.get("DeviceClass") or ""),
                instance_id=instance_id,
                service_mode=cls.classify_service_mode(name, instance_id),
                vid=vid, pid=pid,
                vendor=identity.vendor if identity else "",
                product=identity.product if identity else "",
                problem_code=problem_code,
                driver_inf=str(item.get("DriverInf") or ""),
                driver_version=str(item.get("DriverVersion") or ""),
                driver_provider=str(item.get("DriverProvider") or ""),
                driver_date=str(item.get("DriverDate") or ""),
            ))
        return built

    def scan(self) -> UsbDiagnosticReport:
        if os.name != "nt":
            return UsbDiagnosticReport(False, (), "USB PnP diagnostika je dostupná pouze ve Windows 10/11.")
        try:
            proc = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", self.POWERSHELL_QUERY],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return UsbDiagnosticReport(True, (), f"Dotaz na Windows PnP selhal: {exc}")
        if proc.returncode != 0:
            message = (proc.stderr or proc.stdout or "PowerShell vrátil chybu.").strip()
            return UsbDiagnosticReport(True, (), message)
        try:
            raw = json.loads(proc.stdout.strip() or "[]")
        except json.JSONDecodeError as exc:
            return UsbDiagnosticReport(True, (), f"Výstup Windows PnP nebylo možné přečíst: {exc}")
        devices = tuple(self.parse_pnp_items(raw))
        return UsbDiagnosticReport(True, devices, f"Nalezeno {len(devices)} přítomných USB/PnP zařízení.")
