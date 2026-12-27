"""ROM katalog: datové modely, validace, offline zdroje, filtry a řazení.

Čistě datová vrstva větve ROM — žádná síť, žádný flash. Adaptéry zdrojů
jsou v :mod:`src.core.rom_providers`, stahování v ``rom_downloader``.
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

REGIONS = ("EU", "Global", "EEA", "CN", "IN", "ID", "RU", "TR", "TW", "US", "JP", "KR", "unknown")
CHANNELS = ("stable", "beta", "alpha", "community", "nightly")
PACKAGE_TYPES = (
    "ota_ab", "ota_non_ab", "ota_hybrid", "factory_zip", "fastboot_zip",
    "fastboot_tgz", "initial_images", "gsi_system", "odin_tar", "sp_flash",
    "recovery_zip", "unknown",
)
TRUST_LEVELS = ("high", "medium", "low", "unknown")
MODES = ("adb", "fastboot", "fastbootd", "recovery", "sideload", "download", "edl", "unknown")

# Xiaomi/HyperOS region suffix in build numbers, e.g. OS1.0.x.0.UMAEUXM.
XIAOMI_REGION_SUFFIX = {
    "EUXM": "EU", "MIXM": "Global", "CNXM": "CN", "INXM": "IN", "IDXM": "ID",
    "RUXM": "RU", "TRXM": "TR", "TWXM": "TW", "JPXM": "JP", "KRXM": "KR",
}
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_MD5_RE = re.compile(r"^[0-9a-fA-F]{32}$")
_CODENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,63}$")


class RomCatalogError(RuntimeError):
    pass


@dataclass
class DeviceProfile:
    """Snapshot připojeného (nebo ručně zadaného) zařízení pro výběr ROM."""
    codename: str = ""
    model: str = ""
    brand: str = ""
    region: str = ""          # EU/Global/EEA/CN… nebo CSC/SKU kód
    csc: str = ""             # Samsung CSC / Xiaomi region kód
    sku: str = ""
    build: str = ""           # fingerprint / build number
    android: str = ""
    patch_level: str = ""     # YYYY-MM-DD
    unlocked: bool | None = None
    slot: str = ""            # a / b / ""
    mode: str = "unknown"     # adb/fastboot/…
    serial: str = ""

    def validate(self) -> list[str]:
        errors: list[str] = []
        if self.codename and not _CODENAME_RE.match(self.codename):
            errors.append(f"Neplatný codename: {self.codename!r}")
        if self.mode not in MODES:
            errors.append(f"Neznámý režim: {self.mode!r}")
        if self.slot not in ("", "a", "b", "_a", "_b"):
            errors.append(f"Neplatný slot: {self.slot!r}")
        if self.patch_level and not re.match(r"^\d{4}-\d{2}(-\d{2})?$", self.patch_level):
            errors.append(f"Neplatný patch level: {self.patch_level!r}")
        return errors


@dataclass
class RomBuild:
    """Jeden stažitelný build z jednoho zdroje."""
    provider: str
    codename: str
    url: str
    filename: str = ""
    variants: list[str] = field(default_factory=list)  # další podporované codenames
    region: str = "Global"
    official: bool = False
    channel: str = "stable"
    package_type: str = "unknown"
    version: str = ""
    android: str = ""
    patch_level: str = ""
    date: str = ""            # ISO YYYY-MM-DD
    size: int | None = None
    sha256: str = ""
    md5: str = ""
    trust: str = "unknown"
    required_vendor_firmware: str = ""
    notes: str = ""

    def __post_init__(self) -> None:
        if not self.filename and self.url:
            self.filename = self.url.rstrip("/").rsplit("/", 1)[-1].split("?")[0]
        self.sha256 = self.sha256.strip().lower()
        self.md5 = self.md5.strip().lower()
        if self.codename and self.codename not in self.variants:
            self.variants = [self.codename, *self.variants]

    def validate(self) -> list[str]:
        errors: list[str] = []
        if not self.provider:
            errors.append("Chybí provider.")
        if not self.codename or not _CODENAME_RE.match(self.codename):
            errors.append(f"Neplatný codename: {self.codename!r}")
        if not self.url.startswith("https://"):
            errors.append("URL musí být HTTPS.")
        if self.region not in REGIONS:
            errors.append(f"Neznámý region: {self.region!r}")
        if self.channel not in CHANNELS:
            errors.append(f"Neznámý kanál: {self.channel!r}")
        if self.package_type not in PACKAGE_TYPES:
            errors.append(f"Neznámý typ balíčku: {self.package_type!r}")
        if self.trust not in TRUST_LEVELS:
            errors.append(f"Neznámá úroveň důvěry: {self.trust!r}")
        if self.sha256 and not _SHA256_RE.match(self.sha256):
            errors.append("SHA-256 musí mít 64 hex znaků.")
        if self.md5 and not _MD5_RE.match(self.md5):
            errors.append("MD5 musí mít 32 hex znaků.")
        if self.size is not None and self.size < 0:
            errors.append("Velikost nesmí být záporná.")
        if self.date and not re.match(r"^\d{4}-\d{2}-\d{2}$", self.date):
            errors.append(f"Datum musí být YYYY-MM-DD: {self.date!r}")
        return errors

    @property
    def is_valid(self) -> bool:
        return not self.validate()

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "RomBuild":
        known = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in data.items() if k in known})


@dataclass(frozen=True)
class RomSource:
    provider: str
    name: str
    type: str
    official: bool
    channels: tuple[str, ...]
    regions: tuple[str, ...]
    url_patterns: tuple[str, ...]
    license: str
    attribution: str
    trust: str
    homepage: str = ""


def default_sources_path() -> Path:
    return Path(__file__).resolve().parent / "data" / "rom_sources.json"


def load_sources(path: str | Path | None = None) -> list[RomSource]:
    """Načte offline snapshot katalogu zdrojů (bez sítě)."""
    source_path = Path(path) if path else default_sources_path()
    try:
        data = json.loads(source_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RomCatalogError(f"Nelze načíst katalog zdrojů {source_path}: {exc}") from exc
    if data.get("schema") != 1 or not isinstance(data.get("sources"), list):
        raise RomCatalogError("Neplatné schéma katalogu zdrojů.")
    sources: list[RomSource] = []
    for item in data["sources"]:
        try:
            sources.append(RomSource(
                provider=item["provider"], name=item["name"], type=item["type"],
                official=bool(item["official"]), channels=tuple(item["channels"]),
                regions=tuple(item["regions"]), url_patterns=tuple(item["url_patterns"]),
                license=item["license"], attribution=item["attribution"],
                trust=item["trust"], homepage=item.get("homepage", ""),
            ))
        except (KeyError, TypeError) as exc:
            raise RomCatalogError(f"Neplatný záznam zdroje: {item!r}") from exc
    return sources


def xiaomi_region_from_build(build: str) -> str:
    """OS1.0.5.0.UMAEUXM → EU; neznámý suffix → 'unknown'."""
    upper = (build or "").upper()
    for suffix, region in XIAOMI_REGION_SUFFIX.items():
        if suffix in upper:
            return region
    return "unknown"


def filter_builds(
    builds: list[RomBuild], *, official: bool | None = None,
    channels: tuple[str, ...] | None = None, regions: tuple[str, ...] | None = None,
    codename: str = "", include_beta: bool = True,
) -> list[RomBuild]:
    """Filtry pro UI: oficiální/neoficiální, beta, region EU/Global, codename."""
    result = []
    for build in builds:
        if official is not None and build.official is not official:
            continue
        if not include_beta and build.channel in ("beta", "alpha", "nightly"):
            continue
        if channels and build.channel not in channels:
            continue
        if regions and build.region not in regions:
            continue
        if codename and codename not in build.variants:
            continue
        result.append(build)
    return result


_CHANNEL_RANK = {"stable": 0, "community": 1, "beta": 2, "nightly": 3, "alpha": 4}
_TRUST_RANK = {"high": 0, "medium": 1, "low": 2, "unknown": 3}


def sort_builds(builds: list[RomBuild], *, prefer_region: str = "") -> list[RomBuild]:
    """Oficiální a stabilní první, pak nejnovější datum, preferovaný region."""
    def key(b: RomBuild) -> tuple:
        return (
            0 if b.official else 1,
            _CHANNEL_RANK.get(b.channel, 9),
            0 if prefer_region and b.region == prefer_region else 1,
            _TRUST_RANK.get(b.trust, 9),
            # datum sestupně přes negaci číselné podoby
            -int(b.date.replace("-", "")) if b.date else 0,
            b.provider, b.filename,
        )
    return sorted(builds, key=key)


def compatibility_warnings(profile: DeviceProfile, build: RomBuild) -> list[str]:
    """Orientační varování (nenahrazuje ověření při flashi)."""
    warnings: list[str] = []
    if profile.codename and profile.codename not in build.variants:
        warnings.append(
            f"Build je pro {', '.join(build.variants)}, zařízení hlásí {profile.codename}.")
    if profile.region and build.region not in ("Global", "unknown") \
            and profile.region != build.region:
        warnings.append(f"Region buildu {build.region} ≠ region zařízení {profile.region}.")
    if profile.unlocked is False and not build.official:
        warnings.append("Bootloader je zamčený — neoficiální ROM nelze nainstalovat.")
    if build.required_vendor_firmware:
        warnings.append(f"Vyžaduje vendor firmware: {build.required_vendor_firmware}")
    if not build.sha256 and not build.md5:
        warnings.append("Zdroj neuvádí hash — integritu nelze ověřit.")
    return warnings
