"""TWRP / Magisk / OrangeFox centrum: katalog, verze, stahování, nastavení
a automatizovaná instalace s pojistkami.

Offline část (katalog a české návody) je přibalená v
``data/recovery_catalog.json``. Online se stahují jen soubory a aktualizace
katalogu z oficiálních zdrojů uvedených v katalogu; stažení z jiného hosta
se odmítne. Flashování nikdy neproběhne bez výslovného potvrzení, kontroly
codename a odemčeného bootloaderu.
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

DATA_PATH = Path(__file__).resolve().parent / "data" / "recovery_catalog.json"
TOOLS = ("twrp", "magisk", "orangefox", "shrp", "pitchblack",
         "lineage_recovery")
CODENAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
SERIAL_RE = re.compile(r"[A-Za-z0-9._:-]{1,128}\Z")
PACKAGE_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)+\Z")
PARTITIONS = ("recovery", "recovery_ab", "boot", "init_boot", "vendor_boot")
MAX_DOWNLOAD = 512 * 1024 * 1024


class RecoveryCenterError(RuntimeError):
    pass


@dataclass(frozen=True)
class VersionEntry:
    version: str
    note: str
    url: str
    filename: str = ""
    sha256: str = ""


@dataclass(frozen=True)
class DeviceInfo:
    serial: str
    mode: str  # adb | fastboot
    codename: str = ""
    model: str = ""
    android: str = ""
    slot: str = ""
    unlocked: bool | None = None
    partitions: tuple[str, ...] = ()
    raw: dict = field(default_factory=dict)


@dataclass(frozen=True)
class InstallPlan:
    tool: str
    serial: str
    codename: str
    image_path: str
    mode: str  # boot | flash
    partition: str
    steps: tuple[str, ...]
    warnings: tuple[str, ...]
    commands: tuple[tuple[str, ...], ...]


def load_catalog(path: Path | str | None = None) -> dict:
    source = Path(path) if path else DATA_PATH
    try:
        data = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RecoveryCenterError(f"Nelze načíst offline katalog: {exc}") from exc
    for tool in TOOLS:
        if tool not in data.get("tools", {}):
            raise RecoveryCenterError(f"V katalogu chybí nástroj {tool}.")
    return data


def tool_info(catalog: dict, tool: str) -> dict:
    if tool not in TOOLS:
        raise RecoveryCenterError(f"Neznámý nástroj: {tool}")
    return catalog["tools"][tool]


def guides(catalog: dict, tool: str) -> list[dict]:
    tool_info(catalog, tool)
    return list(catalog.get("guides", {}).get(tool, []))


def device_page_url(catalog: dict, tool: str, codename: str) -> str:
    info = tool_info(catalog, tool)
    code = str(codename or "").strip()
    if tool == "magisk":
        return info["devices"]
    if not CODENAME_RE.fullmatch(code):
        raise RecoveryCenterError("Neplatný codename zařízení.")
    return info["device_page"].format(codename=urllib.parse.quote(code))


def offline_versions(catalog: dict, tool: str) -> list[VersionEntry]:
    return [VersionEntry(v.get("version", ""), v.get("note", ""), v.get("url", ""))
            for v in tool_info(catalog, tool).get("versions", [])]


def _fetch_text(url: str, opener=None, timeout: int = 30) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "ACID-FLASH"})
    open_fn = opener or (lambda req: urllib.request.urlopen(req, timeout=timeout))
    with open_fn(request) as response:
        return response.read(4 * 1024 * 1024).decode("utf-8", "replace")


def parse_twrp_listing(html: str, codename: str) -> list[VersionEntry]:
    entries = []
    for href in re.findall(r'href="([^"]+\.(?:img|tar|zip))"', html or "", re.I):
        filename = urllib.parse.unquote(href.rsplit("/", 1)[-1])
        if codename.casefold() not in filename.casefold():
            continue
        match = re.search(r"twrp-([0-9][0-9A-Za-z._-]*)", filename)
        url = href if href.startswith("http") else f"https://eu.dl.twrp.me/{codename}/{filename}"
        entries.append(VersionEntry(match.group(1) if match else filename,
                                    "Oficiální build z dl.twrp.me", url, filename))
    return entries


def parse_orangefox_page(html: str, codename: str) -> list[VersionEntry]:
    entries = []
    for href in re.findall(r'href="([^"]+\.(?:zip|img))"', html or "", re.I):
        filename = urllib.parse.unquote(href.rsplit("/", 1)[-1])
        if "orangefox" not in filename.casefold():
            continue
        match = re.search(r"(R[0-9][0-9A-Za-z._-]*)", filename)
        url = urllib.parse.urljoin("https://orangefox.download/", href)
        entries.append(VersionEntry(match.group(1) if match else filename,
                                    "Oficiální build z orangefox.download", url, filename))
    return entries


def parse_magisk_releases(payload: str) -> list[VersionEntry]:
    try:
        releases = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise RecoveryCenterError("Neplatná odpověď GitHub API.") from exc
    entries = []
    for release in releases if isinstance(releases, list) else []:
        for asset in release.get("assets", []):
            name = asset.get("name", "")
            if name.casefold().endswith(".apk"):
                entries.append(VersionEntry(
                    release.get("tag_name", ""), release.get("name", "") or "Magisk APK",
                    asset.get("browser_download_url", ""), name))
    return entries


def fetch_versions(catalog: dict, tool: str, codename: str = "", opener=None) -> list[VersionEntry]:
    """Online seznam verzí z oficiálního zdroje; při chybě vyhodí výjimku,
    UI pak ukáže offline katalog."""
    if tool == "magisk":
        return parse_magisk_releases(_fetch_text(
            "https://api.github.com/repos/topjohnwu/Magisk/releases?per_page=10", opener))
    url = device_page_url(catalog, tool, codename)
    html = _fetch_text(url, opener)
    if tool == "twrp":
        entries = parse_twrp_listing(html, codename)
    elif tool == "orangefox":
        entries = parse_orangefox_page(html, codename)
    else:
        entries = parse_generic_listing(html, codename, url)
    if not entries:
        raise RecoveryCenterError(
            "Na oficiální stránce zařízení nebyl nalezen žádný soubor ke stažení. "
            "Ověř codename a podporu zařízení.")
    return entries


def parse_generic_listing(html: str, codename: str, base_url: str) -> list[VersionEntry]:
    """Seznam .img/.zip buildů z oficiální stránky zařízení (SHRP/PitchBlack/
    LineageOS Recovery)."""
    entries = []
    for href in re.findall(r'href="([^"]+\.(?:img|zip))"', html or "", re.I):
        filename = urllib.parse.unquote(href.rsplit("/", 1)[-1])
        if codename and codename.casefold() not in (filename + href).casefold() \
                and "recovery" not in filename.casefold():
            continue
        entries.append(VersionEntry(
            filename, "Oficiální build ze stránky zařízení",
            urllib.parse.urljoin(base_url, href), filename))
    return entries


def fetch_module_catalog(catalog: dict, opener=None) -> list[dict]:
    """Katalog modulů z Magisk Modules Alt Repo (json-v2)."""
    repos = tool_info(catalog, "magisk").get("module_repos", [])
    index = next((r["index"] for r in repos if r.get("index")), "")
    if not index:
        raise RecoveryCenterError("V katalogu chybí index repozitáře modulů.")
    payload = json.loads(_fetch_text(index, opener, timeout=60))
    modules = payload.get("modules", payload) if isinstance(payload, dict) else payload
    result = []
    for item in modules if isinstance(modules, list) else []:
        if not isinstance(item, dict):
            continue
        result.append({
            "id": str(item.get("id", "")), "name": str(item.get("name", "")),
            "version": str(item.get("version", "")),
            "description": str(item.get("description", "")),
            "author": str(item.get("author", "")),
            "url": str(item.get("zipUrl") or item.get("downloadUrl") or item.get("url") or ""),
        })
    return [m for m in result if m["name"]]


def check_download_host(catalog: dict, tool: str, url: str) -> None:
    host = (urllib.parse.urlparse(url).hostname or "").casefold()
    allowed = [h.casefold() for h in tool_info(catalog, tool).get("allowed_hosts", [])]
    if urllib.parse.urlparse(url).scheme != "https" or not any(
            host == h or host.endswith("." + h) for h in allowed):
        raise RecoveryCenterError(
            f"Stažení z {host or url} je odmítnuto – není to oficiální zdroj pro {tool}.")


def download_file(catalog: dict, tool: str, url: str, destination: Path | str,
                  expected_sha256: str = "", opener=None) -> dict:
    check_download_host(catalog, tool, url)
    dest = Path(destination).expanduser()
    dest.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(url, headers={"User-Agent": "ACID-FLASH"})
    open_fn = opener or (lambda req: urllib.request.urlopen(req, timeout=120))
    hasher, size = hashlib.sha256(), 0
    tmp = dest.with_suffix(dest.suffix + ".part")
    with open_fn(request) as response, tmp.open("wb") as out:
        while True:
            chunk = response.read(1024 * 256)
            if not chunk:
                break
            size += len(chunk)
            if size > MAX_DOWNLOAD:
                tmp.unlink(missing_ok=True)
                raise RecoveryCenterError("Soubor překračuje limit 512 MB.")
            hasher.update(chunk)
            out.write(chunk)
    digest = hasher.hexdigest()
    if expected_sha256 and digest.casefold() != expected_sha256.casefold():
        tmp.unlink(missing_ok=True)
        raise RecoveryCenterError("SHA-256 staženého souboru nesouhlasí; soubor byl smazán.")
    tmp.replace(dest)
    return {"path": str(dest), "size": size, "sha256": digest,
            "hash_verified": bool(expected_sha256)}


def extract_recovery_image(zip_path: Path | str, destination_dir: Path | str) -> Path:
    """Z OrangeFox/TWRP ZIPu vytáhne recovery.img (bez spouštění skriptů)."""
    archive = Path(zip_path).expanduser()
    if not archive.is_file():
        raise RecoveryCenterError("ZIP soubor nebyl nalezen.")
    with zipfile.ZipFile(archive) as zf:
        names = [n for n in zf.namelist()
                 if Path(n.replace("\\", "/")).name.casefold() in
                 {"recovery.img", "twrp.img", "orangefox.img"}]
        if not names:
            raise RecoveryCenterError("ZIP neobsahuje recovery.img.")
        name = names[0]
        if ".." in Path(name.replace("\\", "/")).parts:
            raise RecoveryCenterError("ZIP obsahuje nebezpečnou cestu.")
        data = zf.read(name)
    dest = Path(destination_dir).expanduser() / "recovery.img"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    return dest


class RecoveryCenter:
    def __init__(self, adb_path=None, fastboot_path=None, runner: Callable | None = None,
                 catalog: dict | None = None):
        self.adb_path = adb_path
        self.fastboot_path = fastboot_path
        self._runner = runner or subprocess.run
        self.catalog = catalog or load_catalog()

    def _run(self, command: list[str], timeout: int = 30):
        if not command or not command[0]:
            raise RecoveryCenterError("Chybí cesta k adb/fastboot z Platform-Tools.")
        try:
            return self._runner(command, capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=timeout,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired as exc:
            raise RecoveryCenterError("Příkaz překročil časový limit.") from exc
        except OSError as exc:
            raise RecoveryCenterError(f"Nástroj nelze spustit: {exc}") from exc

    @staticmethod
    def _serial(serial: str) -> str:
        value = str(serial or "").strip()
        if not SERIAL_RE.fullmatch(value):
            raise RecoveryCenterError("Neplatné sériové číslo zařízení.")
        return value

    def _adb(self, serial, *args, timeout=30):
        return self._run([self.adb_path or "", "-s", self._serial(serial), *args], timeout)

    def _fastboot(self, serial, *args, timeout=60):
        return self._run([self.fastboot_path or "", "-s", self._serial(serial), *args], timeout)

    # --- rozpoznání zařízení -------------------------------------------------
    def detect_adb(self, serial: str) -> DeviceInfo:
        props = {}
        proc = self._adb(serial, "shell", "getprop", timeout=20)
        if proc.returncode != 0:
            raise RecoveryCenterError("Zařízení neodpovídá přes ADB (autorizace/ladění USB).")
        for line in (proc.stdout or "").splitlines():
            match = re.match(r"\[(.+?)\]: \[(.*?)\]", line.strip())
            if match:
                props[match.group(1)] = match.group(2)
        codename = props.get("ro.product.device", "")
        return DeviceInfo(
            serial=self._serial(serial), mode="adb", codename=codename,
            model=props.get("ro.product.model", ""),
            android=props.get("ro.build.version.release", ""),
            slot=props.get("ro.boot.slot_suffix", "").lstrip("_"),
            unlocked=None, raw=props)

    def detect_fastboot(self, serial: str) -> DeviceInfo:
        values = {}
        for var in ("product", "current-slot", "unlocked", "is-userspace"):
            proc = self._fastboot(serial, "getvar", var, timeout=15)
            text = (proc.stdout or "") + (proc.stderr or "")
            match = re.search(rf"{re.escape(var)}:\s*(\S+)", text)
            if match:
                values[var] = match.group(1)
        if not values.get("product"):
            raise RecoveryCenterError("Zařízení neodpovídá ve fastboot režimu.")
        partitions = []
        for part in PARTITIONS:
            proc = self._fastboot(serial, "getvar", f"partition-size:{part}", timeout=12)
            text = (proc.stdout or "") + (proc.stderr or "")
            match = re.search(rf"partition-size:{part}\s*:\s*0x([0-9a-f]+)", text, re.I)
            if match and int(match.group(1), 16) > 0:
                partitions.append(part)
        unlocked = values.get("unlocked", "").casefold()
        return DeviceInfo(
            serial=self._serial(serial), mode="fastboot",
            codename=values.get("product", ""), slot=values.get("current-slot", ""),
            unlocked=True if unlocked in {"yes", "true", "1"} else
                     False if unlocked in {"no", "false", "0"} else None,
            partitions=tuple(partitions), raw=values)

    # --- automatizovaná instalace -------------------------------------------
    def build_install_plan(self, tool: str, device: DeviceInfo, image_path: str,
                           mode: str = "boot", partition: str = "recovery") -> InstallPlan:
        tool_info(self.catalog, tool)
        if tool == "magisk":
            raise RecoveryCenterError(
                "Magisk se instaluje patchováním boot/init_boot – použij průvodce "
                "v záložce Bootloader & Root.")
        if mode not in {"boot", "flash"}:
            raise RecoveryCenterError("Režim musí být boot (dočasný) nebo flash (trvalý).")
        if partition not in PARTITIONS:
            raise RecoveryCenterError(f"Nepodporovaný oddíl: {partition}")
        image = Path(image_path).expanduser()
        if not image.is_file() or image.suffix.casefold() != ".img":
            raise RecoveryCenterError("Vyber existující .img soubor recovery.")
        codename = device.codename.strip()
        if not CODENAME_RE.fullmatch(codename):
            raise RecoveryCenterError("Codename zařízení se nepodařilo zjistit.")
        if codename.casefold() not in image.name.casefold() and \
                image.name.casefold() not in {"recovery.img", "twrp.img", "orangefox.img"}:
            raise RecoveryCenterError(
                f"Název souboru {image.name} neobsahuje codename {codename}. "
                "Ověř, že build patří přesně tomuto zařízení.")
        if device.unlocked is False:
            raise RecoveryCenterError(
                "Bootloader je zamčený. Nejdřív ho odemkni oficiální cestou výrobce "
                "(obvykle smaže data).")
        warnings = [
            "Odemčení bootloaderu a formát dat mažou uživatelská data – měj zálohu.",
            "Špatný build pro codename/ROM může způsobit bootloop; měj stock firmware po ruce.",
            "Po flashi restartuj přímo do recovery a ověř dešifrování /data.",
        ]
        if device.unlocked is None:
            warnings.append("Stav odemčení bootloaderu se nepodařilo ověřit – "
                            "potvrď ho ručně před pokračováním.")
        if device.partitions and partition not in device.partitions and mode == "flash":
            warnings.append(f"Oddíl {partition} nebyl ve fastbootu potvrzen "
                            f"(nalezeno: {', '.join(device.partitions)}).")
        if mode == "boot":
            commands = (("boot", str(image)),)
            steps = ("Kontrola zařízení a codename", "Dočasný boot recovery (bez zápisu)",
                     "Ověření v recovery: dotyk, úložiště, dešifrování")
        else:
            commands = (("flash", partition, str(image)), ("reboot", "recovery"))
            steps = ("Kontrola zařízení, codename a slotu",
                     f"Flash do oddílu {partition}", "Restart přímo do recovery",
                     "Ověření dešifrování /data a záloha boot/recovery")
            if tool == "orangefox":
                steps += ("V OrangeFox flashnout celý ZIP pro dokončení instalace",)
        return InstallPlan(tool, device.serial, codename, str(image), mode,
                           partition, steps, tuple(warnings), commands)

    def execute_install_plan(self, plan: InstallPlan, *, confirmed: bool = False,
                             typed_confirmation: str = "") -> str:
        if not confirmed:
            raise RecoveryCenterError("Instalace vyžaduje výslovné potvrzení.")
        if plan.mode == "flash" and typed_confirmation.strip().upper() != "FLASH":
            raise RecoveryCenterError("Pro trvalý flash napiš potvrzení FLASH.")
        device = self.detect_fastboot(plan.serial)
        if device.codename.casefold() != plan.codename.casefold():
            raise RecoveryCenterError(
                f"Codename se změnil ({device.codename} ≠ {plan.codename}); instalace zastavena.")
        if device.unlocked is False:
            raise RecoveryCenterError("Bootloader je zamčený; instalace zastavena.")
        output = []
        for command in plan.commands:
            proc = self._fastboot(plan.serial, *command, timeout=180)
            text = ((proc.stdout or "") + (proc.stderr or "")).strip()
            output.append(f"fastboot {' '.join(command[:2])}: {text}")
            if proc.returncode != 0:
                raise RecoveryCenterError(
                    f"Příkaz fastboot {' '.join(command[:2])} selhal:\n{text}")
        return "\n".join(output)

    # --- Magisk nastavení a moduly ------------------------------------------
    def _root_shell(self, serial: str, command: str, timeout: int = 30) -> str:
        proc = self._adb(serial, "shell", "su", "-c", command, timeout=timeout)
        text = ((proc.stdout or "") + (proc.stderr or "")).strip()
        if proc.returncode != 0:
            raise RecoveryCenterError(text or "Root příkaz selhal (MagiskSU oprávnění?).")
        return proc.stdout or ""

    def magisk_settings(self, serial: str) -> dict:
        out = self._root_shell(
            serial, "magisk --sqlite \"SELECT key,value FROM settings\"")
        settings = {}
        for line in out.splitlines():
            match = re.search(r"key=(\w+)\|value=(\S+)", line) or \
                re.match(r"\s*(\w+)[|=](\S+)", line)
            if match:
                settings[match.group(1)] = match.group(2)
        denylist = self._adb(serial, "shell", "su", "-c", "magisk --denylist status")
        settings["_denylist_status"] = ((denylist.stdout or "") +
                                        (denylist.stderr or "")).strip()
        return settings

    MAGISK_SETTING_KEYS = {"zygisk", "denylist", "sulist", "bootloop"}

    def set_magisk_setting(self, serial: str, key: str, enabled: bool) -> str:
        if key not in self.MAGISK_SETTING_KEYS:
            raise RecoveryCenterError(f"Nepodporované nastavení Magisku: {key}")
        value = 1 if enabled else 0
        self._root_shell(
            serial,
            f"magisk --sqlite \"REPLACE INTO settings (key,value) VALUES('{key}',{value})\"")
        return f"Nastavení {key} = {value}. Změna se projeví po restartu."

    def denylist(self, serial: str) -> list[str]:
        out = self._root_shell(serial, "magisk --denylist ls")
        return [line.strip() for line in out.splitlines() if line.strip()]

    def denylist_change(self, serial: str, package: str, add: bool) -> str:
        if not PACKAGE_RE.fullmatch(str(package or "").strip()):
            raise RecoveryCenterError("Neplatný název balíčku.")
        action = "add" if add else "rm"
        self._root_shell(serial, f"magisk --denylist {action} {package.strip()}")
        return f"Balíček {package} byl {'přidán do' if add else 'odebrán z'} DenyListu."

    def install_magisk_module(self, serial: str, zip_path: str, *,
                              confirmed: bool = False) -> str:
        if not confirmed:
            raise RecoveryCenterError("Instalace modulu vyžaduje výslovné potvrzení.")
        archive = Path(zip_path).expanduser()
        if not archive.is_file() or archive.suffix.casefold() != ".zip":
            raise RecoveryCenterError("Vyber existující ZIP modulu.")
        remote = f"/data/local/tmp/{archive.name}"
        push = self._adb(serial, "push", str(archive), remote, timeout=180)
        if push.returncode != 0:
            raise RecoveryCenterError(((push.stdout or "") + (push.stderr or "")).strip()
                                      or "Přenos modulu selhal.")
        out = self._root_shell(serial, f"magisk --install-module {remote}", timeout=180)
        self._adb(serial, "shell", "rm", "-f", remote)
        return (out.strip() or "Modul nainstalován.") + \
            "\nZměna se projeví po restartu zařízení."

    # --- nastavení recovery (.twrps / .fox_settings) -------------------------
    RECOVERY_SETTINGS_FILES = {
        "twrp": "/sdcard/TWRP/.twrps",
        "orangefox": "/sdcard/Fox/.fox_settings",
    }

    def read_recovery_settings(self, serial: str, tool: str) -> str:
        path = self.RECOVERY_SETTINGS_FILES.get(tool)
        if not path:
            raise RecoveryCenterError("Pro tento nástroj se nastavení takto nečte.")
        proc = self._adb(serial, "shell", "cat", path, timeout=20)
        if proc.returncode != 0 or not (proc.stdout or "").strip():
            raise RecoveryCenterError(
                f"Soubor {path} se nepodařilo přečíst. Recovery musí běžet a "
                "úložiště musí být dešifrované.")
        return proc.stdout

    def backup_recovery_settings(self, serial: str, tool: str,
                                 destination: Path | str) -> str:
        path = self.RECOVERY_SETTINGS_FILES.get(tool)
        if not path:
            raise RecoveryCenterError("Pro tento nástroj se nastavení takto nezálohuje.")
        dest = Path(destination).expanduser()
        dest.parent.mkdir(parents=True, exist_ok=True)
        proc = self._adb(serial, "pull", path, str(dest), timeout=60)
        if proc.returncode != 0 or not dest.is_file():
            raise RecoveryCenterError(
                ((proc.stdout or "") + (proc.stderr or "")).strip() or
                "Záloha nastavení selhala.")
        return str(dest)
