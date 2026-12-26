"""Read-only BusyBox and Android device-policy diagnostics.

No command in this module installs software, changes policy, or attempts to
bypass Factory Reset Protection. All device queries are scoped to one ADB
serial selected by the user.
"""
from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from typing import Callable


class ServiceAuditError(RuntimeError):
    """Raised when an audit input or ADB operation is invalid."""


@dataclass(frozen=True)
class BusyBoxReport:
    serial: str
    system_path: str
    root_path: str
    version: str
    applets: tuple[str, ...]
    root_available: bool
    notes: tuple[str, ...]


@dataclass(frozen=True)
class DevicePolicyReport:
    serial: str
    device_owner: str
    profile_owners: tuple[str, ...]
    policy_controller: str
    frp_status: str
    raw_summary: str


class AndroidServiceAudit:
    """Safe, read-only service checks over an injected ADB executable."""

    _SERIAL = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")

    def __init__(self, adb_path: str, runner: Callable[..., object] | None = None) -> None:
        self.adb_path = adb_path
        self._runner = runner or subprocess.run

    def _run(self, serial: str, shell_args: list[str], timeout: int = 12) -> str:
        if not self._SERIAL.fullmatch(serial or ""):
            raise ServiceAuditError("Neplatné sériové číslo zařízení.")
        command = [self.adb_path, "-s", serial, "shell", *shell_args]
        try:
            proc = self._runner(
                command, capture_output=True, text=True, errors="replace",
                timeout=timeout, check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ServiceAuditError(f"ADB dotaz selhal: {exc}") from exc
        output = (getattr(proc, "stdout", "") or "").strip()
        error = (getattr(proc, "stderr", "") or "").strip()
        if getattr(proc, "returncode", 1) != 0:
            raise ServiceAuditError(error or output or "Zařízení odmítlo ADB dotaz.")
        return output

    def inspect_busybox(self, serial: str) -> BusyBoxReport:
        """Locate BusyBox in normal and root contexts; never install it."""
        system = self._run(serial, ["sh", "-c", "command -v busybox 2>/dev/null || true"])
        root = ""
        root_available = False
        try:
            root = self._run(
                serial,
                ["su", "-c", "command -v busybox 2>/dev/null || true"],
                timeout=15,
            )
            root_available = True
        except ServiceAuditError:
            pass
        # Only invoke a conventional absolute binary path returned by the device.
        # Reject shell metacharacters and whitespace from unexpected command output.
        candidate = system or root
        path = candidate if re.fullmatch(r"/[A-Za-z0-9_./-]{1,240}", candidate or "") else ""
        version = ""
        if candidate and not path:
            notes = ["Zařízení vrátilo neobvyklou cestu k BusyBoxu; binárka nebyla spuštěna."]
        else:
            notes = []
        applets: tuple[str, ...] = ()
        if path:
            try:
                output = self._run(serial, [path, "--help"], timeout=8)
                lines = [line.strip() for line in output.splitlines() if line.strip()]
                version = next((line for line in lines if "busybox" in line.lower()), lines[0] if lines else "Dostupný")
                # BusyBox help usually places applets after the version header.
                candidates = re.findall(r"(?m)^\s{2,}([a-z0-9][a-z0-9_.-]*)(?:\s|$)", output)
                applets = tuple(dict.fromkeys(candidates))
            except ServiceAuditError as exc:
                notes.append(f"Binárka nalezena, ale detailní výpis selhal: {exc}")
        else:
            notes.append("BusyBox nebyl nalezen v běžném PATH ani v PATH dostupném přes su.")
        if not root_available:
            notes.append("Root shell nebyl dostupný; kontrola root PATH mohla být omezena.")
        notes.append("Instalace ani změna systému nebyla provedena.")
        return BusyBoxReport(serial, system or "Nenalezeno", root or "Nedostupné / nenalezeno",
                             version or ("Verze nezjištěna" if path else "Nenainstalováno"),
                             applets, root_available, tuple(notes))

    def inspect_device_policy(self, serial: str) -> DevicePolicyReport:
        """Summarize Device Owner/Profile Owner without treating it as FRP proof."""
        raw = self._run(serial, ["dumpsys", "device_policy"], timeout=18)
        lower = raw.casefold()
        device_owner = "Nenalezen"
        owner_patterns = (
            r"(?im)^\s*device owner(?: component)?\s*[:=]\s*(.+?)\s*$",
            r"(?im)^\s*deviceowner\s*[:=]\s*(.+?)\s*$",
        )
        for pattern in owner_patterns:
            match = re.search(pattern, raw)
            if match:
                device_owner = match.group(1).strip()
                if device_owner.casefold() in {"none", "null", "unknown", "not set"}:
                    device_owner = "Nenalezen"
                break
        profile_owners: list[str] = []
        for pattern in (
            r"(?im)^\s*profile owner(?: \(user \d+\))?(?: component)?\s*[:=]\s*(.+?)\s*$",
            r"(?im)^\s*profileowner\s*[:=]\s*(.+?)\s*$",
        ):
            profile_owners.extend(m.group(1).strip() for m in re.finditer(pattern, raw))
        profile_owners = list(dict.fromkeys(profile_owners))
        controller = "Nezjištěn"
        controller_match = re.search(r"(?im)^\s*(?:device policy management role holder|policy controller)\s*[:=]\s*(.+?)\s*$", raw)
        if controller_match:
            controller = controller_match.group(1).strip()
        if "factory reset protection" in lower or "persistent data block" in lower:
            frp = "Zmínka v dumpsys; stav FRP nelze tímto výpisem spolehlivě potvrdit."
        else:
            frp = "Nezjištěno. Device Owner/Profile Owner není důkaz zapnutí ani vypnutí FRP."
        summary_lines = [
            f"Device Owner: {device_owner}",
            f"Profile Owner: {', '.join(profile_owners) if profile_owners else 'Nenalezen'}",
            f"Policy controller: {controller}",
            f"FRP: {frp}",
        ]
        return DevicePolicyReport(serial, device_owner, tuple(profile_owners), controller,
                                  frp, "\n".join(summary_lines))
