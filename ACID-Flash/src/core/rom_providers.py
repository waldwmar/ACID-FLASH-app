"""Adaptéry ROM zdrojů: build_url(codename) + parse(payload) -> list[RomBuild].

Fetcher je injektovatelný (``Callable[[str], bytes]``) pro testy i cache;
výchozí používá urllib jen přes HTTPS s limitem velikosti indexu.
Adaptéry nikdy nestahují samotné ROM — jen indexy/metadata.
"""
from __future__ import annotations

import json
import re
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Callable
from urllib.parse import quote

from src.core.rom_catalog import RomBuild, xiaomi_region_from_build

Fetcher = Callable[[str], bytes]
MAX_INDEX_BYTES = 32 * 1024 * 1024
USER_AGENT = "ACID-FLASH ROM catalog (+https://github.com/waldwmar/ACID-FLASH-app)"


class RomProviderError(RuntimeError):
    pass


def default_fetcher(url: str) -> bytes:
    if not url.startswith("https://"):
        raise RomProviderError("Index lze stáhnout jen přes HTTPS.")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
        data = response.read(MAX_INDEX_BYTES + 1)
    if len(data) > MAX_INDEX_BYTES:
        raise RomProviderError("Index je příliš velký.")
    return data


def _date_from_ts(ts: object) -> str:
    try:
        return datetime.fromtimestamp(int(ts), timezone.utc).strftime("%Y-%m-%d")  # type: ignore[arg-type]
    except (TypeError, ValueError, OverflowError, OSError):
        return ""


def _int_or_none(value: object) -> int | None:
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


class RomProvider:
    provider = "base"
    official = False
    trust = "unknown"

    def __init__(self, fetcher: Fetcher | None = None) -> None:
        self.fetcher = fetcher or default_fetcher

    def build_url(self, codename: str) -> str:
        raise NotImplementedError

    def parse(self, payload: bytes, codename: str) -> list[RomBuild]:
        raise NotImplementedError

    def fetch(self, codename: str) -> list[RomBuild]:
        """Stáhne index a naparsuje; chyby sítě/formátu → RomProviderError."""
        url = self.build_url(codename)
        try:
            payload = self.fetcher(url)
        except RomProviderError:
            raise
        except Exception as exc:  # síť, HTTP, timeout
            raise RomProviderError(f"{self.provider}: stažení indexu selhalo: {exc}") from exc
        try:
            builds = self.parse(payload, codename)
        except RomProviderError:
            raise
        except Exception as exc:
            raise RomProviderError(f"{self.provider}: neplatný formát indexu: {exc}") from exc
        return [b for b in builds if b.url.startswith("https://")]


