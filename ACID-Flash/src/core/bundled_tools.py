"""Locate external tools bundled with ACID FLASH.

The repository ships verified third-party binaries under ``tools/`` at the
repository root (see ``tools/tools-manifest.json`` for versions, sources,
licenses and SHA-256 hashes). The Windows build copies that tree next to
``ACID-Flash.exe`` as ``tools/`` so the installer and the portable ZIP work
without any separate tool installation.

Lookup order for the tools root:

1. ``ACID_FLASH_TOOLS_DIR`` environment override,
2. ``tools/`` next to the frozen executable (PyInstaller build),
3. ``tools/`` in the repository root / application folder (development),
4. ``tools/`` in the current working directory.

User-configured paths always take precedence: callers pass their saved
setting first and only fall back to :func:`tool_path` when it is empty.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ENV_OVERRIDE = "ACID_FLASH_TOOLS_DIR"

# Logical tool name -> candidate paths relative to the tools root.
TOOL_PATHS: dict[str, tuple[str, ...]] = {
    "adb": ("platform-tools/adb.exe", "platform-tools/adb"),
    "fastboot": ("platform-tools/fastboot.exe", "platform-tools/fastboot"),
    "scrcpy": ("scrcpy/scrcpy.exe", "scrcpy/scrcpy"),
    "payload-dumper-go": (
        "payload-dumper-go/payload-dumper-go.exe",
        "payload-dumper-go/payload-dumper-go",
    ),
    "bundletool": ("bundletool/bundletool-all-1.18.3.jar",),
    "java": ("jre/bin/java.exe", "jre/bin/java"),
    "python": ("python/python.exe", "python/python"),
    "aapt": ("build-tools/aapt.exe", "build-tools/aapt"),
    "aapt2": ("build-tools/aapt2.exe", "build-tools/aapt2"),
    "apksigner": ("build-tools/apksigner.bat", "build-tools/apksigner"),
    "zipalign": ("build-tools/zipalign.exe", "build-tools/zipalign"),
    "zadig": ("drivers/zadig/zadig-2.9.exe",),
    "unpack_bootimg": ("aosp/unpack_bootimg.py",),
    "avbtool": ("aosp/avbtool.py",),
    # AOSP partition tools have no trustworthy official Windows build yet;
    # the mapping is ready for when they are added to tools/partition-tools/.
    "lpdump": ("partition-tools/lpdump.exe", "partition-tools/lpdump"),
    "lpadd": ("partition-tools/lpadd.exe", "partition-tools/lpadd"),
    "lpunpack": ("partition-tools/lpunpack.exe", "partition-tools/lpunpack"),
    "lpmake": ("partition-tools/lpmake.exe", "partition-tools/lpmake"),
    "simg2img": ("partition-tools/simg2img.exe", "partition-tools/simg2img"),
    "img2simg": ("partition-tools/img2simg.exe", "partition-tools/img2simg"),
}

IOS_TOOL_NAMES = (
    "idevice_id", "ideviceinfo", "idevicepair", "ideviceinstaller",
    "idevicediagnostics", "ideviceenterrecovery", "idevicescreenshot",
    "ideviceimagemounter", "idevicedevmodectl", "idevicecrashreport",
    "idevicesyslog", "idevicerestore", "irecovery",
)
for _name in IOS_TOOL_NAMES:
    TOOL_PATHS[_name] = (f"libimobiledevice/{_name}.exe", f"libimobiledevice/{_name}")

# Logical directory name -> path relative to the tools root.
TOOL_DIRS: dict[str, str] = {
    "platform-tools": "platform-tools",
    "scrcpy": "scrcpy",
    "libimobiledevice": "libimobiledevice",
    "ios": "libimobiledevice",
    "build-tools": "build-tools",
    "bundletool": "bundletool",
    "jre": "jre",
    "python": "python",
    "aosp": "aosp",
    "partition-tools": "partition-tools",
    "drivers": "drivers",
    "qualcomm-drivers": "drivers/qualcomm-qud",
    "zadig": "drivers/zadig",
}


def _candidate_roots() -> list[Path]:
    roots: list[Path] = []
    override = os.environ.get(ENV_OVERRIDE, "").strip()
    if override:
        roots.append(Path(override).expanduser())
    if getattr(sys, "frozen", False):
        roots.append(Path(sys.executable).resolve().parent / "tools")
    here = Path(__file__).resolve()
    # src/core/bundled_tools.py -> src/ -> ACID-Flash/ -> repository root
    roots.append(here.parents[3] / "tools")
    roots.append(here.parents[2] / "tools")
    roots.append(Path.cwd() / "tools")
    # Nástroje stažené při prvním spuštění (first_run_downloads).
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
    roots.append((Path(base) / "ACIDFlash" / "tools") if base
                 else Path.home() / ".cache" / "acidflash" / "tools")
    return roots


def tools_root() -> Path | None:
    """Return the first existing bundled tools directory, if any."""
    for root in _candidate_roots():
        try:
            if root.is_dir():
                return root.resolve()
        except OSError:
            continue
    return None


def tool_path(name: str) -> str | None:
    """Return the bundled executable/script path for *name*, or None."""
    root = tools_root()
    if root is None:
        return None
    for relative in TOOL_PATHS.get(name, ()):
        candidate = root / relative
        if candidate.is_file():
            return str(candidate.resolve())
    return None


def tool_dir(name: str) -> str | None:
    """Return the bundled directory for *name*, or None."""
    root = tools_root()
    if root is None:
        return None
    relative = TOOL_DIRS.get(name)
    if not relative:
        return None
    candidate = root / relative
    return str(candidate.resolve()) if candidate.is_dir() else None


def prefer(user_value: str | Path | None, bundled_name: str) -> str | None:
    """User setting wins; fall back to the bundled tool when unset."""
    value = str(user_value).strip() if user_value else ""
    return value or tool_path(bundled_name)


def prefer_dir(user_value: str | Path | None, bundled_name: str) -> str | None:
    value = str(user_value).strip() if user_value else ""
    return value or tool_dir(bundled_name)
