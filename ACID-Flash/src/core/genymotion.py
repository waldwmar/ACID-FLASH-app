"""Genymotion Desktop integration through its gmtool CLI.

Genymotion is proprietary and is not bundled with ACID FLASH; this module
only drives a user-installed copy. ``admin list/start/stop`` work in the
free Personal Use licence; creating devices from the CLI is a paid
feature and is deliberately not offered. ADB connection uses plain
``adb connect <adb_serial>`` instead of the paid ``device adbconnect``.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

GENYMOTION_DOWNLOAD_URL = "https://www.genymotion.com/download/"
GENYMOTION_PERSONAL_URL = "https://www.genymotion.com/product-desktop/download/"

_SERIAL_RE = re.compile(r"^[A-Za-z0-9._-]+:\d{2,6}$")
Runner = Callable[..., "subprocess.CompletedProcess[str]"]


class GenymotionError(RuntimeError):
    """Genymotion is missing or a gmtool/ADB operation failed."""


@dataclass(frozen=True)
class GenymotionDevice:
    name: str
    uuid: str
    state: str  # "on" / "off" as reported by gmtool
    adb_serial: str = ""

    @property
    def running(self) -> bool:
        return self.state.casefold() in {"on", "running", "online"}

    def label(self) -> str:
        serial = f"  [{self.adb_serial}]" if self.adb_serial else ""
        return f"{self.name}  ({'běží' if self.running else 'vypnuto'}){serial}"


@dataclass(frozen=True)
class GenymotionStatus:
    installed: bool
    gmtool_path: str | None
    version: str
    devices: tuple[GenymotionDevice, ...]
    message: str


def default_gmtool_candidates() -> list[Path]:
    candidates: list[Path] = []
    if os.name == "nt":
        for env in ("ProgramFiles", "ProgramFiles(x86)"):
            base = os.environ.get(env)
            if base:
                candidates.append(Path(base) / "Genymobile" / "Genymotion" / "gmtool.exe")
        local = os.environ.get("LOCALAPPDATA")
        if local:
            candidates.append(Path(local) / "Genymobile" / "Genymotion" / "gmtool.exe")
    else:
        candidates += [Path("/opt/genymobile/genymotion/gmtool"),
                       Path("/usr/local/bin/gmtool")]
    return candidates


class GenymotionManager:
    """Detect and drive a user-installed Genymotion Desktop via gmtool."""

    def __init__(
        self,
        gmtool_path: str | Path | None = None,
        adb_path: str | Path | None = None,
        runner: Runner | None = None,
    ) -> None:
        self._configured = Path(gmtool_path).expanduser() if gmtool_path else None
        self.adb_path = str(adb_path) if adb_path else None
        self._runner = runner or subprocess.run

    def gmtool(self) -> Path | None:
        if self._configured and self._configured.is_file():
            return self._configured.resolve()
        for candidate in default_gmtool_candidates():
            if candidate.is_file():
                return candidate.resolve()
        found = shutil.which("gmtool")
        return Path(found).resolve() if found else None

    def _run(self, args: list[str], timeout: int = 120) -> tuple[str, str, int | None]:
        try:
            proc = self._runner(
                args, capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=timeout,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return proc.stdout or "", proc.stderr or "", proc.returncode
        except subprocess.TimeoutExpired:
            return "", f"Příkaz překročil časový limit ({timeout} s).", None
        except OSError as exc:
            return "", str(exc), None

    def _require_gmtool(self) -> Path:
        path = self.gmtool()
        if not path:
            raise GenymotionError(
                "Genymotion Desktop nebyl nalezen. Nainstaluj ho z oficiálního webu "
                "(Personal Use je zdarma po vytvoření účtu) nebo nastav cestu ke gmtool.exe.")
        return path

    @staticmethod
    def _error_text(out: str, err: str, fallback: str) -> str:
        # gmtool --format json reports errors as a JSON document too.
        for text in (out, err):
            try:
                data = json.loads(text)
            except (ValueError, TypeError):
                continue
            if isinstance(data, dict) and data.get("message"):
                return str(data["message"])
        combined = "\n".join(p.strip() for p in (out, err) if p and p.strip()).strip()
        return combined or fallback

    def version(self) -> str:
        gmtool = self._require_gmtool()
        out, err, code = self._run([str(gmtool), "version"], timeout=30)
        if code != 0:
            raise GenymotionError(self._error_text(out, err, "Verzi Genymotion se nepodařilo zjistit."))
        try:
            data = json.loads(out)
            if isinstance(data, dict) and data.get("version"):
                return str(data["version"])
        except ValueError:
            pass
        match = re.search(r"Version\s*:\s*([0-9][\w.\-]*)", out)
        return match.group(1) if match else (out.strip().splitlines() or [""])[0]

    def list_devices(self) -> list[GenymotionDevice]:
        gmtool = self._require_gmtool()
        out, err, code = self._run([str(gmtool), "--format", "json", "admin", "list"], timeout=60)
        if code != 0:
            raise GenymotionError(self._error_text(out, err, "Seznam Genymotion zařízení se nepodařilo načíst."))
        try:
            data = json.loads(out)
        except ValueError as exc:
            raise GenymotionError("gmtool vrátil neplatný JSON seznam zařízení.") from exc
        instances = data.get("instances", []) if isinstance(data, dict) else []
        devices: list[GenymotionDevice] = []
        for item in instances:
            if not isinstance(item, dict) or not item.get("name"):
                continue
            devices.append(GenymotionDevice(
                name=str(item["name"]),
                uuid=str(item.get("uuid", "")),
                state=str(item.get("state", "")),
                adb_serial=str(item.get("adb_serial", "") or ""),
            ))
        return sorted(devices, key=lambda d: d.name.casefold())

    def status(self) -> GenymotionStatus:
        path = self.gmtool()
        if not path:
            return GenymotionStatus(
                False, None, "", (),
                "Genymotion Desktop není nainstalovaný. Personal Use verze je zdarma "
                "po vytvoření účtu (jen osobní použití); ACID FLASH ho nepřibaluje.")
        try:
            version = self.version()
            devices = tuple(self.list_devices())
            message = f"Genymotion {version}: {len(devices)} virtuálních zařízení."
        except GenymotionError as exc:
            return GenymotionStatus(True, str(path), "", (), f"Genymotion nalezen, ale: {exc}")
        return GenymotionStatus(True, str(path), version, devices, message)

    def _admin(self, action: str, device: GenymotionDevice, timeout: int) -> str:
        gmtool = self._require_gmtool()
        target = device.uuid or device.name
        out, err, code = self._run(
            [str(gmtool), "--format", "json", "admin", action, target], timeout=timeout)
        if code != 0:
            raise GenymotionError(self._error_text(
                out, err, f"gmtool admin {action} pro {device.name} selhalo (kód {code})."))
        return out.strip()

    def start_device(self, device: GenymotionDevice, timeout: int = 600) -> GenymotionDevice:
        """Start a device (free Personal Use) and return its fresh state."""
        self._admin("start", device, timeout)
        for fresh in self.list_devices():
            if fresh.uuid == device.uuid or fresh.name == device.name:
                return fresh
        return device

    def stop_device(self, device: GenymotionDevice, timeout: int = 300) -> str:
        self._admin("stop", device, timeout)
        return f"Genymotion zařízení {device.name} bylo zastaveno."

    def connect_adb(self, device: GenymotionDevice) -> str:
        """Connect a running device via plain adb connect (no paid gmtool)."""
        serial = device.adb_serial.strip()
        if not device.running:
            # Refresh: adb_serial port changes when the device starts.
            for fresh in self.list_devices():
                if fresh.uuid == device.uuid or fresh.name == device.name:
                    device, serial = fresh, fresh.adb_serial.strip()
                    break
        if not _SERIAL_RE.fullmatch(serial):
            raise GenymotionError(
                f"Zařízení {device.name} nemá platný ADB serial ({serial or 'žádný'}). "
                "Nejdřív ho spusť a obnov seznam.")
        adb = self.adb_path or shutil.which("adb")
        if not adb:
            raise GenymotionError("ADB nebylo nalezeno, zařízení nelze připojit.")
        out, err, code = self._run([adb, "connect", serial], timeout=30)
        result = "\n".join(p.strip() for p in (out, err) if p and p.strip()).strip()
        if code != 0 or ("connected" not in result.casefold() and "already" not in result.casefold()):
            raise GenymotionError(result or f"adb connect {serial} selhalo.")
        return serial
