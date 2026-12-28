"""První spuštění: nabídka stažení VŠECH dodatečných souborů a databází.

Po instalaci aplikace sama zkontroluje, co chybí (externí nástroje,
ffmpeg, databáze/katalogy, balíčky ovladačů, Android cmdline-tools),
a nabídne stažení všeho najednou – uživatel nemusí nic stahovat ručně
po jednotlivých záložkách. Stahuje se jen z oficiálních zdrojů uvedených
v katalogu níže (Google, GitHub vydavatelů, Samsung, Huawei, projektový
repozitář) a kde je známý SHA-256, ověří se; nesouhlas = soubor se zahodí.

Ovladače se jen stáhnou jako balíček – instalace ovladače dál probíhá
v záložce ovladačů s potvrzením a právy správce, nikdy tiše odsud.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from src.core import bundled_tools

USER_AGENT = "ACID-FLASH/0.68 (+https://github.com/waldwmar/ACID-FLASH-app)"
MAX_BYTES = 600 * 1024 * 1024
DATA_REPO_RAW = ("https://raw.githubusercontent.com/waldwmar/"
                 "ACID-FLASH-app/main/ACID-Flash/src/core/data/")


def cache_root() -> Path:
    """%LOCALAPPDATA%/ACIDFlash na Windows, ~/.cache/acidflash jinde."""
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
    if base:
        return Path(base) / "ACIDFlash"
    return Path.home() / ".cache" / "acidflash"


@dataclass
class DownloadItem:
    item_id: str
    name: str
    category: str               # Nástroje / Databáze a katalogy / Ovladače / Emulátor
    size_mb: float              # přibližná velikost stažení
    url: str = ""
    sha256: str = ""
    present: bool = False
    note: str = ""
    kind: str = "archive"       # archive | file | ffmpeg | cmdline | data
    target_dir: str = ""        # relativně k cache/tools (archive)
    file_name: str = ""         # pro kind=file/data

    @property
    def missing(self) -> bool:
        return not self.present

    @property
    def target_label(self) -> str:
        """Kam aplikace položku sama nainstaluje/uloží (přesná složka)."""
        root = cache_root()
        if self.kind == "data":
            return str(root / "data" / self.file_name)
        if self.kind == "ffmpeg":
            return str(root / "ffmpeg")
        if self.kind == "cmdline":
            return str(root / "android-sdk" / "cmdline-tools" / "latest")
        if self.category == "Externí nástroje":
            return str(root / "tools" / self.target_dir)
        return str(root / self.target_dir / self.file_name)


# Oficiální zdroje + SHA-256 shodné s tools/tools-manifest.json.
_TOOLS = (
    # id, název, MB, url, sha256, cílová složka, kontrolní nástroj
    ("platform-tools", "Android Platform-Tools (ADB + Fastboot)", 8,
     "https://dl.google.com/android/repository/platform-tools_r37.0.3-win.zip",
     "89d108360a3bf2924d3bea837239edaccc22fd6ff5befd3787c4348a9fe4f09d",
     "platform-tools", "adb"),
    ("build-tools", "Android Build-Tools (aapt2, apksigner, zipalign)", 60,
     "https://dl.google.com/android/repository/build-tools_r36.1_windows.zip",
     "23189d2d52b40a070a05e9cf7e497c9563f67fee76902e8fd3135ef29ef4dbeb",
     "build-tools", "aapt2"),
    ("scrcpy", "scrcpy (zrcadlení obrazovky)", 12,
     "https://github.com/Genymobile/scrcpy/releases/download/v5.2/scrcpy-win64-v5.2.zip",
     "f5f70ed1f7fa09577f1b6d79743623bfd52f325c5e4d3c37eec6771d8234e0fa",
     "scrcpy", "scrcpy"),
    ("payload-dumper-go", "payload-dumper-go (rozbalení payload.bin)", 4,
     "https://github.com/ssut/payload-dumper-go/releases/download/2.1.0/payload-dumper-go_2.1.0_windows_amd64.tar.gz",
     "45483c54bdd9219b8dcdb757256e7ce7a2bf9552d0e43f32e03389a1f0c55b15",
     "payload-dumper-go", "payload-dumper-go"),
    ("libimobiledevice", "libimobiledevice (nástroje pro iOS)", 25,
     "https://github.com/jrjr/libimobiledevice-windows/releases/download/v20261220-74585f8/libimobile-suite-latest_w64.zip",
     "ba8f9c388fbb8b1d7f1d6d59e87a9c6b87e23aaa91baca7a7a3ee5fc17b43587",
     "libimobiledevice", "idevice_id"),
    ("bundletool", "Google bundletool (AAB/APKS)", 31,
     "https://github.com/google/bundletool/releases/download/1.18.3/bundletool-all-1.18.3.jar",
     "a099cfa1543f55593bc2ed16a70a7c67fe54b1747bb7301f37fdfd6d91028e29",
     "bundletool", "bundletool"),
    ("jre", "Java runtime Temurin 21 (pro bundletool a SDK)", 48,
     "https://github.com/adoptium/temurin21-binaries/releases/download/jdk-21.0.13.1%2B2/OpenJDK21U-jre_x64_windows_hotspot_21.0.13.1_2.zip",
     "e15ee1e54a5a3b38027a09cedfa87bc3348d7dd3ce50866dd3d9671d7fffc6c1",
     "jre", "java"),
    ("python-embed", "Python embeddable (skripty AOSP)", 11,
     "https://www.python.org/ftp/python/3.12.8/python-3.12.8-embed-amd64.zip",
     "8d3f33be9eb810f23c102f08475af2854e50484b8e4e06275e937be61ce3d2fb",
     "python", "python"),
)

_DATA_FILES = (
    ("devices.json.gz", "Databáze Android zařízení (55 193 modelů)", 0.6),
    ("tac.json.gz", "Databáze TAC kódů IMEI", 2.2),
    ("usb_ids.json.gz", "Databáze USB VID/PID režimů", 0.3),
    ("uad_lists.json", "Katalog debloatu UAD-NG", 1.6),
    ("retro_models.json.gz", "Databáze retro telefonů", 0.1),
    ("retro_codes.json", "Tajné kódy retro telefonů", 0.2),
    ("retro_catalogs.json", "Katalogy retro nástrojů a firmware", 0.1),
    ("driver_catalog.json", "Katalog USB ovladačů", 0.1),
    ("recovery_catalog.json", "Katalog recovery (TWRP/OrangeFox…)", 0.1),
    ("tool_catalog.json", "Katalog root/GApps nástrojů", 0.1),
    ("rom_sources.json", "Zdroje ROM", 0.1),
    ("oem_tools.json", "Katalog OEM flash nástrojů", 0.1),
    ("phone_backup_catalog.json", "Katalog zálohování telefonu", 0.1),
)


def _data_dir() -> Path:
    frozen = getattr(sys, "_MEIPASS", None)
    if frozen:
        candidate = Path(frozen) / "src" / "core" / "data"
        if candidate.is_dir():
            return candidate
    return Path(__file__).resolve().parent / "data"


def collect_items() -> list[DownloadItem]:
    """Přehled všeho dodatečného a zda už to v počítači je."""
    items: list[DownloadItem] = []
    for item_id, name, size, url, sha, target, check in _TOOLS:
        items.append(DownloadItem(
            item_id, name, "Externí nástroje", size, url, sha,
            present=bundled_tools.tool_path(check) is not None,
            kind="file" if item_id == "bundletool" else "archive",
            target_dir=target,
            file_name="bundletool-all-1.18.3.jar" if item_id == "bundletool" else ""))
    try:
        from src.core.boot_animation import find_ffmpeg
        ffmpeg_present = find_ffmpeg() is not None
    except Exception:
        ffmpeg_present = shutil.which("ffmpeg") is not None
    items.append(DownloadItem(
        "ffmpeg", "ffmpeg + ffprobe (video boot animace)", "Externí nástroje",
        80, present=ffmpeg_present, kind="ffmpeg",
        note="Stáhne se z oficiálního buildu BtbN (LGPL) a ověří SHA-256."))
    data_dir = _data_dir()
    for file_name, name, size in _DATA_FILES:
        items.append(DownloadItem(
            f"data-{file_name}", name, "Databáze a katalogy", size,
            url=DATA_REPO_RAW + file_name,
            present=(data_dir / file_name).is_file()
            or (cache_root() / "data" / file_name).is_file(),
            kind="data", file_name=file_name))
    # Balíčky ovladačů s přímým oficiálním odkazem (jen stažení).
    try:
        catalog = json.loads((data_dir / "driver_catalog.json")
                             .read_text(encoding="utf-8"))
        for entry in catalog.get("entries", []):
            url = entry.get("download_url") or ""
            if not url:
                continue
            cached = cache_root() / "drivers" / f"{entry['id']}.bin"
            items.append(DownloadItem(
                f"driver-{entry['id']}", f"Ovladač: {entry.get('name', entry['id'])}",
                "Ovladače (balíčky ke stažení)", 25, url=url,
                present=cached.is_file(), kind="file",
                target_dir="drivers", file_name=f"{entry['id']}.bin",
                note="Jen stažení balíčku; instalace v záložce ovladačů."))
    except (OSError, ValueError):
        pass
    sdk = cache_root() / "android-sdk" / "cmdline-tools" / "latest"
    items.append(DownloadItem(
        "cmdline-tools", "Android SDK cmdline-tools (emulátor)",
        "Emulátor", 130, present=sdk.is_dir(), kind="cmdline",
        note="Oficiální Google ZIP, ověření SHA-256 v průvodci emulátorem."))
    return items


def missing_items(items=None) -> list[DownloadItem]:
    return [i for i in (items if items is not None else collect_items())
            if i.missing]


def _download(url: str, dest: Path, progress=None) -> None:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    downloaded = 0
    with urllib.request.urlopen(request, timeout=60) as response, \
            open(dest, "wb") as handle:
        total = int(response.headers.get("Content-Length") or 0)
        while True:
            chunk = response.read(1024 * 256)
            if not chunk:
                break
            downloaded += len(chunk)
            if downloaded > MAX_BYTES:
                raise RuntimeError("Stahovaný soubor je větší než povolený limit.")
            handle.write(chunk)
            if progress and total:
                progress(downloaded / total)


def _verify(path: Path, sha256: str) -> None:
    if not sha256:
        return
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 256), b""):
            digest.update(chunk)
    if digest.hexdigest().lower() != sha256.lower():
        path.unlink(missing_ok=True)
        raise RuntimeError("Kontrolní součet SHA-256 nesouhlasí, soubor zahozen.")


def _safe_extract(archive: Path, dest: Path) -> None:
    """Rozbal ZIP/TAR.GZ bez path traversal; jednu kořenovou složku zplošti."""
    dest.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        staging = Path(tmp)
        if zipfile.is_zipfile(archive):
            with zipfile.ZipFile(archive) as bundle:
                for member in bundle.infolist():
                    target = (staging / member.filename).resolve()
                    if not str(target).startswith(str(staging.resolve())):
                        raise RuntimeError("Archiv obsahuje nebezpečnou cestu.")
                bundle.extractall(staging)
        else:
            with tarfile.open(archive) as bundle:
                for member in bundle.getmembers():
                    target = (staging / member.name).resolve()
                    if not str(target).startswith(str(staging.resolve())) \
                            or member.islnk() or member.issym():
                        raise RuntimeError("Archiv obsahuje nebezpečnou cestu.")
                bundle.extractall(staging)
        entries = [p for p in staging.iterdir()]
        source = entries[0] if len(entries) == 1 and entries[0].is_dir() else staging
        for entry in source.iterdir():
            target = dest / entry.name
            if target.exists():
                if target.is_dir():
                    shutil.rmtree(target)
                else:
                    target.unlink()
            shutil.move(str(entry), str(target))


@dataclass
class DownloadReport:
    done: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    cancelled: bool = False

    def summary(self) -> str:
        lines = [f"Staženo a připraveno: {len(self.done)} položek."]
        if self.failed:
            lines.append("Nepodařilo se: " + "; ".join(self.failed))
        if self.cancelled:
            lines.append("Stahování bylo přerušeno.")
        return "\n".join(lines)


def download_all(items, progress=None, cancel_event=None) -> DownloadReport:
    """Stáhni všechny chybějící položky. progress(i, total, name, frac, msg)."""
    report = DownloadReport()
    todo = [i for i in items if i.missing]
    root = cache_root()
    for index, item in enumerate(todo, 1):
        if cancel_event is not None and cancel_event.is_set():
            report.cancelled = True
            break
        def report_progress(frac, _i=index, _item=item):
            if progress:
                progress(_i, len(todo), _item.name, frac,
                         f"Stahuji {_item.name}… {int(frac * 100)} %")
        try:
            if progress:
                progress(index, len(todo), item.name, 0.0,
                         f"Stahuji {item.name}…")
            if item.kind == "ffmpeg":
                from src.core.boot_animation import ensure_ffmpeg
                status = ensure_ffmpeg(
                    confirmed=True,
                    progress_cb=lambda frac, msg: report_progress(frac))
                if not status.path:
                    raise RuntimeError(status.message)
            elif item.kind == "cmdline":
                from src.core.emulator_setup import EmulatorSetup
                EmulatorSetup(
                    progress=lambda msg: progress and progress(
                        index, len(todo), item.name, 0.5, msg)
                ).ensure_cmdline_tools()
            elif item.kind == "data":
                dest_dir = root / "data"
                dest_dir.mkdir(parents=True, exist_ok=True)
                _download(item.url, dest_dir / item.file_name, report_progress)
                # Když jde zapisovat do dat aplikace, dej kopii i tam.
                try:
                    shutil.copy2(dest_dir / item.file_name,
                                 _data_dir() / item.file_name)
                except OSError:
                    pass
            elif item.kind == "file":
                dest_dir = root / ("tools" if item.category == "Externí nástroje"
                                   else "") / item.target_dir
                dest_dir.mkdir(parents=True, exist_ok=True)
                dest = dest_dir / item.file_name
                _download(item.url, dest, report_progress)
                _verify(dest, item.sha256)
            else:  # archive
                dest_dir = root / "tools" / item.target_dir
                with tempfile.TemporaryDirectory() as tmp:
                    archive = Path(tmp) / "download.bin"
                    _download(item.url, archive, report_progress)
                    _verify(archive, item.sha256)
                    _safe_extract(archive, dest_dir)
            item.present = True
            report.done.append(item.name)
        except Exception as exc:  # jedna chyba nesmí zastavit zbytek
            report.failed.append(f"{item.name}: {exc}")
    return report