def _json(payload: bytes) -> object:
    try:
        return json.loads(payload.decode("utf-8", errors="strict"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RomProviderError(f"Neplatný JSON: {exc}") from exc


class LineageOSProvider(RomProvider):
    """download.lineageos.org/api/v2/devices/{codename}/builds (ověřeno 2026-12-27)."""
    provider, trust = "lineageos", "high"

    def build_url(self, codename: str) -> str:
        return f"https://download.lineageos.org/api/v2/devices/{quote(codename)}/builds"

    def parse(self, payload: bytes, codename: str) -> list[RomBuild]:
        data = _json(payload)
        if not isinstance(data, list):
            raise RomProviderError("LineageOS API nevrátilo seznam buildů.")
        builds: list[RomBuild] = []
        for entry in data:
            if not isinstance(entry, dict):
                continue
            for f in entry.get("files", []):
                if not isinstance(f, dict) or not str(f.get("filename", "")).endswith(".zip"):
                    continue  # boot/dtbo/vendor_boot img nejsou ROM balíčky
                name = f["filename"]
                version = name.split("-")[1] if name.count("-") >= 2 else ""
                builds.append(RomBuild(
                    provider=self.provider, codename=codename, url=str(f.get("url", "")),
                    filename=name, channel="community", package_type="ota_ab",
                    version=version, patch_level=str(f.get("os_patch_level", "")),
                    date=str(f.get("date") or entry.get("date") or ""),
                    size=_int_or_none(f.get("size")), sha256=str(f.get("sha256", "")),
                    trust=self.trust, notes=f"typ: {entry.get('type', f.get('type', ''))}",
                ))
        return builds


class _OtaJsonProvider(RomProvider):
    """Společný formát crDroid/Evolution X/iodéOS: {"response":[{...}]}."""
    branch = "14.0"

    def parse(self, payload: bytes, codename: str) -> list[RomBuild]:
        data = _json(payload)
        items = data.get("response") if isinstance(data, dict) else data
        if not isinstance(items, list):
            raise RomProviderError(f"{self.provider}: chybí seznam 'response'.")
        builds = []
        for item in items:
            if not isinstance(item, dict):
                continue
            url = str(item.get("download") or item.get("url") or "")
            if not url:
                continue
            builds.append(RomBuild(
                provider=self.provider, codename=codename, url=url,
                filename=str(item.get("filename", "")), channel="stable",
                package_type="ota_ab", version=str(item.get("version", "")),
                date=_date_from_ts(item.get("timestamp") or item.get("datetime")),
                size=_int_or_none(item.get("size")), sha256=str(item.get("sha256", "")),
                md5=str(item.get("md5", "")), trust=self.trust,
                required_vendor_firmware=str(item.get("firmware", "")),
                notes=str(item.get("buildtype", "")),
            ))
        return builds


class CrDroidProvider(_OtaJsonProvider):
    provider, trust, branch = "crdroid", "medium", "14.0"

    def build_url(self, codename: str) -> str:
        return ("https://raw.githubusercontent.com/crdroidandroid/"
                f"android_vendor_crDroidOTA/{self.branch}/{quote(codename)}.json")


class EvolutionXProvider(_OtaJsonProvider):
    provider, trust, branch = "evolutionx", "medium", "master"

    def build_url(self, codename: str) -> str:
        return f"https://raw.githubusercontent.com/Evolution-X/OTA/{self.branch}/builds/{quote(codename)}.json"


class IodeOSProvider(_OtaJsonProvider):
    provider, trust = "iodeos", "medium"

    def build_url(self, codename: str) -> str:
        return f"https://gitlab.com/iode/os/ota/-/raw/master/{quote(codename)}.json"


class GrapheneOSProvider(RomProvider):
    """Kanál soubor releases.grapheneos.org/{codename}-{channel}:
    '<build> <timestamp> <codename> <channel>' (ověřeno 2026-12-27).
    Z buildu se skládají factory + OTA URL; hashe GrapheneOS zveřejňuje
    v podepsaných metadatech, ne v tomto souboru."""
    provider, trust = "grapheneos", "high"

    def __init__(self, fetcher: Fetcher | None = None, channel: str = "stable") -> None:
        super().__init__(fetcher)
        self.channel = channel

    def build_url(self, codename: str) -> str:
        return f"https://releases.grapheneos.org/{quote(codename)}-{self.channel}"

    def parse(self, payload: bytes, codename: str) -> list[RomBuild]:
        text = payload.decode("utf-8", errors="replace").strip()
        # overview.json varianta: {"husky": {"stable": "2026121600", ...}}
        builds: list[RomBuild] = []
        if text.startswith("{"):
            data = _json(payload)
            channels = data.get(codename, {}) if isinstance(data, dict) else {}
            items = [(ch, str(v)) for ch, v in channels.items()] if isinstance(channels, dict) else []
        else:
            parts = text.split()
            if len(parts) < 1 or not parts[0].isdigit():
                raise RomProviderError("GrapheneOS: neočekávaný obsah kanálového souboru.")
            items = [(parts[3] if len(parts) > 3 else self.channel, parts[0])]
        for channel, version in items:
            if channel not in ("stable", "beta", "alpha"):
                continue
            for kind, ptype in (("factory", "factory_zip"), ("ota_update", "ota_ab")):
                builds.append(RomBuild(
                    provider=self.provider, codename=codename,
                    url=f"https://releases.grapheneos.org/{codename}-{kind}-{version}.zip",
                    channel=channel, package_type=ptype, version=version,
                    trust=self.trust,
                    notes="Hash ověřit z podepsaných metadat GrapheneOS (signify).",
                ))
        return builds


_PIXEL_LINK_RE = re.compile(
    r"https://dl\.google\.com/dl/android/aosp/"
    r"(?P<codename>[a-z0-9_]+)-(?P<build>[a-z0-9.]+)-(?P<kind>factory|ota)-(?P<hash>[0-9a-f]{8})\.zip")


class PixelProvider(RomProvider):
    """Factory/OTA stránky Google; parsuje dl.google.com odkazy. Stránka je
    JS-heavy — bez odkazů vrátí prázdný seznam (kurátorované vzory jsou
    v rom_sources.json). SHA-256 Google uvádí vedle odkazu v tabulce."""
    provider, official, trust = "pixel", True, "high"

    def __init__(self, fetcher: Fetcher | None = None, kind: str = "factory") -> None:
        super().__init__(fetcher)
        self.kind = kind  # factory | ota

    def build_url(self, codename: str) -> str:
        page = "images" if self.kind == "factory" else "ota"
        return f"https://developers.google.com/android/{page}"

    def parse(self, payload: bytes, codename: str) -> list[RomBuild]:
        html = payload.decode("utf-8", errors="replace")
        hashes: dict[str, str] = {}
        for m in _PIXEL_LINK_RE.finditer(html):
            tail = html[m.end():m.end() + 2000]
            hash_m = re.search(r"\b([0-9a-f]{64})\b", tail, re.IGNORECASE)
            if hash_m:
                hashes[m.group(0).rsplit("/", 1)[-1]] = hash_m.group(1).lower()
        builds = []
        for m in _PIXEL_LINK_RE.finditer(html):
            if m.group("codename") != codename:
                continue
            filename = m.group(0).rsplit("/", 1)[-1]
            builds.append(RomBuild(
                provider=self.provider, codename=codename, url=m.group(0),
                filename=filename, official=True, channel="stable",
                package_type="factory_zip" if m.group("kind") == "factory" else "ota_ab",
                version=m.group("build"), sha256=hashes.get(filename, ""),
                trust=self.trust,
            ))
        return builds


class XiaomiProvider(RomProvider):
    """Index Xiaomi Firmware Updater (latest.yml, ~1 MB, ověřeno 2026-12-27):
    YAML záznamy android/branch/codename/date/link/md5/method/name/size/version.
    Parsuje se bez PyYAML (jednoduché klíč: hodnota řádky)."""
    provider, official, trust = "xiaomi", True, "medium"

    def build_url(self, codename: str) -> str:
        return ("https://raw.githubusercontent.com/XiaomiFirmwareUpdater/"
                "miui-updates-tracker/master/data/latest.yml")

    def parse(self, payload: bytes, codename: str) -> list[RomBuild]:
        text = payload.decode("utf-8", errors="replace")
        builds: list[RomBuild] = []
        record: dict[str, str] = {}

        def flush(rec: dict[str, str]) -> None:
            if rec.get("codename", "").lower() != codename.lower() or not rec.get("link"):
                return
            method = rec.get("method", "").lower()
            builds.append(RomBuild(
                provider=self.provider, codename=codename, url=rec["link"],
                official=True,
                channel="beta" if "weekly" in rec.get("branch", "").lower() else "stable",
                package_type="fastboot_tgz" if method == "fastboot" else "recovery_zip",
                version=rec.get("version", ""), android=rec.get("android", ""),
                region=xiaomi_region_from_build(rec.get("version", "")),
                date=rec.get("date", "")[:10], md5=rec.get("md5", ""),
                size=_parse_human_size(rec.get("size", "")), trust=self.trust,
                notes=f"{rec.get('name', '')} ({rec.get('method', '')})".strip(),
            ))

        for line in text.splitlines():
            if line.startswith("- "):
                flush(record)
                record = {}
                line = line[2:]
            if ":" in line:
                key, _, value = line.partition(":")
                record[key.strip()] = value.strip().strip("'\"")
        flush(record)
        return builds


def _parse_human_size(text: str) -> int | None:
    m = re.match(r"([\d.]+)\s*(KB|MB|GB)", text or "", re.IGNORECASE)
    if not m:
        return None
    factor = {"KB": 1024, "MB": 1024 ** 2, "GB": 1024 ** 3}[m.group(2).upper()]
    return int(float(m.group(1)) * factor)


class EosProvider(RomProvider):
    """Listing images.ecloud.global/{channel}/{codename}/ — HTML s odkazy
    na .zip (+ .sha256sum). Stránka je částečně JS; parser bere href odkazy."""
    provider, trust = "eos", "high"

    def __init__(self, fetcher: Fetcher | None = None, channel: str = "stable") -> None:
        super().__init__(fetcher)
        self.channel = channel

    def build_url(self, codename: str) -> str:
        return f"https://images.ecloud.global/{self.channel}/{quote(codename)}/"

    def parse(self, payload: bytes, codename: str) -> list[RomBuild]:
        html = payload.decode("utf-8", errors="replace")
        builds = []
        for href in re.findall(r'href="([^"]+\.zip)"', html):
            url = href if href.startswith("https://") else \
                f"https://images.ecloud.global/{self.channel}/{codename}/{href.lstrip('/')}"
            name = url.rsplit("/", 1)[-1]
            date_m = re.search(r"(\d{8})", name)
            date = ""
            if date_m:
                d = date_m.group(1)
                date = f"{d[:4]}-{d[4:6]}-{d[6:]}"
            builds.append(RomBuild(
                provider=self.provider, codename=codename, url=url, filename=name,
                channel=self.channel if self.channel in ("stable", "community") else "community",
                package_type="ota_ab" if "ota" in name.lower() else "recovery_zip",
                date=date, trust=self.trust,
                notes="SHA-256 v souboru .sha256sum vedle buildu.",
            ))
        return builds


class CalyxOSProvider(RomProvider):
    """Factory obrazy release.calyxinstitute.org/{codename}-factory-{ver}.zip;
    verze se čte z get stránky (odkazy), hash z .sha256sum souboru."""
    provider, trust = "calyxos", "high"

    def build_url(self, codename: str) -> str:
        return "https://calyxos.org/get/"

    def parse(self, payload: bytes, codename: str) -> list[RomBuild]:
        html = payload.decode("utf-8", errors="replace")
        builds, seen = [], set()
        pattern = re.compile(
            r"https://release\.calyxinstitute\.org/"
            + re.escape(codename) + r"-factory-([\w.]+)\.zip")
        for m in pattern.finditer(html):
            if m.group(0) in seen:
                continue
            seen.add(m.group(0))
            builds.append(RomBuild(
                provider=self.provider, codename=codename, url=m.group(0),
                channel="stable", package_type="factory_zip", version=m.group(1),
                trust=self.trust, notes="SHA-256 v .sha256sum vedle buildu.",
            ))
        return builds


class FairphoneProvider(RomProvider):
    """Oficiální factory ZIPy Fairphone (support stránka / DigitalOcean CDN).
    Parser bere odkazy *.zip obsahující codename (FP4/FP5…)."""
    provider, official, trust = "fairphone", True, "high"

    def build_url(self, codename: str) -> str:
        return "https://support.fairphone.com/hc/en-us/articles/4405858220945"

    def parse(self, payload: bytes, codename: str) -> list[RomBuild]:
        html = payload.decode("utf-8", errors="replace")
        builds, seen = [], set()
        for url in re.findall(r'https://[^\s"<>]+\.zip', html):
            if codename.lower() not in url.lower() or url in seen:
                continue
            seen.add(url)
            builds.append(RomBuild(
                provider=self.provider, codename=codename, url=url, official=True,
                region="EU", channel="stable", package_type="factory_zip",
                trust=self.trust,
            ))
        return builds


class AsusProvider(RomProvider):
    """ASUS Download Center — odkazy na firmware ZIPy pro daný model/codename."""
    provider, official, trust = "asus", True, "medium"

    def build_url(self, codename: str) -> str:
        return "https://www.asus.com/support/Download-Center/"

    def parse(self, payload: bytes, codename: str) -> list[RomBuild]:
        html = payload.decode("utf-8", errors="replace")
        builds, seen = [], set()
        for url in re.findall(r'https://[^\s"<>]+\.zip', html):
            if codename.lower() not in url.lower() or url in seen:
                continue
            seen.add(url)
            builds.append(RomBuild(
                provider=self.provider, codename=codename, url=url, official=True,
                channel="stable", package_type="recovery_zip", trust=self.trust,
                notes="ASUS firmware (UL-…-user.zip), instalace přes recovery/aktualizaci.",
            ))
        return builds


class NothingArchiveProvider(RomProvider):
    """Nothing Archive (GitHub): README/index s odkazy na oficiální OTA ZIPy.
    Parser bere https odkazy na .zip obsahující codename."""
    provider, official, trust = "nothing", True, "medium"

    def build_url(self, codename: str) -> str:
        return "https://raw.githubusercontent.com/spike0en/nothing_archive/main/README.md"

    def parse(self, payload: bytes, codename: str) -> list[RomBuild]:
        text = payload.decode("utf-8", errors="replace")
        builds, seen = [], set()
        for url in re.findall(r'https://[^\s"<>)\]]+\.zip', text):
            if codename.lower() not in url.lower() or url in seen:
                continue
            seen.add(url)
            builds.append(RomBuild(
                provider=self.provider, codename=codename, url=url, official=True,
                channel="beta" if "beta" in url.lower() else "stable",
                package_type="ota_ab", trust=self.trust,
                notes="Oficiální OTA z archivu Nothing Archive.",
            ))
        return builds


class XiaomiEuProvider(RomProvider):
    """Xiaomi.eu přes SourceForge RSS. Cache: poslední payload v paměti
    (RSS je velké/pomalé); ``cache_ttl`` v sekundách."""
    provider, trust = "xiaomi_eu", "medium"

    def __init__(self, fetcher: Fetcher | None = None, cache_ttl: int = 3600) -> None:
        super().__init__(fetcher)
        self.cache_ttl = cache_ttl
        self._cache: tuple[float, bytes] | None = None

    def build_url(self, codename: str) -> str:
        return ("https://sourceforge.net/projects/xiaomi-eu-multilang-miui-roms/"
                "rss?path=/xiaomi.eu")

    def fetch(self, codename: str) -> list[RomBuild]:
        import time
        now = time.monotonic()
        if self._cache and now - self._cache[0] < self.cache_ttl:
            return self.parse(self._cache[1], codename)
        url = self.build_url(codename)
        try:
            payload = self.fetcher(url)
        except Exception as exc:
            raise RomProviderError(f"xiaomi_eu: stažení RSS selhalo: {exc}") from exc
        self._cache = (now, payload)
        return self.parse(payload, codename)

    def parse(self, payload: bytes, codename: str) -> list[RomBuild]:
        try:
            root = ET.fromstring(payload)
        except ET.ParseError as exc:
            raise RomProviderError(f"xiaomi_eu: neplatné RSS: {exc}") from exc
        builds = []
        for item in root.iter("item"):
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            if codename.lower() not in title.lower() or not link.startswith("https://"):
                continue
            if not title.lower().endswith((".zip", ".tgz")):
                continue
            builds.append(RomBuild(
                provider=self.provider, codename=codename, url=link,
                filename=title.rsplit("/", 1)[-1], region="EU",
                channel="beta" if "weekly" in title.lower() or "beta" in title.lower() else "stable",
                package_type="fastboot_tgz" if title.lower().endswith(".tgz") else "recovery_zip",
                trust=self.trust, notes="Neoficiální Xiaomi.eu (upravená HyperOS/MIUI).",
            ))
        return builds


class GsiTrebleDroidProvider(RomProvider):
    """GitHub releases TrebleDroid — system-*.img.xz assety (ověřeno 2026-12-27)."""
    provider, trust = "gsi_trebledroid", "medium"

    def build_url(self, codename: str) -> str:
        return "https://api.github.com/repos/TrebleDroid/treble_experimentations/releases?per_page=5"

    def parse(self, payload: bytes, codename: str) -> list[RomBuild]:
        data = _json(payload)
        if not isinstance(data, list):
            raise RomProviderError("TrebleDroid: GitHub API nevrátilo seznam releases.")
        builds = []
        for release in data:
            if not isinstance(release, dict):
                continue
            date = str(release.get("published_at", ""))[:10]
            for asset in release.get("assets", []):
                name = str(asset.get("name", ""))
                if not (name.startswith("system-") and name.endswith((".img.xz", ".img"))):
                    continue
                builds.append(RomBuild(
                    provider=self.provider, codename=codename or "gsi",
                    url=str(asset.get("browser_download_url", "")), filename=name,
                    variants=["gsi"], channel="community", package_type="gsi_system",
                    version=str(release.get("tag_name", "")), date=date,
                    size=_int_or_none(asset.get("size")), trust=self.trust,
                    notes="GSI system image (xz nutno rozbalit); vyžaduje Treble zařízení.",
                ))
        return builds


PROVIDERS: dict[str, type[RomProvider]] = {
    cls.provider: cls for cls in (
        LineageOSProvider, CrDroidProvider, EvolutionXProvider, GrapheneOSProvider,
        PixelProvider, XiaomiProvider, FairphoneProvider, AsusProvider,
        NothingArchiveProvider, EosProvider, IodeOSProvider, CalyxOSProvider,
        XiaomiEuProvider, GsiTrebleDroidProvider,
    )
}


def get_provider(name: str, fetcher: Fetcher | None = None) -> RomProvider:
    try:
        return PROVIDERS[name](fetcher)
    except KeyError:
        raise RomProviderError(f"Neznámý ROM zdroj: {name}") from None
