"""Device side of the boot-animation branch for ACID FLASH.

Detection is read-only. Installing a new animation never overwrites or deletes
anything on a system partition: the animation is delivered as a systemless
root module (``id=acid_flash_bootanim``) through
:class:`~src.core.root_platform_manager.RootPlatformManager`, so removing or
disabling that module restores the original animation. Before any install the
original file is backed up locally (fail-closed: no backup, no install).

Samsung devices use the proprietary ``bootsamsung.qmg`` format and ignore
``bootanimation.zip``; a ZIP without a matching loop file risks a bootloop
there, so ZIP installation is refused there. Package 3 adds three opt-in
modes on top of the plain systemless module:

* :meth:`BootAnimationDeviceManager.install_bind_mount` -- for OEM paths a
  module overlay cannot reach (``/my_product``, ``/prism``, ``/optics``,
  ``/oem`` ...): the animation lives in ``/data/adb/acid_flash_bootanim/``
  and a ``post-fs-data.sh`` bind-mounts it over the original at boot.
* :meth:`BootAnimationDeviceManager.install_direct_expert` -- expert-only
  direct write onto the partition, typed confirmation, writability probe,
  hash verification and rollback from the mandatory backup.
* :meth:`BootAnimationDeviceManager.install_samsung_qmg` -- expert-only
  Samsung QMG pair delivered systemlessly as ``system/media/*.qmg``.

All device operations are serial-scoped, use an injectable runner (argv list
-> CompletedProcess-like) like the other core modules, and carry timeouts.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import zipfile
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from src.core.root_platform_manager import RootPlatformManager, RootPlatformManagerError

MODULE_ID = "acid_flash_bootanim"
MODULE_PATH = f"/data/adb/modules/{MODULE_ID}"
# Bind-mount payload lives outside the module so remove() can clean it up
# explicitly and a failed module install never clobbers a working payload.
BIND_DATA_DIR = "/data/adb/acid_flash_bootanim"
BIND_DATA_FILE = f"{BIND_DATA_DIR}/bootanimation.zip"
# Partitions a Magisk/KernelSU/APatch overlay can normally reach. Anything
# else (OEM partitions) may need the bind-mount mode instead.
OVERLAY_PREFIXES: tuple[str, ...] = (
    "/system/", "/product/", "/vendor/", "/system_ext/",
)
DIRECT_TYPED_CONFIRMATION = "ZAPSAT"
QMG_TYPED_CONFIRMATION = "QMG"
BIND_MOUNT_WARNINGS: tuple[str, ...] = (
    "Bind mount závisí na post-fs-data skriptu root správce (Magisk/"
    "KernelSU/APatch); když se skript nespustí včas nebo vůbec, naběhne "
    "původní animace.",
    "Na některých OEM firmwarích bind mount nemusí fungovat (jiný mount "
    "namespace, SELinux politika nebo časování startu bootanimation).",
    "Obnova: odebrat modul " + MODULE_ID + " (remove uklidí i data v " +
    BIND_DATA_DIR + ") a restartovat.",
)
DIRECT_EXPERT_WARNINGS: tuple[str, ...] = (
    "EXPERTNÍ přímý zápis přepisuje soubor přímo na systémovém oddílu; "
    "nejde o systemless změnu.",
    "OTA aktualizace může po přímém zápisu selhat, změnu přepsat, nebo "
    "vyžadovat obnovu původního oddílu.",
    "Verified boot / dm-verity může upravený oddíl odmítnout a zařízení "
    "nemusí nabootovat (riziko bricku / bootloopu).",
    "Před zápisem je povinná záloha původní animace; při selhání se "
    "provádí rollback ze zálohy, ale ani ten není zaručený.",
)
SAMSUNG_QMG_WARNINGS: tuple[str, ...] = (
    "EXPERTNÍ režim: instalace Samsung QMG animace není ověřená na "
    "reálném zařízení.",
    "Vadný nebo nekompatibilní bootsamsung.qmg / bootsamsungloop.qmg "
    "může způsobit bootloop; chybějící loop soubor je obzvlášť rizikový.",
    "Záloha obou původních QMG souborů je povinná; obnova = odebrat "
    "modul " + MODULE_ID + " a restartovat.",
)

# Priority order in which Android looks for bootanimation.zip (AOSP
# BootAnimation.cpp), including the dark-mode variants and the
# OnePlus/Oppo /my_product location.
ZIP_CANDIDATES: tuple[str, ...] = (
    "/apex/com.android.bootanimation/etc/bootanimation.zip",
    "/apex/com.android.bootanimation/etc/bootanimation-dark.zip",
    "/product/media/bootanimation.zip",
    "/product/media/bootanimation-dark.zip",
    "/my_product/media/bootanimation.zip",
    "/my_product/media/bootanimation-dark.zip",
    "/oem/media/bootanimation.zip",
    "/oem/media/bootanimation-dark.zip",
    "/vendor/media/bootanimation.zip",
    "/system_ext/media/bootanimation.zip",
    "/prism/media/bootanimation.zip",
    "/optics/media/bootanimation.zip",
    "/system/media/bootanimation.zip",
    "/system/media/bootanimation-dark.zip",
)
# Samsung proprietary animation files (ZIP is ignored on those devices).
QMG_CANDIDATES: tuple[str, ...] = (
    "/system/media/bootsamsung.qmg",
    "/system/media/bootsamsungloop.qmg",
    "/product/media/bootsamsung.qmg",
    "/product/media/bootsamsungloop.qmg",
)

_XIAOMI_BRANDS = {"xiaomi", "redmi", "poco"}
_PROVIDERS = ("magisk", "kernelsu", "apatch")
_SERIAL_RE = re.compile(r"[A-Za-z0-9._:-]{1,128}\Z")
_SIZE_RE = re.compile(r"(\d{2,5})x(\d{2,5})")
_SELINUX_RE = re.compile(r"[A-Za-z0-9_]+:[A-Za-z0-9_]+:[A-Za-z0-9_]+:s\d+(?::c\d+(?:,c\d+)*)?\Z")
_SHA256_RE = re.compile(r"[0-9a-fA-F]{64}\Z")
_MAX_DESC_BYTES = 64 * 1024
_MAX_LOGCAT_LINES = 50
_REMOTE_PATH_RE = re.compile(r"/[A-Za-z0-9._/-]+\Z")
_DYNAMIC_MOUNTPOINTS = {"/system", "/product", "/vendor", "/system_ext", "/odm"}


class BootAnimationDeviceError(RuntimeError):
    """Boot-animation detection, backup, install or verification error."""


@dataclass(frozen=True)
class BootAnimFile:
    """One existing animation file found on the device."""

    path: str
    format: str  # "zip" | "samsung_qmg"
    size_bytes: int | None = None
    permissions: str = ""
    selinux_context: str = ""
    is_dark: bool = False


@dataclass(frozen=True)
class BootAnimDeviceState:
    """Everything the UI / generator needs to know about one device."""

    serial: str
    model: str = ""
    manufacturer: str = ""
    brand: str = ""
    codename: str = ""
    android_version: str = ""
    sdk_int: int | None = None
    soc: str = ""
    # Effective display size (Override wins over Physical when present).
    width: int = 0
    height: int = 0
    physical_width: int = 0
    physical_height: int = 0
    override_width: int = 0
    override_height: int = 0
    density_dpi: int = 0
    physical_density_dpi: int = 0
    override_density_dpi: int = 0
    ram_total_kb: int = 0
    ram_gb: float = 0.0
    root_available: bool = False
    root_providers: tuple[str, ...] = ()
    # Highest-priority existing animation (ZIP preferred unless Samsung QMG).
    existing_path: str = ""
    existing_format: str = "none"  # "zip" | "samsung_qmg" | "none"
    existing_size_bytes: int | None = None
    existing_permissions: str = ""
    existing_selinux_context: str = ""
    existing_is_dark: bool = False
    found_candidates: tuple[BootAnimFile, ...] = ()
    samsung_qmg_path: str = ""
    is_xiaomi: bool = False
    our_module_installed: bool = False
    # "enabled" | "disabled" | "remove_pending" | "not_installed" | "unknown"
    our_module_state: str = "unknown"
    warnings: tuple[str, ...] = ()

    @property
    def is_samsung(self) -> bool:
        return self.manufacturer.casefold() == "samsung" or self.brand.casefold() == "samsung"

    @property
    def is_samsung_qmg(self) -> bool:
        """True when the device plays the proprietary QMG animation."""
        return self.existing_format == "samsung_qmg" or bool(
            self.samsung_qmg_path and self.is_samsung
        )

    @property
    def can_install_module(self) -> bool:
        return bool(self.root_providers) and not self.is_samsung_qmg


@dataclass(frozen=True)
class DeviceDisplayProfile:
    """Display/hardware profile handed to the animation generator.

    Mirrors ``boot_animation.DeviceProfile`` from the core module; use
    :meth:`to_core_kwargs` to build it without importing that module here.
    """

    width: int
    height: int
    ram_gb: float = 0.0
    soc: str = ""
    manufacturer: str = ""
    model: str = ""
    density_dpi: int = 0
    codename: str = ""
    android_version: str = ""

    def to_core_kwargs(self) -> dict:
        """Keyword arguments for ``boot_animation.DeviceProfile(**kwargs)``."""
        return {
            "width": self.width,
            "height": self.height,
            "ram_gb": self.ram_gb,
            "soc": self.soc,
            "manufacturer": self.manufacturer,
            "model": self.model,
        }


@dataclass(frozen=True)
class BootAnimBackup:
    serial: str
    existed: bool
    original_path: str
    format: str
    local_file: str | None
    metadata_path: str
    sha256: str = ""
    size_bytes: int | None = None
    desc_txt: str | None = None
    created_at: str = ""


@dataclass(frozen=True)
class BootAnimInstallResult:
    serial: str
    provider_id: str
    module_id: str
    backup: BootAnimBackup
    message: str
    reboot_required: bool = True
    # "module" | "bind_mount" | "direct_expert" | "samsung_qmg"
    mode: str = "module"
    target_path: str = ""
    warnings: tuple[str, ...] = ()
    # All backups taken (QMG backs up the pair); ``backup`` is the first.
    backups: tuple[BootAnimBackup, ...] = ()


@dataclass(frozen=True)
class BootAnimRemoveResult:
    serial: str
    provider_id: str
    action: str  # "uninstall" | "disable"
    message: str
    reboot_required: bool = True
    cleaned_bind_data: bool = False
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class BootAnimVerifyResult:
    serial: str
    boot_completed: bool
    target_path: str = ""
    file_exists: bool = False
    file_sha256: str = ""
    expected_sha256: str = ""
    hash_matches: bool | None = None
    logcat_lines: tuple[str, ...] = ()
    ok: bool = False
    message: str = ""


# --------------------------------------------------------------------------- #
# Pure parsers (unit-testable without a device)
# --------------------------------------------------------------------------- #
def parse_wm_size(text: str) -> dict[str, tuple[int, int] | None]:
    """Parse ``wm size`` output into physical / override / effective sizes."""
    physical: tuple[int, int] | None = None
    override: tuple[int, int] | None = None
    for line in (text or "").splitlines():
        match = _SIZE_RE.search(line)
        if not match:
            continue
        size = (int(match.group(1)), int(match.group(2)))
        lowered = line.casefold()
        if "override" in lowered:
            override = size
        elif "physical" in lowered or physical is None:
            physical = size
    return {"physical": physical, "override": override, "effective": override or physical}


def parse_wm_density(text: str) -> dict[str, int | None]:
    """Parse ``wm density`` output into physical / override / effective DPI."""
    physical: int | None = None
    override: int | None = None
    for line in (text or "").splitlines():
        match = re.search(r"(\d{2,4})\s*$", line.strip())
        if not match:
            continue
        value = int(match.group(1))
        lowered = line.casefold()
        if "override" in lowered:
            override = value
        elif "physical" in lowered or physical is None:
            physical = value
    return {"physical": physical, "override": override, "effective": override or physical}


def parse_meminfo_ram_kb(text: str) -> int:
    """Return MemTotal from ``/proc/meminfo`` in KiB (0 when unknown)."""
    match = re.search(r"^MemTotal:\s*(\d+)\s*kB", text or "", re.MULTILINE)
    return int(match.group(1)) if match else 0


def parse_ls_lz(text: str, path: str) -> BootAnimFile | None:
    """Parse one ``ls -lZ <path>`` line; None when the file does not exist."""
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or path not in line:
            continue
        tokens = line.split()
        if len(tokens) < 5 or not re.fullmatch(r"[-dlbcps][rwxstST-]{9}[.+@]?", tokens[0]):
            continue
        permissions = tokens[0]
        context = next((t for t in tokens if _SELINUX_RE.fullmatch(t)), "")
        size: int | None = None
        if context:
            index = tokens.index(context)
            if index + 1 < len(tokens) and tokens[index + 1].isdigit():
                size = int(tokens[index + 1])
        if size is None:
            # Fallback: the numeric token right before the date (YYYY-MM-DD).
            for index, token in enumerate(tokens):
                if re.fullmatch(r"\d{4}-\d{2}-\d{2}", token) and index > 0 and tokens[index - 1].isdigit():
                    size = int(tokens[index - 1])
                    break
        fmt = "samsung_qmg" if path.endswith(".qmg") else "zip"
        return BootAnimFile(
            path=path, format=fmt, size_bytes=size, permissions=permissions,
            selinux_context=context, is_dark=path.endswith("-dark.zip"),
        )
    return None


def parse_getprop(text: str) -> dict[str, str]:
    """Parse full ``getprop`` output (``[key]: [value]`` lines)."""
    props: dict[str, str] = {}
    for line in (text or "").splitlines():
        line = line.strip()
        if line.startswith("[") and "]: [" in line:
            key, value = line[1:].split("]: [", 1)
            props[key.strip()] = value.rstrip("]").strip()
    return props


def profile_for_ideal_params(state: BootAnimDeviceState) -> DeviceDisplayProfile:
    """Build the generator profile (ideal resolution/FPS inputs) from state."""
    return DeviceDisplayProfile(
        width=state.width,
        height=state.height,
        ram_gb=state.ram_gb,
        soc=state.soc,
        manufacturer=state.manufacturer,
        model=state.model,
        density_dpi=state.density_dpi,
        codename=state.codename,
        android_version=state.android_version,
    )


@dataclass(frozen=True)
class MountEntry:
    """One parsed line of ``mount`` / ``/proc/mounts`` output."""

    source: str
    mountpoint: str
    fstype: str = ""
    options: tuple[str, ...] = ()

    @property
    def read_only(self) -> bool:
        return "ro" in self.options

    @property
    def read_write(self) -> bool:
        return "rw" in self.options

    @property
    def is_dynamic(self) -> bool:
        """Dynamic (super) partition devices live under /dev/block/mapper."""
        return "/dev/block/mapper/" in self.source


def parse_mounts(text: str) -> tuple[MountEntry, ...]:
    """Parse both ``mount`` flavours:

    ``/dev/block/x on /system type ext4 (ro,seclabel,...)`` and
    ``/dev/block/x /system ext4 ro,seclabel,... 0 0`` (/proc/mounts).
    """
    entries: list[MountEntry] = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        match = re.match(r"(\S+) on (\S+) type (\S+) \(([^)]*)\)", line)
        if match:
            entries.append(MountEntry(
                source=match.group(1), mountpoint=match.group(2),
                fstype=match.group(3),
                options=tuple(o for o in match.group(4).split(",") if o),
            ))
            continue
        parts = line.split()
        if len(parts) >= 4 and parts[1].startswith("/"):
            entries.append(MountEntry(
                source=parts[0], mountpoint=parts[1], fstype=parts[2],
                options=tuple(o for o in parts[3].split(",") if o),
            ))
    return tuple(entries)


def find_mount_for_path(entries, path: str) -> MountEntry | None:
    """Longest-mountpoint-prefix entry covering *path* (None if unknown)."""
    best: MountEntry | None = None
    for entry in entries or ():
        mountpoint = entry.mountpoint.rstrip("/") or "/"
        if path == mountpoint or path.startswith(mountpoint.rstrip("/") + "/"):
            if best is None or len(mountpoint) > len(best.mountpoint):
                best = entry
    return best


def needs_bind_mount(target_path: str) -> bool:
    """True when a module overlay probably cannot reach *target_path*.

    Covers OEM locations such as ``/my_product``, ``/prism``, ``/optics``
    and ``/oem``; ``/system``, ``/product``, ``/vendor`` and
    ``/system_ext`` are overlayable by Magisk/KernelSU/APatch.
    """
    path = str(target_path or "")
    return bool(path) and not path.startswith(OVERLAY_PREFIXES)


def _safe_remote_path(path: str) -> str:
    value = str(path or "").strip()
    if (not _REMOTE_PATH_RE.fullmatch(value) or ".." in value.split("/")
            or "//" in value):
        raise BootAnimationDeviceError(f"Neplatná cesta na zařízení: {path!r}")
    return value


def build_bind_mount_script(target_path: str, selinux_context: str = "") -> str:
    """post-fs-data.sh that bind-mounts our payload over *target_path*.

    Best-effort by design: it must never block or break boot, so every
    step is guarded and the script always exits 0. The payload gets
    chmod 0644 and the SELinux context of the target file (read at
    runtime, falling back to the context captured during detection).
    ``nsenter -t 1 -m`` enters init's mount namespace, where the
    bootanimation service actually looks; plain ``mount --bind`` is the
    fallback. Whether this wins the race against bootanimation start
    depends on the OEM firmware -- see BIND_MOUNT_WARNINGS.
    """
    target = _safe_remote_path(target_path)
    context = selinux_context if _SELINUX_RE.fullmatch(selinux_context or "") else ""
    return (
        "#!/system/bin/sh\n"
        "# ACID FLASH boot animace: bind mount pres OEM cestu.\n"
        "# Best-effort: nikdy nesmi zablokovat boot.\n"
        f'SRC="{BIND_DATA_FILE}"\n'
        f'DST="{target}"\n'
        f'LOG="{BIND_DATA_DIR}/bind-mount.log"\n'
        '[ -f "$SRC" ] || exit 0\n'
        '[ -e "$DST" ] || exit 0\n'
        'chmod 0644 "$SRC" 2>/dev/null\n'
        'CTX="$(stat -c %C "$DST" 2>/dev/null)"\n'
        f'[ -n "$CTX" ] && [ "$CTX" != "?" ] || CTX="{context}"\n'
        '[ -n "$CTX" ] && chcon "$CTX" "$SRC" 2>/dev/null\n'
        'if command -v nsenter >/dev/null 2>&1; then\n'
        '  nsenter -t 1 -m mount --bind "$SRC" "$DST" 2>>"$LOG" '
        '|| mount --bind "$SRC" "$DST" 2>>"$LOG"\n'
        "else\n"
        '  mount --bind "$SRC" "$DST" 2>>"$LOG"\n'
        "fi\n"
        "exit 0\n"
    )


def _mode_from_permissions(permissions: str) -> str:
    """'-rw-r--r--' -> '0644' (fallback 0644 for anything unparseable)."""
    text = str(permissions or "")
    if len(text) < 10:
        return "0644"
    value = 0
    for index, bit in enumerate((0o400, 0o200, 0o100, 0o040, 0o020, 0o010,
                                 0o004, 0o002, 0o001)):
        if text[1 + index] in "rwxstST":
            value |= bit
    return f"{value:04o}" if value else "0644"



class BootAnimationDeviceManager:
    """Detect, back up, install (systemless), remove and verify animations."""

    def __init__(
        self,
        adb_path: str | None = None,
        runner: Callable | None = None,
        backup_dir: str | Path | None = None,
        root_manager=None,
    ) -> None:
        self._custom_runner = runner is not None
        self._runner = runner or subprocess.run
        found = shutil.which("adb") if not adb_path else None
        self.adb_path = adb_path or found or "adb"
        self._adb_missing = not adb_path and not found and not self._custom_runner
        self.backup_dir = Path(backup_dir) if backup_dir else self._default_backup_dir()
        # Shared runner so tests / UI see one consistent command channel.
        self._root_manager = root_manager or RootPlatformManager(self.adb_path, self._runner)

    @staticmethod
    def _default_backup_dir() -> Path:
        base = os.environ.get("APPDATA") or os.environ.get("LOCALAPPDATA")
        if base:
            return Path(base) / "ACIDFlash" / "bootanim-backups"
        return Path.home() / ".local" / "share" / "ACIDFlash" / "bootanim-backups"

    # ------------------------------------------------------------------ #
    # Runner plumbing (same pattern as root_platform_manager / debloater)
    # ------------------------------------------------------------------ #
    @staticmethod
    def _serial(serial: str) -> str:
        value = str(serial or "").strip()
        if not _SERIAL_RE.fullmatch(value):
            raise BootAnimationDeviceError("Neplatné sériové číslo zařízení.")
        return value

    def _run(self, command: list[str], timeout: int = 30):
        if self._adb_missing or not command or not command[0]:
            raise BootAnimationDeviceError(
                "Není nastaven ADB z Android SDK Platform-Tools."
            )
        try:
            return self._runner(
                command, capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=timeout,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired as exc:
            raise BootAnimationDeviceError("Příkaz ADB překročil časový limit.") from exc
        except OSError as exc:
            raise BootAnimationDeviceError(f"ADB nelze spustit: {exc}") from exc

    def _adb(self, serial: str, *args: str, timeout: int = 30):
        return self._run([self.adb_path, "-s", self._serial(serial), *args], timeout)

    def _shell(self, serial: str, *args: str, timeout: int = 30):
        return self._adb(serial, "shell", *args, timeout=timeout)

    def _su(self, serial: str, command: str, timeout: int = 30):
        return self._adb(serial, "shell", "su", "-c", command, timeout=timeout)

    def _require_device(self, serial: str) -> str:
        serial = self._serial(serial)
        proc = self._adb(serial, "get-state", timeout=12)
        if proc.returncode != 0 or (proc.stdout or "").strip().casefold() != "device":
            raise BootAnimationDeviceError(
                "Zařízení není dostupné nebo není autorizováno přes ADB."
            )
        return serial

    # ------------------------------------------------------------------ #
    # Detection
    # ------------------------------------------------------------------ #
    def _scan_candidates(self, serial: str) -> tuple[BootAnimFile, ...]:
        found: list[BootAnimFile] = []
        for path in (*ZIP_CANDIDATES, *QMG_CANDIDATES):
            proc = self._shell(serial, "ls", "-lZ", path, timeout=12)
            if proc.returncode != 0:
                continue
            entry = parse_ls_lz(proc.stdout or "", path)
            if entry is not None:
                found.append(entry)
        return tuple(found)

    def _root_state(self, serial: str, warnings: list[str]):
        """Return (root_available, providers, our_module_state).

        Prefers RootPlatformManager.inspect_device; falls back to ``su id``
        so non-root / provider-less devices still produce a usable state.
        """
        try:
            report = self._root_manager.inspect_device(serial)
        except Exception as exc:  # RootPlatformManagerError or injected double
            proc = self._su(serial, "id", timeout=15)
            output = (proc.stdout or "") + (proc.stderr or "")
            root_available = proc.returncode == 0 and bool(
                re.search(r"\buid=0(?:\(|\s|$)", output)
            )
            if root_available:
                warnings.append(
                    "Root je dostupný, ale nebyl nalezen Magisk/KernelSU/APatch "
                    f"správce modulů ({exc})."
                )
                check = self._su(serial, f"test -d {shlex.quote(MODULE_PATH)}", timeout=12)
                module_state = "enabled" if check.returncode == 0 else "not_installed"
            else:
                module_state = "unknown"
            return root_available, (), module_state
        providers = tuple(p.provider_id for p in report.providers)
        module_state = "not_installed"
        for module in report.modules:
            if module.module_id == MODULE_ID:
                state_text = (module.state or "").casefold()
                if "odebrání" in state_text or "remove" in state_text:
                    module_state = "remove_pending"
                elif "vypnuto" in state_text or "disable" in state_text:
                    module_state = "disabled"
                else:
                    module_state = "enabled"
                break
        return bool(report.root_available), providers, module_state

    def detect(self, serial: str) -> BootAnimDeviceState:
        serial = self._require_device(serial)
        warnings: list[str] = []

        props_proc = self._shell(serial, "getprop", timeout=15)
        props = parse_getprop(props_proc.stdout or "") if props_proc.returncode == 0 else {}
        if not props:
            warnings.append("Nepodařilo se načíst vlastnosti zařízení (getprop).")

        size_proc = self._shell(serial, "wm", "size", timeout=12)
        sizes = parse_wm_size(size_proc.stdout or "") if size_proc.returncode == 0 else {
            "physical": None, "override": None, "effective": None}
        density_proc = self._shell(serial, "wm", "density", timeout=12)
        densities = parse_wm_density(density_proc.stdout or "") if density_proc.returncode == 0 else {
            "physical": None, "override": None, "effective": None}
        if not sizes["effective"]:
            warnings.append("Nepodařilo se zjistit rozlišení displeje (wm size).")

        mem_proc = self._shell(serial, "cat", "/proc/meminfo", timeout=12)
        ram_kb = parse_meminfo_ram_kb(mem_proc.stdout or "") if mem_proc.returncode == 0 else 0

        found = self._scan_candidates(serial)
        zip_files = [f for f in found if f.format == "zip"]
        qmg_files = [f for f in found if f.format == "samsung_qmg"]

        manufacturer = props.get("ro.product.manufacturer", "")
        brand = props.get("ro.product.brand", "")
        is_samsung = manufacturer.casefold() == "samsung" or brand.casefold() == "samsung"
        is_xiaomi = (
            manufacturer.casefold() in _XIAOMI_BRANDS or brand.casefold() in _XIAOMI_BRANDS
        )

        # Samsung plays QMG and ignores ZIP, so QMG is the effective format
        # there even if a stray ZIP also exists.
        if qmg_files and (is_samsung or not zip_files):
            existing = qmg_files[0]
        elif zip_files:
            existing = zip_files[0]
        elif qmg_files:
            existing = qmg_files[0]
        else:
            existing = None

        root_available, providers, module_state = self._root_state(serial, warnings)

        if existing is not None and existing.format == "samsung_qmg":
            warnings.append(
                "Zařízení používá proprietární Samsung animaci bootsamsung.qmg; "
                "bootanimation.zip ignoruje a instalace ZIP modulu se odmítne "
                "(chybějící loop soubor = riziko bootloopu)."
            )
        if existing is not None and existing.format == "zip" and needs_bind_mount(existing.path):
            warnings.append(
                f"Aktivní animace je na OEM cestě {existing.path}, kterou "
                "systemless overlay modulu nemusí překrýt; zvaž režim "
                "install_bind_mount (post-fs-data bind mount)."
            )
        if zip_files and zip_files[0].path.startswith("/apex/"):
            warnings.append(
                "Aktivní animace je v /apex, která má nejvyšší prioritu; "
                "systemless overlay v /product nebo /system ji nemusí přebít."
            )
        if any(f.is_dark for f in zip_files):
            warnings.append(
                "Na zařízení je i bootanimation-dark.zip; v tmavém režimu může "
                "mít přednost před běžnou variantou."
            )
        if existing is None:
            warnings.append("Na zařízení nebyla nalezena žádná stávající boot animace.")
        if not root_available:
            warnings.append(
                "Root není dostupný; systemless instalace přes modul není možná."
                + (" U Xiaomi lze animaci nasadit bez rootu přes .mtz téma."
                   if is_xiaomi else "")
            )
        elif not providers:
            warnings.append(
                "Root je dostupný, ale chybí Magisk/KernelSU/APatch správce modulů."
            )
        if len(providers) > 1:
            warnings.append(
                "Nalezeno více root správců (" + ", ".join(providers) +
                "); při instalaci je nutné jednoho výslovně vybrat."
            )
        if module_state not in {"not_installed", "unknown"}:
            warnings.append(
                f"Modul {MODULE_ID} už je na zařízení nainstalovaný (stav: {module_state}); "
                "nová instalace ho přepíše, odebrání obnoví původní animaci."
            )

        effective = sizes["effective"] or (0, 0)
        physical = sizes["physical"] or (0, 0)
        override = sizes["override"] or (0, 0)
        try:
            sdk_int = int(props.get("ro.build.version.sdk", "") or 0) or None
        except ValueError:
            sdk_int = None
        return BootAnimDeviceState(
            serial=serial,
            model=props.get("ro.product.model", ""),
            manufacturer=manufacturer,
            brand=brand,
            codename=props.get("ro.product.device", "") or props.get("ro.build.product", ""),
            android_version=props.get("ro.build.version.release", ""),
            sdk_int=sdk_int,
            soc=props.get("ro.soc.model", "") or props.get("ro.board.platform", ""),
            width=effective[0], height=effective[1],
            physical_width=physical[0], physical_height=physical[1],
            override_width=override[0], override_height=override[1],
            density_dpi=densities["effective"] or 0,
            physical_density_dpi=densities["physical"] or 0,
            override_density_dpi=densities["override"] or 0,
            ram_total_kb=ram_kb,
            ram_gb=round(ram_kb * 1024 / (1024 ** 3), 2) if ram_kb else 0.0,
            root_available=root_available,
            root_providers=providers,
            existing_path=existing.path if existing else "",
            existing_format=existing.format if existing else "none",
            existing_size_bytes=existing.size_bytes if existing else None,
            existing_permissions=existing.permissions if existing else "",
            existing_selinux_context=existing.selinux_context if existing else "",
            existing_is_dark=existing.is_dark if existing else False,
            found_candidates=found,
            samsung_qmg_path=qmg_files[0].path if qmg_files else "",
            is_xiaomi=is_xiaomi,
            our_module_installed=module_state not in {"not_installed", "unknown"},
            our_module_state=module_state,
            warnings=tuple(warnings),
        )

    def profile_for_ideal_params(self, state: BootAnimDeviceState) -> DeviceDisplayProfile:
        return profile_for_ideal_params(state)

    # ------------------------------------------------------------------ #
    # Backup of the original animation (fail-closed before install)
    # ------------------------------------------------------------------ #
    def _backup_directory(self, serial: str) -> Path:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
        safe_serial = re.sub(r"[^A-Za-z0-9._-]", "_", serial)
        directory = self.backup_dir / safe_serial / stamp
        suffix = 1
        while directory.exists():
            suffix += 1
            directory = self.backup_dir / safe_serial / f"{stamp}-{suffix}"
        directory.mkdir(parents=True)
        return directory

    @staticmethod
    def _read_desc_txt(local_file: Path) -> str | None:
        try:
            with zipfile.ZipFile(local_file) as archive:
                if "desc.txt" not in archive.namelist():
                    return None
                raw = archive.read("desc.txt")[:_MAX_DESC_BYTES]
            return raw.decode("utf-8", errors="replace")
        except (OSError, zipfile.BadZipFile, KeyError):
            return None

    def _pull_original(self, serial: str, remote: str, local: Path) -> None:
        proc = self._adb(serial, "pull", remote, str(local), timeout=300)
        if proc.returncode == 0 and local.is_file() and local.stat().st_size > 0:
            return
        # Root fallback: copy to a shell-readable staging file, pull, clean up.
        # The original file itself is never modified or deleted.
        local.unlink(missing_ok=True)
        staging = "/data/local/tmp/acid_flash_bootanim_backup" + Path(remote).suffix
        copied = self._su(
            serial,
            f"cp {shlex.quote(remote)} {shlex.quote(staging)} && chmod 644 {shlex.quote(staging)}",
            timeout=60,
        )
        if copied.returncode != 0:
            detail = ((copied.stdout or "") + (copied.stderr or "")).strip()
            raise BootAnimationDeviceError(
                "Zálohu původní animace se nepodařilo stáhnout ani přes root"
                + (f": {detail}" if detail else ".")
            )
        try:
            proc = self._adb(serial, "pull", staging, str(local), timeout=300)
            if proc.returncode != 0 or not local.is_file() or local.stat().st_size == 0:
                detail = ((proc.stdout or "") + (proc.stderr or "")).strip()
                raise BootAnimationDeviceError(
                    "Zálohu původní animace se nepodařilo stáhnout (adb pull)"
                    + (f": {detail}" if detail else ".")
                )
        finally:
            try:
                self._su(serial, f"rm -f {shlex.quote(staging)}", timeout=15)
            except BootAnimationDeviceError:
                pass

    def backup_original(self, serial: str, state: BootAnimDeviceState) -> BootAnimBackup:
        """Back up the current animation + metadata; raises on any failure."""
        serial = self._serial(serial)
        if state is None or state.serial != serial:
            raise BootAnimationDeviceError(
                "Stav zařízení neodpovídá sériovému číslu; spusť detekci znovu."
            )
        created_at = datetime.now(timezone.utc).isoformat()
        directory = self._backup_directory(serial)
        metadata_path = directory / "metadata.json"
        existed = bool(state.existing_path)
        local_file: Path | None = None
        sha256 = ""
        size_bytes: int | None = None
        desc_txt: str | None = None
        try:
            if existed:
                local_file = directory / Path(state.existing_path).name
                self._pull_original(serial, state.existing_path, local_file)
                size_bytes = local_file.stat().st_size
                if state.existing_size_bytes and size_bytes != state.existing_size_bytes:
                    raise BootAnimationDeviceError(
                        "Stažená záloha má jinou velikost než soubor na zařízení "
                        f"({size_bytes} vs {state.existing_size_bytes} B); instalace se zastavuje."
                    )
                digest = hashlib.sha256()
                with local_file.open("rb") as handle:
                    for block in iter(lambda: handle.read(1024 * 1024), b""):
                        digest.update(block)
                sha256 = digest.hexdigest()
                if state.existing_format == "zip":
                    desc_txt = self._read_desc_txt(local_file)
            metadata = {
                "serial": serial,
                "existed": existed,
                "original_path": state.existing_path,
                "format": state.existing_format,
                "size_bytes": size_bytes,
                "sha256": sha256,
                "permissions": state.existing_permissions,
                "selinux_context": state.existing_selinux_context,
                "is_dark": state.existing_is_dark,
                "desc_txt": desc_txt,
                "model": state.model,
                "manufacturer": state.manufacturer,
                "codename": state.codename,
                "android_version": state.android_version,
                "backed_up_at": created_at,
                "note": (
                    "Obnova: odebrat/zakázat modul " + MODULE_ID +
                    " a restartovat; původní soubor na zařízení se nikdy nepřepisuje."
                    if existed else
                    "Na zařízení žádná původní animace nebyla; odebrání modulu "
                    + MODULE_ID + " vrátí výchozí chování systému."
                ),
            }
            metadata_path.write_text(
                json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except BootAnimationDeviceError:
            if local_file is not None:
                local_file.unlink(missing_ok=True)
            raise
        except OSError as exc:
            if local_file is not None:
                local_file.unlink(missing_ok=True)
            raise BootAnimationDeviceError(f"Zálohu nelze uložit: {exc}") from exc
        return BootAnimBackup(
            serial=serial, existed=existed, original_path=state.existing_path,
            format=state.existing_format,
            local_file=str(local_file) if local_file else None,
            metadata_path=str(metadata_path), sha256=sha256,
            size_bytes=size_bytes, desc_txt=desc_txt, created_at=created_at,
        )

    # ------------------------------------------------------------------ #
    # Install / remove (systemless module only, never touches /system)
    # ------------------------------------------------------------------ #
    @staticmethod
    def _module_zip_id(module_zip: str | Path) -> str:
        path = Path(module_zip).expanduser()
        if not path.is_file():
            raise BootAnimationDeviceError(f"Modul ZIP neexistuje: {path}")
        try:
            with zipfile.ZipFile(path) as archive:
                if "module.prop" not in archive.namelist():
                    raise BootAnimationDeviceError(
                        "Modul ZIP neobsahuje module.prop; není to root modul."
                    )
                raw = archive.read("module.prop")[:32 * 1024].decode(
                    "utf-8", errors="replace")
        except zipfile.BadZipFile as exc:
            raise BootAnimationDeviceError("Modul ZIP není platný ZIP archiv.") from exc
        for line in raw.splitlines():
            if line.strip().startswith("id="):
                return line.split("=", 1)[1].strip()
        raise BootAnimationDeviceError("module.prop neobsahuje id modulu.")

    def _choose_provider(
        self, state: BootAnimDeviceState, provider_id: str | None
    ) -> str:
        if provider_id:
            provider = str(provider_id).strip().casefold()
            if provider not in _PROVIDERS:
                raise BootAnimationDeviceError(
                    "Vyber podporovaný root správce: Magisk, KernelSU nebo APatch."
                )
            if state.root_providers and provider not in state.root_providers:
                raise BootAnimationDeviceError(
                    f"Správce {provider} nebyl na zařízení nalezen "
                    f"(nalezeno: {', '.join(state.root_providers)})."
                )
            return provider
        if len(state.root_providers) == 1:
            return state.root_providers[0]
        if len(state.root_providers) > 1:
            raise BootAnimationDeviceError(
                "Na zařízení je více root správců (" +
                ", ".join(state.root_providers) +
                "); vyber přesně jednoho (provider_id)."
            )
        guidance = (
            "Instalace vyžaduje root s Magisk, KernelSU nebo APatch správcem "
            "modulů; bez něj nelze animaci nasadit systemless. "
        )
        if state.is_xiaomi:
            guidance += (
                "U Xiaomi lze animaci bez rootu nasadit přes .mtz téma "
                "(exportuj .mtz a použij ho v aplikaci Témata), "
            )
        guidance += (
            "případně exportuj modul ZIP a nainstaluj ho ručně až po rootnutí. "
            "Přímé přepisování /system se záměrně neprovádí."
        )
        raise BootAnimationDeviceError(guidance)

    def install(
        self,
        serial: str,
        module_zip: str | Path,
        state: BootAnimDeviceState,
        confirmed: bool = False,
        provider_id: str | None = None,
    ) -> BootAnimInstallResult:
        """Back up the original, then install the systemless module.

        Requires explicit ``confirmed=True`` (UI confirmation). Refuses
        Samsung QMG devices and devices without a root module provider.
        """
        if confirmed is not True:
            raise BootAnimationDeviceError(
                "Instalace boot animace vyžaduje výslovné potvrzení uživatele."
            )
        serial = self._serial(serial)
        if state is None or state.serial != serial:
            raise BootAnimationDeviceError(
                "Stav zařízení neodpovídá sériovému číslu; spusť detekci znovu."
            )
        if state.is_samsung_qmg:
            raise BootAnimationDeviceError(
                "Samsung zařízení používá proprietární animaci bootsamsung.qmg "
                f"({state.samsung_qmg_path or state.existing_path}) a "
                "bootanimation.zip ignoruje. Nasazení ZIP modulu by animaci "
                "nezměnilo a chybějící loop soubor hrozí bootloopem, proto se "
                "instalace odmítá. Původní animace zůstává nedotčená."
            )
        provider = self._choose_provider(state, provider_id)
        module_id = self._module_zip_id(module_zip)
        if module_id != MODULE_ID:
            raise BootAnimationDeviceError(
                f"Modul ZIP má id={module_id!r}, očekává se {MODULE_ID!r}; "
                "přes větev boot animací se instaluje jen vlastní modul."
            )
        # Fail-closed: a failed backup aborts before the module is touched.
        backup = self.backup_original(serial, state)
        try:
            output = self._root_manager.install_module(
                serial, provider, module_zip, confirmed=True
            )
        except RootPlatformManagerError as exc:
            raise BootAnimationDeviceError(str(exc)) from exc
        message = (
            f"Boot animace byla nainstalována systemless jako modul {MODULE_ID} "
            f"přes {provider}. Restartuj zařízení, aby se projevila. "
            f"Záloha původní animace: {backup.metadata_path}. "
            "Obnova: modul odeber nebo zakaž a restartuj."
        )
        if output:
            message += "\n" + str(output)
        return BootAnimInstallResult(
            serial=serial, provider_id=provider, module_id=MODULE_ID,
            backup=backup, message=message, reboot_required=True,
            mode="module", target_path=state.existing_path,
            backups=(backup,),
        )

    def remove(
        self, serial: str, provider: str | None = None, action: str = "uninstall",
        cleanup_bind_data: bool = True,
    ) -> BootAnimRemoveResult:
        """Remove (or disable) our module, restoring the original animation.

        Uninstall also cleans the bind-mount payload directory
        (``/data/adb/acid_flash_bootanim``) so the bind-mount variant
        leaves nothing behind; disable keeps the data so re-enabling the
        module works. If the module is already gone but bind data
        remains, the data is still cleaned and that is reported instead
        of failing.
        """
        serial = self._serial(serial)
        provider_id = str(provider or "").strip().casefold()
        if provider_id not in _PROVIDERS:
            raise BootAnimationDeviceError(
                "Vyber podporovaný root správce: Magisk, KernelSU nebo APatch."
            )
        action = str(action or "").strip().casefold()
        if action not in {"uninstall", "disable"}:
            raise BootAnimationDeviceError("Akce musí být 'uninstall' nebo 'disable'.")
        output = ""
        module_error: BootAnimationDeviceError | None = None
        try:
            if action == "uninstall":
                output = self._root_manager.request_module_uninstall(
                    serial, provider_id, MODULE_ID)
            else:
                output = self._root_manager.set_module_enabled(
                    serial, provider_id, MODULE_ID, False)
        except RootPlatformManagerError as exc:
            module_error = BootAnimationDeviceError(str(exc))

        cleaned = False
        warnings: list[str] = []
        # Clean bind data only when the module removal went through (or
        # the module is already gone); on other errors leave everything
        # as it was so a still-installed module keeps working.
        if action == "uninstall" and cleanup_bind_data and (
                module_error is None or "neexistuje" in str(module_error)):
            try:
                proc = self._su(
                    serial, f"rm -rf {shlex.quote(BIND_DATA_DIR)}", timeout=30)
                cleaned = proc.returncode == 0
            except BootAnimationDeviceError:
                cleaned = False
            if not cleaned:
                warnings.append(
                    f"Data bind mountu v {BIND_DATA_DIR} se nepodařilo "
                    "smazat; smaž je ručně přes root, jinak po dalším "
                    "nainstalování modulu může ožít stará animace."
                )
        if module_error is not None:
            if cleaned and "neexistuje" in str(module_error):
                return BootAnimRemoveResult(
                    serial=serial, provider_id=provider_id, action=action,
                    message=(
                        f"Modul {MODULE_ID} na zařízení už není, ale data "
                        f"bind mountu v {BIND_DATA_DIR} byla uklizena. "
                        "Restartuj zařízení; původní animace se tím obnoví."
                    ),
                    reboot_required=True, cleaned_bind_data=True,
                    warnings=tuple(warnings),
                )
            raise module_error
        verb = "odebrání" if action == "uninstall" else "zakázání"
        message = (
            f"Požadavek na {verb} modulu {MODULE_ID} byl předán správci "
            f"{provider_id}. Restartuj zařízení; původní animace se tím obnoví."
        )
        if action == "uninstall" and cleanup_bind_data and cleaned:
            message += f" Data bind mountu ({BIND_DATA_DIR}) byla smazána."
        elif action == "disable":
            message += (
                f" Data bind mountu ({BIND_DATA_DIR}) zůstávají pro "
                "případné opětovné zapnutí modulu."
            )
        if warnings:
            message += " " + " ".join(warnings)
        if output:
            message += "\n" + str(output)
        return BootAnimRemoveResult(
            serial=serial, provider_id=provider_id, action=action,
            message=message, reboot_required=True,
            cleaned_bind_data=cleaned, warnings=tuple(warnings),
        )

    def disable(self, serial: str, provider: str | None = None) -> BootAnimRemoveResult:
        return self.remove(serial, provider, action="disable")

    # ------------------------------------------------------------------ #
    # Package 3: bind-mount / direct expert / Samsung QMG
    # ------------------------------------------------------------------ #
    def _validate_state(self, serial: str, state: BootAnimDeviceState) -> str:
        serial = self._serial(serial)
        if state is None or state.serial != serial:
            raise BootAnimationDeviceError(
                "Stav zařízení neodpovídá sériovému číslu; spusť detekci znovu."
            )
        return serial

    @staticmethod
    def _require_confirmed(confirmed: bool, what: str) -> None:
        if confirmed is not True:
            raise BootAnimationDeviceError(
                f"{what} vyžaduje výslovné potvrzení uživatele."
            )

    @staticmethod
    def _sha256_file(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(block)
        return digest.hexdigest()

    def _validate_local_bootanimation(self, bootanimation_zip) -> tuple[Path, str]:
        path = Path(bootanimation_zip).expanduser()
        if not path.is_file() or path.stat().st_size == 0:
            raise BootAnimationDeviceError(
                f"bootanimation.zip neexistuje nebo je prázdný: {path}"
            )
        try:
            with zipfile.ZipFile(path) as archive:
                names = archive.namelist()
        except zipfile.BadZipFile as exc:
            raise BootAnimationDeviceError(
                "Vybraný soubor není platný bootanimation.zip archiv."
            ) from exc
        if "desc.txt" not in names:
            raise BootAnimationDeviceError(
                "bootanimation.zip neobsahuje desc.txt; taková animace by "
                "se nepřehrála, instalace se odmítá."
            )
        return path, self._sha256_file(path)

    def _require_zip_target(self, state: BootAnimDeviceState) -> str:
        if state.is_samsung_qmg:
            raise BootAnimationDeviceError(
                "Samsung zařízení používá proprietární animaci bootsamsung.qmg "
                f"({state.samsung_qmg_path or state.existing_path}) a "
                "bootanimation.zip ignoruje. Nasazení ZIP by animaci "
                "nezměnilo a chybějící loop soubor hrozí bootloopem, proto "
                "se instalace odmítá. Původní animace zůstává nedotčená."
            )
        if not state.existing_path or state.existing_format != "zip":
            raise BootAnimationDeviceError(
                "Na zařízení nebyla nalezena stávající bootanimation.zip; "
                "bez známé cílové cesty nelze tento režim použít. Spusť "
                "detekci znovu, případně použij systemless modul (install)."
            )
        return _safe_remote_path(state.existing_path)

    _UPDATE_BINARY = (
        "#!/sbin/sh\n"
        "umask 022\n"
        'ui_print() { echo "$1"; }\n'
        "require_new_magisk() {\n"
        '  ui_print " Please install Magisk v20.4+! "\n'
        "  exit 1\n"
        "}\n"
        "OUTFD=$2\n"
        "ZIPFILE=$3\n"
        "mount /data 2>/dev/null\n"
        "[ -f /data/adb/magisk/util_functions.sh ] || require_new_magisk\n"
        ". /data/adb/magisk/util_functions.sh\n"
        "[ $MAGISK_VER_CODE -lt 20400 ] && require_new_magisk\n"
        "install_module\n"
        "exit 0\n"
    )

    def _build_module_zip(self, description: str, entries: dict,
                          customize_lines: tuple[str, ...] = ()) -> Path:
        """Build our module ZIP in a temp dir; caller deletes it."""
        directory = Path(tempfile.mkdtemp(prefix="acid-flash-bootanim-"))
        module_zip = directory / f"{MODULE_ID}.zip"
        module_prop = (
            f"id={MODULE_ID}\n"
            "name=ACID FLASH Boot Animation\n"
            "version=v1.0\n"
            "versionCode=1\n"
            "author=ACID FLASH\n"
            f"description={description}\n"
        )
        customize = "#!/system/bin/sh\n" + "".join(
            line + "\n" for line in customize_lines)
        uninstall = (
            "#!/system/bin/sh\n"
            "# Uklid bind-mount dat pri odebrani modulu spravcem.\n"
            f"rm -f {BIND_DATA_FILE} {BIND_DATA_FILE}.new "
            f"{BIND_DATA_DIR}/bind-mount.log\n"
            f"rmdir {BIND_DATA_DIR} 2>/dev/null\n"
            "exit 0\n"
        )
        all_entries = {
            "module.prop": module_prop,
            "customize.sh": customize,
            "uninstall.sh": uninstall,
            "META-INF/com/google/android/update-binary": self._UPDATE_BINARY,
            "META-INF/com/google/android/updater-script": "#MAGISK\n",
            **entries,
        }
        with zipfile.ZipFile(module_zip, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for name, content in all_entries.items():
                if isinstance(content, Path):
                    archive.write(content, name)
                    continue
                info = zipfile.ZipInfo(name)
                info.external_attr = (0o755 if name.endswith(".sh")
                                      or name.endswith("update-binary")
                                      else 0o644) << 16
                archive.writestr(info, content)
        return module_zip

    @staticmethod
    def _discard_module_zip(module_zip: Path | None) -> None:
        if module_zip is None:
            return
        try:
            module_zip.unlink(missing_ok=True)
            module_zip.parent.rmdir()
        except OSError:
            pass

    def _push_staging(self, serial: str, local: Path, staging: str) -> None:
        proc = self._adb(serial, "push", str(local), staging, timeout=300)
        if proc.returncode != 0:
            detail = ((proc.stdout or "") + (proc.stderr or "")).strip()
            raise BootAnimationDeviceError(
                "Nahrání animace do zařízení selhalo (adb push)"
                + (f": {detail}" if detail else ".")
            )

    def _su_checked(self, serial: str, command: str, what: str, timeout: int = 60):
        proc = self._su(serial, command, timeout=timeout)
        if proc.returncode != 0:
            detail = ((proc.stdout or "") + (proc.stderr or "")).strip()
            raise BootAnimationDeviceError(
                what + (f": {detail}" if detail else ".")
            )
        return proc

    def install_bind_mount(
        self,
        serial: str,
        bootanimation_zip: str | Path,
        state: BootAnimDeviceState,
        confirmed: bool = False,
        provider_id: str | None = None,
    ) -> BootAnimInstallResult:
        """Install via post-fs-data bind mount for OEM animation paths.

        Uploads the animation to ``/data/adb/acid_flash_bootanim/`` and
        installs module ``acid_flash_bootanim`` whose ``post-fs-data.sh``
        bind-mounts it over the detected target at boot. The original is
        backed up first (fail-closed) and never overwritten. Refuses
        Samsung QMG devices exactly like :meth:`install`.
        """
        self._require_confirmed(confirmed, "Instalace přes bind mount")
        serial = self._validate_state(serial, state)
        target = self._require_zip_target(state)
        provider = self._choose_provider(state, provider_id)
        local, _sha = self._validate_local_bootanimation(bootanimation_zip)
        backup = self.backup_original(serial, state)  # fail-closed

        staging = "/data/local/tmp/acid_flash_bootanim_new.zip"
        pending = BIND_DATA_FILE + ".new"
        module_zip: Path | None = None
        activated = False
        try:
            self._push_staging(serial, local, staging)
            self._su_checked(
                serial,
                f"mkdir -p {shlex.quote(BIND_DATA_DIR)} && "
                f"cp {shlex.quote(staging)} {shlex.quote(pending)} && "
                f"chmod 0644 {shlex.quote(pending)}",
                "Uložení animace do " + BIND_DATA_DIR + " selhalo",
            )
            if _SELINUX_RE.fullmatch(state.existing_selinux_context or ""):
                # Best effort; the boot script retries with the live context.
                self._su(serial, f"chcon {shlex.quote(state.existing_selinux_context)} "
                                 f"{shlex.quote(pending)}", timeout=15)
            module_zip = self._build_module_zip(
                f"Boot animace pres bind mount na {target}.",
                {"post-fs-data.sh": build_bind_mount_script(
                    target, state.existing_selinux_context)},
                customize_lines=(
                    'ui_print "- ACID FLASH boot animace (bind mount)"',
                    f'ui_print "- Cil: {target}"',
                    'set_perm "$MODPATH/post-fs-data.sh" 0 0 0755',
                ),
            )
            try:
                output = self._root_manager.install_module(
                    serial, provider, module_zip, confirmed=True)
            except RootPlatformManagerError as exc:
                raise BootAnimationDeviceError(str(exc)) from exc
            # Only now replace the live payload, so a failed module install
            # cannot clobber a previously working bind-mount animation.
            self._su_checked(
                serial,
                f"mv {shlex.quote(pending)} {shlex.quote(BIND_DATA_FILE)} && "
                f"chmod 0644 {shlex.quote(BIND_DATA_FILE)}",
                "Modul je nainstalovaný, ale aktivace dat v " + BIND_DATA_DIR
                + " selhala; modul odeber přes remove()",
            )
            activated = True
        except BaseException:
            if not activated:
                try:
                    self._su(serial, f"rm -f {shlex.quote(pending)}", timeout=15)
                except BootAnimationDeviceError:
                    pass
            raise
        finally:
            try:
                self._su(serial, f"rm -f {shlex.quote(staging)}", timeout=15)
            except BootAnimationDeviceError:
                pass
            self._discard_module_zip(module_zip)

        warnings = list(BIND_MOUNT_WARNINGS)
        if not needs_bind_mount(target):
            warnings.append(
                f"Cíl {target} umí překrýt i běžný systemless modul "
                "(install); bind mount je tu zbytečně křehčí volba."
            )
        message = (
            f"Boot animace byla nainstalována přes bind mount na {target} "
            f"(modul {MODULE_ID} přes {provider}, data v {BIND_DATA_FILE}). "
            "Restartuj zařízení, aby se projevila. "
            f"Záloha původní animace: {backup.metadata_path}. "
            + " ".join(warnings)
        )
        if output:
            message += "\n" + str(output)
        return BootAnimInstallResult(
            serial=serial, provider_id=provider, module_id=MODULE_ID,
            backup=backup, message=message, reboot_required=True,
            mode="bind_mount", target_path=target,
            warnings=tuple(warnings), backups=(backup,),
        )

    # ------------------------------------------------------------------ #
    # Direct expert write
    # ------------------------------------------------------------------ #
    def _mount_table(self, serial: str) -> tuple[MountEntry, ...]:
        proc = self._shell(serial, "mount", timeout=15)
        entries = parse_mounts(proc.stdout or "") if proc.returncode == 0 else ()
        if not entries:
            proc = self._su(serial, "mount", timeout=15)
            entries = parse_mounts(proc.stdout or "") if proc.returncode == 0 else ()
        return entries

    def _getprop(self, serial: str, key: str) -> str:
        proc = self._shell(serial, "getprop", key, timeout=12)
        return (proc.stdout or "").strip() if proc.returncode == 0 else ""

    def _target_metadata(self, serial: str, state: BootAnimDeviceState,
                         target: str) -> tuple[str, str, str, str]:
        """(mode, uid, gid, selinux_context) of the original file."""
        mode = _mode_from_permissions(state.existing_permissions)
        uid = gid = "0"
        context = state.existing_selinux_context or ""
        proc = self._su(
            serial,
            f"stat -c {shlex.quote('%a %u %g %C')} {shlex.quote(target)}",
            timeout=15,
        )
        if proc.returncode == 0:
            parts = (proc.stdout or "").strip().split()
            if len(parts) >= 3 and all(p.isdigit() for p in parts[:3]):
                mode = parts[0].zfill(4)
                uid, gid = parts[1], parts[2]
            if len(parts) >= 4 and _SELINUX_RE.fullmatch(parts[3]):
                context = parts[3]
        return mode, uid, gid, context

    def _apply_metadata(self, serial: str, target: str, mode: str, uid: str,
                        gid: str, context: str) -> bool:
        """chmod/chown (must succeed) + restorecon/chcon. True if context ok."""
        self._su_checked(
            serial,
            f"chmod {mode} {shlex.quote(target)} && "
            f"chown {uid}:{gid} {shlex.quote(target)}",
            f"Nastavení práv {mode} {uid}:{gid} na {target} selhalo",
        )
        proc = self._su(serial, f"restorecon {shlex.quote(target)}", timeout=15)
        if proc.returncode == 0:
            return True
        if context and _SELINUX_RE.fullmatch(context):
            proc = self._su(
                serial, f"chcon {shlex.quote(context)} {shlex.quote(target)}",
                timeout=15)
            return proc.returncode == 0
        return False

    def install_direct_expert(
        self,
        serial: str,
        bootanimation_zip: str | Path,
        state: BootAnimDeviceState,
        confirmed: bool = False,
        typed_confirmation: str = "",
    ) -> BootAnimInstallResult:
        """EXPERT ONLY: overwrite the animation directly on its partition.

        Requires ``confirmed=True`` plus typing ``ZAPSAT``. The original
        is backed up first (fail-closed), writability is probed via
        ``mount`` + ``ro.boot.veritymode`` (remount-rw is attempted only
        for non-dynamic, non-verity-protected partitions), the write goes
        through ``su cp`` with the original mode/owner/SELinux context,
        the result is hash-verified and any failure rolls back from the
        backup. Unverifiable writability refuses and recommends the
        systemless Magisk module instead.
        """
        self._require_confirmed(confirmed, "Expertní přímý zápis boot animace")
        if str(typed_confirmation or "").strip() != DIRECT_TYPED_CONFIRMATION:
            raise BootAnimationDeviceError(
                "Expertní přímý zápis vyžaduje opsané potvrzení "
                f"{DIRECT_TYPED_CONFIRMATION!r}. " + " ".join(DIRECT_EXPERT_WARNINGS)
            )
        serial = self._validate_state(serial, state)
        target = self._require_zip_target(state)
        if not state.root_available and not state.root_providers:
            raise BootAnimationDeviceError(
                "Přímý zápis vyžaduje root (su), který na zařízení není "
                "dostupný. Doporučený postup je systemless Magisk modul "
                "(install) po rootnutí; bez rootu nelze animaci nasadit."
            )
        local, new_sha = self._validate_local_bootanimation(bootanimation_zip)
        backup = self.backup_original(serial, state)  # fail-closed, mandatory
        if not backup.existed or not backup.sha256:
            raise BootAnimationDeviceError(
                "Záloha původní animace není kompletní; přímý zápis se "
                "bez ověřené zálohy neprovede."
            )

        def refuse(reason: str) -> BootAnimationDeviceError:
            return BootAnimationDeviceError(
                reason + " Přímý zápis se odmítá; doporučený postup je "
                "systemless Magisk modul (install), případně bind mount "
                "(install_bind_mount) pro OEM cesty. Původní animace "
                "zůstává nedotčená, záloha: " + backup.metadata_path
            )

        entry = find_mount_for_path(self._mount_table(serial), target)
        if entry is None:
            raise refuse(
                f"Zapisovatelnost oddílu pro {target} nejde ověřit "
                "(mount výstup neobsahuje příslušný mountpoint)."
            )
        remounted = False
        if not entry.read_write:
            verity = self._getprop(serial, "ro.boot.veritymode").casefold()
            dynamic_prop = self._getprop(
                serial, "ro.boot.dynamic_partitions").casefold() == "true"
            dynamic = entry.is_dynamic or (
                dynamic_prop and entry.mountpoint in _DYNAMIC_MOUNTPOINTS)
            if dynamic or verity in {"enforcing", "eio", "restart"}:
                raise refuse(
                    f"Oddíl {entry.mountpoint} je připojený jen pro čtení a "
                    + ("jde o dynamický oddíl (super)" if dynamic else
                       f"je chráněný verified bootem (ro.boot.veritymode={verity})")
                    + "; remount rw se záměrně nezkouší."
                )
            proc = self._su(
                serial,
                f"mount -o remount,rw {shlex.quote(entry.mountpoint)}",
                timeout=30,
            )
            entry_after = find_mount_for_path(self._mount_table(serial), target)
            if proc.returncode != 0 or entry_after is None \
                    or not entry_after.read_write:
                raise refuse(
                    f"Oddíl {entry.mountpoint} se nepodařilo přemountovat "
                    "do režimu rw, zapisovatelnost tedy není ověřená."
                )
            entry = entry_after
            remounted = True

        mode, uid, gid, context = self._target_metadata(serial, state, target)
        staging = "/data/local/tmp/acid_flash_bootanim_new.zip"
        original_staging = "/data/local/tmp/acid_flash_bootanim_original.zip"
        notes: list[str] = []
        try:
            self._push_staging(serial, local, staging)
            # On-device copy of the original for rollback, hash-checked
            # against the local backup before anything is overwritten.
            self._su_checked(
                serial,
                f"cp {shlex.quote(target)} {shlex.quote(original_staging)} && "
                f"chmod 0644 {shlex.quote(original_staging)}",
                "Kopii původní animace pro rollback se nepodařilo vytvořit",
            )
            if self._remote_sha256(serial, original_staging) != backup.sha256:
                raise BootAnimationDeviceError(
                    "Kopie původní animace pro rollback neodpovídá záloze "
                    "(SHA-256); přímý zápis se neprovede."
                )
            try:
                self._su_checked(
                    serial, f"cp {shlex.quote(staging)} {shlex.quote(target)}",
                    f"Přímý zápis na {target} selhal",
                )
                context_ok = self._apply_metadata(
                    serial, target, mode, uid, gid, context)
                if not context_ok and context:
                    raise BootAnimationDeviceError(
                        f"SELinux kontext {context} se na {target} "
                        "nepodařilo nastavit (restorecon ani chcon)."
                    )
                if self._remote_sha256(serial, target) != new_sha:
                    raise BootAnimationDeviceError(
                        f"Ověření SHA-256 po zápisu na {target} selhalo."
                    )
            except BaseException as exc:
                rolled_back = self._rollback_direct(
                    serial, target, original_staging, backup,
                    mode, uid, gid, context)
                raise BootAnimationDeviceError(
                    f"Přímý zápis selhal ({exc}); rollback ze zálohy "
                    + ("proběhl a původní animace je obnovená."
                       if rolled_back else
                       "SE NEPODAŘIL ověřit -- zařízení nerestartuj a "
                       f"obnov {target} ručně ze zálohy {backup.local_file} "
                       f"(metadata: {backup.metadata_path}).")
                ) from exc
        finally:
            for path in (staging, original_staging):
                try:
                    self._su(serial, f"rm -f {shlex.quote(path)}", timeout=15)
                except BootAnimationDeviceError:
                    pass
            if remounted:
                proc = self._su(
                    serial,
                    f"mount -o remount,ro {shlex.quote(entry.mountpoint)}",
                    timeout=30,
                )
                if proc.returncode != 0:
                    notes.append(
                        f"Oddíl {entry.mountpoint} zůstal připojený rw "
                        "(remount,ro selhal); po restartu se vrátí ro."
                    )

        warnings = list(DIRECT_EXPERT_WARNINGS) + notes
        message = (
            f"Boot animace byla EXPERTNĚ zapsána přímo na {target} "
            f"(práva {mode}, vlastník {uid}:{gid}"
            + (f", SELinux {context}" if context else "") +
            ", SHA-256 ověřeno). Restartuj zařízení, aby se projevila. "
            f"Záloha původní animace: {backup.local_file} "
            f"(metadata: {backup.metadata_path}); obnova = ruční zápis "
            "zálohy zpět stejným expertním postupem. "
            + " ".join(warnings)
        )
        return BootAnimInstallResult(
            serial=serial, provider_id="", module_id="",
            backup=backup, message=message, reboot_required=True,
            mode="direct_expert", target_path=target,
            warnings=tuple(warnings), backups=(backup,),
        )

    def _rollback_direct(self, serial: str, target: str, original_staging: str,
                         backup: BootAnimBackup, mode: str, uid: str,
                         gid: str, context: str) -> bool:
        try:
            self._su_checked(
                serial,
                f"cp {shlex.quote(original_staging)} {shlex.quote(target)}",
                "Rollback kopie selhala",
            )
            self._apply_metadata(serial, target, mode, uid, gid, context)
        except BootAnimationDeviceError:
            return False
        return self._remote_sha256(serial, target) == backup.sha256

    # ------------------------------------------------------------------ #
    # Samsung QMG (expert, systemless module only)
    # ------------------------------------------------------------------ #
    def backup_samsung_qmg(
        self, serial: str, state: BootAnimDeviceState
    ) -> tuple[BootAnimBackup, BootAnimBackup]:
        """Back up bootsamsung.qmg AND bootsamsungloop.qmg (fail-closed).

        A loop file that does not exist on the device is recorded as
        absent in its metadata; an existing file that cannot be pulled
        aborts the whole backup.
        """
        serial = self._validate_state(serial, state)
        main_path = state.samsung_qmg_path or state.existing_path
        if not main_path.endswith("bootsamsung.qmg"):
            raise BootAnimationDeviceError(
                "Na zařízení nebyla nalezena bootsamsung.qmg; QMG záloha "
                "ani instalace nejsou možné."
            )
        directory = main_path.rsplit("/", 1)[0]
        loop_path = directory + "/bootsamsungloop.qmg"
        sizes = {f.path: f.size_bytes for f in state.found_candidates}
        backups = []
        for path in (main_path, loop_path):
            if path == loop_path:
                probe = self._shell(serial, "ls", "-lZ", path, timeout=12)
                entry = parse_ls_lz(probe.stdout or "", path) \
                    if probe.returncode == 0 else None
                if entry is None:
                    absent = self.backup_original(serial, replace(
                        state, existing_path="", existing_format="none",
                        existing_size_bytes=None))
                    backups.append(replace(absent, original_path=loop_path))
                    continue
                sizes[path] = entry.size_bytes
            backups.append(self.backup_original(serial, replace(
                state, existing_path=path, existing_format="samsung_qmg",
                existing_size_bytes=sizes.get(path),
            )))
        return backups[0], backups[1]

    def install_samsung_qmg(
        self,
        serial: str,
        qmg_dir: str | Path,
        state: BootAnimDeviceState,
        confirmed: bool = False,
        typed_confirmation: str = "",
        provider_id: str | None = None,
    ) -> BootAnimInstallResult:
        """EXPERT ONLY: install a Samsung QMG pair via systemless module.

        Requires ``confirmed=True`` plus typing ``QMG``, a directory
        containing both ``bootsamsung.qmg`` and ``bootsamsungloop.qmg``,
        and a mandatory backup of both originals. Delivery is always a
        Magisk-style module overlaying ``system/media/*.qmg`` -- never a
        direct write -- so removing the module restores the original.
        Unverified on real Samsung hardware; bootloop risk applies.
        """
        self._require_confirmed(confirmed, "Expertní instalace Samsung QMG")
        if str(typed_confirmation or "").strip() != QMG_TYPED_CONFIRMATION:
            raise BootAnimationDeviceError(
                "Expertní instalace Samsung QMG vyžaduje opsané potvrzení "
                f"{QMG_TYPED_CONFIRMATION!r}. " + " ".join(SAMSUNG_QMG_WARNINGS)
            )
        serial = self._validate_state(serial, state)
        if not state.is_samsung_qmg:
            raise BootAnimationDeviceError(
                "Zařízení nepoužívá Samsung QMG animaci (bootsamsung.qmg "
                "nebyla nalezena); QMG instalace se odmítá. Pro ZIP "
                "animace použij install / install_bind_mount."
            )
        provider = self._choose_provider(state, provider_id)
        directory = Path(qmg_dir).expanduser()
        qmg_files = {}
        for name in ("bootsamsung.qmg", "bootsamsungloop.qmg"):
            candidate = directory / name
            if not candidate.is_file() or candidate.stat().st_size == 0:
                raise BootAnimationDeviceError(
                    f"V adresáři {directory} chybí neprázdný {name}; bez "
                    "kompletní dvojice (animace + loop) se QMG instalace "
                    "odmítá kvůli riziku bootloopu."
                )
            qmg_files[name] = candidate
        backups = self.backup_samsung_qmg(serial, state)  # fail-closed
        if not backups[0].existed:
            raise BootAnimationDeviceError(
                "Záloha původní bootsamsung.qmg není kompletní; QMG "
                "instalace se bez ní neprovede."
            )

        context = state.existing_selinux_context \
            if _SELINUX_RE.fullmatch(state.existing_selinux_context or "") \
            else "u:object_r:system_file:s0"
        module_zip = self._build_module_zip(
            "Samsung QMG boot animace (system/media, expertní).",
            {f"system/media/{name}": path for name, path in qmg_files.items()},
            customize_lines=(
                'ui_print "- ACID FLASH Samsung QMG animace (EXPERTNI)"',
                'set_perm "$MODPATH/system/media/bootsamsung.qmg" '
                f"0 0 0644 {context}",
                'set_perm "$MODPATH/system/media/bootsamsungloop.qmg" '
                f"0 0 0644 {context}",
            ),
        )
        try:
            try:
                output = self._root_manager.install_module(
                    serial, provider, module_zip, confirmed=True)
            except RootPlatformManagerError as exc:
                raise BootAnimationDeviceError(str(exc)) from exc
        finally:
            self._discard_module_zip(module_zip)

        warnings = list(SAMSUNG_QMG_WARNINGS)
        original_dir = (state.samsung_qmg_path or state.existing_path).rsplit("/", 1)[0]
        if original_dir != "/system/media":
            warnings.append(
                f"Původní QMG je v {original_dir}, modul ale překrývá "
                "/system/media; overlay nemusí původní cestu přebít."
            )
        if not backups[1].existed:
            warnings.append(
                "Na zařízení chyběla původní bootsamsungloop.qmg; její "
                "absence je zaznamenaná v metadatech zálohy."
            )
        message = (
            "Samsung QMG animace byla EXPERTNĚ nainstalována systemless "
            f"jako modul {MODULE_ID} přes {provider} "
            "(system/media/bootsamsung.qmg + bootsamsungloop.qmg, žádný "
            "přímý zápis). Restartuj zařízení, aby se projevila. "
            "Zálohy původních souborů: "
            + ", ".join(b.metadata_path for b in backups) + ". "
            + " ".join(warnings)
        )
        if output:
            message += "\n" + str(output)
        return BootAnimInstallResult(
            serial=serial, provider_id=provider, module_id=MODULE_ID,
            backup=backups[0], message=message, reboot_required=True,
            mode="samsung_qmg", target_path="/system/media/bootsamsung.qmg",
            warnings=tuple(warnings), backups=backups,
        )

    # ------------------------------------------------------------------ #
    # Verification after reboot
    # ------------------------------------------------------------------ #
    def _remote_sha256(self, serial: str, path: str) -> str:
        proc = self._shell(serial, "sha256sum", path, timeout=30)
        if proc.returncode != 0:
            proc = self._su(serial, f"sha256sum {shlex.quote(path)}", timeout=30)
        if proc.returncode == 0:
            token = (proc.stdout or "").strip().split()
            if token and _SHA256_RE.fullmatch(token[0]):
                return token[0].casefold()
        return ""

    def verify_after_reboot(
        self,
        serial: str,
        state: BootAnimDeviceState | None = None,
        expected_sha256: str | None = None,
    ) -> BootAnimVerifyResult:
        serial = self._require_device(serial)
        boot_proc = self._shell(serial, "getprop", "sys.boot_completed", timeout=12)
        boot_completed = (boot_proc.stdout or "").strip() == "1"

        found = self._scan_candidates(serial)
        zip_files = [f for f in found if f.format == "zip"]
        target = ""
        if state is not None and state.existing_path and state.existing_format == "zip":
            target = state.existing_path
        elif zip_files:
            target = zip_files[0].path
        file_exists = bool(target) and any(f.path == target for f in found)
        file_sha256 = self._remote_sha256(serial, target) if file_exists else ""

        log_proc = self._shell(serial, "logcat", "-d", "-s", "BootAnimation", timeout=30)
        lines: list[str] = []
        if log_proc.returncode == 0:
            for line in (log_proc.stdout or "").splitlines():
                line = line.strip()
                if line and "bootanimation" in line.casefold():
                    lines.append(line[:300])
            lines = lines[-_MAX_LOGCAT_LINES:]

        expected = str(expected_sha256 or "").strip().casefold()
        hash_matches: bool | None = None
        if expected:
            hash_matches = bool(file_sha256) and file_sha256 == expected
        ok = boot_completed and file_exists and hash_matches is not False
        if not boot_completed:
            message = "Zařízení ještě nedokončilo boot (sys.boot_completed != 1)."
        elif not file_exists:
            message = "Po restartu nebyla nalezena žádná bootanimation.zip na známých cestách."
        elif hash_matches is False:
            message = "Soubor animace na zařízení neodpovídá očekávanému SHA-256."
        else:
            message = "Boot dokončen a soubor animace je na místě."
        return BootAnimVerifyResult(
            serial=serial, boot_completed=boot_completed, target_path=target,
            file_exists=file_exists, file_sha256=file_sha256,
            expected_sha256=expected, hash_matches=hash_matches,
            logcat_lines=tuple(lines), ok=ok, message=message,
        )


__all__ = [
    "MODULE_ID", "MODULE_PATH", "ZIP_CANDIDATES", "QMG_CANDIDATES",
    "BIND_DATA_DIR", "BIND_DATA_FILE", "OVERLAY_PREFIXES",
    "DIRECT_TYPED_CONFIRMATION", "QMG_TYPED_CONFIRMATION",
    "BIND_MOUNT_WARNINGS", "DIRECT_EXPERT_WARNINGS", "SAMSUNG_QMG_WARNINGS",
    "BootAnimationDeviceError", "BootAnimationDeviceManager",
    "BootAnimDeviceState", "BootAnimFile", "BootAnimBackup",
    "BootAnimInstallResult", "BootAnimRemoveResult", "BootAnimVerifyResult",
    "DeviceDisplayProfile", "profile_for_ideal_params", "MountEntry",
    "parse_wm_size", "parse_wm_density", "parse_meminfo_ram_kb",
    "parse_ls_lz", "parse_getprop", "parse_mounts", "find_mount_for_path",
    "needs_bind_mount", "build_bind_mount_script",
]
