"""Centrum nástrojů ve stylu TWRP/Magisk/OrangeFox pro další záložky:

Balíček 1 (root ekosystém): KernelSU, APatch, LSPosed, Shizuku.
Balíček 2 (Google služby): GApps, microG + alternativní obchody,
zálohy a soukromí, diagnostika Play Integrity/Widevine jen pro čtení.
Balíček 3: OEM flash nástroje (Heimdall, Pixel průvodce, MiFlash/SP Flash
katalog), kritické oddíly (záloha/obnova vlastních EFS/persist/modem)
a katalog doplňků (custom kernely, GCam, audio, boot logo, fonty).

Offline katalog a české návody jsou v ``data/tool_catalog.json``. Online se
stahuje jen z oficiálních hostů uvedených v katalogu. Proprietární balíčky
(GApps, MiFlash, SP Flash Tool) se nepřibalují – aplikace jen odkazuje a na
výslovné potvrzení stahuje z oficiálního zdroje. Žádné moduly na obcházení
Play Integrity ani atestace tu nejsou; diagnostika je jen pro čtení.
Destruktivní akce (flash, obnova oddílu, sideload) vyžadují potvrzení a
kontroly zařízení; obnova kritického oddílu navíc opsané potvrzení a shodu
hashe i identity zařízení se zálohovacím manifestem.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

DATA_PATH = Path(__file__).resolve().parent / "data" / "tool_catalog.json"
TOOLS = ("kernelsu", "apatch", "lsposed", "shizuku", "gapps", "microg",
         "backup_privacy", "oem_flash", "critical_partitions", "extras")
ROOT_TOOLS = ("kernelsu", "apatch")
SERIAL_RE = re.compile(r"[A-Za-z0-9._:-]{1,128}\Z")
PACKAGE_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)+\Z")
MODULE_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
MAX_DOWNLOAD = 1024 * 1024 * 1024
# Oddíly, které smí záložka Kritické oddíly zálohovat/obnovovat. Jen vlastní
# zařízení; cizí EFS/persist ničí IMEI a kalibrace.
CRITICAL_PARTITIONS = ("efs", "modemst1", "modemst2", "fsg", "fsc", "persist",
                       "modem", "dsp", "bluetooth", "sec_efs", "nvram", "nvdata",
                       "protect1", "protect2", "proinfo")
SHIZUKU_PACKAGE = "moe.shizuku.privileged.api"
SHIZUKU_START_SCRIPT = ("/storage/emulated/0/Android/data/"
                        "moe.shizuku.privileged.api/start.sh")


class ToolCenterError(RuntimeError):
    pass


@dataclass(frozen=True)
class VersionEntry:
    version: str
    note: str
    url: str
    filename: str = ""
    sha256: str = ""


@dataclass(frozen=True)
class KernelInfo:
    release: str
    version: tuple[int, ...]
    gki: bool
    kmi: str
    recommendation: str


@dataclass(frozen=True)
class GappsRecommendation:
    package: str
    variant: str
    url: str
    note: str
    fits: bool


@dataclass(frozen=True)
class PartitionBackup:
    partition: str
    path: str
    size: int
    sha256: str
    manifest_path: str


def load_catalog(path: Path | str | None = None) -> dict:
    source = Path(path) if path else DATA_PATH
    try:
        data = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ToolCenterError(f"Nelze načíst offline katalog: {exc}") from exc
    for tool in TOOLS:
        if tool not in data.get("tools", {}):
            raise ToolCenterError(f"V katalogu chybí nástroj {tool}.")
    return data


def tool_info(catalog: dict, tool: str) -> dict:
    if tool not in TOOLS:
        raise ToolCenterError(f"Neznámý nástroj: {tool}")
    return catalog["tools"][tool]


def guides(catalog: dict, tool: str) -> list[dict]:
    tool_info(catalog, tool)
    return list(catalog.get("guides", {}).get(tool, []))


def offline_versions(catalog: dict, tool: str) -> list[VersionEntry]:
    return [VersionEntry(v.get("version", ""), v.get("note", ""), v.get("url", ""),
                         v.get("filename", ""), v.get("sha256", ""))
            for v in tool_info(catalog, tool).get("versions", [])]


def catalog_items(catalog: dict, tool: str) -> list[dict]:
    """Moduly / aplikace / doplňky z offline katalogu."""
    return list(tool_info(catalog, tool).get("items", []))


def _fetch_text(url: str, opener=None, timeout: int = 30) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "ACID-FLASH"})
    open_fn = opener or (lambda req: urllib.request.urlopen(req, timeout=timeout))
    with open_fn(request) as response:
        return response.read(8 * 1024 * 1024).decode("utf-8", "replace")


def parse_github_releases(payload: str, extensions=(".apk", ".zip")) -> list[VersionEntry]:
    try:
        releases = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise ToolCenterError("Neplatná odpověď GitHub API.") from exc
    entries = []
    for release in releases if isinstance(releases, list) else []:
        if release.get("draft"):
            continue
        for asset in release.get("assets", []):
            name = asset.get("name", "")
            if name.casefold().endswith(tuple(extensions)):
                digest = str(asset.get("digest", ""))
                sha = digest.split(":", 1)[1] if digest.startswith("sha256:") else ""
                entries.append(VersionEntry(
                    release.get("tag_name", ""), release.get("name", "") or name,
                    asset.get("browser_download_url", ""), name, sha))
    return entries


def fetch_versions(catalog: dict, tool: str, opener=None) -> list[VersionEntry]:
    """Online verze z oficiálního GitHub repozitáře nástroje, pokud ho má."""
    repo = tool_info(catalog, tool).get("github_repo", "")
    if not repo:
        raise ToolCenterError(
            "Tento nástroj nemá jednotný online seznam verzí – použij offline "
            "katalog a přímé odkazy na oficiální stránky.")
    entries = parse_github_releases(_fetch_text(
        f"https://api.github.com/repos/{repo}/releases?per_page=10", opener))
    if not entries:
        raise ToolCenterError("V oficiálních releases nebyl nalezen žádný soubor.")
    return entries


def parse_lsposed_modules(payload: str) -> list[dict]:
    """Katalog LSPosed modulů (modules.lsposed.org / repo JSON)."""
    try:
        data = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise ToolCenterError("Neplatný katalog LSPosed modulů.") from exc
    items = data.get("modules", data) if isinstance(data, dict) else data
    result = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("title") or "")
        if not name:
            continue
        result.append({
            "id": str(item.get("packageName") or item.get("id") or ""),
            "name": name,
            "version": str(item.get("versionName") or item.get("version") or ""),
            "description": str(item.get("description") or item.get("summary") or ""),
            "author": str(item.get("author") or ""),
            "url": str(item.get("downloadUrl") or item.get("url") or ""),
        })
    return result


def fetch_lsposed_modules(catalog: dict, opener=None) -> list[dict]:
    index = tool_info(catalog, "lsposed").get("module_index", "")
    if not index:
        raise ToolCenterError("V katalogu chybí index LSPosed modulů.")
    return parse_lsposed_modules(_fetch_text(index, opener, timeout=60))


def check_download_host(catalog: dict, tool: str, url: str) -> None:
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").casefold()
    allowed = [h.casefold() for h in tool_info(catalog, tool).get("allowed_hosts", [])]
    if parsed.scheme != "https" or not any(
            host == h or host.endswith("." + h) for h in allowed):
        raise ToolCenterError(
            f"Stažení z {host or url} je odmítnuto – není to oficiální zdroj pro {tool}.")


def download_file(catalog: dict, tool: str, url: str, destination: Path | str,
                  expected_sha256: str = "", opener=None) -> dict:
    check_download_host(catalog, tool, url)
    dest = Path(destination).expanduser()
    dest.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(url, headers={"User-Agent": "ACID-FLASH"})
    open_fn = opener or (lambda req: urllib.request.urlopen(req, timeout=180))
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
                raise ToolCenterError("Soubor překračuje limit 1 GB.")
            hasher.update(chunk)
            out.write(chunk)
    digest = hasher.hexdigest()
    if expected_sha256 and digest.casefold() != expected_sha256.casefold():
        tmp.unlink(missing_ok=True)
        raise ToolCenterError("SHA-256 staženého souboru nesouhlasí; soubor byl smazán.")
    tmp.replace(dest)
    return {"path": str(dest), "size": size, "sha256": digest,
            "hash_verified": bool(expected_sha256)}


# --- KernelSU / APatch: rozpoznání kernelu -----------------------------------

def parse_kernel_release(release: str) -> KernelInfo:
    """Z `uname -r` určí verzi, GKI a KMI (kernel module interface)."""
    text = str(release or "").strip()
    match = re.match(r"(\d+)\.(\d+)(?:\.(\d+))?", text)
    if not match:
        raise ToolCenterError(f"Verzi kernelu se nepodařilo rozpoznat: {text!r}")
    version = tuple(int(g) for g in match.groups() if g is not None)
    # GKI kernely: 5.10-android12+, 5.15-android13+, 6.1-android14+, 6.6-android15+
    gki_map = {(5, 10): "android12-5.10", (5, 15): "android13-5.15",
               (6, 1): "android14-6.1", (6, 6): "android15-6.6",
               (6, 12): "android16-6.12"}
    android_match = re.search(r"android(\d+)", text)
    kmi = ""
    if android_match and version[:2] in gki_map:
        kmi = f"android{android_match.group(1)}-{version[0]}.{version[1]}"
    elif version[:2] in gki_map and "-g" in text:
        kmi = gki_map[version[:2]]
    gki = bool(kmi)
    if gki:
        recommendation = (f"GKI kernel ({kmi}): KernelSU/APatch lze nasadit přes "
                          "LKM (loadable kernel module) patch boot/init_boot image "
                          f"pro KMI {kmi}, případně AnyKernel3 ZIP pro tento model.")
    else:
        recommendation = ("Non-GKI kernel: je potřeba kernel zkompilovaný s "
                          "KernelSU/APatch pro přesný model, nebo patch zdrojového "
                          "kernelu výrobce. Obecný LKM balíček nepoužívej.")
    return KernelInfo(text, version, gki, kmi, recommendation)


# --- GApps doporučení ----------------------------------------------------------

def recommend_gapps(catalog: dict, android: str, abi: str = "arm64-v8a",
                    free_system_mb: int | None = None,
                    variant: str = "") -> list[GappsRecommendation]:
    """Doporučí balíčky GApps podle verze Androidu, ABI a volného místa.

    Google aplikace jsou proprietární: vrací se jen odkazy na oficiální
    zdroje balíčků, nic se nepřibaluje.
    """
    packages = tool_info(catalog, "gapps").get("packages", [])
    result = []
    for package in packages:
        if android and android not in package.get("android_versions", []):
            continue
        if abi and abi not in package.get("abis", []):
            continue
        for item in package.get("variants", []):
            if variant and item["name"].casefold() != variant.casefold():
                continue
            need = int(item.get("size_mb", 0))
            fits = free_system_mb is None or need <= free_system_mb
            note = item.get("description", "")
            if not fits:
                note += f" Nevejde se: potřebuje ~{need} MB, volných je {free_system_mb} MB."
            result.append(GappsRecommendation(
                package["name"], item["name"], package["url"], note, fits))
    # Vejdoucí se a menší varianty první.
    result.sort(key=lambda r: (not r.fits, r.package, r.variant))
    return result


# --- Pixel / OEM plán ------------------------------------------------------------

def pixel_flash_plan(factory_zip: str) -> dict:
    """Zkontroluje Pixel factory image ZIP a sestaví plán; skripty nespouští."""
    archive = Path(factory_zip).expanduser()
    if not archive.is_file() or archive.suffix.casefold() != ".zip":
        raise ToolCenterError("Vyber factory image ZIP z developers.google.com.")
    with zipfile.ZipFile(archive) as zf:
        names = zf.namelist()
    inner = [n for n in names if n.casefold().endswith(".zip") and "image-" in n.casefold()]
    has_flash_all = any(Path(n).name.casefold().startswith("flash-all") for n in names)
    if not inner:
        raise ToolCenterError(
            "ZIP neobsahuje image-*.zip – není to kompletní Pixel factory image.")
    return {
        "archive": str(archive),
        "image_zip": inner[0],
        "has_flash_all": has_flash_all,
        "steps": [
            "Zálohuj data; odemčení bootloaderu je maže.",
            "Telefon do fastbootu (Power + Volume Down), ověř codename a slot.",
            "Volitelně: fastboot update --skip-reboot pro zachování dat jen u "
            "stejné verze a bez -w; jinak počítej s wipe.",
            "Aplikace nikdy nespouští flash-all skript z balíčku; flash probíhá "
            "krok za krokem přes fastboot s potvrzením každého zápisu.",
            "Po flashi ověř boot do systému a slot; druhý slot nech jako zálohu.",
        ],
        "warnings": [
            "Anti-rollback: neflashuj starší verzi, než jakou má telefon.",
            "Špatný factory image pro jiný codename může zařízení bricknout.",
        ],
    }


def heimdall_status(which: Callable | None = None) -> dict:
    path = (which or shutil.which)("heimdall")
    return {"installed": bool(path), "path": path or "",
            "note": "Heimdall je open-source alternativa Odinu pro Samsung "
                    "Download mode (MIT). Aplikace ho nepřibaluje; stáhni ho "
                    "z oficiálního zdroje a ověř hash."}


class ToolCenter:
    def __init__(self, adb_path=None, fastboot_path=None, runner: Callable | None = None,
                 catalog: dict | None = None):
        self.adb_path = adb_path
        self.fastboot_path = fastboot_path
        self._runner = runner or subprocess.run
        self.catalog = catalog or load_catalog()

    def _run(self, command: list[str], timeout: int = 30):
        if not command or not command[0]:
            raise ToolCenterError("Chybí cesta k adb/fastboot z Platform-Tools.")
        try:
            return self._runner(command, capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=timeout,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired as exc:
            raise ToolCenterError("Příkaz překročil časový limit.") from exc
        except OSError as exc:
            raise ToolCenterError(f"Nástroj nelze spustit: {exc}") from exc

    @staticmethod
    def _serial(serial: str) -> str:
        value = str(serial or "").strip()
        if not SERIAL_RE.fullmatch(value):
            raise ToolCenterError("Neplatné sériové číslo zařízení.")
        return value

    def _adb(self, serial, *args, timeout=30):
        return self._run([self.adb_path or "", "-s", self._serial(serial), *args], timeout)

    def _shell(self, serial, command: str, timeout=30, root=False):
        args = ["shell", "su", "-c", command] if root else ["shell", command]
        proc = self._adb(serial, *args, timeout=timeout)
        text = ((proc.stdout or "") + (proc.stderr or "")).strip()
        if proc.returncode != 0:
            raise ToolCenterError(text or "Příkaz v telefonu selhal.")
        return proc.stdout or ""

    def device_props(self, serial: str) -> dict:
        out = self._shell(serial, "getprop", timeout=20)
        props = {}
        for line in out.splitlines():
            match = re.match(r"\[(.+?)\]: \[(.*?)\]", line.strip())
            if match:
                props[match.group(1)] = match.group(2)
        if not props:
            raise ToolCenterError("Zařízení neodpovídá přes ADB (autorizace/ladění USB).")
        return props

    def kernel_info(self, serial: str) -> KernelInfo:
        return parse_kernel_release(self._shell(serial, "uname -r", timeout=15))

    # --- KernelSU / APatch ---------------------------------------------------
    _ROOT_CLI = {"kernelsu": "ksud", "apatch": "apd"}

    def root_status(self, serial: str, tool: str) -> dict:
        if tool not in ROOT_TOOLS:
            raise ToolCenterError(f"Nástroj {tool} není root správce.")
        cli = self._ROOT_CLI[tool]
        status = {"tool": tool, "installed": False, "version": "", "modules": []}
        try:
            out = self._shell(serial, f"{cli} -V", timeout=15, root=True)
            status["installed"] = True
            status["version"] = out.strip().splitlines()[0] if out.strip() else ""
        except ToolCenterError:
            return status
        status["modules"] = self.root_modules(serial, tool)
        return status

    def root_modules(self, serial: str, tool: str) -> list[dict]:
        if tool not in ROOT_TOOLS:
            raise ToolCenterError(f"Nástroj {tool} není root správce.")
        out = self._shell(
            serial,
            "for d in /data/adb/modules/*/; do "
            "[ -f \"$d/module.prop\" ] && echo \"==$d\" && cat \"$d/module.prop\" "
            "&& [ -f \"$d/disable\" ] && echo \"disabled=1\"; done",
            timeout=20, root=True)
        modules, current = [], None
        for line in out.splitlines():
            if line.startswith("=="):
                current = {"path": line[2:].strip()}
                modules.append(current)
            elif current is not None and "=" in line:
                key, value = line.split("=", 1)
                current[key.strip()] = value.strip()
        for module in modules:
            module["enabled"] = module.get("disabled") != "1"
        return [m for m in modules if m.get("id")]

    def install_root_module(self, serial: str, tool: str, zip_path: str, *,
                            confirmed: bool = False) -> str:
        if tool not in ROOT_TOOLS:
            raise ToolCenterError(f"Nástroj {tool} není root správce.")
        if not confirmed:
            raise ToolCenterError("Instalace modulu vyžaduje výslovné potvrzení.")
        archive = Path(zip_path).expanduser()
        if not archive.is_file() or archive.suffix.casefold() != ".zip":
            raise ToolCenterError("Vyber existující ZIP modulu.")
        remote = f"/data/local/tmp/{archive.name}"
        push = self._adb(serial, "push", str(archive), remote, timeout=180)
        if push.returncode != 0:
            raise ToolCenterError(((push.stdout or "") + (push.stderr or "")).strip()
                                  or "Přenos modulu selhal.")
        cli = self._ROOT_CLI[tool]
        out = self._shell(serial, f"{cli} module install {remote}",
                          timeout=180, root=True)
        self._adb(serial, "shell", "rm", "-f", remote)
        return (out.strip() or "Modul nainstalován.") + \
            "\nZměna se projeví po restartu zařízení."

    def set_root_module_enabled(self, serial: str, tool: str, module_id: str,
                                enabled: bool) -> str:
        if tool not in ROOT_TOOLS:
            raise ToolCenterError(f"Nástroj {tool} není root správce.")
        if not MODULE_ID_RE.fullmatch(str(module_id or "").strip()):
            raise ToolCenterError("Neplatné ID modulu.")
        flag = f"/data/adb/modules/{module_id.strip()}/disable"
        command = f"rm -f {flag}" if enabled else f"touch {flag}"
        self._shell(serial, command, timeout=15, root=True)
        return (f"Modul {module_id} bude po restartu "
                f"{'zapnutý' if enabled else 'vypnutý'}.")

    def remove_root_module(self, serial: str, tool: str, module_id: str, *,
                           confirmed: bool = False) -> str:
        if tool not in ROOT_TOOLS:
            raise ToolCenterError(f"Nástroj {tool} není root správce.")
        if not confirmed:
            raise ToolCenterError("Odebrání modulu vyžaduje výslovné potvrzení.")
        if not MODULE_ID_RE.fullmatch(str(module_id or "").strip()):
            raise ToolCenterError("Neplatné ID modulu.")
        self._shell(serial, f"touch /data/adb/modules/{module_id.strip()}/remove",
                    timeout=15, root=True)
        return f"Modul {module_id} se odebere při příštím restartu."

    def root_autoinstall_plan(self, serial: str, tool: str) -> dict:
        """Plán automatizované instalace KernelSU/APatch s pojistkami."""
        if tool not in ROOT_TOOLS:
            raise ToolCenterError(f"Nástroj {tool} není root správce.")
        props = self.device_props(serial)
        kernel = self.kernel_info(serial)
        return {
            "tool": tool, "serial": self._serial(serial),
            "codename": props.get("ro.product.device", ""),
            "model": props.get("ro.product.model", ""),
            "android": props.get("ro.build.version.release", ""),
            "kernel": kernel.release, "gki": kernel.gki, "kmi": kernel.kmi,
            "recommendation": kernel.recommendation,
            "steps": [
                "Záloha dat a stock boot/init_boot image pro přesnou verzi ROM.",
                "Stažení správného balíčku z oficiálního GitHubu (záložka Verze).",
                "Patch boot/init_boot v aplikaci nástroje v telefonu.",
                "Flash patchnutého image přes fastboot jen po opsaném potvrzení "
                "a kontrole codename/slotu (záložka Bootloader & Root).",
                "Restart, ověření rootu a instalace modulů; při bootloopu návrat "
                "stock bootu.",
            ],
            "warnings": [
                "Jen s odemčeným bootloaderem; odemčení maže data.",
                "Špatný KMI/build způsobí bootloop – stock boot měj po ruce.",
                "APatch SuperKey si bezpečně ulož; bez něj se do správy nedostaneš.",
            ] if tool == "apatch" else [
                "Jen s odemčeným bootloaderem; odemčení maže data.",
                "Špatný KMI/build způsobí bootloop – stock boot měj po ruce.",
            ],
        }

    # --- LSPosed ---------------------------------------------------------------
    def lsposed_status(self, serial: str) -> dict:
        props = self.device_props(serial)
        modules = []
        try:
            out = self._shell(
                serial, "ls /data/adb/modules 2>/dev/null", timeout=15, root=True)
            modules = [line.strip() for line in out.splitlines() if line.strip()]
        except ToolCenterError:
            pass
        return {
            "android": props.get("ro.build.version.release", ""),
            "codename": props.get("ro.product.device", ""),
            "root_modules": modules,
            "zygisk_next": any("zygisksu" in m.casefold() or "zygisk" in m.casefold()
                               for m in modules),
            "lsposed": any("lsposed" in m.casefold() for m in modules),
            "note": "Pořadí: root (Magisk/KernelSU/APatch) → Zygisk Next (u "
                    "KernelSU/APatch) → LSPosed → moduly a jejich scope v "
                    "LSPosed Manageru. Scope se nastavuje jen v manageru.",
        }

    def install_apk(self, serial: str, apk_path: str, *,
                    confirmed: bool = False) -> str:
        if not confirmed:
            raise ToolCenterError("Instalace APK vyžaduje výslovné potvrzení.")
        archive = Path(apk_path).expanduser()
        if not archive.is_file() or archive.suffix.casefold() != ".apk":
            raise ToolCenterError("Vyber existující .apk soubor.")
        proc = self._adb(serial, "install", "-r", str(archive), timeout=300)
        text = ((proc.stdout or "") + (proc.stderr or "")).strip()
        if proc.returncode != 0 or "Success" not in text:
            raise ToolCenterError(text or "Instalace APK selhala.")
        return text

    # --- Shizuku -----------------------------------------------------------------
    def shizuku_status(self, serial: str) -> dict:
        installed = False
        try:
            out = self._shell(serial, f"pm path {SHIZUKU_PACKAGE}", timeout=15)
            installed = "package:" in out
        except ToolCenterError:
            installed = False
        running = False
        if installed:
            try:
                out = self._shell(serial, "ps -A | grep -i shizuku", timeout=15)
                running = "shizuku" in out.casefold()
            except ToolCenterError:
                running = False
        return {"installed": installed, "running": running,
                "package": SHIZUKU_PACKAGE,
                "note": "Po restartu telefonu je potřeba Shizuku znovu spustit "
                        "(přes ADB z této aplikace, nebo wireless debugging)."}

    def start_shizuku(self, serial: str, *, confirmed: bool = False) -> str:
        if not confirmed:
            raise ToolCenterError("Spuštění Shizuku vyžaduje výslovné potvrzení.")
        status = self.shizuku_status(serial)
        if not status["installed"]:
            raise ToolCenterError(
                "Shizuku není v telefonu nainstalované. Stáhni ho ze záložky "
                "Verze a nainstaluj přes APK Manager.")
        out = self._shell(serial, f"sh {SHIZUKU_START_SCRIPT}", timeout=60)
        return (out.strip() or "Startovací skript Shizuku proběhl.") + \
            "\nOvěř stav tlačítkem Stav Shizuku."

    def shizuku_authorized_apps(self, serial: str) -> list[str]:
        """Aplikace s oprávněním Shizuku API (jen čtení)."""
        out = self._shell(
            serial,
            "dumpsys package moe.shizuku.privileged.api 2>/dev/null | head -5; "
            "cmd appops query-op --op MANAGE_EXTERNAL_STORAGE allow 2>/dev/null; "
            "pm list packages -3",
            timeout=30)
        packages = []
        for line in out.splitlines():
            match = re.match(r"package:([A-Za-z][\w.]+)", line.strip())
            if match:
                packages.append(match.group(1))
        return packages

    # --- GApps sideload ------------------------------------------------------------
    def gapps_device_info(self, serial: str) -> dict:
        props = self.device_props(serial)
        free_mb = None
        try:
            out = self._shell(serial, "df -m /system | tail -1", timeout=15)
            numbers = re.findall(r"\d+", out)
            if len(numbers) >= 3:
                free_mb = int(numbers[2])
        except ToolCenterError:
            pass
        return {"codename": props.get("ro.product.device", ""),
                "android": props.get("ro.build.version.release", ""),
                "abi": props.get("ro.product.cpu.abi", ""),
                "free_system_mb": free_mb}

    def sideload_zip(self, serial: str, zip_path: str, *,
                     confirmed: bool = False,
                     typed_confirmation: str = "") -> str:
        """ADB sideload ZIPu (GApps/ROM) v recovery; pojistky a potvrzení."""
        if not confirmed or typed_confirmation.strip().upper() != "SIDELOAD":
            raise ToolCenterError("Pro sideload napiš potvrzení SIDELOAD.")
        archive = Path(zip_path).expanduser()
        if not archive.is_file() or archive.suffix.casefold() != ".zip":
            raise ToolCenterError("Vyber existující .zip balíček.")
        state = self._adb(serial, "get-state", timeout=15)
        if "sideload" not in ((state.stdout or "") + (state.stderr or "")).casefold():
            raise ToolCenterError(
                "Zařízení není v režimu ADB sideload. V recovery zvol "
                "Apply update → Apply from ADB (nebo Sideload v TWRP/OrangeFox) "
                "a zkus to znovu.")
        proc = self._adb(serial, "sideload", str(archive), timeout=900)
        text = ((proc.stdout or "") + (proc.stderr or "")).strip()
        if proc.returncode != 0:
            raise ToolCenterError(text or "Sideload selhal.")
        return text or "Sideload dokončen. V recovery ověř výsledek před restartem."

    # --- Play Integrity / Widevine diagnostika (jen čtení) -------------------------
    def integrity_diagnostics(self, serial: str) -> dict:
        props = self.device_props(serial)
        widevine = ""
        try:
            out = self._shell(
                serial, "dumpsys media.drm 2>/dev/null | grep -i -m5 widevine",
                timeout=20)
            widevine = out.strip()
        except ToolCenterError:
            widevine = ""
        verified = props.get("ro.boot.verifiedbootstate", "")
        return {
            "verified_boot_state": verified or "nezjištěno",
            "vbmeta_digest": props.get("ro.boot.vbmeta.digest", "")[:16],
            "fingerprint": props.get("ro.build.fingerprint", ""),
            "security_patch": props.get("ro.build.version.security_patch", ""),
            "widevine": widevine or "nezjištěno (zkontroluj aplikací DRM Info)",
            "explanation": (
                "Jen diagnostika pro čtení. Odemčený bootloader (orange/red) "
                "znamená, že Play Integrity hardware atestace neprojde a "
                "Widevine může spadnout z L1 na L3; to nelze legálně vrátit "
                "jinak než zamčením bootloaderu se stock firmwarem. Aplikace "
                "neobsahuje žádné Play Integrity Fix moduly ani obcházení "
                "atestace."),
        }

    # --- Kritické oddíly --------------------------------------------------------------
    def list_critical_partitions(self, serial: str) -> list[str]:
        out = self._shell(serial, "ls /dev/block/by-name", timeout=20, root=True)
        found = [line.strip() for line in out.splitlines() if line.strip()]
        return [p for p in CRITICAL_PARTITIONS
                if p in found or f"{p}_a" in found or f"{p}_b" in found]

    def backup_partition(self, serial: str, partition: str,
                         destination_dir: Path | str, *,
                         confirmed: bool = False) -> PartitionBackup:
        if partition not in CRITICAL_PARTITIONS:
            raise ToolCenterError(f"Oddíl {partition} není na seznamu kritických oddílů.")
        if not confirmed:
            raise ToolCenterError("Záloha oddílu vyžaduje výslovné potvrzení.")
        props = self.device_props(serial)
        remote = f"/data/local/tmp/acid-{partition}.img"
        self._shell(
            serial,
            f"dd if=/dev/block/by-name/{partition} of={remote} bs=1M && chmod 644 {remote}",
            timeout=300, root=True)
        dest_dir = Path(destination_dir).expanduser()
        dest_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        dest = dest_dir / f"{props.get('ro.product.device', 'device')}-{partition}-{stamp}.img"
        pull = self._adb(serial, "pull", remote, str(dest), timeout=300)
        self._adb(serial, "shell", "rm", "-f", remote)
        if pull.returncode != 0 or not dest.is_file() or dest.stat().st_size == 0:
            raise ToolCenterError("Zálohu oddílu se nepodařilo přenést do PC.")
        digest = hashlib.sha256(dest.read_bytes()).hexdigest()
        manifest = {
            "partition": partition, "file": dest.name,
            "size": dest.stat().st_size, "sha256": digest,
            "serial": self._serial(serial),
            "codename": props.get("ro.product.device", ""),
            "model": props.get("ro.product.model", ""),
            "created_utc": datetime.now(timezone.utc).isoformat(),
            "warning": "Záloha patří jen tomuto zařízení. Obnova do jiného "
                       "telefonu ničí IMEI a kalibrace.",
        }
        manifest_path = dest.with_suffix(".json")
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                                 encoding="utf-8")
        return PartitionBackup(partition, str(dest), manifest["size"], digest,
                               str(manifest_path))

    def restore_partition(self, serial: str, image_path: str, *,
                          confirmed: bool = False,
                          typed_confirmation: str = "") -> str:
        if not confirmed or typed_confirmation.strip().upper() != "OBNOVIT":
            raise ToolCenterError("Pro obnovu oddílu napiš potvrzení OBNOVIT.")
        image = Path(image_path).expanduser()
        manifest_path = image.with_suffix(".json")
        if not image.is_file() or not manifest_path.is_file():
            raise ToolCenterError(
                "Chybí image nebo jeho manifest (.json vedle image). Bez "
                "manifestu se kritický oddíl neobnovuje.")
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ToolCenterError("Manifest zálohy je poškozený.") from exc
        partition = manifest.get("partition", "")
        if partition not in CRITICAL_PARTITIONS:
            raise ToolCenterError(f"Oddíl {partition} není na seznamu kritických oddílů.")
        digest = hashlib.sha256(image.read_bytes()).hexdigest()
        if digest != manifest.get("sha256") or image.stat().st_size != manifest.get("size"):
            raise ToolCenterError("Hash/velikost image nesouhlasí s manifestem; "
                                   "obnova zastavena.")
        props = self.device_props(serial)
        if manifest.get("codename") and \
                manifest["codename"] != props.get("ro.product.device", ""):
            raise ToolCenterError(
                f"Záloha je pro codename {manifest['codename']}, připojené "
                f"zařízení je {props.get('ro.product.device', '?')}. Obnova "
                "cizího kritického oddílu je odmítnuta.")
        if manifest.get("serial") and manifest["serial"] != self._serial(serial):
            raise ToolCenterError(
                "Záloha patří jinému sériovému číslu zařízení. Obnova cizího "
                "EFS/persist je odmítnuta.")
        remote = f"/data/local/tmp/acid-restore-{partition}.img"
        push = self._adb(serial, "push", str(image), remote, timeout=300)
        if push.returncode != 0:
            raise ToolCenterError(((push.stdout or "") + (push.stderr or "")).strip()
                                  or "Přenos image selhal.")
        self._shell(
            serial,
            f"dd if={remote} of=/dev/block/by-name/{partition} bs=1M && sync",
            timeout=300, root=True)
        self._adb(serial, "shell", "rm", "-f", remote)
        return (f"Oddíl {partition} obnoven ze zálohy {image.name}. "
                "Restartuj zařízení a ověř IMEI/senzory/síť.")
