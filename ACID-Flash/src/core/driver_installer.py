"""Safe installation of catalogue drivers: offline, online and service kit.

Safety rules enforced here:

* nothing is downloaded or installed without ``confirmed=True`` from the UI
  (which shows source, version and size first);
* downloads only from the catalogue URL over HTTPS, verified by pinned
  SHA-256 and/or Authenticode publisher before execution;
* a restore point and an export of the currently bound driver package are
  attempted before changes, every action is journaled, and rollback
  reinstalls the exported package;
* one UAC prompt per elevated batch; signature verification is never
  disabled.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import time
import urllib.parse
import urllib.request
import webbrowser
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Sequence

from src.core import bundled_tools
from src.core.driver_catalog import (
    CATALOG_UPDATE_URL, DriverCatalog, DriverEntry, DriverRecommendation,
    parse_catalog, sony_model_link,
)
from src.core.driver_manager import WindowsDriverManager
from src.core.usb_diagnostics import UsbDevice, UsbDiagnostics

MAX_DOWNLOAD_BYTES = 400 * 1024 * 1024
MAX_CATALOG_BYTES = 2 * 1024 * 1024


class DriverInstallError(RuntimeError):
    """Raised when a driver download/install cannot be completed safely."""


@dataclass
class DriverInstallResult:
    entry_id: str
    action: str
    ok: bool
    message: str
    history_id: str = ""
    backup_path: str = ""
    verified: str = ""


def default_driver_cache() -> Path:
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA")
        root = Path(base) if base else Path.home() / "AppData" / "Local"
    else:
        root = Path.home() / ".local" / "share"
    return root / "ACIDFlash" / "drivers"


def host_architecture() -> str:
    machine = platform.machine().casefold()
    return "arm64" if machine in {"arm64", "aarch64"} else "x64"


def _ps_quote(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


class DriverInstaller:
    def __init__(
        self,
        catalog: DriverCatalog | None = None,
        manager: WindowsDriverManager | None = None,
        cache_dir: str | Path | None = None,
        runner: Callable[..., subprocess.CompletedProcess] | None = None,
        downloader: Callable[[str, Path], None] | None = None,
        opener: Callable[[str], object] | None = None,
        is_windows: bool | None = None,
        architecture: str | None = None,
        scanner: Callable[[], object] | None = None,
    ) -> None:
        self.cache_dir = Path(cache_dir).expanduser() if cache_dir else default_driver_cache()
        self.catalog = catalog or DriverCatalog(
            cached_path=self.cache_dir / "driver_catalog.json")
        self.manager = manager or WindowsDriverManager()
        self.runner = runner or subprocess.run
        self._downloader = downloader
        self._opener = opener or webbrowser.open
        self.is_windows = os.name == "nt" if is_windows is None else bool(is_windows)
        self.architecture = architecture or host_architecture()
        self._scanner = scanner or (lambda: UsbDiagnostics().scan())
        self.history_path = self.cache_dir / "driver-history.json"

    # -- helpers -----------------------------------------------------------
    def _require_windows(self) -> None:
        if not self.is_windows:
            raise DriverInstallError("Instalace Windows ovladačů je dostupná pouze ve Windows.")

    @staticmethod
    def _require_confirmed(confirmed: bool, what: str) -> None:
        if not confirmed:
            raise DriverInstallError(f"{what} byla zastavena: chybí potvrzení uživatele.")

    def _run(self, command: Sequence[str], timeout: int = 900) -> subprocess.CompletedProcess:
        try:
            return self.runner(
                list(map(str, command)), capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=timeout,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired as exc:
            raise DriverInstallError(f"Příkaz překročil časový limit {timeout} s: {command[0]}") from exc
        except OSError as exc:
            raise DriverInstallError(f"Příkaz se nepodařilo spustit ({command[0]}): {exc}") from exc

    @staticmethod
    def _output(proc: subprocess.CompletedProcess) -> str:
        return "\n".join(p.strip() for p in (proc.stdout, proc.stderr) if p and p.strip())

    # -- history -----------------------------------------------------------
    def history(self) -> list[dict]:
        try:
            data = json.loads(self.history_path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except (OSError, ValueError):
            return []

    def _record(self, record: dict) -> str:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        records = self.history()
        record = {"id": f"{int(time.time())}-{len(records)}",
                  "time": time.strftime("%Y-%m-%d %H:%M:%S"), **record}
        records.append(record)
        self.history_path.write_text(
            json.dumps(records[-200:], ensure_ascii=False, indent=2), encoding="utf-8")
        return record["id"]

    # -- download + verification ------------------------------------------
    def download(self, entry: DriverEntry, confirmed: bool = False) -> Path:
        self._require_confirmed(confirmed, "Stažení ovladače")
        if not entry.download_url:
            raise DriverInstallError(f"{entry.name} nemá přímý odkaz ke stažení; použij oficiální stránku.")
        if urllib.parse.urlparse(entry.download_url).scheme != "https":
            raise DriverInstallError("Stažení ovladače je povoleno jen přes HTTPS.")
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        filename = entry.filename or Path(urllib.parse.urlparse(entry.download_url).path).name
        if not re.fullmatch(r"[A-Za-z0-9._-]{3,120}", filename or ""):
            filename = f"{entry.id}.exe"
        target = self.cache_dir / filename
        if target.is_file() and entry.sha256 and self._sha256(target) == entry.sha256:
            return target
        partial = target.with_suffix(target.suffix + ".part")
        if self._downloader:
            self._downloader(entry.download_url, partial)
        else:
            request = urllib.request.Request(
                entry.download_url, headers={"User-Agent": "ACID-FLASH driver installer"})
            try:
                with urllib.request.urlopen(request, timeout=120) as response, \
                        partial.open("wb") as stream:
                    total = 0
                    while True:
                        chunk = response.read(1024 * 1024)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > MAX_DOWNLOAD_BYTES:
                            raise DriverInstallError("Stahovaný soubor je větší než povolený limit.")
                        stream.write(chunk)
            except DriverInstallError:
                partial.unlink(missing_ok=True)
                raise
            except Exception as exc:
                partial.unlink(missing_ok=True)
                raise DriverInstallError(f"Stažení z oficiálního zdroje selhalo: {exc}") from exc
        if entry.sha256 and self._sha256(partial) != entry.sha256:
            partial.unlink(missing_ok=True)
            raise DriverInstallError(
                "SHA-256 staženého souboru nesouhlasí s katalogem; soubor byl smazán a nic se neinstaluje.")
        partial.replace(target)
        if entry.expected_publisher:
            self.verify_publisher(target, entry.expected_publisher)
        return target

    @staticmethod
    def _sha256(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    def verify_publisher(self, path: Path, expected_publisher: str) -> str:
        """Check Authenticode status + publisher via PowerShell (Windows)."""
        self._require_windows()
        script = (
            f"$s = Get-AuthenticodeSignature -LiteralPath {_ps_quote(str(path))}; "
            "[pscustomobject]@{Status=[string]$s.Status; "
            "Subject=[string]$s.SignerCertificate.Subject} | ConvertTo-Json -Compress")
        proc = self._run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                         timeout=120)
        try:
            data = json.loads(proc.stdout.strip() or "{}")
        except ValueError:
            data = {}
        status = str(data.get("Status") or "")
        subject = str(data.get("Subject") or "")
        if status != "Valid" or expected_publisher.casefold() not in subject.casefold():
            raise DriverInstallError(
                f"Podpis staženého souboru není platný pro vydavatele {expected_publisher} "
                f"(stav: {status or 'neznámý'}, subjekt: {subject or 'neuveden'}). Nic se neinstaluje.")
        return subject

    # -- safety: restore point + backup ------------------------------------
    def create_restore_point(self) -> str:
        if not self.is_windows:
            return "bod obnovení přeskočen (není Windows)"
        script = ("Checkpoint-Computer -Description 'ACID FLASH driver install' "
                  "-RestorePointType 'DEVICE_DRIVER_INSTALL'")
        proc = self._run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                         timeout=300)
        if proc.returncode == 0:
            return "bod obnovení vytvořen"
        return ("bod obnovení se nepodařilo vytvořit (limit 1/24 h nebo vypnutá ochrana systému): "
                + (self._output(proc) or f"kód {proc.returncode}"))

    def backup_bound_driver(self, device: UsbDevice | None) -> str:
        if not device or not re.fullmatch(r"oem[0-9]+\.inf", device.driver_inf or "", re.IGNORECASE):
            return ""
        stamp = time.strftime("%Y%m%d-%H%M%S")
        target = self.cache_dir / "backups" / f"{stamp}-{device.driver_inf}"
        try:
            self.manager.export_driver(device.driver_inf, target)
            return str(target)
        except Exception:
            return ""

    # -- elevated batch (one UAC) -------------------------------------------
    @staticmethod
    def elevated_script(commands: Sequence[Sequence[str]]) -> str:
        lines = ["$ErrorActionPreference = 'Stop'"]
        for command in commands:
            args = ", ".join(_ps_quote(str(part)) for part in command[1:])
            lines.append(
                f"$p = Start-Process -FilePath {_ps_quote(str(command[0]))} "
                f"-ArgumentList @({args}) -Wait -PassThru -NoNewWindow; "
                "if ($p.ExitCode -ne 0) { exit $p.ExitCode }")
        return "\n".join(lines) + "\n"

    def run_elevated(self, commands: Sequence[Sequence[str]], timeout: int = 1800) -> str:
        self._require_windows()
        if not commands:
            return ""
        if self.manager.is_admin():
            outputs = []
            for command in commands:
                proc = self._run(command, timeout=timeout)
                if proc.returncode != 0:
                    raise DriverInstallError(
                        self._output(proc) or f"Příkaz {command[0]} skončil s kódem {proc.returncode}.")
                outputs.append(self._output(proc))
            return "\n".join(part for part in outputs if part)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        script_path = self.cache_dir / "elevated-driver-batch.ps1"
        script_path.write_text(self.elevated_script(commands), encoding="utf-8")
        launcher = (
            f"$p = Start-Process powershell.exe -Verb RunAs -Wait -PassThru -ArgumentList "
            f"@('-NoProfile','-ExecutionPolicy','Bypass','-File',{_ps_quote(str(script_path))}); "
            "exit $p.ExitCode")
        proc = self._run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", launcher],
            timeout=timeout)
        if proc.returncode != 0:
            raise DriverInstallError(
                "Elevovaná instalace selhala nebo byla odmítnuta v UAC dialogu "
                f"(kód {proc.returncode}). " + self._output(proc))
        return "Elevovaná dávka dokončena (jeden UAC prompt)."

    # -- per-kind install commands ------------------------------------------
    def offline_driver_dir(self, entry: DriverEntry) -> Path:
        if entry.id == "qualcomm-qud":
            found = bundled_tools.tool_dir("qualcomm-drivers")
            if found:
                return Path(found)
        raise DriverInstallError(f"Offline balíček {entry.name} nebyl nalezen v tools/.")

    def zadig_path(self) -> Path:
        found = bundled_tools.tool_path("zadig")
        if not found:
            raise DriverInstallError("Přibalený Zadig nebyl nalezen v tools/drivers/zadig.")
        return Path(found)

    def _pnputil(self) -> str:
        return self.manager.pnputil_path

    def install_commands(self, entry: DriverEntry, downloaded: Path | None = None,
                         sdk_usb_inf: Path | None = None) -> list[list[str]]:
        kind = entry.install_kind
        if kind == "inf_dir":
            return [[self._pnputil(), "/add-driver",
                     str(self.offline_driver_dir(entry) / "*.inf"), "/subdirs", "/install"]]
        if kind == "exe_silent":
            if not downloaded:
                raise DriverInstallError("Chybí stažený instalační soubor.")
            return [[str(downloaded), *entry.silent_args]]
        if kind == "sdkmanager":
            if not sdk_usb_inf:
                raise DriverInstallError("Chybí android_winusb.inf ze staženého SDK balíčku.")
            return [[self._pnputil(), "/add-driver", str(sdk_usb_inf), "/install"]]
        if kind == "winget":
            return [["winget", "install", "--id", entry.winget_id, "--exact", "--silent",
                     "--accept-package-agreements", "--accept-source-agreements"]]
        if kind == "store":
            return [["winget", "install", "--id", entry.winget_id, "--exact",
                     "--source", "msstore", "--accept-package-agreements",
                     "--accept-source-agreements"]]
        if kind == "windows_update":
            return [[self._pnputil(), "/scan-devices"]]
        raise DriverInstallError(f"Instalace typu {kind} se nespouští jako příkazová dávka.")

    def install_google_driver(self, confirmed: bool = False,
                              accept_sdk_license: bool = False) -> Path:
        """Download Google USB driver via sdkmanager, return the INF path."""
        self._require_confirmed(confirmed, "Stažení Google ovladače")
        if not accept_sdk_license:
            raise DriverInstallError(
                "Stažení zastaveno: nejprve potvrď přijetí licence Android SDK.")
        from src.core.bundled_tools import tool_path
        from src.core.emulator_setup import EmulatorSetup, default_setup_sdk_root
        setup = EmulatorSetup(sdk_root=default_setup_sdk_root(),
                              java_path=tool_path("java"))
        setup.ensure_cmdline_tools()
        setup.manager().install_packages(
            ["extras;google;usb_driver"], accept_licenses=True, timeout=900)
        inf = setup.sdk_root / "extras" / "google" / "usb_driver" / "android_winusb.inf"
        if not inf.is_file():
            raise DriverInstallError("sdkmanager balíček stáhl, ale android_winusb.inf nebyl nalezen.")
        return inf

    # -- main entry points ---------------------------------------------------
    def install(self, entry: DriverEntry, device: UsbDevice | None = None,
                confirmed: bool = False, accept_sdk_license: bool = False) -> DriverInstallResult:
        self._require_confirmed(confirmed, "Instalace ovladače")
        if self.architecture not in entry.architectures:
            raise DriverInstallError(
                f"{entry.name} nemá variantu pro {self.architecture} "
                f"(dostupné: {', '.join(entry.architectures)}).")
        kind = entry.install_kind
        if kind == "none":
            return DriverInstallResult(entry.id, "none", True,
                                       "Inbox ovladač Windows – nic se neinstaluje.")
        if kind == "link":
            url = entry.source_url
            if entry.id == "sony-xperia" and device is not None:
                url = sony_model_link(device.product or device.name)
            self._opener(url)
            history_id = self._record({"entry": entry.id, "action": "open_link", "url": url})
            return DriverInstallResult(entry.id, "open_link", True,
                                       f"Otevřen oficiální zdroj: {url}", history_id)
        if kind == "import":
            history_id = self._record({"entry": entry.id, "action": "import_requested"})
            return DriverInstallResult(
                entry.id, "import", True,
                "Oficiální veřejný zdroj neexistuje. Importuj INF balíček od výrobce/servisu "
                "přes „Vybrat INF…“ výše; ACID FLASH ho nainstaluje přes PnPUtil.", history_id)
        self._require_windows()
        restore_note = self.create_restore_point()
        backup_path = self.backup_bound_driver(device)
        downloaded = None
        sdk_inf = None
        if kind in {"exe_silent", "exe_interactive"}:
            downloaded = self.download(entry, confirmed=True)
        elif kind == "sdkmanager":
            sdk_inf = self.install_google_driver(
                confirmed=True, accept_sdk_license=accept_sdk_license)
        if kind == "exe_interactive":
            proc = self._run([str(downloaded)], timeout=1800)
            if proc.returncode != 0:
                raise DriverInstallError(
                    f"Instalátor {entry.name} skončil s kódem {proc.returncode}.")
            message = f"{entry.name}: interaktivní instalace dokončena."
        elif kind == "zadig":
            raise DriverInstallError("Zadig se spouští jen expertní akcí s vlastním varováním.")
        elif kind == "windows_update":
            self._opener("ms-settings:windowsupdate")
            output = self.run_elevated(self.install_commands(entry))
            message = ("Otevřen Windows Update a spuštěn PnP scan. Nainstaluj nabídnutý "
                       f"MediaTek VCOM ovladač z Windows Update. {output}")
        else:
            commands = self.install_commands(entry, downloaded=downloaded, sdk_usb_inf=sdk_inf)
            output = self.run_elevated(commands)
            message = f"{entry.name} nainstalován. {output}".strip()
        verified = self.verify_device(device)
        history_id = self._record({
            "entry": entry.id, "action": "install", "kind": kind,
            "device": device.instance_id if device else "",
            "bound_inf_before": device.driver_inf if device else "",
            "backup_path": backup_path, "restore_point": restore_note,
            "verified": verified, "architecture": self.architecture,
        })
        return DriverInstallResult(entry.id, "install", True,
                                   f"{message}\n{restore_note}.", history_id,
                                   backup_path, verified)

    def install_recommendation(self, recommendation: DriverRecommendation,
                               confirmed: bool = False,
                               accept_sdk_license: bool = False) -> DriverInstallResult:
        if recommendation.action == "restart":
            self._require_confirmed(confirmed, "Restart zařízení")
            result = self.manager.device_action("restart", recommendation.device.instance_id)
            history_id = self._record({"entry": recommendation.entry.id,
                                       "action": "restart_device",
                                       "device": recommendation.device.instance_id})
            return DriverInstallResult(recommendation.entry.id, "restart", True,
                                       result.output or "Zařízení restartováno.", history_id)
        return self.install(recommendation.entry, device=recommendation.device,
                            confirmed=confirmed, accept_sdk_license=accept_sdk_license)

    def launch_zadig(self, confirmed_expert: bool = False) -> DriverInstallResult:
        if not confirmed_expert:
            raise DriverInstallError(
                "Zadig je expertní nástroj: potvrď, že víš, které VID/PID měníš a proč.")
        self._require_windows()
        path = self.zadig_path()
        restore_note = self.create_restore_point()
        history_id = self._record({"entry": "zadig-winusb", "action": "launch_expert",
                                   "restore_point": restore_note})
        # Zadig needs admin itself and shows its own UAC prompt.
        self._opener(str(path)) if self._opener is not webbrowser.open else \
            subprocess.Popen([str(path)], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return DriverInstallResult(
            "zadig-winusb", "expert", True,
            "Zadig spuštěn. Vyber přesně cílové zařízení (Options → List All Devices), "
            "nikdy myš/klávesnici/COM port, a zvol WinUSB. " + restore_note, history_id)

    def install_service_kit(self, confirmed: bool = False,
                            accept_sdk_license: bool = False,
                            include_huawei: bool = False,
                            include_expert: bool = False) -> list[DriverInstallResult]:
        """Prepare a service PC: chip/service drivers first, one UAC batch
        for the elevated commands, winget/Store steps recorded separately."""
        self._require_confirmed(confirmed, "Servisní sada ovladačů")
        self._require_windows()
        entries = self.catalog.service_kit(include_huawei=include_huawei,
                                           include_expert=include_expert)
        restore_note = self.create_restore_point()
        results: list[DriverInstallResult] = []
        elevated: list[list[str]] = []
        elevated_ids: list[str] = []
        for entry in entries:
            if self.architecture not in entry.architectures:
                results.append(DriverInstallResult(
                    entry.id, "skipped", False,
                    f"Přeskočeno: {entry.name} nemá variantu pro {self.architecture}."))
                continue
            try:
                if entry.install_kind == "inf_dir":
                    elevated += self.install_commands(entry)
                    elevated_ids.append(entry.id)
                elif entry.install_kind == "exe_silent":
                    downloaded = self.download(entry, confirmed=True)
                    elevated += self.install_commands(entry, downloaded=downloaded)
                    elevated_ids.append(entry.id)
                elif entry.install_kind == "sdkmanager":
                    sdk_inf = self.install_google_driver(
                        confirmed=True, accept_sdk_license=accept_sdk_license)
                    elevated += self.install_commands(entry, sdk_usb_inf=sdk_inf)
                    elevated_ids.append(entry.id)
                elif entry.install_kind in {"winget", "store", "windows_update", "exe_interactive"}:
                    results.append(self.install(entry, confirmed=True,
                                                accept_sdk_license=accept_sdk_license))
                elif entry.install_kind == "zadig":
                    results.append(DriverInstallResult(
                        entry.id, "expert", True,
                        "Zadig je přibalený offline; spouští se jen expertní akcí, "
                        "v servisní sadě se sám nespouští."))
            except DriverInstallError as exc:
                results.append(DriverInstallResult(entry.id, "install", False, str(exc)))
        if elevated:
            try:
                output = self.run_elevated(elevated)
                for entry_id in elevated_ids:
                    history_id = self._record({
                        "entry": entry_id, "action": "service_kit",
                        "restore_point": restore_note, "architecture": self.architecture})
                    results.append(DriverInstallResult(
                        entry_id, "install", True,
                        f"Nainstalováno v elevované dávce. {output}", history_id))
            except DriverInstallError as exc:
                for entry_id in elevated_ids:
                    results.append(DriverInstallResult(entry_id, "install", False, str(exc)))
        return results

    def verify_device(self, device: UsbDevice | None) -> str:
        if device is None:
            return "ověření přeskočeno (bez konkrétního zařízení)"
        try:
            report = self._scanner()
        except Exception as exc:
            return f"ověření se nezdařilo: {exc}"
        for current in getattr(report, "devices", ()):
            if current.instance_id == device.instance_id:
                state = "OK" if current.healthy else f"stav {current.status}, kód {current.problem_code}"
                return (f"po instalaci: {state}, navázáno {current.driver_inf or '—'} "
                        f"({current.driver_provider or '—'} {current.driver_version or ''})").strip()
        return "zařízení po instalaci není v PnP seznamu – odpoj a znovu připoj kabel"

    def rollback(self, history_id: str, confirmed: bool = False) -> DriverInstallResult:
        self._require_confirmed(confirmed, "Návrat ovladače")
        record = next((r for r in self.history() if r.get("id") == history_id), None)
        if record is None:
            raise DriverInstallError("Záznam historie nebyl nalezen.")
        backup = str(record.get("backup_path") or "")
        if not backup or not Path(backup).is_dir():
            raise DriverInstallError(
                "K tomuto záznamu není exportovaná záloha balíčku; návrat přes bod obnovení "
                "Windows nebo odebrání balíčku v sekci správy úložiště.")
        self._require_windows()
        commands = [[self._pnputil(), "/add-driver", str(Path(backup) / "*.inf"),
                     "/subdirs", "/install"]]
        output = self.run_elevated(commands)
        new_id = self._record({"entry": record.get("entry", ""), "action": "rollback",
                               "rollback_of": history_id, "backup_path": backup})
        return DriverInstallResult(str(record.get("entry", "")), "rollback", True,
                                   f"Původní balíček znovu nainstalován ze zálohy. {output}", new_id, backup)

    def update_catalog(self, confirmed: bool = False,
                       url: str = CATALOG_UPDATE_URL) -> str:
        self._require_confirmed(confirmed, "Aktualizace katalogu ovladačů")
        if urllib.parse.urlparse(url).scheme != "https":
            raise DriverInstallError("Katalog lze aktualizovat jen přes HTTPS.")
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        target = self.cache_dir / "driver_catalog.json"
        partial = target.with_suffix(".json.part")
        if self._downloader:
            self._downloader(url, partial)
        else:
            request = urllib.request.Request(url, headers={"User-Agent": "ACID-FLASH"})
            try:
                with urllib.request.urlopen(request, timeout=60) as response:
                    data = response.read(MAX_CATALOG_BYTES + 1)
            except Exception as exc:
                raise DriverInstallError(f"Aktualizace katalogu selhala: {exc}") from exc
            if len(data) > MAX_CATALOG_BYTES:
                raise DriverInstallError("Stažený katalog je větší než povolený limit.")
            partial.write_bytes(data)
        try:
            version, entries = parse_catalog(json.loads(partial.read_text(encoding="utf-8")))
        except (ValueError, Exception) as exc:
            partial.unlink(missing_ok=True)
            raise DriverInstallError(f"Stažený katalog není platný: {exc}") from exc
        if version <= self.catalog.version:
            partial.unlink(missing_ok=True)
            return f"Katalog je aktuální (verze {self.catalog.version}, {len(self.catalog.entries)} ovladačů)."
        partial.replace(target)
        self.catalog = DriverCatalog(cached_path=target)
        return f"Katalog aktualizován na verzi {version} ({len(entries)} ovladačů)."
