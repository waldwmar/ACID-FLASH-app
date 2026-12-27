"""Stahování velkých ROM souborů: resume (Range), retry, zrušení, hash.

Bezpečnost: jen HTTPS, potvrzení řeší UI přes ``confirm`` callback,
soubor se zapisuje do ``<jméno>.part`` a po ověření hashe přejmenuje.
Opener je injektovatelný pro testy.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol

CHUNK_SIZE = 1024 * 1024


class RomDownloadError(RuntimeError):
    pass


class DownloadCancelled(RomDownloadError):
    pass


@dataclass
class DownloadProgress:
    downloaded: int
    total: int | None
    speed_bps: float
    eta_seconds: float | None

    @property
    def fraction(self) -> float | None:
        return self.downloaded / self.total if self.total else None


@dataclass
class DownloadResult:
    path: Path
    size: int
    sha256: str
    resumed_bytes: int
    hash_verified: bool


class _Response(Protocol):
    status: int
    headers: dict

    def read(self, amount: int) -> bytes: ...
    def close(self) -> None: ...


# opener(url, headers) -> response s .status, .headers (case-insensitive get), .read(n)
Opener = Callable[[str, dict], _Response]


def _default_opener(url: str, headers: dict) -> _Response:
    request = urllib.request.Request(url, headers=headers)
    return urllib.request.urlopen(request, timeout=60)  # noqa: S310


def _header(headers: object, name: str) -> str:
    getter = getattr(headers, "get", None)
    if getter is None:
        return ""
    return str(getter(name) or getter(name.lower()) or getter(name.title()) or "")


def file_hash(path: Path, algorithm: str = "sha256") -> str:
    digest = hashlib.new(algorithm)
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


class RomDownloader:
    def __init__(self, opener: Opener | None = None, retries: int = 3,
                 retry_delay: float = 2.0, sleep: Callable[[float], None] = time.sleep) -> None:
        self.opener = opener or _default_opener
        self.retries = max(1, retries)
        self.retry_delay = retry_delay
        self.sleep = sleep

    def download(
        self, url: str, destination: str | Path, *,
        expected_size: int | None = None, sha256: str = "", md5: str = "",
        confirm: Callable[[str, int | None], bool] | None = None,
        progress: Callable[[DownloadProgress], None] | None = None,
        cancelled: Callable[[], bool] | None = None,
    ) -> DownloadResult:
        if not url.startswith("https://"):
            raise RomDownloadError("Stahovat lze jen přes HTTPS.")
        target = Path(destination).expanduser()
        target.parent.mkdir(parents=True, exist_ok=True)
        if confirm is not None and not confirm(url, expected_size):
            raise DownloadCancelled("Stažení nebylo potvrzeno.")
        part = target.with_name(target.name + ".part")
        existing = part.stat().st_size if part.is_file() else 0
        if expected_size and existing > expected_size:
            part.unlink()
            existing = 0
        self._check_space(target.parent, expected_size, existing)

        resumed = existing
        last_error: Exception | None = None
        for attempt in range(self.retries):
            try:
                total = self._download_once(url, part, progress, cancelled)
                break
            except DownloadCancelled:
                raise
            except Exception as exc:  # síť/HTTP — retry s resume z .part
                last_error = exc
                if attempt + 1 < self.retries:
                    self.sleep(self.retry_delay * (attempt + 1))
        else:
            raise RomDownloadError(f"Stažení selhalo po {self.retries} pokusech: {last_error}")

        size = part.stat().st_size
        if expected_size and size != expected_size:
            raise RomDownloadError(
                f"Velikost nesouhlasí: {size} ≠ {expected_size} B (.part ponechán pro resume).")
        verified = self._verify(part, sha256, md5)
        os.replace(part, target)
        return DownloadResult(target, size, file_hash(target), resumed, verified)

    @staticmethod
    def _check_space(folder: Path, expected_size: int | None, existing: int) -> None:
        if not expected_size:
            return
        needed = expected_size - existing
        free = shutil.disk_usage(folder).free
        if free < needed:
            raise RomDownloadError(
                f"Nedostatek místa: potřeba {needed} B, volných {free} B.")

    @staticmethod
    def _verify(part: Path, sha256: str, md5: str) -> bool:
        if sha256:
            actual = file_hash(part, "sha256")
            if actual != sha256.strip().lower():
                raise RomDownloadError(f"SHA-256 nesouhlasí: {actual} (.part ponechán).")
            return True
        if md5:
            actual = file_hash(part, "md5")
            if actual != md5.strip().lower():
                raise RomDownloadError(f"MD5 nesouhlasí: {actual} (.part ponechán).")
            return True
        return False

    def _download_once(self, url: str, part: Path,
                       progress: Callable[[DownloadProgress], None] | None,
                       cancelled: Callable[[], bool] | None) -> int | None:
        offset = part.stat().st_size if part.is_file() else 0
        headers = {"User-Agent": "ACID-FLASH ROM downloader"}
        if offset:
            headers["Range"] = f"bytes={offset}-"
        response = self.opener(url, headers)
        try:
            status = int(getattr(response, "status", 200))
            if status not in (200, 206):
                raise RomDownloadError(f"Server vrátil HTTP {status}.")
            if offset and status == 200:
                offset = 0  # server Range ignoroval — začít znovu
            total = self._total_size(response, offset, status)
            mode = "ab" if offset else "wb"
            downloaded = offset
            started = time.monotonic()
            with part.open(mode) as handle:
                while True:
                    if cancelled and cancelled():
                        raise DownloadCancelled("Stažení zrušeno uživatelem.")
                    chunk = response.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    handle.write(chunk)
                    downloaded += len(chunk)
                    if progress:
                        elapsed = max(time.monotonic() - started, 1e-6)
                        speed = (downloaded - offset) / elapsed
                        eta = (total - downloaded) / speed if total and speed else None
                        progress(DownloadProgress(downloaded, total, speed, eta))
            return total
        finally:
            close = getattr(response, "close", None)
            if close:
                close()

    @staticmethod
    def _total_size(response: _Response, offset: int, status: int) -> int | None:
        content_range = _header(response.headers, "Content-Range")
        if "/" in content_range:
            tail = content_range.rsplit("/", 1)[-1].strip()
            if tail.isdigit():
                return int(tail)
        length = _header(response.headers, "Content-Length")
        if length.isdigit():
            return offset + int(length) if status == 206 else int(length)
        return None
