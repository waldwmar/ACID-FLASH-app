"""Katalog „Ke stažení“: vše, co se nestahuje automaticky.

Sesbírá z existujících offline katalogů aplikace položky, které aplikace
nemůže nebo nesmí stáhnout sama: proprietární ovladače a nástroje výrobců,
firmware/ROM/recovery podle přesného zařízení, GApps balíčky podle verze
Androidu a architektury, retro firmware/nástroje/kabely, databáze jen
k odkazu a služby vyžadující účet či licenci. Automaticky stahované
soubory řeší ``first_run_downloads`` – tady jsou jen přímé oficiální
odkazy (nebo poctivá poznámka, že oficiální veřejný odkaz neexistuje).
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path

CATEGORIES = ("Ovladače", "Databáze", "Nástroje", "ROM a recovery",
              "GApps a služby", "Retro", "Ostatní")


@dataclass(frozen=True)
class DownloadLink:
    name: str
    category: str
    description: str
    reason: str          # proč manuálně
    url: str = ""
    license: str = ""
    size: str = ""

    @property
    def searchable(self) -> str:
        return " ".join((self.name, self.category, self.description,
                         self.reason, self.license, self.url)).casefold()


def _data_dir() -> Path:
    frozen = getattr(sys, "_MEIPASS", None)
    if frozen:
        candidate = Path(frozen) / "src" / "core" / "data"
        if candidate.is_dir():
            return candidate
    return Path(__file__).resolve().parent / "data"


def _load(name: str) -> dict:
    try:
        return json.loads((_data_dir() / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _size_mb(value) -> str:
    try:
        size = float(value)
    except (TypeError, ValueError):
        return ""
    return f"~{size:.0f} MB" if size else ""


def collect_links() -> list[DownloadLink]:
    items: list[DownloadLink] = []
    seen: set[tuple[str, str]] = set()

    def add(name, category, description="", reason="", url="",
            license="", size=""):
        name = (name or "").strip()
        if not name or category not in CATEGORIES:
            return
        url = (url or "").strip()
        if url.startswith("http://"):
            url = "https://" + url[len("http://"):]
        key = (name.casefold(), url.casefold())
        if key in seen:
            return
        seen.add(key)
        items.append(DownloadLink(
            name, category, (description or "").strip(),
            (reason or "Stahuje se ručně z oficiálního zdroje.").strip(),
            url, (license or "").strip(), (size or "").strip()))

    # --- ovladače: vše mimo inbox a offline přibalené -------------------
    for entry in _load("driver_catalog.json").get("entries", []):
        acquisition = entry.get("acquisition", "")
        if acquisition in ("inbox", "offline"):
            continue
        reasons = {
            "online": "Proprietární ovladač výrobce – aplikace ho "
                      "nepřibaluje; instalace vyžaduje potvrzení a práva "
                      "správce v záložce Ovladače USB.",
            "link": "Výrobce nabízí ovladač jen přes svou stránku podle "
                    "přesného modelu zařízení.",
            "import": "Oficiální veřejný zdroj neexistuje – balíček musíš "
                      "získat legálně od výrobce/servisu a v aplikaci "
                      "naimportovat.",
            "expert": "Expertní nástroj na výměnu ovladače; přibalený je "
                      "offline, novější verze a dokumentace jsou online.",
        }
        add(entry.get("name"), "Ovladače", entry.get("notes"),
            reasons.get(acquisition), entry.get("source_url")
            or entry.get("download_url"), entry.get("license"),
            _size_mb((entry.get("size_bytes") or 0) / 1_000_000))

    # --- databáze: upstream zdroje offline snapshotů ---------------------
    meta = _load("device_data.meta.json")
    counts = meta.get("counts", {})
    db_names = {
        "google": ("Google Play supported devices",
                   f"Seznam {counts.get('google', '')} Android zařízení "
                   "od Googlu (zdroj offline databáze)."),
        "lineage": ("LineageOS wiki – specifikace zařízení",
                    f"Specifikace {counts.get('lineage', '')} zařízení "
                    "LineageOS (zdroj offline databáze)."),
        "usb_ids": ("USB ID databáze (linux-usb.org)",
                    "Oficiální seznam USB VID/PID."),
        "udev": ("Android udev rules",
                 "Pravidla USB oprávnění pro Linux."),
        "tac": ("TAC databáze IMEI",
                f"{counts.get('tac', '')} TAC kódů pro rozpoznání modelu "
                "z IMEI (zdroj offline databáze)."),
        "ios": ("AppleDB – databáze Apple zařízení",
                f"{counts.get('ios', '')} iOS modelů (zdroj offline "
                "databáze)."),
        "rom_devices": ("Android ROM Compat – zařízení",
                        "Kompatibilita zařízení s ROM (zdroj offline dat)."),
        "rom_support": ("Android ROM Compat – podpora",
                        "Podpora ROM podle zařízení (zdroj offline dat)."),
    }
    for key, url in (meta.get("sources") or {}).items():
        name, description = db_names.get(key, (key, "Zdroj offline dat."))
        add(name, "Databáze", description,
            "Aplikace má offline snapshot; novější surová data se "
            "stahují a zpracovávají ručně.", url)
    uad = _load("uad_lists.meta.json")
    if uad:
        add("UAD-NG katalog debloatu", "Databáze",
            f"Katalog {uad.get('entries', '')} balíčků pro debloat "
            "(zdroj offline katalogu v aplikaci).",
            "Aplikace má offline snapshot; aktuální katalog je online.",
            uad.get("catalog_url") or uad.get("project_url"),
            uad.get("license"))
    add("GSMArena – specifikace telefonů", "Databáze",
        "Podrobné specifikace modelů pro ruční dohledání.",
        "Redistribuce dat GSMArena je zakázaná, proto jen odkaz, "
        "žádné přibalené kopie.", "https://www.gsmarena.com/")
    add("ipsw.me – iOS firmware", "Databáze",
        "Přehled podepisovaných IPSW podle modelu iPhonu/iPadu.",
        "Firmware se vybírá podle přesného modelu a stahuje ručně.",
        "https://ipsw.me/")
    add("Apple Developer Downloads", "Databáze",
        "Beta IPSW a nástroje Apple pro vývojáře.",
        "Vyžaduje Apple ID / vývojářský účet.",
        "https://developer.apple.com/download/all/")

    # --- nástroje: OEM, servisní poskytovatelé, externí katalog ----------
    for tool in _load("oem_tools.json").get("tools", []):
        acquisition = tool.get("acquisition", "")
        reason = {
            "winget": "Proprietární nástroj výrobce; instalace přes "
                      "winget/oficiální stránku, ne přibalený v aplikaci.",
            "not-public": "Interní servisní nástroj – výrobce ho veřejně "
                          "nedistribuuje, nestahuj kopie z neoficiálních "
                          "webů.",
            "download": "Proprietární nástroj výrobce; stahuje se ručně "
                        "z oficiální stránky a ověřuje podpis vydavatele.",
            "link": "Veřejná cesta je OTA/Local upgrade podle přesného "
                    "modelu a regionu; servisní nástroj není veřejný.",
        }.get(acquisition, "Proprietární nástroj výrobce.")
        add(tool.get("name"), "Nástroje", tool.get("summary"), reason,
            tool.get("official_url") or tool.get("download_url"),
            tool.get("license"))
    try:
        from src.core.provider_catalog import PROVIDERS
        for provider in PROVIDERS:
            add(f"{provider.name} – {provider.product}", "Nástroje",
                provider.summary,
                "Licencovaný servisní nástroj: vyžaduje účet/licenci/"
                "kredity poskytovatele a přesný podporovaný model. "
                "Aplikace ho nestahuje ani neautomatizuje.",
                provider.source_url, "Proprietární, licencované")
    except Exception:
        pass
    try:
        from src.core.external_tool_catalog import _ENTRIES
        skip = {"instant-unlock-provider", "matvel-miunlockappproved",
                "miuirom-mi-flash-unlock"}
        for entry in _ENTRIES:
            if entry.key in skip:
                continue
            add(entry.name, "Nástroje", entry.summary,
                "Ruční stažení/použití mimo aplikaci: " + entry.integration,
                entry.source_url, entry.license)
    except Exception:
        pass
    add("Genymotion Desktop (Personal Use)", "Nástroje",
        "Android emulátor s virtuálními zařízeními; aplikace ho umí "
        "detekovat a ovládat přes gmtool.",
        "Proprietární; vyžaduje účet Genymotion, stahuje se ručně.",
        "https://www.genymotion.com/product-desktop/download/",
        "Proprietární, Personal Use zdarma s účtem")
    add("Android Studio", "Nástroje",
        "Oficiální IDE a SDK Manager od Googlu.",
        "Velký proprietární balíček; cmdline-tools pro emulátor umí "
        "aplikace stáhnout sama, Studio se instaluje ručně.",
        "https://developer.android.com/studio", "Android SDK License")
    add("SP Flash Tool (MediaTek)", "Nástroje",
        "Oficiální flash nástroj MediaTek pro scatter firmware.",
        "Proprietární; aplikace připraví Download Only plán, zápis "
        "dělá oficiální nástroj stažený ručně.",
        "https://spflashtool.com/", "Proprietární MediaTek")
    add("MiFlash / Xiaomi firmware", "Nástroje",
        "Oficiální flash nástroj a firmware Xiaomi pro fastboot ROM.",
        "Proprietární; firmware podle přesného modelu/regionu, "
        "odemčení přes oficiální Mi Unlock a účet Xiaomi.",
        "https://c.mi.com/global/miuidownload/detail/guide/1",
        "Proprietární Xiaomi")
    add("Heimdall (Samsung Download Mode)", "Nástroje",
        "Open-source alternativa Odinu pro flash Samsung zařízení.",
        "Stahuje se ručně; aplikace má vlastní Odin protokol.",
        "https://glassechidna.com.au/heimdall/", "MIT")

    # --- ROM a recovery ----------------------------------------------------
    for source in _load("rom_sources.json").get("sources", []):
        add(source.get("name"), "ROM a recovery",
            f"Zdroj ROM ({source.get('type', 'rom')}, regiony: "
            f"{', '.join(source.get('regions') or [])}).",
            "Build se vybírá podle přesného codename/modelu a regionu; "
            "aplikace umí část zdrojů prohledat v záložce ROM, oficiální "
            "stránka je ruční cesta.", source.get("homepage"),
            source.get("license"))
    for tool in _load("recovery_catalog.json").get("tools", {}).values():
        add(tool.get("name"), "ROM a recovery", tool.get("description"),
            "Recovery/root balíček podle přesného codename, slotu a "
            "verze Androidu; ruční výběr na oficiální stránce zařízení.",
            tool.get("devices") or tool.get("official"))
    add("Google Pixel factory images / OTA", "ROM a recovery",
        "Oficiální factory a OTA obrazy pro Pixel zařízení.",
        "Výběr podle přesného modelu; flash-all aplikace nespouští, "
        "jen ověří ZIP a připraví plán.",
        "https://developers.google.com/android/images",
        "Proprietární Google")

    # --- GApps a služby + root nástroje z tool katalogu --------------------
    tools = _load("tool_catalog.json").get("tools", {})
    gapps = tools.get("gapps", {})
    for package in gapps.get("packages", []):
        variants = package.get("variants") or []
        sizes = [v.get("size_mb") for v in variants if v.get("size_mb")]
        add(f"GApps: {package.get('name')}", "GApps a služby",
            "Balíček Google aplikací pro custom ROM; varianty: "
            + ", ".join(v.get("name", "") for v in variants) + ".",
            "Proprietární Google aplikace – nepřibalují se; varianta "
            "podle verze Androidu, ABI a volného místa v /system.",
            package.get("url"), "Proprietární Google",
            _size_mb(max(sizes)) if sizes else "")
    for key in ("microg", "backup_privacy"):
        tool = tools.get(key, {})
        add(tool.get("name"), "GApps a služby", tool.get("description"),
            "Stahuje se ručně z oficiálního zdroje; instalace podle "
            "návodu v příslušné záložce.",
            tool.get("devices") or tool.get("official"))
        for item in tool.get("items", []):
            if item.get("url"):
                add(item.get("name"), "GApps a služby",
                    item.get("description"),
                    "Ruční stažení z oficiálního zdroje.", item.get("url"))
    for key in ("kernelsu", "apatch", "lsposed", "shizuku", "extras"):
        tool = tools.get(key, {})
        add(tool.get("name"), "Nástroje", tool.get("description"),
            "Balíček podle přesného zařízení/kernelu; ruční výběr "
            "z oficiálních releases.", tool.get("devices")
            or tool.get("official"))
        for item in tool.get("items", []):
            if item.get("url"):
                add(item.get("name"), "Nástroje", item.get("description"),
                    "Ruční stažení z oficiálního zdroje.", item.get("url"))

    # --- retro -------------------------------------------------------------
    retro = _load("retro_catalogs.json")
    retro_groups = (
        ("tools", "Retro servisní nástroj"),
        ("firmware_sources", "Zdroj retro firmware"),
        ("content_sources", "Zdroj retro obsahu (hry/aplikace)"),
        ("cables_drivers", "Retro kabel / ovladač"),
        ("custom_mods", "Retro custom úprava"),
        ("other_os", "Retro jiný OS / poznámka"),
    )
    for group, label in retro_groups:
        for entry in retro.get(group, []):
            platforms = ", ".join(entry.get("platforms") or [])
            description = entry.get("purpose") or entry.get("description") \
                or entry.get("kind") or entry.get("note") or label
            if platforms:
                description = f"{description} Platformy: {platforms}."
            warning = entry.get("warning") or ""
            if entry.get("url"):
                reason = ("Firmware/obsah třetích stran se nepřibaluje; "
                          "ověř přesný model a hash. " + warning).strip()
            elif entry.get("license_type") == "proprietary" \
                    or group in ("tools", "cables_drivers"):
                reason = ("Proprietární / bez oficiálního veřejného "
                          "zdroje – používat jen legálně získanou kopii. "
                          + warning).strip()
            else:
                reason = ("Bez oficiálního odkazu v katalogu; hledat "
                          "podle přesného modelu. " + warning).strip()
            add(entry.get("name"), "Retro", description, reason,
                entry.get("url"), entry.get("license_type", ""))

    # --- ostatní: zálohy, účty, opravy ------------------------------------
    backup = _load("phone_backup_catalog.json")
    for link in backup.get("links", []):
        add(link.get("label"), "Ostatní", link.get("note", ""),
            "Externí aplikace/služba; instalace nebo přihlášení "
            "probíhá ručně mimo aplikaci (účet zadávej jen u "
            "poskytovatele).", link.get("url"))
    for name, description, url in (
        ("iFixit – návody a díly", "Opravy a náhradní díly podle modelu.",
         "https://www.ifixit.com/"),
        ("Fairphone náhradní díly", "Oficiální díly Fairphone.",
         "https://shop.fairphone.com/spare-parts"),
        ("Samsung Self-Repair", "Oficiální samooprava Samsung.",
         "https://www.samsung.com/us/support/self-repair/"),
        ("Apple Self Service Repair", "Oficiální samooprava Apple.",
         "https://support.apple.com/self-service-repair"),
        ("ACID FLASH APK (Android aplikace)",
         "Mobilní aplikace párovaná s desktopem.",
         "https://github.com/waldwmar/ACID-FLASH-apk/releases"),
        ("ACID FLASH desktop – nejnovější verze",
         "Instalátor a portable ZIP desktopové aplikace.",
         "https://github.com/waldwmar/ACID-FLASH-app/releases"),
    ):
        add(name, "Ostatní", description,
            "Ruční stažení/otevření mimo aplikaci.", url)

    order = {name: index for index, name in enumerate(CATEGORIES)}
    return sorted(items, key=lambda i: (order[i.category],
                                        i.name.casefold()))


def search_links(query: str = "", category: str = "",
                 items=None) -> list[DownloadLink]:
    values = list(items) if items is not None else collect_links()
    if category and category != "Vše":
        values = [i for i in values if i.category == category]
    terms = (query or "").casefold().split()
    if terms:
        values = [i for i in values
                  if all(term in i.searchable for term in terms)]
    return values


def category_counts(items=None) -> dict[str, int]:
    values = list(items) if items is not None else collect_links()
    return {name: sum(1 for i in values if i.category == name)
            for name in CATEGORIES}


# --- cílové umístění, návody, stažení do aplikace a import ---------------
import os
import re
import shutil
import unicodedata
import urllib.parse
import urllib.request

_CATEGORY_DIRS = {
    "Ovladače": "drivers",
    "Databáze": "data",
    "Nástroje": "tools",
    "ROM a recovery": "rom",
    "GApps a služby": "gapps",
    "Retro": "retro",
    "Ostatní": "downloads",
}
_DIRECT_SUFFIXES = (".zip", ".7z", ".rar", ".tar.gz", ".tgz", ".exe",
                    ".msi", ".apk", ".jar", ".json", ".json.gz", ".gz",
                    ".img", ".bin", ".iso", ".cab", ".inf")
MAX_DOWNLOAD_BYTES = 2 * 1024 * 1024 * 1024


def app_data_root() -> Path:
    """%LOCALAPPDATA%\\ACIDFlash na Windows, ~/.cache/acidflash jinde.

    Stejný kořen jako first_run_downloads.cache_root(), aby aplikace
    stažené soubory vždy našla na jednom místě.
    """
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
    if base:
        return Path(base) / "ACIDFlash"
    return Path.home() / ".cache" / "acidflash"


def slugify(name: str) -> str:
    text = unicodedata.normalize("NFKD", name or "")
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-").lower()
    return text[:64] or "polozka"


def target_dir(item: DownloadLink, root: Path | None = None) -> Path:
    """Složka, kam aplikace soubor této položky uloží / kam patří."""
    base = (root or app_data_root()) / _CATEGORY_DIRS.get(
        item.category, "downloads")
    # Databáze patří přímo do data/, ostatní do vlastní podsložky.
    if item.category == "Databáze":
        return base
    return base / slugify(item.name)


def target_label(item: DownloadLink) -> str:
    return str(target_dir(item))


def is_direct_download(item: DownloadLink) -> bool:
    """True, když odkaz míří přímo na soubor a jde stáhnout do aplikace."""
    if not item.url.startswith("https://"):
        return False
    path = urllib.parse.urlparse(item.url).path.casefold()
    return path.endswith(_DIRECT_SUFFIXES)


def install_guide(item: DownloadLink) -> str:
    """Přesný český návod, kam soubor patří a co s ním po stažení."""
    target = target_label(item)
    steps = [f"Cílová složka aplikace: {target}"]
    if is_direct_download(item):
        steps.append(
            "Tlačítko „Stáhnout do aplikace“ soubor stáhne z oficiálního "
            "odkazu rovnou do cílové složky (archiv ZIP/TAR.GZ i bezpečně "
            "rozbalí), nic nemusíš kopírovat ručně.")
    elif item.url:
        steps.append(
            "1. Otevři oficiální odkaz a stáhni soubor pro přesný model/"
            "verzi svého zařízení.\n"
            "2. Vrať se sem a klikni „Importovat stažený soubor…“ – "
            "aplikace vybraný soubor sama zkopíruje (archiv i rozbalí) "
            "do cílové složky výše.\n"
            "3. Ručně to jde také: zkopíruj stažený soubor do cílové "
            "složky (tlačítko „Otevřít cílovou složku“ ji otevře).")
    else:
        steps.append(
            "Oficiální veřejný odkaz neexistuje. Legálně získaný soubor "
            "naimportuj tlačítkem „Importovat stažený soubor…“ – aplikace "
            "ho zkopíruje do cílové složky výše, nebo ho tam zkopíruj ručně.")
    steps += {
        "Ovladače": "Instalace ovladače: balíček se jen uloží do cílové "
                    "složky; vlastní instalaci spusť v záložce Ovladače "
                    "USB s potvrzením a právy správce. INF balíček "
                    "nainstaluješ přes Správce zařízení → Aktualizovat "
                    "ovladač → Procházet počítač → cílová složka.",
        "Databáze": "Databáze patří přímo do složky data výše; aplikace "
                    "ji odtud načte při dalším spuštění. Surová data "
                    "z upstreamu může být nutné nejdřív zpracovat "
                    "generátorem v repozitáři.",
        "Nástroje": "Nástroj patří do cílové složky výše; instalátor "
                    "(EXE/MSI) spusť odtud a nainstaluj standardně, "
                    "přenosný ZIP nech rozbalený v cílové složce – "
                    "aplikace ho tam najde. Licencované nástroje "
                    "aktivuj jen vlastním účtem/licencí poskytovatele.",
        "ROM a recovery": "ROM/recovery patří do cílové složky výše a "
                          "používá se z ní v záložkách ROM / TWRP / "
                          "OrangeFox. Před flashem ověř přesný codename, "
                          "region a hash; flashuj jen na odemčeném "
                          "bootloaderu nebo oficiální cestou.",
        "GApps a služby": "Balíček patří do cílové složky výše; instaluje "
                          "se sideloadem z recovery podle návodu v záložce "
                          "GApps (varianta podle Androidu a ABI), APK "
                          "nainstaluj do telefonu jako běžnou aplikaci.",
        "Retro": "Soubor patří do cílové složky výše; firmware/obsah "
                 "používej v záložce Retro telefony, ověř přesný model, "
                 "platformu a hash. Kabelový ovladač nainstaluj přes "
                 "Správce zařízení z cílové složky.",
        "Ostatní": "Soubor patří do cílové složky výše; APK nainstaluj "
                   "do telefonu, instalátor spusť odtud, u služeb se "
                   "přihlašuj jen na stránce poskytovatele.",
    }.get(item.category, "")
    return "\n".join(s for s in steps if s)


def _safe_extract_into(archive: Path, dest: Path) -> bool:
    """Bezpečně rozbal ZIP/TAR.GZ do dest; False když to není archiv."""
    try:
        from src.core.first_run_downloads import _safe_extract
        _safe_extract(archive, dest)
        return True
    except Exception:
        return False


def download_into_app(item: DownloadLink, progress=None,
                      root: Path | None = None) -> Path:
    """Stáhni přímý oficiální soubor rovnou do cílové složky aplikace."""
    if not is_direct_download(item):
        raise ValueError(
            "Odkaz nevede přímo na soubor – stáhni ho ručně z oficiální "
            "stránky a pak použij Importovat stažený soubor.")
    dest_dir = target_dir(item, root)
    dest_dir.mkdir(parents=True, exist_ok=True)
    name = Path(urllib.parse.urlparse(item.url).path).name or "stazeno.bin"
    dest = dest_dir / name
    request = urllib.request.Request(
        item.url, headers={"User-Agent": "ACID-FLASH/0.68"})
    downloaded = 0
    with urllib.request.urlopen(request, timeout=60) as response, \
            open(dest, "wb") as handle:
        total = int(response.headers.get("Content-Length") or 0)
        while True:
            chunk = response.read(1024 * 256)
            if not chunk:
                break
            downloaded += len(chunk)
            if downloaded > MAX_DOWNLOAD_BYTES:
                dest.unlink(missing_ok=True)
                raise RuntimeError("Soubor je větší než povolený limit 2 GB.")
            handle.write(chunk)
            if progress and total:
                progress(downloaded / total)
    if dest.suffix.casefold() in (".zip", ".gz", ".tgz"):
        _safe_extract_into(dest, dest_dir)
    return dest


def import_file(item: DownloadLink, source,
                root: Path | None = None) -> Path:
    """Zkopíruj uživatelem stažený soubor na správné místo podle položky."""
    source = Path(source)
    if not source.is_file():
        raise FileNotFoundError(f"Soubor neexistuje: {source}")
    dest_dir = target_dir(item, root)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / source.name
    if source.resolve() != dest.resolve():
        shutil.copy2(source, dest)
    if dest.suffix.casefold() in (".zip", ".gz", ".tgz"):
        _safe_extract_into(dest, dest_dir)
    return dest
