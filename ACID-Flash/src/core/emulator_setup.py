"""One-click Android Emulator setup for users without an Android SDK.

Downloads Google's official SDK Command-line Tools from dl.google.com
(pinned build, SHA-256 verified), installs the emulator packages through
sdkmanager, creates an AVD and starts it. SDK licences are accepted only
when the caller passes ``accept_licenses=True`` after explicit user
confirmation in the UI. Everything installs per-user, no admin rights.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import tempfile
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Callable

from src.core.android_runtime import AndroidRuntimeError, AndroidSDKManager

# Pinned official Command-line Tools build (developer.android.com/studio,
# verified 2026-12-26). Update build, size and hash together.
CMDLINE_TOOLS_BUILD = "15859902"
CMDLINE_TOOLS_VERSION = "22.0"
CMDLINE_TOOLS_URL = (
    f"https://dl.google.com/android/repository/"
    f"commandlinetools-win-{CMDLINE_TOOLS_BUILD}_latest.zip"
)
CMDLINE_TOOLS_SIZE = 155_655_386
CMDLINE_TOOLS_SHA256 = "90ae805d20434428bffcb699c290860f19bb5f66a67e6b330067e3de801fb04a"
MAX_ARCHIVE_BYTES = 400 * 1024 * 1024
MAX_EXTRACTED_BYTES = 1024 * 1024 * 1024

DEFAULT_API_LEVEL = "37.0"  # Android 17, latest stable (verified in Google's sys-img index)
DEFAULT_IMAGE_VARIANT = "google_apis"
DEFAULT_ABI = "x86_64"
DEFAULT_AVD_NAME = "ACID-Android-37"
DEFAULT_DEVICE_PROFILE = "pixel_6"
API_CHOICES = ("37.0", "36", "35", "34")
IMAGE_VARIANTS = ("google_apis", "google_apis_playstore", "default")

_API_RE = re.compile(r"^[0-9]{2,3}(\.[0-9]{1,2})?$")

ProgressCallback = Callable[[str], None]


class EmulatorSetupError(RuntimeError):
    """Emulator setup failed validation, download or installation."""


@dataclass(frozen=True)
class EmulatorSetupResult:
    sdk_root: str
    avd_name: str
    serial: str
    steps: tuple[str, ...]

    def render_text(self) -> str:
        lines = ["ANDROID EMULATOR PŘIPRAVEN", *self.steps,
                 f"SDK: {self.sdk_root}", f"AVD: {self.avd_name}",
                 f"ADB zařízení: {self.serial}"]
        return "\n".join(lines)


def default_setup_sdk_root() -> Path:
    """Per-user SDK location used when the user has no Android SDK yet."""
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA")
        root = Path(base) if base else Path.home() / "AppData" / "Local"
    else:
        root = Path.home() / ".local" / "share"
    return root / "ACIDFlash" / "android-sdk"


def java_home_from_java_path(java_path: str | Path | None) -> Path | None:
    """Derive JAVA_HOME from a java executable path (…/bin/java.exe)."""
    if not java_path:
        return None
    path = Path(java_path).expanduser()
    if path.is_file() and path.parent.name.casefold() == "bin" and path.parent.parent.is_dir():
        return path.parent.parent
    return None


class EmulatorSetup:
    """Install SDK + emulator + system image + AVD, then start the AVD."""

    def __init__(
        self,
        sdk_root: str | Path | None = None,
        java_path: str | Path | None = None,
        progress: ProgressCallback | None = None,
        downloader: Callable[[str, Path, ProgressCallback], None] | None = None,
    ) -> None:
        self.sdk_root = Path(sdk_root).expanduser() if sdk_root else default_setup_sdk_root()
        self.java_home = java_home_from_java_path(java_path)
        self._progress = progress or (lambda _message: None)
        self._downloader = downloader or self._download

    # -- planning ---------------------------------------------------------
    @staticmethod
    def packages_for(api_level: str, image_variant: str = DEFAULT_IMAGE_VARIANT,
                     abi: str = DEFAULT_ABI) -> list[str]:
        api = str(api_level).strip()
        if not _API_RE.fullmatch(api):
            raise EmulatorSetupError(f"Neplatná API úroveň: {api_level!r} (například 37.0 nebo 36).")
        if image_variant not in IMAGE_VARIANTS:
            raise EmulatorSetupError(f"Nepodporovaná varianta system image: {image_variant!r}.")
        if abi not in {"x86_64", "arm64-v8a"}:
            raise EmulatorSetupError(f"Nepodporovaná architektura: {abi!r}.")
        return [
            "platform-tools",
            "emulator",
            f"platforms;android-{api}",
            f"system-images;android-{api};{image_variant};{abi}",
        ]

    def manager(self) -> AndroidSDKManager:
        return AndroidSDKManager(self.sdk_root, java_home=self.java_home)

    def missing_pieces(self, api_level: str = DEFAULT_API_LEVEL,
                       image_variant: str = DEFAULT_IMAGE_VARIANT,
                       abi: str = DEFAULT_ABI,
                       avd_name: str = DEFAULT_AVD_NAME) -> list[str]:
        """Human-readable list of what setup still has to install/create."""
        manager = self.manager()
        status = manager.status()
        missing: list[str] = []
        if not status.sdkmanager_path:
            missing.append("Android SDK Command-line Tools (stažení ~156 MB z dl.google.com)")
        if not status.adb_path:
            missing.append("platform-tools (ADB/Fastboot)")
        if not status.emulator_path:
            missing.append("Android Emulator")
        image = f"android-{api_level}/{image_variant}/{abi}"
        if image not in status.installed_system_images:
            missing.append(f"systémový image {image} (stažení ~1 GB)")
        if status.emulator_path:
            try:
                if avd_name not in manager.list_avds():
                    missing.append(f"virtuální zařízení {avd_name}")
            except AndroidRuntimeError:
                missing.append(f"virtuální zařízení {avd_name}")
        else:
            missing.append(f"virtuální zařízení {avd_name}")
        return missing

    # -- cmdline-tools bootstrap ------------------------------------------
    def _download(self, url: str, destination: Path, progress: ProgressCallback) -> None:
        request = urllib.request.Request(url, headers={"User-Agent": "ACID-FLASH"})
        downloaded = 0
        last_percent = -10
        with urllib.request.urlopen(request, timeout=120) as response, \
                destination.open("wb") as out:
            if response.geturl().split("/")[2] != "dl.google.com":
                raise EmulatorSetupError("Stažení bylo přesměrováno mimo dl.google.com, ruším.")
            while True:
                chunk = response.read(1024 * 256)
                if not chunk:
                    break
                downloaded += len(chunk)
                if downloaded > MAX_ARCHIVE_BYTES:
                    raise EmulatorSetupError("Stahovaný archiv překročil povolenou velikost.")
                out.write(chunk)
                percent = downloaded * 100 // CMDLINE_TOOLS_SIZE
                if percent >= last_percent + 10:
                    last_percent = percent
                    progress(f"Stahuji Command-line Tools… {percent} % "
                             f"({downloaded // (1024 * 1024)} / {CMDLINE_TOOLS_SIZE // (1024 * 1024)} MB)")

    @staticmethod
    def _sha256(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    @staticmethod
    def _safe_extract(archive_path: Path, staging: Path) -> Path:
        """Extract the cmdline-tools ZIP, rejecting traversal/special files."""
        total = 0
        with zipfile.ZipFile(archive_path) as archive:
            for info in archive.infolist():
                if info.is_dir():
                    continue
                pure = PurePosixPath(info.filename.replace("\\", "/"))
                if pure.is_absolute() or ".." in pure.parts or any(":" in p for p in pure.parts):
                    raise EmulatorSetupError(f"Archiv obsahuje nebezpečnou cestu: {info.filename}")
                if not pure.parts or pure.parts[0] != "cmdline-tools" or len(pure.parts) < 2:
                    continue
                unix_mode = (info.external_attr >> 16) & 0xFFFF
                if unix_mode and (unix_mode & 0o170000) not in (0, 0o100000, 0o040000):
                    raise EmulatorSetupError(f"Archiv obsahuje nepovolený speciální soubor: {info.filename}")
                total += info.file_size
                if total > MAX_EXTRACTED_BYTES:
                    raise EmulatorSetupError("Rozbalený archiv překračuje povolenou velikost.")
                destination = staging.joinpath(*pure.parts[1:])
                destination.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info, "r") as source, destination.open("wb") as target:
                    shutil.copyfileobj(source, target)
        if not (staging / "bin" / "sdkmanager.bat").is_file():
            raise EmulatorSetupError("Stažený archiv neobsahuje sdkmanager, instalace zrušena.")
        return staging

    def ensure_cmdline_tools(self) -> str:
        """Download and install cmdline-tools/latest if sdkmanager is missing."""
        if self.manager().status().sdkmanager_path:
            return "Command-line Tools už jsou nainstalované."
        self.sdk_root.mkdir(parents=True, exist_ok=True)
        self._progress(
            f"Stahuji oficiální Android SDK Command-line Tools {CMDLINE_TOOLS_VERSION} "
            f"z dl.google.com (~156 MB)…")
        with tempfile.TemporaryDirectory(prefix="acid-cmdline-", dir=self.sdk_root.parent) as temp:
            temp_root = Path(temp)
            archive_path = temp_root / "commandlinetools.zip"
            try:
                self._downloader(CMDLINE_TOOLS_URL, archive_path, self._progress)
            except EmulatorSetupError:
                raise
            except OSError as exc:
                raise EmulatorSetupError(f"Stažení Command-line Tools selhalo: {exc}") from exc
            if archive_path.stat().st_size != CMDLINE_TOOLS_SIZE or \
                    self._sha256(archive_path) != CMDLINE_TOOLS_SHA256:
                raise EmulatorSetupError(
                    "Stažený archiv neodpovídá očekávané velikosti/SHA-256, instalace zrušena.")
            self._progress("Checksum ověřen, rozbaluji Command-line Tools…")
            staging = self._safe_extract(archive_path, temp_root / "staging")
            latest = self.sdk_root / "cmdline-tools" / "latest"
            latest.parent.mkdir(parents=True, exist_ok=True)
            if latest.exists():
                backup = latest.with_name("latest.previous")
                suffix = 1
                while backup.exists():
                    suffix += 1
                    backup = latest.with_name(f"latest.previous-{suffix}")
                latest.rename(backup)
            shutil.move(str(staging), str(latest))
        if not self.manager().status().sdkmanager_path:
            raise EmulatorSetupError("sdkmanager se po instalaci nenašel, zkontroluj složku SDK.")
        return f"Command-line Tools {CMDLINE_TOOLS_VERSION} nainstalovány do {self.sdk_root}."

    # -- full wizard --------------------------------------------------------
    def run(
        self,
        accept_licenses: bool = False,
        api_level: str = DEFAULT_API_LEVEL,
        image_variant: str = DEFAULT_IMAGE_VARIANT,
        abi: str = DEFAULT_ABI,
        avd_name: str = DEFAULT_AVD_NAME,
        device_profile: str = DEFAULT_DEVICE_PROFILE,
        start: bool = True,
        boot_timeout: int = 600,
    ) -> EmulatorSetupResult:
        if not accept_licenses:
            raise EmulatorSetupError(
                "Instalace byla zastavena: nejprve v průvodci potvrď přijetí licencí Android SDK.")
        packages = self.packages_for(api_level, image_variant, abi)
        steps: list[str] = []

        steps.append(self.ensure_cmdline_tools())
        manager = self.manager()

        self._progress("Instaluji SDK balíčky přes sdkmanager (emulátor + systémový image, ~1+ GB)…")
        try:
            manager.install_packages(packages, accept_licenses=True, timeout=3600)
        except AndroidRuntimeError as exc:
            raise EmulatorSetupError(f"Instalace SDK balíčků selhala:\n{exc}") from exc
        steps.append(f"SDK balíčky nainstalovány: {', '.join(packages)}")

        if avd_name in manager.list_avds():
            steps.append(f"Virtuální zařízení {avd_name} už existuje.")
        else:
            self._progress(f"Vytvářím virtuální zařízení {avd_name}…")
            try:
                manager.create_avd(avd_name, api_level, image_variant, device_profile, abi=abi)
            except AndroidRuntimeError as exc:
                raise EmulatorSetupError(f"Vytvoření AVD selhalo:\n{exc}") from exc
            steps.append(f"Virtuální zařízení {avd_name} vytvořeno (API {api_level}, {image_variant}, {abi}).")

        serial = ""
        if start:
            self._progress("Spouštím emulátor a čekám na nabootování Androidu…")
            try:
                manager.start_emulator(avd_name)
                serial = manager.wait_for_emulator(timeout=boot_timeout)
            except AndroidRuntimeError as exc:
                raise EmulatorSetupError(
                    f"Emulátor se nepodařilo spustit:\n{exc}\n"
                    "Zkontroluj zapnutou virtualizaci v BIOS/UEFI a Windows Hypervisor Platform.") from exc
            steps.append(f"Emulátor běží a Android nabootoval: {serial}")
        return EmulatorSetupResult(str(self.sdk_root), avd_name, serial, tuple(steps))
