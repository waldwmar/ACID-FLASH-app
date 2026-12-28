"""Automatická aktualizace ACID FLASH na nejnovější GitHub Release.

Ať je v PC stažená kterákoli verze, aplikace při spuštění (pokud je
to v Nastavení zapnuté, výchozí ano) zkontroluje nejnovější vydání,
nabídne aktualizaci, stáhne instalátor, ověří SHA-256 podle
SHA256SUMS.txt z vydání a po potvrzení uživatele instalátor spustí.
Běžící exe se nikdy tiše nepřepisuje.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from src import __version__

RELEASES_API = ("https://api.github.com/repos/waldwmar/"
                "ACID-FLASH-app/releases/latest")
ALLOWED_HOSTS = ("github.com", "api.github.com",
                 "objects.githubusercontent.com",
                 "release-assets.githubusercontent.com")


def version_tuple(value: str) -> tuple[int, ...]:
    return tuple(int(p) for p in re.findall(r"\d+", str(value or ""))[:4]) or (0,)


@dataclass(frozen=True)
class ReleaseAsset:
    name: str
    url: str
    size: int = 0


@dataclass(frozen=True)
class AppUpdate:
    current: str
    latest: str
    available: bool
    url: str = ""
    notes: str = ""
    installer: ReleaseAsset | None = None
    portable: ReleaseAsset | None = None
    checksums: ReleaseAsset | None = None


def _check_url(url: str) -> str:
    from urllib.parse import urlparse
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in ALLOWED_HOSTS:
        raise ValueError(f"Nepovolený zdroj aktualizace: {url}")
    return url


def parse_release(payload: dict, current: str = __version__) -> AppUpdate:
    latest = str(payload.get("tag_name", "")).lstrip("vV") or current
    installer = portable = checksums = None
    for asset in payload.get("assets") or []:
        name = str(asset.get("name", ""))
        url = str(asset.get("browser_download_url", ""))
        if not name or not url:
            continue
        item = ReleaseAsset(name, url, int(asset.get("size") or 0))
        lower = name.casefold()
        if lower.endswith(".exe") and "setup" in lower:
            installer = item
        elif lower.endswith(".zip") and "portable" in lower:
            portable = item
        elif lower == "sha256sums.txt":
            checksums = item
    return AppUpdate(
        current=current, latest=latest,
        available=version_tuple(latest) > version_tuple(current),
        url=str(payload.get("html_url", "")),
        notes=str(payload.get("body", ""))[:4000],
        installer=installer, portable=portable, checksums=checksums)


def check_latest(current: str = __version__, opener=None,
                 timeout: float = 10.0) -> AppUpdate:
    request = urllib.request.Request(
        RELEASES_API,
        headers={"Accept": "application/vnd.github+json",
                 "User-Agent": f"ACID-FLASH/{current}"})
    open_fn = opener or (lambda req: urllib.request.urlopen(req, timeout=timeout))
    with open_fn(request) as response:
        payload = json.loads(response.read().decode("utf-8"))
    return parse_release(payload, current)


def parse_checksums(text: str) -> dict[str, str]:
    result = {}
    for line in (text or "").splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]):
            result[parts[-1].lstrip("*")] = parts[0].casefold()
    return result


def _download(url: str, target: Path, opener=None, progress=None) -> Path:
    _check_url(url)
    request = urllib.request.Request(
        url, headers={"User-Agent": f"ACID-FLASH/{__version__}"})
    open_fn = opener or (lambda req: urllib.request.urlopen(req, timeout=60))
    target.parent.mkdir(parents=True, exist_ok=True)
    done = 0
    with open_fn(request) as response, open(target, "wb") as fh:
        total = int(response.headers.get("Content-Length") or 0) \
            if hasattr(response, "headers") else 0
        while True:
            chunk = response.read(1024 * 256)
            if not chunk:
                break
            fh.write(chunk)
            done += len(chunk)
            if progress:
                progress(done, total)
    return target


def download_installer(update: AppUpdate, dest_dir: str | Path | None = None,
                       opener=None, progress=None) -> Path:
    """Stáhni instalátor a ověř SHA-256 podle SHA256SUMS z vydání."""
    asset = update.installer or update.portable
    if asset is None:
        raise ValueError("Vydání neobsahuje instalátor ani portable ZIP.")
    dest = Path(dest_dir) if dest_dir else Path(tempfile.gettempdir()) / "ACIDFlash-update"
    target = dest / asset.name
    _download(asset.url, target, opener=opener, progress=progress)
    if update.checksums is not None:
        sums_path = dest / "SHA256SUMS.txt"
        _download(update.checksums.url, sums_path, opener=opener)
        expected = parse_checksums(
            sums_path.read_text(encoding="utf-8", errors="replace")).get(asset.name)
        if expected:
            digest = hashlib.sha256(target.read_bytes()).hexdigest()
            if digest != expected:
                target.unlink(missing_ok=True)
                raise ValueError(
                    "Kontrolní součet staženého instalátoru nesouhlasí, "
                    "soubor byl zahozen.")
    return target


def launch_installer(path: str | Path) -> None:
    """Spusť stažený instalátor (uživatel ho potvrdil v dialogu)."""
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(str(path))
    if sys.platform.startswith("win") and path.suffix.casefold() == ".exe":
        subprocess.Popen([str(path)], close_fds=True)
    elif sys.platform.startswith("win"):
        os.startfile(str(path))  # noqa: S606 – uživatel potvrdil
    else:
        subprocess.Popen(["xdg-open", str(path)], close_fds=True)
