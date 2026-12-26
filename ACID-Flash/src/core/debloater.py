"""Rootless Android system-app management using serial-scoped ADB.

The UAD-NG community package catalogue ships as a bundled snapshot
(``src/core/data/uad_lists.json``, see ``NOTICE-UAD-NG.md``) so the module
works offline; downloading a fresh copy is explicit, validated, and cached
locally, and a valid downloaded cache takes precedence over the snapshot.
All device-changing operations are scoped to one Android user/profile and
every batch change is journalled locally so the last batch can be undone.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import urllib.request
import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable


CATALOG_URL = (
    "https://raw.githubusercontent.com/Universal-Debloater-Alliance/"
    "universal-android-debloater-next-generation/refs/heads/main/resources/assets/uad_lists.json"
)
MAX_CATALOG_BYTES = 8 * 1024 * 1024
MAX_PACKAGES = 20_000
MAX_IMPORT_BYTES = 1024 * 1024
MAX_IMPORT_PACKAGES = 5_000
MAX_BATCH_PACKAGES = 500
STATE_ENABLED = "Povoleno"
STATE_DISABLED = "Zakázáno"
STATE_REMOVED = "Odebráno"
_STATE_KEYS = {STATE_ENABLED: "enabled", STATE_DISABLED: "disabled", STATE_REMOVED: "removed"}
_SERIAL_RE = re.compile(r"[A-Za-z0-9._:-]{1,128}\Z")
# Upstream catalogue also contains single-label system packages (android, oplus, ...).
_PACKAGE_RE = re.compile(r"[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)*\Z")
_USER_RE = re.compile(r"UserInfo\{(\d+):([^:}]*)(?::([^}]*))?\}")

# These are core Android/account/telephony components, not normal debloat targets.
# OEM launchers and vendor system apps are intentionally not hard-coded here.
_HARD_PROTECTED = frozenset({
    "android",
    "com.android.systemui",
    "com.android.settings",
    "com.android.phone",
    "com.android.server.telecom",
    "com.android.providers.telephony",
    "com.android.providers.settings",
    "com.android.permissioncontroller",
    "com.google.android.permissioncontroller",
    "com.google.android.gms",
    "com.google.android.gsf",
    "com.android.vending",
    "com.android.providers.contacts",
    "com.android.providers.downloads",
    # Common default launchers (vendor variants differ; the community list is advisory).
    "com.android.launcher3",
    "com.miui.home",
    "com.google.android.apps.nexuslauncher",
    "com.sec.android.app.launcher",
    "com.oppo.launcher",
    "com.coloros.launcher",
    "com.realme.launcher",
    "com.oneplus.launcher",
    "com.huawei.android.launcher",
    "com.motorola.launcher3",
    "com.vivo.launcher",
    "com.bbk.launcher2",
    "com.transsion.XOSLauncher",
    # Common input methods; never offer these for package removal.
    "com.google.android.inputmethod.latin",
    "com.android.inputmethod.latin",
    "com.samsung.android.honeyboard",
    "com.touchtype.swiftkey",
    "com.baidu.input",
    "com.sohu.inputmethod.sogou",
    "com.iflytek.inputmethod",
})

_REMOVAL_LABELS = {
    "Recommended": "Doporučeno",
    "Advanced": "Pokročilé",
    "Expert": "Expertní",
    "Unsafe": "Nebezpečné",
}

# Known Package Manager failures translated for the UI, each with a practical
# next step. Matched case-insensitively against the raw PM output.
_PM_ERROR_HINTS: tuple[tuple[str, str], ...] = (
    ("delete_failed_device_policy_manager",
     "Odebrání blokuje správa zařízení (Device Policy / MDM). Balíček spravuje firemní politika; zkus místo odebrání akci Vypnout, případně se obrať na správce zařízení."),
    ("delete_failed_internal_error",
     "Package Manager odmítl odebrání kvůli vnitřní chybě, často jde o chráněný OEM balíček. Zkus balíček místo odebrání vypnout."),
    ("install_failed_invalid_apk",
     "Systémový APK balíčku je poškozený nebo neúplný, obnova přes install-existing není možná. Pomůže až aktualizace firmwaru nebo tovární nastavení."),
    ("install_failed_version_downgrade",
     "V profilu je novější verze balíčku, než jakou lze obnovit. Zkus nejdřív odinstalovat aktualizace aplikace v Nastavení."),
    ("unknown package",
     "Package Manager balíček v tomto profilu nezná. Zkontroluj přesný identifikátor a zvolený Android profil a obnov seznam aplikací."),
    ("not installed for",
     "Balíček není pro tento profil nainstalovaný. Pokud byl odebrán, použij akci Obnovit (install-existing)."),
    ("cannot disable",
     "Tento balíček nelze vypnout, Android ho považuje za nezbytný. Nech ho povolený."),
    ("shell cannot change component state",
     "ADB shell nemá oprávnění měnit stav tohoto balíčku (chráněná systémová součást). Zásah není bez rootu možný."),
    ("securityexception",
     "Android operaci odmítl z bezpečnostních důvodů (chráněný balíček nebo politika zařízení). Zkus místo odebrání vypnutí, případně balíček nech být."),
    ("permission denial",
     "Chybí oprávnění k operaci. Zkontroluj, že je ADB autorizované a zařízení odemčené, a zkus to znovu."),
    ("device offline",
     "Zařízení je offline. Zkontroluj kabel / bezdrátové ADB připojení a potvrzení na telefonu."),
    ("device unauthorized",
     "ADB připojení není na telefonu potvrzené. Odemkni telefon a potvrď dialog ladění USB."),
    ("failure [",
     "Package Manager operaci odmítl. Podrobnost je v původní hlášce výše; u chráněných OEM balíčků často pomůže místo odebrání vypnutí."),
)


class DebloaterError(RuntimeError):
    """Raised when package discovery or management cannot be completed."""


@dataclass(frozen=True)
class AndroidUser:
    user_id: int
    name: str
    current: bool = False


@dataclass(frozen=True)
class PackageCatalogEntry:
    package: str
    source: str = "Unknown"
    description: str = "Balíček není v komunitní databázi UAD-NG. Jeho účel nebyl ověřen."
    dependencies: tuple[str, ...] = ()
    needed_by: tuple[str, ...] = ()
    labels: tuple[str, ...] = ()
    removal: str = "Unknown"

    @property
    def localized_removal(self) -> str:
        return _REMOVAL_LABELS.get(self.removal, "Neznámé")


@dataclass(frozen=True)
class AndroidPackageRecord:
    package: str
    user_id: int
    is_system: bool
    state: str
    catalog: PackageCatalogEntry
    # Enrichment (package 2): filled asynchronously by fetch_package_metadata /
    # fetch_device_roles; empty/None means "not loaded (yet)" and the UI
    # degrades to the plain package list.
    label: str = ""
    version_name: str = ""
    version_code: str = ""
    size_bytes: int | None = None
    apk_paths: tuple[str, ...] = ()
    protection_reason: str = ""
    ota_warning: bool = False

    @property
    def state_key(self) -> str:
        return _STATE_KEYS.get(self.state, "unknown")

    @property
    def display_name(self) -> str:
        return self.label or self.package

    @property
    def is_protected(self) -> bool:
        return self.package in _HARD_PROTECTED or bool(self.protection_reason)

    @property
    def can_recommend_removal(self) -> bool:
        return (
            self.is_system
            and self.state != STATE_REMOVED
            and self.catalog.removal == "Recommended"
            and not self.is_protected
            and not self.ota_warning
        )


@dataclass(frozen=True)
class DebloatOperationResult:
    package: str
    action: str
    success: bool
    message: str


@dataclass(frozen=True)
class DebloatSnapshot:
    serial: str
    user_id: int
    created_at: str
    states: dict[str, str]


@dataclass(frozen=True)
class CatalogInfo:
    """Which catalogue copy is in use: downloaded cache, bundled snapshot, none."""

    source: str  # "downloaded" | "bundled" | "none"
    entries: int
    date: str | None = None
    path: Path | None = None

    def describe(self) -> str:
        if self.source == "downloaded":
            when = f" z {self.date}" if self.date else ""
            return f"Používá se stažená databáze UAD-NG{when} ({self.entries} záznamů)."
        if self.source == "bundled":
            when = f" ze dne {self.date}" if self.date else ""
            return (
                f"Používá se přibalený snapshot databáze UAD-NG{when} ({self.entries} záznamů). "
                "Pro nejnovější data stáhni aktualizaci."
            )
        return "Databáze UAD-NG není dostupná; balíčky se zobrazí bez doporučení."


@dataclass(frozen=True)
class CatalogDiff:
    added: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()
    changed: tuple[str, ...] = ()

    def describe(self) -> str:
        return (
            f"Oproti předchozí databázi: +{len(self.added)} nových, "
            f"-{len(self.removed)} odebraných, {len(self.changed)} změněných záznamů."
        )


@dataclass(frozen=True)
class SelectionImport:
    packages: tuple[str, ...]
    invalid: tuple[str, ...] = ()
    duplicates: int = 0


@dataclass(frozen=True)
class HistoryEntry:
    entry_id: str
    created_at: str
    finished_at: str
    serial: str
    user_id: int
    action: str
    packages: tuple[str, ...]
    previous_states: dict[str, str]
    results: tuple[DebloatOperationResult, ...] = ()
    status: str = "completed"
    note: str = ""
    path: Path | None = field(default=None, compare=False)

    @property
    def succeeded(self) -> int:
        return sum(1 for item in self.results if item.success)

    def describe(self) -> str:
        when = self.created_at.replace("T", " ")[:16]
        action = {
            "uninstall": "Odebrání", "disable": "Vypnutí", "enable": "Povolení",
            "restore": "Obnova", "undo": "Vrácení dávky", "snapshot": "Obnova snapshotu",
            "root-delete": "Smazání z /system (root)", "magisk-hide": "Skrytí přes Magisk",
        }.get(self.action, self.action)
        outcome = f"{self.succeeded}/{len(self.results)} OK" if self.results else "bez výsledků (nedokončeno)"
        return f"{when}  {action}  •  {len(self.packages)} balíčků  •  {outcome}"


@dataclass(frozen=True)
class UndoPreview:
    entry: HistoryEntry
    steps: tuple[tuple[str, tuple[str, ...]], ...]
    skipped: tuple[str, ...] = ()
    risky_packages: tuple[str, ...] = ()


class AndroidDebloater:
    """List and change package state for a selected Android user without root."""

    def __init__(
        self,
        adb_path: str | None = None,
        catalog_path: str | Path | None = None,
        runner: Callable | None = None,
        catalog_fetcher: Callable[[str], bytes] | None = None,
        bundled_catalog_path: str | Path | None = None,
        history_dir: str | Path | None = None,
        backup_dir: str | Path | None = None,
        preset_dir: str | Path | None = None,
    ) -> None:
        self.adb_path = adb_path
        self.catalog_path = Path(catalog_path) if catalog_path else self._default_catalog_path()
        self.bundled_catalog_path = (
            Path(bundled_catalog_path) if bundled_catalog_path else self._default_bundled_catalog_path()
        )
        self.history_dir = Path(history_dir) if history_dir else self._default_history_dir()
        self.backup_dir = Path(backup_dir) if backup_dir else self._app_data_root() / "debloat-backups"
        self.preset_dir = Path(preset_dir) if preset_dir else self._app_data_root() / "debloat-presets"
        # Per-device enrichment caches: (serial, user_id) -> (timestamp, value).
        self._metadata_cache: dict[tuple[str, int], tuple[float, dict]] = {}
        self._roles_cache: dict[tuple[str, int], tuple[float, object]] = {}
        self._runner = runner or subprocess.run
        self._catalog_fetcher = catalog_fetcher or self._fetch_catalog_bytes
        self._catalog: dict[str, PackageCatalogEntry] = {}
        self._catalog_loaded = False
        self._catalog_source = "none"
        self._catalog_date: str | None = None
        self._catalog_active_path: Path | None = None
        self.last_catalog_diff: CatalogDiff | None = None

    @staticmethod
    def _app_data_root() -> Path:
        base = os.environ.get("APPDATA") or os.environ.get("LOCALAPPDATA")
        root = Path(base) if base else Path.home() / ".config"
        return root / "ACIDFlash"

    @classmethod
    def _default_catalog_path(cls) -> Path:
        return cls._app_data_root() / "cache" / "uad_lists.json"

    @classmethod
    def _default_history_dir(cls) -> Path:
        return cls._app_data_root() / "debloat-history"

    @staticmethod
    def _default_bundled_catalog_path() -> Path:
        relative = Path("src") / "core" / "data" / "uad_lists.json"
        candidates = [Path(__file__).resolve().parent / "data" / "uad_lists.json"]
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(Path(meipass) / relative)
        exe_dir = Path(sys.executable).resolve().parent
        candidates.append(exe_dir / "_internal" / relative)
        candidates.append(exe_dir / relative)
        for candidate in candidates:
            if candidate.is_file():
                return candidate
        return candidates[0]

    @staticmethod
    def _fetch_catalog_bytes(url: str) -> bytes:
        request = urllib.request.Request(
            url,
            headers={"User-Agent": "ACID-FLASH-Debloater/0.58.0", "Accept": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=25) as response:
            raw = response.read(MAX_CATALOG_BYTES + 1)
        if len(raw) > MAX_CATALOG_BYTES:
            raise DebloaterError("Komunitní databáze překračuje limit 8 MiB.")
        return raw

    @staticmethod
    def _validate_serial(serial: str) -> None:
        if not _SERIAL_RE.fullmatch(serial or ""):
            raise DebloaterError("Neplatné sériové číslo ADB zařízení.")

    @staticmethod
    def _validate_package(package: str) -> None:
        if package not in {"android"} and not _PACKAGE_RE.fullmatch(package or ""):
            raise DebloaterError(f"Neplatný identifikátor balíčku: {package!r}.")

    @staticmethod
    def is_valid_package(package: str) -> bool:
        return package == "android" or bool(_PACKAGE_RE.fullmatch(package or ""))

    @staticmethod
    def _validate_user_id(user_id: int | str) -> int:
        try:
            value = int(user_id)
        except (TypeError, ValueError) as exc:
            raise DebloaterError("Android user ID musí být celé číslo.") from exc
        if value < 0 or value > 9999:
            raise DebloaterError("Android user ID je mimo povolený rozsah 0–9999.")
        return value

    def _adb(self) -> str:
        import shutil
        candidate = Path(self.adb_path).expanduser() if self.adb_path else None
        if candidate and candidate.is_file():
            return str(candidate.resolve())
        found = shutil.which("adb")
        if found:
            return str(Path(found).resolve())
        raise DebloaterError("ADB nebylo nalezeno. Nastav Android Platform Tools v Nastavení.")

    def _run(self, args: list[str], timeout: int = 45) -> tuple[str, str, int | None]:
        try:
            proc = self._runner(
                args,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return proc.stdout or "", proc.stderr or "", proc.returncode
        except subprocess.TimeoutExpired:
            return "", f"Příkaz překročil časový limit ({timeout} s).", None
        except OSError as exc:
            return "", str(exc), None

    def _require_device(self, serial: str) -> None:
        self._validate_serial(serial)
        out, err, code = self._run([self._adb(), "-s", serial, "get-state"], timeout=15)
        if code != 0 or out.strip() != "device":
            raise DebloaterError((out + "\n" + err).strip() or "Zařízení není online nebo nemá potvrzené ADB oprávnění.")

    @staticmethod
    def _parse_package_lines(output: str) -> set[str]:
        packages: set[str] = set()
        for line in output.splitlines():
            line = line.strip()
            if not line.startswith("package:"):
                continue
            package = line.partition(":")[2].strip().split("=", 1)[-1]
            if package == "android" or _PACKAGE_RE.fullmatch(package):
                packages.add(package)
        return packages

    @staticmethod
    def parse_users(output: str) -> list[AndroidUser]:
        users: list[AndroidUser] = []
        for match in _USER_RE.finditer(output or ""):
            user_id = int(match.group(1))
            name = (match.group(2) or f"User {user_id}").strip() or f"User {user_id}"
            flags = (match.group(3) or "").casefold()
            users.append(AndroidUser(user_id, name, "current" in flags))
        if not users and "0" in (output or ""):
            users.append(AndroidUser(0, "Owner", True))
        return users

    @staticmethod
    def parse_current_user_id(output: str) -> int | None:
        """Parse the integer emitted by `cmd activity get-current-user` / `am get-current-user`."""
        match = re.search(r"(?m)^\s*(\d+)\s*$", output or "")
        if not match:
            return None
        value = int(match.group(1))
        return value if 0 <= value <= 9999 else None

    def list_users(self, serial: str) -> list[AndroidUser]:
        self._require_device(serial)
        out, err, code = self._run([self._adb(), "-s", serial, "shell", "pm", "list", "users"])
        if code != 0:
            raise DebloaterError((out + "\n" + err).strip() or "Nepodařilo se načíst Android uživatele.")
        users = self.parse_users(out)

        # The flags printed by `pm list users` are not consistent across OEMs and
        # Android releases. Ask ActivityManager for the active foreground user.
        current_out, _, current_code = self._run(
            [self._adb(), "-s", serial, "shell", "cmd", "activity", "get-current-user"], timeout=15
        )
        current_id = self.parse_current_user_id(current_out) if current_code == 0 else None
        if current_id is None:
            current_out, _, current_code = self._run(
                [self._adb(), "-s", serial, "shell", "am", "get-current-user"], timeout=15
            )
            current_id = self.parse_current_user_id(current_out) if current_code == 0 else None
        if current_id is not None:
            users = [AndroidUser(item.user_id, item.name, item.user_id == current_id) for item in users]
        return sorted(users, key=lambda item: (not item.current, item.user_id))

    # ------------------------------------------------------------------ #
    # Catalogue: downloaded cache > bundled snapshot > empty (offline-first)
    # ------------------------------------------------------------------ #
    def load_catalog(self, force_refresh: bool = False) -> dict[str, PackageCatalogEntry]:
        if self._catalog_loaded and not force_refresh:
            return dict(self._catalog)
        if force_refresh:
            previous = dict(self._catalog) if self._catalog_loaded else self.load_catalog()
            try:
                raw = self._catalog_fetcher(CATALOG_URL)
                parsed = self._parse_catalog_bytes(raw)
                self._write_catalog_cache(raw)
            except Exception as exc:
                raise DebloaterError(
                    f"Aktualizace UAD-NG databáze selhala: {exc}. "
                    "Zůstává v platnosti dosavadní (stažená nebo přibalená) databáze; "
                    "všechny funkce Debloateru fungují i offline."
                ) from exc
            self.last_catalog_diff = CatalogDiff(
                added=tuple(sorted(set(parsed) - set(previous))),
                removed=tuple(sorted(set(previous) - set(parsed))),
                changed=tuple(sorted(
                    pkg for pkg in set(parsed) & set(previous) if parsed[pkg] != previous[pkg]
                )),
            )
            self._catalog = parsed
            self._catalog_loaded = True
            self._catalog_source = "downloaded"
            self._catalog_date = datetime.now(timezone.utc).date().isoformat()
            self._catalog_active_path = self.catalog_path
            return dict(parsed)
        # Downloaded cache first; an invalid cache is never trusted.
        if self.catalog_path.is_file():
            try:
                raw = self.catalog_path.read_bytes()
                self._catalog = self._parse_catalog_bytes(raw)
                self._catalog_loaded = True
                self._catalog_source = "downloaded"
                self._catalog_date = datetime.fromtimestamp(
                    self.catalog_path.stat().st_mtime, timezone.utc
                ).date().isoformat()
                self._catalog_active_path = self.catalog_path
                return dict(self._catalog)
            except Exception:
                self._catalog = {}
        # Bundled complete snapshot: full offline fallback.
        if self.bundled_catalog_path.is_file():
            try:
                raw = self.bundled_catalog_path.read_bytes()
                self._catalog = self._parse_catalog_bytes(raw)
                self._catalog_loaded = True
                self._catalog_source = "bundled"
                self._catalog_date = self._bundled_catalog_date()
                self._catalog_active_path = self.bundled_catalog_path
                return dict(self._catalog)
            except Exception:
                self._catalog = {}
        self._catalog_loaded = True
        self._catalog_source = "none"
        self._catalog_date = None
        self._catalog_active_path = None
        return dict(self._catalog)

    def _bundled_catalog_date(self) -> str | None:
        meta = self.bundled_catalog_path.with_name("uad_lists.meta.json")
        try:
            payload = json.loads(meta.read_text(encoding="utf-8"))
            date = payload.get("snapshot_date")
            if isinstance(date, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
                return date
        except (OSError, json.JSONDecodeError):
            pass
        try:
            return datetime.fromtimestamp(
                self.bundled_catalog_path.stat().st_mtime, timezone.utc
            ).date().isoformat()
        except OSError:
            return None

    def catalog_info(self) -> CatalogInfo:
        self.load_catalog()
        return CatalogInfo(
            source=self._catalog_source,
            entries=len(self._catalog),
            date=self._catalog_date,
            path=self._catalog_active_path,
        )

    def refresh_catalog(self) -> tuple[dict[str, PackageCatalogEntry], CatalogDiff]:
        catalog = self.load_catalog(force_refresh=True)
        return catalog, self.last_catalog_diff or CatalogDiff()

    def _write_catalog_cache(self, raw: bytes) -> None:
        self.catalog_path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.catalog_path.with_suffix(self.catalog_path.suffix + ".tmp")
        temp.write_bytes(raw)
        temp.replace(self.catalog_path)

    @staticmethod
    def _parse_catalog_bytes(raw: bytes) -> dict[str, PackageCatalogEntry]:
        if not raw or len(raw) > MAX_CATALOG_BYTES:
            raise DebloaterError("Komunitní databáze je prázdná nebo příliš velká.")
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise DebloaterError("Komunitní databáze neobsahuje platný UTF-8 JSON.") from exc
        if not isinstance(payload, dict) or not payload or len(payload) > MAX_PACKAGES:
            raise DebloaterError("Struktura komunitní databáze není platná.")
        result: dict[str, PackageCatalogEntry] = {}
        for package, value in payload.items():
            if not isinstance(package, str) or not (package == "android" or _PACKAGE_RE.fullmatch(package)):
                continue
            if not isinstance(value, dict):
                continue
            removal = value.get("removal")
            if removal not in {"Recommended", "Advanced", "Expert", "Unsafe"}:
                removal = "Unknown"
            def string_tuple(key: str) -> tuple[str, ...]:
                items = value.get(key, [])
                if not isinstance(items, list):
                    return ()
                return tuple(item for item in items if isinstance(item, str) and len(item) <= 255)[:256]
            source = value.get("list") if isinstance(value.get("list"), str) else "Unknown"
            description = value.get("description") if isinstance(value.get("description"), str) else "Bez popisu."
            result[package] = PackageCatalogEntry(
                package=package,
                source=source[:80],
                description=description[:12_000],
                dependencies=string_tuple("dependencies"),
                needed_by=string_tuple("neededBy"),
                labels=string_tuple("labels"),
                removal=removal,
            )
        if not result:
            raise DebloaterError("Databáze neobsahuje žádné platné identifikátory balíčků.")
        return result

    # ------------------------------------------------------------------ #
    # Package listing (installed, disabled and removed-for-profile)
    # ------------------------------------------------------------------ #
    def list_packages(self, serial: str, user_id: int | str = 0, include_third_party: bool = False) -> list[AndroidPackageRecord]:
        self._require_device(serial)
        uid = self._validate_user_id(user_id)
        base = [self._adb(), "-s", serial, "shell", "pm", "list", "packages"]
        all_out, all_err, all_code = self._run(base + ["--user", str(uid)], timeout=90)
        if all_code != 0:
            raise DebloaterError((all_out + "\n" + all_err).strip() or "Seznam balíčků se nepodařilo načíst.")
        installed = self._parse_package_lines(all_out)
        if len(installed) > MAX_PACKAGES:
            raise DebloaterError("Telefon vrátil neobvykle velký seznam balíčků.")
        sys_out, sys_err, sys_code = self._run(base + ["-s", "--user", str(uid)], timeout=90)
        if sys_code != 0:
            raise DebloaterError((sys_out + "\n" + sys_err).strip() or "Klasifikaci systémových balíčků se nepodařilo načíst.")
        system = self._parse_package_lines(sys_out)
        dis_out, _dis_err, dis_code = self._run(base + ["-d", "--user", str(uid)], timeout=90)
        if dis_code != 0:
            # Older OEM package managers may not implement the -d filter.
            disabled: set[str] = set()
        else:
            disabled = self._parse_package_lines(dis_out)
        # System packages known to the firmware but uninstalled for this user:
        # `-s -u` lists system packages including uninstalled ones.
        rem_out, _rem_err, rem_code = self._run(base + ["-s", "-u", "--user", str(uid)], timeout=90)
        if rem_code != 0:
            removed: set[str] = set()
        else:
            removed = self._parse_package_lines(rem_out) - installed
        if len(removed) > MAX_PACKAGES:
            raise DebloaterError("Telefon vrátil neobvykle velký seznam odebraných balíčků.")
        catalog = self.load_catalog()
        result: list[AndroidPackageRecord] = []
        for package in installed:
            is_system = package in system
            if not include_third_party and not is_system:
                continue
            entry = catalog.get(package, PackageCatalogEntry(package=package))
            state = STATE_DISABLED if package in disabled else STATE_ENABLED
            result.append(AndroidPackageRecord(
                package, uid, is_system, state, entry,
                protection_reason=self.protection_reason_for(package),
                ota_warning=self.is_ota_package(package, entry),
            ))
        for package in removed:
            entry = catalog.get(package, PackageCatalogEntry(package=package))
            result.append(AndroidPackageRecord(
                package, uid, True, STATE_REMOVED, entry,
                protection_reason=self.protection_reason_for(package),
                ota_warning=self.is_ota_package(package, entry),
            ))
        return sorted(result, key=lambda item: item.package.casefold())

    # ------------------------------------------------------------------ #
    # Preflight and single-package changes
    # ------------------------------------------------------------------ #
    def transitive_dependents(self, package: str, direct: Iterable[str] | None = None) -> set[str]:
        """All packages that (transitively) need ``package`` per the catalogue."""
        catalog = self.load_catalog()
        if direct is None:
            entry = catalog.get(package)
            direct = entry.needed_by if entry else ()
        seen: set[str] = set()
        queue = list(direct)
        while queue:
            dependent = queue.pop()
            if dependent == package or dependent in seen:
                continue
            seen.add(dependent)
            entry = catalog.get(dependent)
            if entry:
                queue.extend(entry.needed_by)
        return seen

    def _preflight_package_change(
        self,
        package: str,
        installed: set[str],
        record: AndroidPackageRecord | None,
        allow_risky: bool,
        batch_packages: Iterable[str] = (),
        protected: dict[str, str] | None = None,
    ) -> None:
        self._validate_package(package)
        if package in _HARD_PROTECTED:
            raise DebloaterError(f"{package} je chráněná základní součást Androidu a nelze ji odebrat ani vypnout v ACID FLASH.")
        reason = (protected or {}).get(package) or (record.protection_reason if record else "")
        if reason:
            raise DebloaterError(
                f"{package} je na tomto zařízení chráněný: {reason}. "
                "Nejdřív v nastavení Androidu zvol jinou výchozí aplikaci pro tuto roli, "
                "pak seznam obnov a zásah zopakuj.")
        if record is None:
            raise DebloaterError(f"Balíček {package} není v aktuálním seznamu cílového profilu. Obnov seznam aplikací.")
        if not record.is_system:
            raise DebloaterError(f"{package} není systémový balíček. Debloater spravuje pouze předinstalované systémové aplikace.")
        if record.state == STATE_REMOVED:
            raise DebloaterError(f"{package} je pro tento profil už odebrán. Pro návrat použij akci Obnovit.")
        if record.catalog.removal in {"Unsafe", "Expert", "Unknown"} and not allow_risky:
            raise DebloaterError(
                f"{package} má úroveň {record.catalog.localized_removal}. Pro zásah je nutné výslovně povolit expertní/neznámé balíčky."
            )
        dependents = self.transitive_dependents(package, record.catalog.needed_by)
        dependents -= set(batch_packages)
        blocking = dependents & installed
        if blocking and not allow_risky:
            names = ", ".join(sorted(blocking)[:8])
            extra = f" a další {len(blocking) - 8}" if len(blocking) > 8 else ""
            raise DebloaterError(
                f"{package} používají další nainstalované balíčky (včetně nepřímých závislostí): {names}{extra}. Zásah je zablokován."
            )

    @staticmethod
    def disable_first_candidates(records: Iterable[AndroidPackageRecord]) -> tuple[str, ...]:
        """Packages where disabling first is recommended over direct removal."""
        return tuple(
            item.package for item in records
            if item.state != STATE_REMOVED
            and item.catalog.removal in {"Advanced", "Expert", "Unsafe", "Unknown"}
        )

    @staticmethod
    def translate_pm_error(message: str) -> str | None:
        lowered = (message or "").casefold()
        for token, hint in _PM_ERROR_HINTS:
            if token in lowered:
                return hint
        return None

    def change_package_state(
        self,
        serial: str,
        user_id: int | str,
        package: str,
        action: str,
        current_records: Iterable[AndroidPackageRecord],
        allow_risky: bool = False,
        _batch_packages: Iterable[str] = (),
        protected: dict[str, str] | None = None,
    ) -> DebloatOperationResult:
        self._require_device(serial)
        uid = self._validate_user_id(user_id)
        self._validate_package(package)
        record_map = {item.package: item for item in current_records}
        installed = {name for name, item in record_map.items() if item.state != STATE_REMOVED}
        if action in {"uninstall", "disable"}:
            self._preflight_package_change(
                package, installed, record_map.get(package), allow_risky, _batch_packages, protected
            )
        elif action == "enable":
            record = record_map.get(package)
            if record is None or record.state == STATE_REMOVED:
                raise DebloaterError(f"Balíček {package} není pro tento profil nainstalovaný. Použij obnovu systémového balíčku.")
            if not record.is_system:
                raise DebloaterError(f"{package} není systémový balíček. Použij běžný APK Manager.")
        elif action != "restore":
            raise DebloaterError("Neznámá operace Debloateru.")
        if action == "uninstall":
            args = [self._adb(), "-s", serial, "shell", "pm", "uninstall", "-k", "--user", str(uid), package]
        elif action == "disable":
            args = [self._adb(), "-s", serial, "shell", "pm", "disable-user", "--user", str(uid), package]
        elif action == "enable":
            args = [self._adb(), "-s", serial, "shell", "pm", "enable", "--user", str(uid), package]
        else:
            args = [self._adb(), "-s", serial, "shell", "cmd", "package", "install-existing", "--user", str(uid), package]
        out, err, code = self._run(args, timeout=90)
        message = (out + "\n" + err).strip()
        success = code == 0 and not any(
            token in message.casefold()
            for token in ("failure", "unknown package", "not installed", "securityexception", "permission denial", "exception occurred")
        )
        if action == "restore" and not success:
            # A package may still be installed but disabled; enable is a valid fallback.
            fallback = [self._adb(), "-s", serial, "shell", "pm", "enable", "--user", str(uid), package]
            out2, err2, code2 = self._run(fallback, timeout=60)
            message = (out2 + "\n" + err2).strip() or message
            success = code2 == 0 and "failure" not in message.casefold() and "exception" not in message.casefold()
        if not success:
            hint = self.translate_pm_error(message)
            if hint:
                message = f"{message}\n→ {hint}" if message else hint
        return DebloatOperationResult(package, action, success, message or ("OK" if success else f"ADB skončilo s kódem {code}."))

    # ------------------------------------------------------------------ #
    # Journal (debloat-history) and batch execution
    # ------------------------------------------------------------------ #
    @staticmethod
    def _safe_filename_part(value: str) -> str:
        return re.sub(r"[^A-Za-z0-9._-]", "_", value)[:64] or "device"

    def _journal_start(
        self,
        serial: str,
        user_id: int,
        action: str,
        packages: Iterable[str],
        previous_states: dict[str, str],
        note: str = "",
    ) -> tuple[Path, dict]:
        """Write the journal entry *before* any device change (fail-closed)."""
        selected = tuple(packages)
        now = datetime.now(timezone.utc)
        entry_id = uuid.uuid4().hex[:12]
        filename = (
            f"{now.strftime('%Y%m%dT%H%M%S')}_{self._safe_filename_part(serial)}"
            f"_u{user_id}_{entry_id}.json"
        )
        payload = {
            "format": "acid-flash-debloat-history-v1",
            "id": entry_id,
            "created_at": now.isoformat(),
            "finished_at": "",
            "serial": serial,
            "user_id": user_id,
            "action": action,
            "packages": list(selected),
            "previous_states": dict(previous_states),
            "results": [],
            "status": "in_progress",
            "note": note,
        }
        path = self.history_dir / filename
        try:
            self.history_dir.mkdir(parents=True, exist_ok=True)
            temp = path.with_suffix(".json.tmp")
            temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            temp.replace(path)
        except OSError as exc:
            raise DebloaterError(
                f"Žurnál dávky se nepodařilo zapsat do {self.history_dir}: {exc}. "
                "Bez žurnálu se dávka neprovede, aby šla vrátit."
            ) from exc
        return path, payload

    @staticmethod
    def _journal_finish(path: Path, payload: dict, results: Iterable[DebloatOperationResult]) -> None:
        payload = dict(payload)
        payload["finished_at"] = datetime.now(timezone.utc).isoformat()
        payload["status"] = "completed"
        payload["results"] = [
            {"package": item.package, "action": item.action, "success": item.success, "message": item.message[:2000]}
            for item in results
        ]
        try:
            temp = path.with_suffix(".json.tmp")
            temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            temp.replace(path)
        except OSError:
            # The in-progress entry remains; undo is still possible from it.
            pass

    def _run_plans(
        self,
        serial: str,
        uid: int,
        plans: list[tuple[str, tuple[str, ...]]],
        records: tuple[AndroidPackageRecord, ...],
        allow_risky: bool,
        journal_action: str,
        note: str = "",
        protected: dict[str, str] | None = None,
        backup_before: bool = False,
    ) -> list[DebloatOperationResult]:
        """Preflight every step, journal, then execute per-package plans."""
        record_map = {item.package: item for item in records}
        batch_packages = {package for package, _actions in plans}
        # Preflight with a simulated state map so multi-step plans
        # (restore -> disable) validate against their intended sequence.
        simulated = dict(record_map)
        for package, actions in plans:
            for action in actions:
                installed = {name for name, item in simulated.items() if item.state != STATE_REMOVED}
                if action in {"uninstall", "disable"}:
                    self._preflight_package_change(
                        package, installed, simulated.get(package), allow_risky, batch_packages, protected
                    )
                elif action == "enable":
                    self._validate_package(package)
                    record = simulated.get(package)
                    if record is None or not record.is_system or record.state == STATE_REMOVED:
                        raise DebloaterError(f"{package} není nainstalovaný systémový balíček tohoto profilu.")
                elif action == "restore":
                    self._validate_package(package)
                else:
                    raise DebloaterError("Neznámá operace Debloateru.")
                current = simulated.get(package)
                if current is not None:
                    new_state = {
                        "uninstall": STATE_REMOVED, "disable": STATE_DISABLED,
                        "enable": STATE_ENABLED, "restore": STATE_ENABLED,
                    }[action]
                    simulated[package] = replace(current, state=new_state)
                elif action == "restore":
                    entry = self.load_catalog().get(package, PackageCatalogEntry(package=package))
                    simulated[package] = AndroidPackageRecord(package, uid, True, STATE_ENABLED, entry)
        # Optional APK backup (package 2): after preflight, before the journal
        # and any device change. A failed backup aborts the whole batch.
        backups: list[PackageBackup] = []
        if backup_before:
            to_back_up = tuple(dict.fromkeys(
                package for package, actions in plans
                if any(action in {"uninstall", "disable"} for action in actions)))
            if to_back_up:
                backups = list(self.backup_packages(serial, uid, to_back_up, records))
                note = (note + " " if note else "") + "backups:" + ";".join(
                    str(item.directory) for item in backups)
        previous_states = {
            package: (record_map[package].state_key if package in record_map else "removed")
            for package, _actions in plans
        }
        journal_path, payload = self._journal_start(
            serial, uid, journal_action, [p for p, _a in plans], previous_states, note
        )
        results: list[DebloatOperationResult] = []
        live = dict(record_map)
        for package, actions in plans:
            for action in actions:
                try:
                    result = self.change_package_state(
                        serial, uid, package, action, tuple(live.values()), allow_risky,
                        _batch_packages=batch_packages, protected=protected,
                    )
                    if action == "restore" and not result.success:
                        # install-existing/enable failed: fall back to the
                        # newest local APK backup for this device, if any.
                        fallback = self._restore_from_latest_backup(serial, package)
                        if fallback is not None:
                            result = fallback
                except Exception as exc:
                    result = DebloatOperationResult(package, action, False, str(exc))
                results.append(result)
                if not result.success:
                    break
                current = live.get(package)
                new_state = {
                    "uninstall": STATE_REMOVED, "disable": STATE_DISABLED,
                    "enable": STATE_ENABLED, "restore": STATE_ENABLED,
                }[action]
                if current is not None:
                    live[package] = replace(current, state=new_state)
                elif action == "restore":
                    entry = self.load_catalog().get(package, PackageCatalogEntry(package=package))
                    live[package] = AndroidPackageRecord(package, uid, True, STATE_ENABLED, entry)
        self._journal_finish(journal_path, payload, results)
        return results

    def batch_change(
        self,
        serial: str,
        user_id: int | str,
        packages: Iterable[str],
        action: str,
        current_records: Iterable[AndroidPackageRecord],
        allow_risky: bool = False,
        protected: dict[str, str] | None = None,
        backup_before: bool = False,
    ) -> list[DebloatOperationResult]:
        self._require_device(serial)
        uid = self._validate_user_id(user_id)
        selected = tuple(dict.fromkeys(packages))
        if not selected:
            raise DebloaterError("Nebyly vybrány žádné balíčky.")
        if len(selected) > MAX_BATCH_PACKAGES:
            raise DebloaterError(f"Jedna dávka je omezena na {MAX_BATCH_PACKAGES} balíčků.")
        if action not in {"uninstall", "disable", "enable", "restore"}:
            raise DebloaterError("Neznámá operace Debloateru.")
        plans = [(package, (action,)) for package in selected]
        return self._run_plans(serial, uid, plans, tuple(current_records), allow_risky, action,
                               protected=protected,
                               backup_before=backup_before and action in {"uninstall", "disable"})

    # ------------------------------------------------------------------ #
    # History reading and undo
    # ------------------------------------------------------------------ #
    @staticmethod
    def _parse_history_payload(payload: object, path: Path) -> HistoryEntry:
        if not isinstance(payload, dict) or payload.get("format") != "acid-flash-debloat-history-v1":
            raise DebloaterError("Neplatný formát žurnálu.")
        serial = payload.get("serial")
        AndroidDebloater._validate_serial(serial or "")
        user_id = AndroidDebloater._validate_user_id(payload.get("user_id"))
        action = payload.get("action")
        if action not in {"uninstall", "disable", "enable", "restore", "undo", "snapshot", "root-delete", "magisk-hide"}:
            raise DebloaterError("Žurnál obsahuje neznámou akci.")
        packages = payload.get("packages")
        if not isinstance(packages, list) or not packages or len(packages) > MAX_BATCH_PACKAGES:
            raise DebloaterError("Žurnál obsahuje neplatný seznam balíčků.")
        for package in packages:
            AndroidDebloater._validate_package(package)
        previous = payload.get("previous_states")
        if not isinstance(previous, dict):
            raise DebloaterError("Žurnál neobsahuje předchozí stavy.")
        previous_states: dict[str, str] = {}
        for package, state in previous.items():
            AndroidDebloater._validate_package(package)
            if state not in {"enabled", "disabled", "removed", "unknown"}:
                raise DebloaterError("Žurnál obsahuje neplatný předchozí stav.")
            previous_states[package] = state
        results: list[DebloatOperationResult] = []
        raw_results = payload.get("results") if isinstance(payload.get("results"), list) else []
        for item in raw_results[: MAX_BATCH_PACKAGES * 2]:
            if not isinstance(item, dict):
                continue
            package = item.get("package")
            if not isinstance(package, str) or not AndroidDebloater.is_valid_package(package):
                continue
            results.append(DebloatOperationResult(
                package,
                str(item.get("action", ""))[:40],
                bool(item.get("success")),
                str(item.get("message", ""))[:2000],
            ))
        return HistoryEntry(
            entry_id=str(payload.get("id", ""))[:64],
            created_at=str(payload.get("created_at", ""))[:64],
            finished_at=str(payload.get("finished_at", ""))[:64],
            serial=serial,
            user_id=user_id,
            action=action,
            packages=tuple(packages),
            previous_states=previous_states,
            results=tuple(results),
            status=str(payload.get("status", "completed"))[:32],
            note=str(payload.get("note", ""))[:1024],
            path=path,
        )

    def list_history(
        self, serial: str | None = None, user_id: int | str | None = None, limit: int = 100
    ) -> list[HistoryEntry]:
        if serial is not None:
            self._validate_serial(serial)
        uid = self._validate_user_id(user_id) if user_id is not None else None
        entries: list[HistoryEntry] = []
        if not self.history_dir.is_dir():
            return entries
        for path in sorted(self.history_dir.glob("*.json"), reverse=True):
            if len(entries) >= max(1, limit):
                break
            try:
                if path.stat().st_size > 2 * 1024 * 1024:
                    continue
                payload = json.loads(path.read_text(encoding="utf-8"))
                entry = self._parse_history_payload(payload, path)
            except (OSError, json.JSONDecodeError, DebloaterError):
                continue  # A corrupt journal file never blocks the module.
            if serial is not None and entry.serial != serial:
                continue
            if uid is not None and entry.user_id != uid:
                continue
            entries.append(entry)
        entries.sort(key=lambda item: (item.created_at, item.entry_id), reverse=True)
        return entries[: max(1, limit)]

    def latest_history_entry(self, serial: str, user_id: int | str) -> HistoryEntry | None:
        entries = self.list_history(serial, user_id, limit=1)
        return entries[0] if entries else None

    def preview_undo(
        self, serial: str, user_id: int | str, current_records: Iterable[AndroidPackageRecord]
    ) -> UndoPreview | None:
        uid = self._validate_user_id(user_id)
        entry = self.latest_history_entry(serial, uid)
        if entry is None:
            return None
        if entry.action in {"root-delete", "magisk-hide"}:
            steps = tuple((package, ("restore-backup",)) for package in entry.packages)
            return UndoPreview(entry, steps, (), ())
        record_map = {item.package: item for item in current_records}
        installed = {name for name, item in record_map.items() if item.state != STATE_REMOVED}
        plans: list[tuple[str, tuple[str, ...]]] = []
        skipped: list[str] = []
        risky: list[str] = []
        for package in entry.packages:
            desired = entry.previous_states.get(package, "unknown")
            record = record_map.get(package)
            current = record.state_key if record else "removed"
            if desired == "unknown" or desired == current:
                skipped.append(package)
                continue
            if desired == "enabled":
                actions = ("restore",) if current == "removed" else ("enable",)
            elif desired == "disabled":
                actions = ("restore", "disable") if current == "removed" else ("disable",)
            else:  # desired == "removed"
                actions = ("uninstall",)
            plans.append((package, actions))
            if any(action in {"uninstall", "disable"} for action in actions):
                removal = record.catalog.removal if record else "Unknown"
                dependents = self.transitive_dependents(
                    package, record.catalog.needed_by if record else None
                )
                if removal in {"Expert", "Unsafe", "Unknown"} or (dependents & installed):
                    risky.append(package)
        return UndoPreview(entry, tuple(plans), tuple(skipped), tuple(risky))

    def undo_last_batch(
        self,
        serial: str,
        user_id: int | str,
        current_records: Iterable[AndroidPackageRecord],
        allow_risky: bool = False,
        protected: dict[str, str] | None = None,
    ) -> list[DebloatOperationResult]:
        self._require_device(serial)
        uid = self._validate_user_id(user_id)
        records = tuple(current_records)
        preview = self.preview_undo(serial, uid, records)
        if preview is None:
            raise DebloaterError("Pro toto zařízení a profil zatím není v žurnálu žádná dávka k vrácení.")
        if preview.entry.action in {"root-delete", "magisk-hide"}:
            note = preview.entry.note
            if not note.startswith("backup:"):
                raise DebloaterError("Žurnál neobsahuje cestu k záloze; obnov balíček ručně ze zálohy.")
            backup = self.load_backup(note[len("backup:"):])
            if preview.entry.action == "magisk-hide":
                return [self.magisk_unhide_package(serial, backup)]
            return [self.restore_backup(serial, uid, backup)]
        results: list[DebloatOperationResult] = []
        if preview.steps:
            results.extend(self._run_plans(
                serial, uid, list(preview.steps), records, allow_risky, "undo",
                note=f"undo of {preview.entry.entry_id}", protected=protected,
            ))
        for package in preview.skipped:
            results.append(DebloatOperationResult(
                package, "undo", True,
                "Balíček už je v původním stavu, nebo původní stav není známý; přeskočeno.",
            ))
        return results

    # ------------------------------------------------------------------ #
    # Selection import / export
    # ------------------------------------------------------------------ #
    @staticmethod
    def parse_selection_text(text: str) -> SelectionImport:
        packages: list[str] = []
        seen: set[str] = set()
        invalid: list[str] = []
        duplicates = 0
        reader = csv.reader(io.StringIO(text or ""))
        for line_number, row in enumerate(reader, start=1):
            if not row:
                continue
            value = row[0].strip()
            # Tolerate semicolon/tab separated exports in the first field too.
            value = re.split(r"[;\t]", value, maxsplit=1)[0].strip().strip('"').strip("'").strip()
            if not value or value.startswith(("#", "//")):
                continue
            if value.casefold() in {"package", "packages", "name", "id", "package_name"}:
                continue  # CSV header (own export / UAD-NG export)
            if value.casefold().startswith("package:"):
                value = value.split(":", 1)[1].strip()
            if not AndroidDebloater.is_valid_package(value):
                if len(invalid) < 100:
                    invalid.append(f"řádek {line_number}: {value!r}")
                continue
            if value in seen:
                duplicates += 1
                continue
            seen.add(value)
            packages.append(value)
            if len(packages) > MAX_IMPORT_PACKAGES:
                raise DebloaterError(f"Import je omezen na {MAX_IMPORT_PACKAGES} balíčků.")
        return SelectionImport(tuple(packages), tuple(invalid), duplicates)

    @staticmethod
    def import_selection(path: str | Path) -> SelectionImport:
        source = Path(path).expanduser()
        try:
            size = source.stat().st_size
        except OSError as exc:
            raise DebloaterError(f"Importní soubor nelze otevřít: {exc}") from exc
        if size > MAX_IMPORT_BYTES:
            raise DebloaterError(
                f"Importní soubor je příliš velký ({size} B); limit je {MAX_IMPORT_BYTES // 1024} KiB."
            )
        try:
            text = source.read_bytes().decode("utf-8-sig")
        except (OSError, UnicodeDecodeError) as exc:
            raise DebloaterError(f"Importní soubor není platný UTF-8 text: {exc}") from exc
        result = AndroidDebloater.parse_selection_text(text)
        if not result.packages:
            raise DebloaterError(
                "V souboru nebyl nalezen žádný platný identifikátor balíčku. "
                "Očekává se jeden balíček na řádek, případně CSV s balíčkem v prvním sloupci."
            )
        return result

    @staticmethod
    def match_selection(
        packages: Iterable[str], records: Iterable[AndroidPackageRecord]
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        known = {item.package for item in records}
        matched = tuple(package for package in packages if package in known)
        missing = tuple(package for package in packages if package not in known)
        return matched, missing

    @staticmethod
    def export_selection(path: str | Path, packages: Iterable[str]) -> Path:
        destination = Path(path).expanduser()
        selected = tuple(dict.fromkeys(packages))
        for package in selected:
            AndroidDebloater._validate_package(package)
        if destination.exists():
            raise DebloaterError("Exportní soubor již existuje; vyber jinou cestu.")
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open("x", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["package"])
            for package in selected:
                writer.writerow([package])
        return destination

    # ------------------------------------------------------------------ #
    # Snapshots
    # ------------------------------------------------------------------ #
    @staticmethod
    def create_snapshot(serial: str, user_id: int | str, records: Iterable[AndroidPackageRecord]) -> DebloatSnapshot:
        AndroidDebloater._validate_serial(serial)
        uid = AndroidDebloater._validate_user_id(user_id)
        states = {item.package: item.state_key for item in records if item.is_system}
        return DebloatSnapshot(serial, uid, datetime.now(timezone.utc).isoformat(), states)

    @staticmethod
    def save_snapshot(path: str | Path, snapshot: DebloatSnapshot) -> Path:
        destination = Path(path).expanduser()
        if destination.exists():
            raise DebloaterError("Soubor snapshot již existuje. Vyber jinou cestu, aby se nic nepřepsalo.")
        payload = {
            "format": "acid-flash-debloater-snapshot-v1",
            "serial": snapshot.serial,
            "user_id": snapshot.user_id,
            "created_at": snapshot.created_at,
            "states": snapshot.states,
        }
        destination.parent.mkdir(parents=True, exist_ok=True)
        temp = destination.with_suffix(destination.suffix + ".tmp")
        temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(destination)
        return destination

    @staticmethod
    def load_snapshot(path: str | Path) -> DebloatSnapshot:
        try:
            payload = json.loads(Path(path).expanduser().read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise DebloaterError(f"Snapshot nelze načíst: {exc}") from exc
        if not isinstance(payload, dict) or payload.get("format") != "acid-flash-debloater-snapshot-v1":
            raise DebloaterError("Soubor nemá podporovaný formát ACID FLASH snapshotu.")
        serial = payload.get("serial")
        user_id = AndroidDebloater._validate_user_id(payload.get("user_id"))
        AndroidDebloater._validate_serial(serial or "")
        states = payload.get("states")
        if not isinstance(states, dict) or len(states) > MAX_PACKAGES:
            raise DebloaterError("Snapshot obsahuje neplatný seznam stavů balíčků.")
        validated: dict[str, str] = {}
        for package, state in states.items():
            AndroidDebloater._validate_package(package)
            if state not in {"enabled", "disabled", "removed"}:
                raise DebloaterError(f"Snapshot obsahuje neplatný stav balíčku {package}.")
            validated[package] = state
        created_at = payload.get("created_at") if isinstance(payload.get("created_at"), str) else ""
        return DebloatSnapshot(serial, user_id, created_at, validated)

    def apply_snapshot(self, serial: str, user_id: int | str, snapshot: DebloatSnapshot,
                       current_records: Iterable[AndroidPackageRecord],
                       protected: dict[str, str] | None = None) -> list[DebloatOperationResult]:
        uid = self._validate_user_id(user_id)
        if snapshot.serial != serial:
            raise DebloaterError(f"Snapshot patří zařízení {snapshot.serial}, aktuálně je vybráno {serial}.")
        if snapshot.user_id != uid:
            raise DebloaterError(f"Snapshot patří Android profilu {snapshot.user_id}, aktuálně je vybrán profil {uid}.")
        self._require_device(serial)
        records = tuple(current_records)
        current = {item.package: item for item in records}
        plans: list[tuple[str, tuple[str, ...]]] = []
        for package, desired in snapshot.states.items():
            record = current.get(package)
            state = record.state_key if record else "removed"
            if desired == state:
                continue
            if desired == "enabled":
                plans.append((package, ("restore",) if state == "removed" else ("enable",)))
            elif desired == "disabled":
                plans.append((package, ("restore", "disable") if state == "removed" else ("disable",)))
            elif desired == "removed" and state != "removed":
                plans.append((package, ("uninstall",)))
        if not plans:
            return []
        return self._run_plans(serial, uid, plans, records, allow_risky=True,
                               journal_action="snapshot", protected=protected)

    # ------------------------------------------------------------------ #
    # Expert root mode: real deletion from /system with mandatory backup
    # ------------------------------------------------------------------ #
    _SYSTEM_PARTITIONS = ("/system/", "/product/", "/vendor/", "/system_ext/", "/odm/")
    _SAFE_PATH_RE = re.compile(r"/[A-Za-z0-9._/+@-]+(?:/[A-Za-z0-9._/+@-]+)*\Z")

    def _shell(self, serial: str, *args: str, timeout: int = 60) -> tuple[str, str, int | None]:
        return self._run([self._adb(), "-s", serial, "shell", *args], timeout=timeout)

    def _su(self, serial: str, command: str, timeout: int = 60) -> tuple[str, str, int | None]:
        return self._run([self._adb(), "-s", serial, "shell", "su", "-c", command], timeout=timeout)

    def detect_root(self, serial: str) -> "RootStatus":
        self._require_device(serial)
        out, err, code = self._su(serial, "id", timeout=20)
        available = code == 0 and "uid=0" in out
        detail = (out + "\n" + err).strip()
        magisk_version = None
        m_out, _m_err, m_code = self._su(serial, "magisk -v", timeout=20) if available else ("", "", None)
        if m_code == 0 and m_out.strip():
            magisk_version = m_out.strip().splitlines()[0][:80]
        system_read_only: bool | None = None
        mounts_out, _e, mounts_code = self._shell(serial, "cat", "/proc/mounts", timeout=20)
        if mounts_code == 0:
            for line in mounts_out.splitlines():
                parts = line.split()
                if len(parts) >= 4 and parts[1] == "/system":
                    options = parts[3].split(",")
                    system_read_only = "ro" in options and "rw" not in options
                    break
        if not available:
            detail = (
                "Root (su) není na zařízení dostupný nebo nebyl povolen. "
                "Skutečné mazání z /system proto není možné; použij odebrání pro profil "
                "(uninstall --user) nebo vypnutí balíčku, které root nevyžadují."
                + (f"\nOdpověď zařízení: {detail}" if detail else "")
            )
        return RootStatus(available, detail, magisk_version, system_read_only)

    def package_apk_paths(self, serial: str, package: str,
                          allow_non_system: bool = False) -> tuple[str, ...]:
        self._validate_package(package)
        out, err, code = self._shell(serial, "pm", "path", package, timeout=30)
        paths: list[str] = []
        for line in (out or "").splitlines():
            line = line.strip()
            if line.startswith("package:"):
                path = line[len("package:"):].strip()
                if self._SAFE_PATH_RE.fullmatch(path) and path.endswith(".apk"):
                    paths.append(path)
        if code != 0 or not paths:
            raise DebloaterError(
                f"Cestu APK balíčku {package} se nepodařilo zjistit (pm path). "
                f"{(out + ' ' + err).strip()}".strip()
            )
        for path in paths:
            if not allow_non_system and not path.startswith(self._SYSTEM_PARTITIONS):
                raise DebloaterError(
                    f"{package} neleží na systémovém oddílu ({path}); root mazání je určené jen pro "
                    "předinstalované balíčky v /system, /product, /vendor, /system_ext a /odm."
                )
        return tuple(dict.fromkeys(paths))

    def backup_package(
        self, serial: str, user_id: int | str, package: str,
        original_paths: Iterable[str] | None = None,
        kind: str = "manual", version_name: str = "", version_code: str = "",
        allow_non_system: bool = False,
    ) -> "PackageBackup":
        """Pull base+split APKs locally; any failure aborts the caller.

        One unified format for root deletion, Magisk overlay and the optional
        pre-removal backup (``kind``), so restore from the UI handles all.
        """
        self._validate_serial(serial)
        uid = self._validate_user_id(user_id)
        if kind not in {"manual", "root", "magisk", "pre-remove"}:
            raise DebloaterError(f"Neznámý druh zálohy: {kind}.")
        paths = tuple(original_paths) if original_paths else self.package_apk_paths(
            serial, package, allow_non_system=allow_non_system)
        if not version_name and not version_code:
            version_name, version_code = self._package_version(serial, package)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
        directory = self.backup_dir / self._safe_filename_part(serial) / package / stamp
        directory.mkdir(parents=True, exist_ok=True)
        files: list[str] = []
        hashes: dict[str, str] = {}
        for index, remote in enumerate(paths):
            name = Path(remote).name or f"part{index}.apk"
            if name in files:
                name = f"{index}_{name}"
            local = directory / name
            out, err, code = self._run(
                [self._adb(), "-s", serial, "pull", remote, str(local)], timeout=300
            )
            if code != 0 or not local.is_file() or local.stat().st_size == 0:
                raise DebloaterError(
                    f"Záloha {remote} selhala ({(out + ' ' + err).strip()}). "
                    "Bez úplné zálohy se nic nemaže."
                )
            hashes[name] = hashlib.sha256(local.read_bytes()).hexdigest()
            files.append(name)
        total_bytes = sum((directory / name).stat().st_size for name in files)
        created_at = datetime.now(timezone.utc).isoformat()
        metadata = {
            "format": "acid-flash-debloat-backup-v1",
            "package": package,
            "serial": serial,
            "user_id": uid,
            "created_at": created_at,
            "original_paths": list(paths),
            "files": files,
            "sha256": hashes,
            "kind": kind,
            "version_name": version_name,
            "version_code": version_code,
            "total_bytes": total_bytes,
        }
        (directory / "backup.json").write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return PackageBackup(package, serial, uid, created_at, directory, tuple(files), paths,
                             hashes, version_name, version_code, kind, total_bytes)

    def list_backups(self, serial: str | None = None) -> list["PackageBackup"]:
        backups: list[PackageBackup] = []
        if not self.backup_dir.is_dir():
            return backups
        for meta_path in sorted(self.backup_dir.glob("*/*/*/backup.json"), reverse=True):
            try:
                if meta_path.stat().st_size > 256 * 1024:
                    continue
                payload = json.loads(meta_path.read_text(encoding="utf-8"))
                backup = self._parse_backup_payload(payload, meta_path.parent)
            except (OSError, json.JSONDecodeError, DebloaterError):
                continue
            if serial is not None and backup.serial != serial:
                continue
            backups.append(backup)
        backups.sort(key=lambda item: item.created_at, reverse=True)
        return backups

    @staticmethod
    def _parse_backup_payload(payload: object, directory: Path) -> "PackageBackup":
        if not isinstance(payload, dict) or payload.get("format") != "acid-flash-debloat-backup-v1":
            raise DebloaterError("Neplatný formát zálohy.")
        package = payload.get("package")
        AndroidDebloater._validate_package(package or "")
        serial = payload.get("serial")
        AndroidDebloater._validate_serial(serial or "")
        user_id = AndroidDebloater._validate_user_id(payload.get("user_id"))
        files = payload.get("files")
        paths = payload.get("original_paths")
        if not isinstance(files, list) or not files or len(files) > 64:
            raise DebloaterError("Záloha neobsahuje seznam APK souborů.")
        for name in files:
            if not isinstance(name, str) or Path(name).name != name or not name.endswith(".apk"):
                raise DebloaterError("Záloha obsahuje neplatný název souboru.")
        if not isinstance(paths, list) or not paths:
            raise DebloaterError("Záloha neobsahuje původní cesty.")
        for path in paths:
            if not isinstance(path, str) or not AndroidDebloater._SAFE_PATH_RE.fullmatch(path):
                raise DebloaterError("Záloha obsahuje neplatnou cestu.")
        hashes = payload.get("sha256") if isinstance(payload.get("sha256"), dict) else {}
        kind = payload.get("kind") if payload.get("kind") in {"manual", "root", "magisk", "pre-remove"} else "manual"
        total = payload.get("total_bytes")
        return PackageBackup(
            package, serial, user_id, str(payload.get("created_at", ""))[:64],
            directory, tuple(files), tuple(paths),
            {str(k): str(v) for k, v in hashes.items()},
            str(payload.get("version_name", ""))[:64],
            str(payload.get("version_code", ""))[:32],
            kind,
            total if isinstance(total, int) and total >= 0 else 0,
        )

    def load_backup(self, directory: str | Path) -> "PackageBackup":
        folder = Path(directory).expanduser()
        try:
            payload = json.loads((folder / "backup.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise DebloaterError(f"Zálohu v {folder} nelze načíst: {exc}") from exc
        return self._parse_backup_payload(payload, folder)

    def _verify_backup_files(self, backup: "PackageBackup") -> list[Path]:
        local_files: list[Path] = []
        for name in backup.apk_files:
            local = backup.directory / name
            if not local.is_file() or local.stat().st_size == 0:
                raise DebloaterError(f"V záloze chybí soubor {name}; obnova není možná.")
            expected = backup.sha256.get(name)
            if expected and hashlib.sha256(local.read_bytes()).hexdigest() != expected:
                raise DebloaterError(f"Soubor zálohy {name} neodpovídá uloženému SHA-256; obnova se neprovede.")
            local_files.append(local)
        return local_files

    def restore_backup(
        self, serial: str, user_id: int | str, backup: "PackageBackup"
    ) -> DebloatOperationResult:
        """Restore a backed-up system package (root copy-back or plain install)."""
        self._require_device(serial)
        uid = self._validate_user_id(user_id)
        if backup.serial != serial:
            raise DebloaterError(f"Záloha patří zařízení {backup.serial}, aktuálně je vybráno {serial}.")
        local_files = self._verify_backup_files(backup)
        journal_path, payload = self._journal_start(
            serial, uid, "restore", [backup.package], {backup.package: "removed"},
            note=f"backup:{backup.directory}",
        )
        root = self.detect_root(serial)
        result: DebloatOperationResult
        if root.available and len(backup.original_paths) == len(local_files):
            result = self._restore_backup_with_root(serial, uid, backup, local_files)
        else:
            result = self._install_backup(serial, backup, local_files)
        self._journal_finish(journal_path, payload, [result])
        return result

    def _restore_backup_with_root(
        self, serial: str, uid: int, backup: "PackageBackup", local_files: list[Path]
    ) -> DebloatOperationResult:
        staging = "/data/local/tmp/acidflash-restore"
        self._su(serial, f"mkdir -p {staging}")
        for local, remote in zip(local_files, backup.original_paths):
            staged = f"{staging}/{local.name}"
            out, err, code = self._run(
                [self._adb(), "-s", serial, "push", str(local), staged], timeout=300
            )
            if code != 0:
                return DebloatOperationResult(
                    backup.package, "restore-backup", False,
                    f"Nahrání zálohy do zařízení selhalo: {(out + ' ' + err).strip()}",
                )
            directory = remote.rsplit("/", 1)[0]
            mount_point = "/" + remote.split("/")[1]
            self._su(serial, f"mount -o rw,remount {mount_point}")
            command = (
                f"mkdir -p {directory} && cp {staged} {remote} && "
                f"chmod 0644 {remote} && chown root:root {remote} && "
                f"(restorecon {remote} 2>/dev/null || true)"
            )
            out, err, code = self._su(serial, command, timeout=120)
            self._su(serial, f"mount -o ro,remount {mount_point}")
            if code != 0:
                return DebloatOperationResult(
                    backup.package, "restore-backup", False,
                    "Kopírování zpět na systémový oddíl selhalo (oddíl může být read-only). "
                    f"{(out + ' ' + err).strip()} Zkus obnovu instalací bez rootu nebo reflash firmwaru.",
                )
        # Make the restored package visible for the profile again.
        out, err, code = self._shell(
            serial, "cmd", "package", "install-existing", "--user", str(uid), backup.package, timeout=60
        )
        message = (out + "\n" + err).strip()
        success = code == 0 and "failure" not in message.casefold()
        note = "APK zkopírováno zpět na původní místo. Pokud se aplikace neobjeví, restartuj zařízení."
        return DebloatOperationResult(
            backup.package, "restore-backup", success, f"{message}\n{note}".strip()
        )

    def _root_preflight(
        self,
        package: str,
        records: Iterable[AndroidPackageRecord],
        allow_risky: bool,
        protected: dict[str, str] | None = None,
    ) -> AndroidPackageRecord:
        self._validate_package(package)
        if package in _HARD_PROTECTED:
            raise DebloaterError(
                f"{package} je chráněná základní součást Androidu; nesmaže se ani přes root."
            )
        record_map = {item.package: item for item in records}
        record = record_map.get(package)
        if record is None:
            raise DebloaterError(f"Balíček {package} není v aktuálním seznamu. Obnov seznam aplikací.")
        if not record.is_system:
            raise DebloaterError(f"{package} není systémový balíček; root mazání se ho netýká.")
        installed = {name for name, item in record_map.items() if item.state != STATE_REMOVED}
        # Reuse the normal preflight (risk level + transitive neededBy); a
        # package already removed for the profile can still be root-deleted.
        probe = replace(record, state=STATE_ENABLED) if record.state == STATE_REMOVED else record
        self._preflight_package_change(package, installed, probe, allow_risky, protected=protected)
        return record

    def root_delete_package(
        self,
        serial: str,
        user_id: int | str,
        package: str,
        current_records: Iterable[AndroidPackageRecord],
        allow_risky: bool = False,
        protected: dict[str, str] | None = None,
    ) -> tuple[DebloatOperationResult, "PackageBackup"]:
        """Expert: back up, remount RW, delete the APK from its partition, verify."""
        self._require_device(serial)
        uid = self._validate_user_id(user_id)
        record = self._root_preflight(package, current_records, allow_risky, protected)
        root = self.detect_root(serial)
        if not root.available:
            raise DebloaterError(root.detail)
        paths = self.package_apk_paths(serial, package)
        backup = self.backup_package(serial, uid, package, paths, kind="root")  # mandatory, fail-closed
        journal_path, payload = self._journal_start(
            serial, uid, "root-delete", [package], {package: record.state_key},
            note=f"backup:{backup.directory}",
        )
        mount_point = "/" + paths[0].split("/")[1]
        out, err, code = self._su(serial, f"mount -o rw,remount {mount_point}", timeout=60)
        if code != 0:
            message = (
                f"Systémový oddíl {mount_point} se nepodařilo připojit pro zápis "
                f"({(out + ' ' + err).strip()}). Na moderních zařízeních s dynamickými oddíly "
                "(super) je /system read-only a přímé mazání není možné. "
                + (
                    "Na zařízení je Magisk – použij alternativu Skrýt přes Magisk modul, "
                    "která balíček překryje bez zásahu do oddílu."
                    if root.magisk_version else
                    "Magisk na zařízení není; použij odebrání pro profil nebo vypnutí balíčku."
                )
                + f" Záloha APK je uložená v {backup.directory}."
            )
            result = DebloatOperationResult(package, "root-delete", False, message)
            self._journal_finish(journal_path, payload, [result])
            return result, backup
        directories = {path.rsplit("/", 1)[0] for path in paths}
        if len(directories) == 1 and len(next(iter(directories)).split("/")) >= 4:
            delete_command = f"rm -rf {next(iter(directories))}"
        else:
            delete_command = "rm -f " + " ".join(paths)
        out, err, code = self._su(serial, delete_command, timeout=120)
        self._su(serial, f"mount -o ro,remount {mount_point}", timeout=60)
        if code != 0:
            result = DebloatOperationResult(
                package, "root-delete", False,
                f"Mazání selhalo: {(out + ' ' + err).strip()} Záloha je v {backup.directory}.",
            )
            self._journal_finish(journal_path, payload, [result])
            return result, backup
        verify_out, _v_err, _v_code = self._shell(serial, "pm", "path", package, timeout=30)
        still_present = "package:" in (verify_out or "")
        if still_present:
            result = DebloatOperationResult(
                package, "root-delete", False,
                "Soubory byly smazány, ale Package Manager balíček stále hlásí; "
                "restartuj zařízení a ověř stav. Záloha je v " + str(backup.directory) + ".",
            )
        else:
            result = DebloatOperationResult(
                package, "root-delete", True,
                f"Balíček byl skutečně smazán z {mount_point}. Záloha APK: {backup.directory}. "
                "Doporučený je restart zařízení. Pozor: OTA aktualizace může po zásahu do "
                "systémového oddílu selhat a obnova může vyžadovat reflash firmwaru.",
            )
        self._journal_finish(journal_path, payload, [result])
        return result, backup

    @staticmethod
    def _magisk_overlay_dir(apk_path: str) -> str:
        directory = apk_path.rsplit("/", 1)[0]
        if directory.startswith("/system/"):
            return "system/" + directory[len("/system/"):]
        partition = directory.split("/")[1]
        rest = directory[len(partition) + 2:]
        return f"system/{partition}/{rest}"

    def magisk_hide_package(
        self,
        serial: str,
        user_id: int | str,
        package: str,
        current_records: Iterable[AndroidPackageRecord],
        allow_risky: bool = False,
        protected: dict[str, str] | None = None,
    ) -> tuple[DebloatOperationResult, "PackageBackup"]:
        """Hide a system package via a Magisk module .replace overlay."""
        self._require_device(serial)
        uid = self._validate_user_id(user_id)
        record = self._root_preflight(package, current_records, allow_risky, protected)
        root = self.detect_root(serial)
        if not root.available:
            raise DebloaterError(root.detail)
        if not root.magisk_version:
            raise DebloaterError(
                "Magisk na zařízení nebyl nalezen (magisk -v neodpověděl). "
                "Overlay alternativa proto není dostupná; použij odebrání pro profil nebo vypnutí."
            )
        paths = self.package_apk_paths(serial, package)
        backup = self.backup_package(serial, uid, package, paths, kind="magisk")
        journal_path, payload = self._journal_start(
            serial, uid, "magisk-hide", [package], {package: record.state_key},
            note=f"backup:{backup.directory}",
        )
        module = "/data/adb/modules/acid_flash_debloat"
        overlay = f"{module}/{self._magisk_overlay_dir(paths[0])}"
        module_prop = (
            "id=acid_flash_debloat\\nname=ACID FLASH Debloat overlay\\n"
            "version=1\\nversionCode=1\\nauthor=ACID FLASH\\n"
            "description=Hides selected system packages (managed by ACID FLASH Debloater)\\n"
        )
        command = (
            f"mkdir -p {overlay} && touch {overlay}/.replace && "
            f"test -f {module}/module.prop || printf '{module_prop}' > {module}/module.prop"
        )
        out, err, code = self._su(serial, command, timeout=60)
        success = code == 0
        result = DebloatOperationResult(
            package, "magisk-hide", success,
            (
                f"Balíček bude skrytý Magisk overlay modulem po restartu zařízení. Záloha APK: {backup.directory}. "
                "Systémový oddíl zůstává nedotčený; vrácení = odebrání .replace v modulu nebo obnova ze zálohy."
                if success else
                f"Vytvoření Magisk overlay selhalo: {(out + ' ' + err).strip()}"
            ),
        )
        self._journal_finish(journal_path, payload, [result])
        return result, backup

    def magisk_unhide_package(
        self, serial: str, backup: "PackageBackup"
    ) -> DebloatOperationResult:
        self._require_device(serial)
        root = self.detect_root(serial)
        if not root.available:
            raise DebloaterError(root.detail)
        overlay = (
            "/data/adb/modules/acid_flash_debloat/"
            + self._magisk_overlay_dir(backup.original_paths[0])
        )
        out, err, code = self._su(serial, f"rm -f {overlay}/.replace", timeout=60)
        success = code == 0
        return DebloatOperationResult(
            backup.package, "magisk-unhide", success,
            "Overlay odstraněn; balíček se vrátí po restartu zařízení."
            if success else f"Odstranění overlay selhalo: {(out + ' ' + err).strip()}",
        )

    def reboot_device(self, serial: str) -> None:
        self._require_device(serial)
        out, err, code = self._run([self._adb(), "-s", serial, "reboot"], timeout=30)
        if code != 0:
            raise DebloaterError((out + "\n" + err).strip() or "Restart zařízení se nepodařilo vyvolat.")

    # ------------------------------------------------------------------ #
    # Package 2: metadata (label / version / size), dynamic default-role
    # protection, OTA warnings, pre-removal APK backup, presets.
    # Everything here is offline; every device query degrades gracefully.
    # ------------------------------------------------------------------ #
    _CACHE_TTL_SECONDS = 600
    _OTA_PACKAGE_TOKENS = frozenset({
        "ota", "fota", "update", "updater", "updates", "softwareupdate",
        "systemupdate", "firmwareupdate", "otaprovider", "updateengine",
    })
    _OTA_DESCRIPTION_RE = re.compile(
        r"\bOTA\b|over[- ]the[- ]air|firmware update|system update|"
        r"software update|aktualizace (firmwaru|systému|softwaru)",
        re.IGNORECASE,
    )
    # role -> Czech label used in protection reasons
    _ROLE_LABELS = {
        "android.app.role.HOME": "výchozí launcher (domovská obrazovka)",
        "android.app.role.DIALER": "výchozí aplikace pro volání (dialer)",
        "android.app.role.SMS": "výchozí aplikace pro SMS",
        "android.app.role.BROWSER": "výchozí prohlížeč",
        "android.app.role.ASSISTANT": "výchozí asistent",
        "input_method": "výchozí klávesnice (metoda vstupu)",
        "voice_interaction": "výchozí hlasový asistent",
    }

    @staticmethod
    def format_size(size_bytes: int | None) -> str:
        if size_bytes is None:
            return "—"
        value = float(size_bytes)
        for unit in ("B", "kB", "MB", "GB"):
            if value < 1024 or unit == "GB":
                text = f"{value:.0f}" if unit == "B" or value >= 100 else f"{value:.1f}"
                return f"{text.replace('.', ',')} {unit}"
            value /= 1024
        return "—"

    @classmethod
    def is_ota_package(cls, package: str, entry: PackageCatalogEntry | None = None) -> bool:
        """Heuristic OTA / firmware-update warning (never a hard block)."""
        tokens = {token.casefold() for token in re.split(r"[._]", package or "") if token}
        if tokens & cls._OTA_PACKAGE_TOKENS:
            return True
        if entry is not None and cls._OTA_DESCRIPTION_RE.search(entry.description or ""):
            return True
        return False

    @staticmethod
    def protection_reason_for(package: str, dynamic: dict[str, str] | None = None) -> str:
        if package in _HARD_PROTECTED:
            return "chráněná základní součást Androidu"
        return (dynamic or {}).get(package, "")

    # ----- metadata parsing (pure, unit-tested) ----- #
    @staticmethod
    def parse_pm_list_paths(output: str) -> dict[str, str]:
        """`pm list packages -f` -> {package: base APK path}."""
        result: dict[str, str] = {}
        for line in (output or "").splitlines():
            line = line.strip()
            if not line.startswith("package:"):
                continue
            rest = line[len("package:"):]
            path, sep, package = rest.rpartition("=")
            if not sep:
                continue
            package = package.strip()
            path = path.strip()
            if AndroidDebloater.is_valid_package(package) and path.startswith("/"):
                result[package] = path
        return result

    @staticmethod
    def parse_dumpsys_packages(output: str) -> dict[str, dict[str, str]]:
        """Parse `dumpsys package` (all packages or one) sections.

        Extracts versionName/versionCode/codePath and a label when the OEM
        dump carries one (``nonLocalizedLabel=`` / ``applicationLabel=``).
        Resolved resource labels are not in dumpsys; obtaining them for every
        package would mean pulling and parsing hundreds of APKs, so the label
        is best-effort and the UI falls back to the package name.
        """
        result: dict[str, dict[str, str]] = {}
        current: dict[str, str] | None = None
        for raw in (output or "").splitlines():
            section = re.match(r"\s*Package \[([^\]]+)\]", raw)
            if section:
                package = section.group(1).strip()
                current = result.setdefault(package, {}) if AndroidDebloater.is_valid_package(package) else None
                continue
            if current is None:
                continue
            for key, pattern in (
                ("version_name", r"\bversionName=([^\s]+)"),
                ("version_code", r"\bversionCode=(\d+)"),
                ("code_path", r"\bcodePath=([^\s]+)"),
            ):
                if key not in current:
                    match = re.search(pattern, raw)
                    if match and match.group(1) not in {"null", "0"}:
                        current[key] = match.group(1)
            if "label" not in current:
                match = re.search(r"\b(?:nonLocalizedLabel|applicationLabel)=(.+?)\s*$", raw)
                if match and match.group(1).strip() not in {"null", "0", ""}:
                    current["label"] = match.group(1).strip()[:120]
        return result

    @staticmethod
    def parse_apk_sizes(output: str) -> dict[str, int]:
        """Parse `ls -l .../*.apk` (toybox) and `stat -c '%s %n'` lines."""
        sizes: dict[str, int] = {}
        for line in (output or "").splitlines():
            line = line.strip()
            match = re.match(r"^(\d+)\s+(/\S+\.apk)$", line)  # stat format
            if not match:
                match = re.match(
                    r"^[-dl][rwxstST-]{9}\s+\d+\s+\S+\s+\S+\s+(\d+)\s+.*\s(/\S+\.apk)$", line)
            if match:
                sizes[match.group(2)] = int(match.group(1))
        return sizes

    def _package_version(self, serial: str, package: str) -> tuple[str, str]:
        """Best-effort version for one package (backup manifest)."""
        try:
            out, _err, code = self._shell(serial, "dumpsys", "package", package, timeout=45)
            if code == 0:
                info = self.parse_dumpsys_packages(out).get(package, {})
                if info.get("version_name") or info.get("version_code"):
                    return info.get("version_name", ""), info.get("version_code", "")
        except Exception:
            pass
        return "", ""

    def fetch_package_metadata(
        self, serial: str, user_id: int | str = 0, force: bool = False
    ) -> dict[str, "PackageMetadata"]:
        """Label/version/APK size per package; cached per device+profile.

        Three bulk queries (pm list -f, dumpsys package, one ls sweep over the
        app directories incl. splits). Any failing query only loses its part
        of the metadata; this never raises for a partial failure.
        """
        self._validate_serial(serial)
        uid = self._validate_user_id(user_id)
        import time as _time
        cached = self._metadata_cache.get((serial, uid))
        if cached and not force and _time.time() - cached[0] < self._CACHE_TTL_SECONDS:
            return dict(cached[1])
        self._require_device(serial)
        paths: dict[str, str] = {}
        out, _err, code = self._shell(
            serial, "pm", "list", "packages", "-f", "-s", "-u", "--user", str(uid), timeout=90)
        if code != 0 or not out.strip():
            out, _err, code = self._shell(
                serial, "pm", "list", "packages", "-f", "--user", str(uid), timeout=90)
        if code == 0:
            paths = self.parse_pm_list_paths(out)
        dumpsys: dict[str, dict[str, str]] = {}
        out, _err, code = self._shell(serial, "dumpsys", "package", timeout=180)
        if code == 0 and out:
            dumpsys = self.parse_dumpsys_packages(out)
        sizes: dict[str, int] = {}
        sweep = (
            "for d in /system/app/* /system/priv-app/* /product/app/* /product/priv-app/* "
            "/vendor/app/* /system_ext/app/* /system_ext/priv-app/* /odm/app/* "
            "/data/app/*/*; do ls -l \"$d\"/*.apk 2>/dev/null; done; "
            "ls -l /system/app/*.apk /system/priv-app/*.apk /product/app/*.apk "
            "/vendor/app/*.apk /system_ext/app/*.apk 2>/dev/null"
        )
        out, _err, code = self._shell(serial, sweep, timeout=120)
        if code == 0 and out:
            sizes = self.parse_apk_sizes(out)
        if paths and not sizes:
            # Fallback: stat the base APKs in chunks (no split sizes then).
            base_paths = [p for p in paths.values() if self._SAFE_PATH_RE.fullmatch(p)]
            for start in range(0, len(base_paths), 100):
                chunk = base_paths[start:start + 100]
                out, _err, code = self._shell(
                    serial, "stat", "-c", "%s %n", *chunk, timeout=60)
                if code == 0 and out:
                    sizes.update(self.parse_apk_sizes(out))
        directory_totals: dict[str, int] = {}
        directory_counts: dict[str, int] = {}
        for path, size in sizes.items():
            directory = path.rsplit("/", 1)[0]
            directory_totals[directory] = directory_totals.get(directory, 0) + size
            directory_counts[directory] = directory_counts.get(directory, 0) + 1
        metadata: dict[str, PackageMetadata] = {}
        for package in set(paths) | set(dumpsys):
            info = dumpsys.get(package, {})
            base_path = paths.get(package, "")
            if not base_path and info.get("code_path"):
                base_path = info["code_path"]
            size: int | None = None
            apk_paths: tuple[str, ...] = (base_path,) if base_path else ()
            if base_path:
                directory = base_path.rsplit("/", 1)[0]
                if directory_counts.get(directory, 0) > 1:
                    # base + splits live in one app directory
                    size = directory_totals[directory]
                    apk_paths = tuple(sorted(p for p in sizes if p.rsplit("/", 1)[0] == directory))
                elif base_path in sizes:
                    size = sizes[base_path]
            metadata[package] = PackageMetadata(
                package=package,
                label=info.get("label", ""),
                version_name=info.get("version_name", ""),
                version_code=info.get("version_code", ""),
                size_bytes=size,
                apk_paths=apk_paths,
            )
        self._metadata_cache[(serial, uid)] = (_time.time(), dict(metadata))
        return metadata

    def apply_metadata(
        self,
        records: Iterable[AndroidPackageRecord],
        metadata: dict[str, "PackageMetadata"] | None = None,
        dynamic_protected: dict[str, str] | None = None,
    ) -> list[AndroidPackageRecord]:
        """Merge metadata + dynamic protection into records (new objects)."""
        metadata = metadata or {}
        result: list[AndroidPackageRecord] = []
        for record in records:
            info = metadata.get(record.package)
            result.append(replace(
                record,
                label=info.label if info else record.label,
                version_name=info.version_name if info else record.version_name,
                version_code=info.version_code if info else record.version_code,
                size_bytes=info.size_bytes if info else record.size_bytes,
                apk_paths=info.apk_paths if info and info.apk_paths else record.apk_paths,
                protection_reason=self.protection_reason_for(record.package, dynamic_protected),
                ota_warning=self.is_ota_package(record.package, record.catalog),
            ))
        return result

    @staticmethod
    def selection_size(records: Iterable[AndroidPackageRecord]) -> tuple[int, int]:
        """(known total bytes, packages without known size) for a selection."""
        total = 0
        unknown = 0
        for record in records:
            if record.size_bytes is None:
                unknown += 1
            else:
                total += record.size_bytes
        return total, unknown

    # ----- dynamic default-role protection ----- #
    @staticmethod
    def parse_role_holders(output: str) -> tuple[str, ...]:
        holders: list[str] = []
        for token in re.split(r"[\s,\[\]]+", output or ""):
            token = token.strip()
            if AndroidDebloater.is_valid_package(token) and token not in holders:
                holders.append(token)
        return tuple(holders)

    @staticmethod
    def parse_component_package(output: str) -> str | None:
        """Package from a component string / resolve-activity output."""
        match = re.search(r"([A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+)/[A-Za-z0-9_.$]+", output or "")
        if match and AndroidDebloater.is_valid_package(match.group(1)):
            return match.group(1)
        match = re.search(r"\bpackageName=([A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+)", output or "")
        if match and AndroidDebloater.is_valid_package(match.group(1)):
            return match.group(1)
        return None

    def fetch_device_roles(
        self, serial: str, user_id: int | str = 0, force: bool = False
    ) -> "DeviceRoles":
        """Current default launcher/dialer/SMS/browser/keyboard/assistant.

        Holders become hard-protected for this device+profile (normal and
        root mode). Every query degrades independently.
        """
        self._validate_serial(serial)
        uid = self._validate_user_id(user_id)
        import time as _time
        cached = self._roles_cache.get((serial, uid))
        if cached and not force and _time.time() - cached[0] < self._CACHE_TTL_SECONDS:
            return cached[1]  # type: ignore[return-value]
        self._require_device(serial)
        holders: dict[str, tuple[str, ...]] = {}
        for role in ("android.app.role.HOME", "android.app.role.DIALER",
                     "android.app.role.SMS", "android.app.role.BROWSER",
                     "android.app.role.ASSISTANT"):
            out, _err, code = self._shell(
                serial, "cmd", "role", "get-role-holders", "--user", str(uid), role, timeout=20)
            found = self.parse_role_holders(out) if code == 0 else ()
            if found:
                holders[role] = found
        for key, setting in (("input_method", "default_input_method"),
                             ("voice_interaction", "voice_interaction_service")):
            out, _err, code = self._shell(
                serial, "settings", "get", "secure", setting, timeout=20)
            package = self.parse_component_package(out) if code == 0 else None
            if package:
                holders[key] = (package,)
        # Fallbacks for older Android / OEMs without the role service.
        fallbacks = (
            ("android.app.role.HOME",
             ["cmd", "package", "resolve-activity", "--brief", "--user", str(uid),
              "-a", "android.intent.action.MAIN", "-c", "android.intent.category.HOME"]),
            ("android.app.role.DIALER",
             ["cmd", "package", "resolve-activity", "--brief", "--user", str(uid),
              "-a", "android.intent.action.DIAL"]),
            ("android.app.role.SMS",
             ["cmd", "package", "resolve-activity", "--brief", "--user", str(uid),
              "-a", "android.intent.action.SENDTO", "-d", "sms:"]),
            ("android.app.role.BROWSER",
             ["cmd", "package", "resolve-activity", "--brief", "--user", str(uid),
              "-a", "android.intent.action.VIEW", "-d", "https://example.com"]),
        )
        for role, args in fallbacks:
            if role in holders:
                continue
            out, _err, code = self._shell(serial, *args, timeout=20)
            package = self.parse_component_package(out) if code == 0 else None
            if package:
                holders[role] = (package,)
        reasons: dict[str, str] = {}
        for role, packages in holders.items():
            label = self._ROLE_LABELS.get(role, role)
            for package in packages:
                reasons.setdefault(package, label)
        roles = DeviceRoles(holders=holders, reasons=reasons)
        self._roles_cache[(serial, uid)] = (_time.time(), roles)
        return roles

    @staticmethod
    def parse_getprop(output: str) -> dict[str, str]:
        props: dict[str, str] = {}
        for line in (output or "").splitlines():
            match = re.match(r"\[([^\]]+)\]:\s*\[(.*)\]\s*$", line.strip())
            if match:
                props[match.group(1)] = match.group(2)
        return props

    def fetch_device_info(self, serial: str) -> dict[str, str]:
        """Manufacturer/model/Android version for preset metadata (offline)."""
        self._validate_serial(serial)
        out, _err, code = self._shell(serial, "getprop", timeout=30)
        if code != 0 or not out:
            return {}
        props = self.parse_getprop(out)
        return {
            "manufacturer": props.get("ro.product.manufacturer", ""),
            "model": props.get("ro.product.model", ""),
            "android_version": props.get("ro.build.version.release", ""),
            "sdk": props.get("ro.build.version.sdk", ""),
            "build": props.get("ro.build.display.id", ""),
        }

    def fetch_device_context(
        self, serial: str, user_id: int | str = 0, force: bool = False
    ) -> "DeviceContext":
        """Metadata + roles + device info in one background-friendly call."""
        errors: list[str] = []
        metadata: dict[str, PackageMetadata] = {}
        roles = DeviceRoles()
        info: dict[str, str] = {}
        try:
            metadata = self.fetch_package_metadata(serial, user_id, force=force)
        except Exception as exc:  # degrade to the plain list
            errors.append(f"Metadata balíčků se nepodařilo načíst: {exc}")
        try:
            roles = self.fetch_device_roles(serial, user_id, force=force)
        except Exception as exc:
            errors.append(f"Výchozí role se nepodařilo zjistit: {exc}")
        try:
            info = self.fetch_device_info(serial)
        except Exception as exc:
            errors.append(f"Informace o zařízení se nepodařilo načíst: {exc}")
        return DeviceContext(metadata=metadata, roles=roles, device_info=info,
                             errors=tuple(errors))

    # ----- pre-removal APK backup + restore fallback ----- #
    def backup_packages(
        self, serial: str, user_id: int | str, packages: Iterable[str],
        records: Iterable[AndroidPackageRecord] = (),
    ) -> tuple["PackageBackup", ...]:
        """Back up base+split APKs of a batch; any failure aborts (fail-closed)."""
        record_map = {item.package: item for item in records}
        backups: list[PackageBackup] = []
        for package in dict.fromkeys(packages):
            record = record_map.get(package)
            try:
                backups.append(self.backup_package(
                    serial, user_id, package, kind="pre-remove",
                    version_name=record.version_name if record else "",
                    version_code=record.version_code if record else "",
                    allow_non_system=True,
                ))
            except DebloaterError as exc:
                done = (f" Už zálohováno: {len(backups)} balíčků "
                        f"({'; '.join(str(item.directory) for item in backups)})."
                        if backups else "")
                raise DebloaterError(
                    f"Záloha před odebráním selhala u {package}: {exc} "
                    f"Dávka se neprovede.{done}") from exc
        return tuple(backups)

    def _install_backup(
        self, serial: str, backup: "PackageBackup", local_files: list[Path] | None = None
    ) -> DebloatOperationResult:
        files = local_files if local_files is not None else self._verify_backup_files(backup)
        if len(files) == 1:
            args = [self._adb(), "-s", serial, "install", "-r", "-d", str(files[0])]
        else:
            args = [self._adb(), "-s", serial, "install-multiple", "-r", "-d",
                    *[str(path) for path in files]]
        out, err, code = self._run(args, timeout=300)
        message = (out + "\n" + err).strip()
        success = code == 0 and "success" in message.casefold()
        return DebloatOperationResult(
            backup.package, "restore-backup", success,
            message or ("Obnoveno instalací ze zálohy." if success
                        else "Instalace ze zálohy selhala."))

    def latest_backup(self, serial: str, package: str) -> "PackageBackup | None":
        for backup in self.list_backups(serial):
            if backup.package == package:
                return backup
        return None

    def _restore_from_latest_backup(
        self, serial: str, package: str
    ) -> DebloatOperationResult | None:
        backup = self.latest_backup(serial, package)
        if backup is None:
            return None
        try:
            result = self._install_backup(serial, backup)
        except DebloaterError as exc:
            return DebloatOperationResult(package, "restore-backup", False, str(exc))
        return DebloatOperationResult(
            package, "restore", result.success,
            f"install-existing selhalo; obnova instalací ze zálohy {backup.directory}: "
            f"{result.message}")

    # ----- presets / profiles ----- #
    @staticmethod
    def _validate_preset_name(name: str) -> str:
        cleaned = (name or "").strip()
        if not cleaned or len(cleaned) > 80 or any(ord(ch) < 32 for ch in cleaned) \
                or "/" in cleaned or "\\" in cleaned:
            raise DebloaterError("Název presetu musí mít 1–80 znaků bez lomítek.")
        return cleaned

    @staticmethod
    def _preset_payload(preset: "DebloatPreset") -> dict:
        return {
            "format": "acid-flash-debloat-preset-v1",
            "name": preset.name,
            "packages": list(preset.packages),
            "manufacturer": preset.manufacturer,
            "model": preset.model,
            "android_version": preset.android_version,
            "note": preset.note,
            "created_at": preset.created_at,
            "level": preset.level,
        }

    @staticmethod
    def _parse_preset_payload(payload: object) -> "DebloatPreset":
        if not isinstance(payload, dict) or payload.get("format") != "acid-flash-debloat-preset-v1":
            raise DebloaterError("Soubor nemá podporovaný formát ACID FLASH presetu.")
        name = AndroidDebloater._validate_preset_name(str(payload.get("name", "")))
        packages = payload.get("packages")
        if not isinstance(packages, list) or len(packages) > MAX_IMPORT_PACKAGES:
            raise DebloaterError("Preset obsahuje neplatný seznam balíčků.")
        validated: list[str] = []
        for package in packages:
            if not isinstance(package, str) or not AndroidDebloater.is_valid_package(package):
                raise DebloaterError(f"Preset obsahuje neplatný balíček: {package!r}.")
            if package not in validated:
                validated.append(package)
        return DebloatPreset(
            name=name, packages=tuple(validated),
            manufacturer=str(payload.get("manufacturer", ""))[:80],
            model=str(payload.get("model", ""))[:80],
            android_version=str(payload.get("android_version", ""))[:40],
            note=str(payload.get("note", ""))[:500],
            created_at=str(payload.get("created_at", ""))[:64],
            level=str(payload.get("level", ""))[:40],
        )

    def create_preset(
        self, name: str, packages: Iterable[str], manufacturer: str = "",
        model: str = "", android_version: str = "", note: str = "", level: str = "",
    ) -> "DebloatPreset":
        selected = tuple(dict.fromkeys(packages))
        for package in selected:
            self._validate_package(package)
        if not selected:
            raise DebloaterError("Preset nemůže být prázdný; nejdřív vyber balíčky.")
        return DebloatPreset(
            name=self._validate_preset_name(name), packages=selected,
            manufacturer=manufacturer[:80], model=model[:80],
            android_version=android_version[:40], note=note[:500],
            created_at=datetime.now(timezone.utc).isoformat(), level=level[:40])

    def _preset_path(self, name: str) -> Path:
        slug = re.sub(r"[^A-Za-z0-9._-]+", "_", self._validate_preset_name(name)).strip("._") or "preset"
        return self.preset_dir / f"{slug}.json"

    def save_preset(self, preset: "DebloatPreset", overwrite: bool = False) -> Path:
        path = self._preset_path(preset.name)
        if path.exists() and not overwrite:
            raise DebloaterError(f"Preset „{preset.name}“ už existuje; zvol jiný název.")
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(".json.tmp")
        temp.write_text(json.dumps(self._preset_payload(preset), ensure_ascii=False, indent=2),
                        encoding="utf-8")
        temp.replace(path)
        return path

    def list_presets(self) -> list["DebloatPreset"]:
        presets: list[DebloatPreset] = []
        if not self.preset_dir.is_dir():
            return presets
        for path in sorted(self.preset_dir.glob("*.json")):
            try:
                if path.stat().st_size > MAX_IMPORT_BYTES:
                    continue
                presets.append(self._parse_preset_payload(
                    json.loads(path.read_text(encoding="utf-8"))))
            except (OSError, json.JSONDecodeError, DebloaterError):
                continue  # corrupt preset never blocks the module
        return sorted(presets, key=lambda item: item.name.casefold())

    def load_preset(self, name: str) -> "DebloatPreset":
        path = self._preset_path(name)
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise DebloaterError(f"Preset „{name}“ nelze načíst: {exc}") from exc
        return self._parse_preset_payload(payload)

    def delete_preset(self, name: str) -> None:
        path = self._preset_path(name)
        try:
            path.unlink()
        except OSError as exc:
            raise DebloaterError(f"Preset „{name}“ se nepodařilo smazat: {exc}") from exc

    @staticmethod
    def export_preset(path: str | Path, preset: "DebloatPreset") -> Path:
        destination = Path(path).expanduser()
        if destination.exists():
            raise DebloaterError("Exportní soubor již existuje; vyber jinou cestu.")
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(
            json.dumps(AndroidDebloater._preset_payload(preset), ensure_ascii=False, indent=2),
            encoding="utf-8")
        return destination

    @staticmethod
    def import_preset(path: str | Path) -> "DebloatPreset":
        source = Path(path).expanduser()
        try:
            size = source.stat().st_size
            if size > MAX_IMPORT_BYTES:
                raise DebloaterError("Soubor presetu je příliš velký (limit 1 MiB).")
            payload = json.loads(source.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            raise DebloaterError(f"Preset nelze importovat: {exc}") from exc
        return AndroidDebloater._parse_preset_payload(payload)

    def diff_preset(
        self, preset: "DebloatPreset", records: Iterable[AndroidPackageRecord],
        selected: Iterable[str] | None = None,
        protected: dict[str, str] | None = None,
    ) -> "PresetDiff":
        """Preview a preset against the current device/profile listing."""
        record_map = {item.package: item for item in records}
        present: list[str] = []
        missing: list[str] = []
        risky: list[str] = []
        protected_list: list[str] = []
        ota: list[str] = []
        already_removed: list[str] = []
        for package in preset.packages:
            record = record_map.get(package)
            if record is None:
                missing.append(package)
                continue
            present.append(package)
            if record.state == STATE_REMOVED:
                already_removed.append(package)
            if record.catalog.removal in {"Expert", "Unsafe", "Unknown"}:
                risky.append(package)
            if self.protection_reason_for(package, protected) or record.protection_reason:
                protected_list.append(package)
            if record.ota_warning or self.is_ota_package(package, record.catalog):
                ota.append(package)
        selected_set = set(selected or ())
        return PresetDiff(
            preset=preset, present=tuple(present), missing=tuple(missing),
            risky=tuple(risky), protected=tuple(protected_list), ota=tuple(ota),
            already_removed=tuple(already_removed),
            extra_selected=tuple(sorted(selected_set - set(preset.packages))),
            not_selected=tuple(p for p in present if p not in selected_set),
        )

    def builtin_presets(
        self, records: Iterable[AndroidPackageRecord],
        protected: dict[str, str] | None = None,
    ) -> list["DebloatPreset"]:
        """UAD-level presets derived from the current listing (offline).

        Protected (incl. dynamic-role), OTA and already-removed packages and
        packages with installed dependents are always excluded.
        """
        record_list = list(records)
        installed = {item.package for item in record_list if item.state != STATE_REMOVED}

        def eligible(levels: set[str]) -> tuple[str, ...]:
            chosen = []
            for item in record_list:
                if not item.is_system or item.state == STATE_REMOVED:
                    continue
                if item.catalog.removal not in levels:
                    continue
                if item.is_protected or self.protection_reason_for(item.package, protected):
                    continue
                if item.ota_warning or self.is_ota_package(item.package, item.catalog):
                    continue
                dependents = self.transitive_dependents(item.package, item.catalog.needed_by)
                if dependents & installed:
                    continue
                chosen.append(item.package)
            return tuple(sorted(chosen))

        now = datetime.now(timezone.utc).isoformat()
        return [
            DebloatPreset("Vestavěný: Jen doporučené (Recommended)",
                          eligible({"Recommended"}), created_at=now, level="Recommended",
                          note="Odvozeno z úrovní UAD-NG pro aktuální zařízení."),
            DebloatPreset("Vestavěný: Doporučené + Advanced",
                          eligible({"Recommended", "Advanced"}), created_at=now,
                          level="Recommended+Advanced",
                          note="Odvozeno z úrovní UAD-NG pro aktuální zařízení."),
        ]


@dataclass(frozen=True)
class RootStatus:
    available: bool
    detail: str = ""
    magisk_version: str | None = None
    system_read_only: bool | None = None

    def describe(self) -> str:
        if not self.available:
            return self.detail
        parts = ["Root (su) je dostupný (uid=0)."]
        if self.magisk_version:
            parts.append(f"Magisk: {self.magisk_version}.")
        else:
            parts.append("Magisk nebyl nalezen.")
        if self.system_read_only is True:
            parts.append("/system je připojen read-only; přímé mazání bude vyžadovat remount, "
                         "na zařízeních s dynamickými oddíly nemusí být možné.")
        elif self.system_read_only is False:
            parts.append("/system je připojen pro zápis (rw).")
        return " ".join(parts)


@dataclass(frozen=True)
class PackageBackup:
    package: str
    serial: str
    user_id: int
    created_at: str
    directory: Path
    apk_files: tuple[str, ...]
    original_paths: tuple[str, ...]
    sha256: dict[str, str] = field(default_factory=dict)
    version_name: str = ""
    version_code: str = ""
    kind: str = "manual"  # manual | root | magisk | pre-remove
    total_bytes: int = 0

    def describe(self) -> str:
        when = self.created_at.replace("T", " ")[:16]
        kind = {"root": "root mazání", "magisk": "Magisk overlay",
                "pre-remove": "před odebráním", "manual": "ruční"}.get(self.kind, self.kind)
        version = f"  •  v{self.version_name}" if self.version_name else ""
        size = f"  •  {AndroidDebloater.format_size(self.total_bytes)}" if self.total_bytes else ""
        return (f"{when}  {self.package}{version}  •  {len(self.apk_files)} APK{size}  •  "
                f"{kind}  •  {self.directory}")


@dataclass(frozen=True)
class PackageMetadata:
    package: str
    label: str = ""
    version_name: str = ""
    version_code: str = ""
    size_bytes: int | None = None
    apk_paths: tuple[str, ...] = ()


@dataclass(frozen=True)
class DeviceRoles:
    """Default-role holders for one device/profile (dynamic hard-protect)."""

    holders: dict[str, tuple[str, ...]] = field(default_factory=dict)
    reasons: dict[str, str] = field(default_factory=dict)

    def describe(self) -> str:
        if not self.reasons:
            return "Výchozí role se nepodařilo zjistit; platí statická ochrana kritických balíčků."
        parts = [f"{package} ({reason})" for package, reason in sorted(self.reasons.items())]
        return "Dynamicky chráněné výchozí aplikace: " + "; ".join(parts) + "."


@dataclass(frozen=True)
class DeviceContext:
    metadata: dict[str, PackageMetadata] = field(default_factory=dict)
    roles: DeviceRoles = field(default_factory=DeviceRoles)
    device_info: dict[str, str] = field(default_factory=dict)
    errors: tuple[str, ...] = ()


@dataclass(frozen=True)
class DebloatPreset:
    name: str
    packages: tuple[str, ...]
    manufacturer: str = ""
    model: str = ""
    android_version: str = ""
    note: str = ""
    created_at: str = ""
    level: str = ""

    def describe(self) -> str:
        device = " ".join(part for part in (self.manufacturer, self.model) if part)
        android = f"Android {self.android_version}" if self.android_version else ""
        meta = " • ".join(part for part in (device, android) if part)
        return f"{self.name}  •  {len(self.packages)} balíčků" + (f"  •  {meta}" if meta else "")


@dataclass(frozen=True)
class PresetDiff:
    preset: DebloatPreset
    present: tuple[str, ...] = ()
    missing: tuple[str, ...] = ()
    risky: tuple[str, ...] = ()
    protected: tuple[str, ...] = ()
    ota: tuple[str, ...] = ()
    already_removed: tuple[str, ...] = ()
    extra_selected: tuple[str, ...] = ()
    not_selected: tuple[str, ...] = ()

    @property
    def selectable(self) -> tuple[str, ...]:
        skip = set(self.protected) | set(self.already_removed)
        return tuple(package for package in self.present if package not in skip)

    def describe(self) -> str:
        lines = [
            f"Preset: {self.preset.describe()}",
            f"Na zařízení přítomno: {len(self.present)}; k označení: {len(self.selectable)}.",
        ]
        if self.missing:
            lines.append(f"Na zařízení chybí ({len(self.missing)}): " + ", ".join(self.missing[:15])
                         + ("…" if len(self.missing) > 15 else ""))
        if self.already_removed:
            lines.append(f"Už odebráno pro profil ({len(self.already_removed)}): "
                         + ", ".join(self.already_removed[:15]))
        if self.protected:
            lines.append(f"Chráněné, neoznačí se ({len(self.protected)}): "
                         + ", ".join(self.protected[:15]))
        if self.risky:
            lines.append(f"Rizikové Expert/Unsafe/neznámé ({len(self.risky)}): "
                         + ", ".join(self.risky[:15])
                         + " – zásah vyžaduje povolení expertních balíčků a potvrzení RIZIKO.")
        if self.ota:
            lines.append(f"Varování OTA/aktualizace ({len(self.ota)}): " + ", ".join(self.ota[:15])
                         + " – odebrání může rozbít aktualizace firmwaru.")
        if self.extra_selected:
            lines.append(f"Ve výběru navíc oproti presetu ({len(self.extra_selected)}): "
                         + ", ".join(self.extra_selected[:15]))
        if self.preset.note:
            lines.append(f"Poznámka: {self.preset.note}")
        return "\n".join(lines)
