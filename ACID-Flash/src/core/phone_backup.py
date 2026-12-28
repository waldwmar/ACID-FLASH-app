"""Zálohování telefonu: kontakty, zprávy, nastavení, aplikace s daty,
soubory, účty a průvodce správci hesel/authenticatorem.

Poctivé limity Androidu:
- Bez rootu nelze číst soukromá data jiných aplikací (sandbox). ADB backup
  (``adb backup``) je od Androidu 12 prakticky mrtvý a většina aplikací má
  ``allowBackup=false``; proto aplikace nabízí root cestu (tar /data/data
  + /data/user_de), spolupráci s Neo Backup/Swift Backup a Seedvault.
- Tokeny účtů jsou vázané na zařízení (Keystore) a přenést nejdou; přehled
  účtů je jen pro čtení (název + typ, žádná hesla/tokeny).
- Hesla a TOTP semena se nikdy nedolují z cizích aplikací; uživatel může
  do balíčku přidat vlastní export ze správce hesel (šifrování
  volitelné, výchozí vypnuté).

Přenosový balíček ACID FLASH: složka/ZIP s ``manifest.json`` (zařízení,
Android, ABI, aplikace s verzemi a SHA-256 každého souboru), volitelně
šifrování heslem je volitelné a výchozí vypnuté
(scrypt + AES-256-GCM, přípona .acidbak); nešifrovaný balíček je
plnohodnotná volba. Obnova do jiného telefonu ověří
kompatibilitu a integritu před instalací.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

DATA_PATH = Path(__file__).resolve().parent / "data" / "phone_backup_catalog.json"
MANIFEST_NAME = "manifest.json"
PACKAGE_FORMAT = "acid-flash-phone-backup"
PACKAGE_VERSION = 1
ENCRYPTED_SUFFIX = ".acidbak"

_PACKAGE_RE = re.compile(r"^[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+$")
_SERIAL_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")

MEDIA_FOLDERS = {
    "Fotky (DCIM)": "/sdcard/DCIM",
    "Obrázky": "/sdcard/Pictures",
    "Videa": "/sdcard/Movies",
    "Hudba": "/sdcard/Music",
    "Dokumenty": "/sdcard/Documents",
    "Stažené": "/sdcard/Download",
    "Nahrávky": "/sdcard/Recordings",
    "WhatsApp média": "/sdcard/Android/media/com.whatsapp/WhatsApp/Media",
    "Telegram média": "/sdcard/Android/media/org.telegram.messenger/Telegram",
}


class PhoneBackupError(RuntimeError):
    pass


def load_catalog(path: Path | None = None) -> dict:
    target = path or DATA_PATH
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PhoneBackupError(f"Katalog zálohování nelze načíst: {exc}") from exc
    if not data.get("guides"):
        raise PhoneBackupError("Katalog zálohování je prázdný.")
    return data


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def human_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{value:.1f} GB"


# --- šifrování balíčku -------------------------------------------------------

def encrypt_bytes(data: bytes, password: str) -> bytes:
    """scrypt + AES-256-GCM. Formát: magic|salt16|nonce12|ciphertext."""
    if not password:
        raise PhoneBackupError("Heslo nesmí být prázdné.")
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    salt, nonce = os.urandom(16), os.urandom(12)
    key = Scrypt(salt=salt, length=32, n=2 ** 15, r=8, p=1).derive(
        password.encode("utf-8"))
    return b"ACIDBAK1" + salt + nonce + AESGCM(key).encrypt(nonce, data, None)


def decrypt_bytes(blob: bytes, password: str) -> bytes:
    if not blob.startswith(b"ACIDBAK1") or len(blob) < 36:
        raise PhoneBackupError("Soubor není šifrovaný balíček ACID FLASH.")
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    salt, nonce, ciphertext = blob[8:24], blob[24:36], blob[36:]
    key = Scrypt(salt=salt, length=32, n=2 ** 15, r=8, p=1).derive(
        password.encode("utf-8"))
    try:
        return AESGCM(key).decrypt(nonce, ciphertext, None)
    except InvalidTag as exc:
        raise PhoneBackupError("Špatné heslo nebo poškozený balíček.") from exc


# --- parsování výstupů zařízení (čisté funkce, testovatelné) -----------------

def parse_packages(text: str) -> list[dict]:
    """``pm list packages -3 -f`` -> [{package, apk_path}]."""
    result = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("package:"):
            continue
        body = line[len("package:"):]
        path, _, package = body.rpartition("=")
        if _PACKAGE_RE.match(package):
            result.append({"package": package, "apk_path": path})
    return result


def parse_apk_paths(text: str) -> list[str]:
    """``pm path <pkg>`` -> cesty base + split APK."""
    return [line[len("package:"):].strip() for line in text.splitlines()
            if line.strip().startswith("package:")]


def parse_package_info(text: str) -> dict:
    """Z ``dumpsys package <pkg>`` vytáhne verzi a instalátor."""
    info = {}
    for key, pattern in (("version_name", r"versionName=(\S+)"),
                         ("version_code", r"versionCode=(\d+)"),
                         ("installer", r"installerPackageName=(\S+)"),
                         ("first_install", r"firstInstallTime=([\d-]+ [\d:]+)")):
        match = re.search(pattern, text)
        if match and match.group(1) != "null":
            info[key] = match.group(1)
    return info


def parse_accounts(text: str) -> list[dict]:
    """Z ``dumpsys account`` jen název a typ účtu, nikdy tokeny."""
    accounts, seen = [], set()
    for match in re.finditer(r"Account \{name=([^,]+), type=([^}]+)\}", text):
        key = (match.group(1).strip(), match.group(2).strip())
        if key not in seen:
            seen.add(key)
            accounts.append({"name": key[0], "type": key[1]})
    return accounts


def parse_content_rows(text: str) -> list[dict]:
    """Výstup ``content query``: ``Row: 0 _id=1, address=..., body=...``."""
    rows = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("Row:"):
            continue
        body = re.sub(r"^Row:\s*\d+\s*", "", line)
        row = {}
        for part in re.split(r", (?=[A-Za-z_][A-Za-z0-9_]*=)", body):
            if "=" in part:
                key, _, value = part.partition("=")
                row[key.strip()] = value.strip()
        if row:
            rows.append(row)
    return rows


def contacts_to_vcard(rows: list[dict]) -> str:
    cards = []
    for row in rows:
        name = row.get("display_name") or row.get("name") or ""
        number = row.get("number") or row.get("data1") or ""
        if not name and not number:
            continue
        cards += ["BEGIN:VCARD", "VERSION:3.0", f"FN:{name}",
                  f"TEL;TYPE=CELL:{number}", "END:VCARD"]
    return "\r\n".join(cards) + ("\r\n" if cards else "")


def rows_to_csv(rows: list[dict]) -> str:
    if not rows:
        return ""
    fields = sorted({key for row in rows for key in row})
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=fields)
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue()


def parse_find_listing(text: str) -> list[dict]:
    """Řádky ``velikost mtime cesta`` z find/stat na zařízení."""
    entries = []
    for line in text.splitlines():
        match = re.match(r"^(\d+)\s+(\d+)\s+(/.+)$", line.strip())
        if match:
            entries.append({"size": int(match.group(1)),
                            "mtime": int(match.group(2)),
                            "path": match.group(3)})
    return entries


def changed_files(remote: list[dict], known: dict) -> list[dict]:
    """Přírůstková záloha: jen nové/změněné soubory podle velikosti a mtime."""
    result = []
    for entry in remote:
        previous = known.get(entry["path"])
        if not previous or previous.get("size") != entry["size"] \
                or previous.get("mtime") != entry["mtime"]:
            result.append(entry)
    return result


def compatibility_report(manifest: dict, target: dict) -> list[str]:
    """Kontrola přenosu do jiného telefonu; vrací seznam varování."""
    warnings = []
    source = manifest.get("device", {})
    if source.get("abi") and target.get("abi") \
            and source["abi"] != target["abi"]:
        warnings.append(
            f"Jiná architektura: záloha {source['abi']}, cíl {target['abi']} – "
            "aplikace s nativními knihovnami nemusí jít nainstalovat.")
    try:
        if int(target.get("sdk", 0)) < int(source.get("sdk", 0)):
            warnings.append(
                "Cílový telefon má starší Android než zdrojový – novější "
                "verze aplikací a některá data nemusí fungovat.")
    except (TypeError, ValueError):
        pass
    if not target.get("root"):
        warnings.append(
            "Cílový telefon nemá root: aplikace se nainstalují, ale jejich "
            "soukromá data bez rootu obnovit nelze (sandbox Androidu).")
    return warnings


# --- hlavní třída ------------------------------------------------------------

COMPANION_PACKAGE = "cz.acidflash.companion"
COMPANION_EXPORT_DIR = f"/sdcard/Android/data/{COMPANION_PACKAGE}/files"
SHIZUKU_PACKAGE = "moe.shizuku.privileged.api"
SEEDVAULT_PACKAGES = ("app.grapheneos.backup", "com.stevesoltys.seedvault")


def no_root_matrix(root: bool, shizuku: bool, seedvault: bool,
                   companion: bool) -> list[dict]:
    """Co jde zálohovat bez rootu a co ne – poctivá matice možností."""
    return [
        {"cast": "Kontakty, SMS, hovory", "bez_rootu": "ano",
         "jak": "ADB content provider, nebo companion aplikace "
                "s oprávněními v telefonu",
         "alternativa": "SMS Backup & Restore, export z Kontaktů"},
        {"cast": "Soubory (fotky, hudba, videa, dokumenty)",
         "bez_rootu": "ano",
         "jak": "ADB pull ze sdíleného úložiště, přírůstkově s hashi",
         "alternativa": "companion export, Google Fotky"},
        {"cast": "APK balíčky aplikací vč. splitů", "bez_rootu": "ano",
         "jak": "ADB pm path + pull, instalace do jiného telefonu "
                "install-multiple",
         "alternativa": "opětovné stažení z obchodu"},
        {"cast": "Soukromá data aplikací", "bez_rootu": "ne",
         "jak": "sandbox Androidu je bez rootu nepustí; adb backup je "
                "od Androidu 12 prakticky mrtvé a allowBackup=false "
                "většinu aplikací blokuje",
         "alternativa": "Seedvault/Auto Backup (jen aplikace, které "
                        "zálohu dovolí), vlastní záloha aplikace, "
                        "Shizuku jen u podporovaných aplikací "
                        "(např. Swift Backup), root"},
        {"cast": "Nastavení telefonu", "bez_rootu": "částečně",
         "jak": "settings list system/secure/global + seznam aplikací; "
                "obnova jen ručně/výběrově",
         "alternativa": "Google záloha / přenos výrobce (Smart Switch, "
                        "Mi Mover…) při nastavení nového telefonu"},
        {"cast": "Wi-Fi hesla", "bez_rootu": "částečně",
         "jak": "QR sdílení uložené sítě (Android 10+) a opsání hesla, "
                "Google záloha/Seedvault sítě přenese",
         "alternativa": "root čtení WifiConfigStore.xml"},
        {"cast": "Účty", "bez_rootu": "částečně",
         "jak": "přehled účtů jen pro čtení; tokeny jsou vázané na "
                "zařízení, na novém telefonu přihlášení znovu",
         "alternativa": "Google/Samsung/Xiaomi přenos účtů"},
        {"cast": "Hesla a authenticator", "bez_rootu": "ano",
         "jak": "export přímo ve správci/authenticatoru a uložení do "
                "balíčku (šifrování volitelné, výchozí vypnuté)",
         "alternativa": "synchronizace správce hesel, přenos účtů "
                        "authenticatoru přes QR"},
        {"cast": "Shizuku", "bez_rootu": "ano" if shizuku else "lze přidat",
         "jak": "spuštění služby přes ADB jedním kliknutím; oprávněné "
                "aplikace pak umí víc (App Ops, Swift Backup…)",
         "alternativa": "záložka Shizuku v aplikaci"},
        {"cast": "Seedvault / Auto Backup",
         "bez_rootu": "ano" if seedvault else "lze přidat",
         "jak": "záloha aplikací a souborů bez rootu, jen aplikace "
                "dovolující zálohu; stav přes bmgr",
         "alternativa": "Google záloha (Nastavení > Google > Záloha)"},
        {"cast": "Companion ACID FLASH v telefonu",
         "bez_rootu": "ano" if companion else "lze přidat",
         "jak": "kontakty/SMS/seznam aplikací/soubory exportuje přímo "
                "v telefonu, PC si export stáhne přes USB (ADB pull) "
                "nebo Wi-Fi",
         "alternativa": "ADB cesty výše"},
    ]


def parse_bmgr_transports(text: str) -> list[str]:
    transports = []
    for line in text.splitlines():
        match = re.search(r"\*?\s*([\w.]+/[\w.$]+)", line)
        if match and "transport" in line.lower() or (match and "/" in line):
            name = match.group(1)
            if name not in transports:
                transports.append(name)
    return transports


@dataclass
class BackupResult:
    path: str
    files: int = 0
    bytes: int = 0
    notes: list = field(default_factory=list)


class PhoneBackup:
    """Zálohování přes autorizované ADB; runner je injektovatelný pro testy."""

    def __init__(self, adb_path: str | None = None, runner=None):
        self.adb_path = adb_path
        self._runner = runner

    # -- ADB plumbing ---------------------------------------------------------
    def _adb(self) -> str:
        if self.adb_path and Path(self.adb_path).is_file():
            return str(Path(self.adb_path).resolve())
        found = shutil.which("adb")
        if found:
            return found
        raise PhoneBackupError("ADB nebylo nalezeno. Nastav Platform Tools.")

    def _run(self, args: list[str], timeout: int = 300):
        if self._runner is not None:
            return self._runner(args)
        try:
            proc = subprocess.run(
                [self._adb(), *args], capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=timeout,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return proc.stdout or "", proc.stderr or "", proc.returncode
        except subprocess.TimeoutExpired:
            return "", f"Příkaz překročil časový limit ({timeout} s).", None
        except OSError as exc:
            return "", str(exc), None

    @staticmethod
    def _check_serial(serial: str) -> None:
        if not _SERIAL_RE.match(serial or ""):
            raise PhoneBackupError("Neplatné sériové číslo zařízení.")

    def shell(self, serial: str, command: str, timeout: int = 300) -> str:
        self._check_serial(serial)
        out, err, code = self._run(["-s", serial, "shell", command], timeout)
        if code not in (0, None) and not out.strip():
            raise PhoneBackupError(err.strip() or f"ADB shell selhal ({code}).")
        return out

    def root_shell(self, serial: str, command: str, timeout: int = 900) -> str:
        return self.shell(serial, f"su -c {json.dumps(command)}", timeout)

    def pull(self, serial: str, remote: str, local: Path,
             timeout: int = 1800) -> None:
        self._check_serial(serial)
        local.parent.mkdir(parents=True, exist_ok=True)
        out, err, code = self._run(
            ["-s", serial, "pull", remote, str(local)], timeout)
        if code != 0:
            raise PhoneBackupError(
                f"Stažení {remote} selhalo: {(err or out).strip()[:300]}")

    def push(self, serial: str, local: Path, remote: str,
             timeout: int = 1800) -> None:
        self._check_serial(serial)
        out, err, code = self._run(
            ["-s", serial, "push", str(local), remote], timeout)
        if code != 0:
            raise PhoneBackupError(
                f"Nahrání {local.name} selhalo: {(err or out).strip()[:300]}")

    # -- informace o zařízení --------------------------------------------------
    def device_info(self, serial: str) -> dict:
        props = {}
        for key, prop in (("model", "ro.product.model"),
                          ("manufacturer", "ro.product.manufacturer"),
                          ("android", "ro.build.version.release"),
                          ("sdk", "ro.build.version.sdk"),
                          ("abi", "ro.product.cpu.abi")):
            props[key] = self.shell(serial, f"getprop {prop}").strip()
        return props

    def has_root(self, serial: str) -> bool:
        out, _, code = self._run(
            ["-s", serial, "shell", "su -c id"], timeout=30)
        return code == 0 and "uid=0" in out

    def list_apps(self, serial: str) -> list[dict]:
        return parse_packages(
            self.shell(serial, "pm list packages -3 -f"))

    def app_size_estimate(self, serial: str, package: str,
                          root: bool) -> int:
        """Odhad velikosti APK + dat (data jen s rootem)."""
        total = 0
        for path in parse_apk_paths(self.shell(serial, f"pm path {package}")):
            out = self.shell(serial, f"stat -c %s {path}").strip()
            if out.isdigit():
                total += int(out)
        if root:
            out = self.root_shell(
                serial, f"du -sk /data/data/{package} /data/user_de/0/{package} "
                        "2>/dev/null").strip()
            for line in out.splitlines():
                match = re.match(r"^(\d+)", line)
                if match:
                    total += int(match.group(1)) * 1024
        return total

    # -- kontakty, zprávy, hovory ----------------------------------------------
    def _content_query(self, serial: str, uri: str,
                       projection: str) -> list[dict]:
        out = self.shell(
            serial, f"content query --uri {uri} --projection {projection}")
        if "Permission Denial" in out or "SecurityException" in out:
            raise PhoneBackupError(
                "Android shellu čtení nepovolil (oprávnění). Použij zálohovací "
                "aplikaci z katalogu (SMS Backup & Restore) nebo export "
                "přímo v aplikaci Kontakty/Zprávy – viz návod CZ.")
        return parse_content_rows(out)

    def backup_contacts(self, serial: str, folder: Path) -> BackupResult:
        rows = self._content_query(
            serial, "content://com.android.contacts/data/phones",
            "display_name:number")
        folder.mkdir(parents=True, exist_ok=True)
        vcard = folder / "kontakty.vcf"
        vcard.write_text(contacts_to_vcard(rows), encoding="utf-8")
        (folder / "kontakty.csv").write_text(rows_to_csv(rows),
                                             encoding="utf-8")
        return BackupResult(str(folder), 2, vcard.stat().st_size,
                            [f"Kontaktů: {len(rows)}"])

    def backup_messages(self, serial: str, folder: Path) -> BackupResult:
        folder.mkdir(parents=True, exist_ok=True)
        notes, files = [], 0
        for name, uri, projection in (
                ("sms", "content://sms", "address:body:date:type"),
                ("hovory", "content://call_log/calls",
                 "number:date:duration:type")):
            try:
                rows = self._content_query(serial, uri, projection)
            except PhoneBackupError as exc:
                notes.append(f"{name}: {exc}")
                continue
            (folder / f"{name}.csv").write_text(rows_to_csv(rows),
                                                encoding="utf-8")
            (folder / f"{name}.json").write_text(
                json.dumps(rows, ensure_ascii=False, indent=1),
                encoding="utf-8")
            files += 2
            notes.append(f"{name}: {len(rows)} záznamů")
        if not files:
            raise PhoneBackupError("; ".join(notes))
        return BackupResult(str(folder), files, 0, notes)

    # -- nastavení a účty --------------------------------------------------------
    def backup_settings(self, serial: str, folder: Path,
                        root: bool) -> BackupResult:
        folder.mkdir(parents=True, exist_ok=True)
        notes, files = [], 0
        for namespace in ("system", "secure", "global"):
            text = self.shell(serial, f"settings list {namespace}")
            (folder / f"nastaveni-{namespace}.txt").write_text(
                text, encoding="utf-8")
            files += 1
        apps = self.list_apps(serial)
        (folder / "aplikace.json").write_text(
            json.dumps(apps, ensure_ascii=False, indent=1), encoding="utf-8")
        files += 1
        accounts = self.list_accounts(serial)
        (folder / "ucty.json").write_text(
            json.dumps(accounts, ensure_ascii=False, indent=1),
            encoding="utf-8")
        files += 1
        notes.append(f"Účtů v zařízení: {len(accounts)} (jen přehled, "
                     "tokeny přenést nelze)")
        if root:
            for remote, name in (
                    ("/data/misc/apexdata/com.android.wifi/WifiConfigStore.xml",
                     "wifi-sítě.xml"),
                    ("/data/misc/wifi/WifiConfigStore.xml", "wifi-sítě.xml"),
                    ("/data/system/users/0/wallpaper", "tapeta")):
                target = folder / name
                if target.exists():
                    continue
                try:
                    self.root_shell(
                        serial, f"cp {remote} /sdcard/acid-backup-tmp && "
                                "chmod 644 /sdcard/acid-backup-tmp")
                    self.pull(serial, "/sdcard/acid-backup-tmp", target)
                    self.shell(serial, "rm /sdcard/acid-backup-tmp")
                    files += 1
                except PhoneBackupError:
                    pass
            notes.append("Wi-Fi sítě a tapeta zálohovány s rootem, "
                         "pokud existují.")
        else:
            notes.append("Bez rootu nelze zálohovat hesla Wi-Fi sítí ani "
                         "tapetu ze systémové složky.")
        return BackupResult(str(folder), files, 0, notes)

    def list_accounts(self, serial: str) -> list[dict]:
        return parse_accounts(self.shell(serial, "dumpsys account"))

    # -- aplikace s daty ---------------------------------------------------------
    def backup_app(self, serial: str, package: str, folder: Path,
                   root: bool, include_data: bool = True) -> dict:
        """APK balíčky vč. splitů + (s rootem) data a nastavení aplikace."""
        if not _PACKAGE_RE.match(package):
            raise PhoneBackupError(f"Neplatný název balíčku: {package}")
        app_dir = folder / package
        app_dir.mkdir(parents=True, exist_ok=True)
        entry = {"package": package, "files": []}
        entry.update(parse_package_info(
            self.shell(serial, f"dumpsys package {package}")))
        for remote in parse_apk_paths(
                self.shell(serial, f"pm path {package}")):
            local = app_dir / Path(remote).name
            if not local.is_file():  # pokračování po přerušení
                self.pull(serial, remote, local)
            entry["files"].append({
                "name": local.name, "kind": "apk",
                "sha256": sha256_file(local), "size": local.stat().st_size})
        entry["data"] = False
        if include_data and root:
            self.shell(serial, f"am force-stop {package}")
            for source, archive in (
                    (f"/data/data/{package}", "data.tar"),
                    (f"/data/user_de/0/{package}", "data_de.tar")):
                local = app_dir / archive
                if local.is_file() and local.stat().st_size > 0:
                    entry["data"] = True
                    continue
                remote_tar = f"/sdcard/acid-{package}-{archive}"
                out = self.root_shell(
                    serial,
                    f"if [ -d {source} ]; then tar -cf {remote_tar} "
                    f"-C {Path(source).parent.as_posix()} {package} && "
                    f"chmod 644 {remote_tar} && echo OK; else echo MISSING; fi")
                if "OK" not in out:
                    continue
                try:
                    self.pull(serial, remote_tar, local)
                finally:
                    self.shell(serial, f"rm -f {remote_tar}")
                entry["data"] = True
                entry["files"].append({
                    "name": archive, "kind": "data",
                    "sha256": sha256_file(local),
                    "size": local.stat().st_size})
        elif include_data and not root:
            entry["data_note"] = (
                "Bez rootu data aplikace zálohovat nelze (sandbox). "
                "Použij Neo Backup/Swift Backup se Shizuku, Seedvault, "
                "nebo vlastní zálohu aplikace – viz návod CZ.")
        return entry

    def restore_app(self, serial: str, package_dir: Path, entry: dict,
                    root: bool) -> list[str]:
        """Instalace APK vč. splitů + obnova dat s vlastníkem a SELinuxem."""
        notes = []
        apks = [package_dir / f["name"] for f in entry["files"]
                if f["kind"] == "apk"]
        for apk in apks:
            expected = next(f["sha256"] for f in entry["files"]
                            if f["name"] == apk.name)
            if sha256_file(apk) != expected:
                raise PhoneBackupError(f"Poškozený soubor v záloze: {apk.name}")
        args = ["-s", serial, "install-multiple", "-r", "-g",
                *[str(a) for a in apks]]
        out, err, code = self._run(args, timeout=900)
        if code != 0 or "Success" not in out:
            raise PhoneBackupError(
                f"Instalace {entry['package']} selhala: "
                f"{(out or err).strip()[:300]}")
        notes.append("APK nainstalováno (vč. splitů).")
        data_archives = [f for f in entry["files"] if f["kind"] == "data"]
        if data_archives and not root:
            notes.append("Data neobnovena: cílový telefon nemá root.")
            return notes
        package = entry["package"]
        self.shell(serial, f"am force-stop {package}")
        uid_out = self.root_shell(
            serial, f"stat -c %u /data/data/{package}").strip()
        for archive in data_archives:
            local = package_dir / archive["name"]
            if sha256_file(local) != archive["sha256"]:
                raise PhoneBackupError(f"Poškozená data: {archive['name']}")
            remote = f"/sdcard/acid-restore-{package}-{archive['name']}"
            self.push(serial, local, remote)
            base = "/data/data" if archive["name"] == "data.tar" \
                else "/data/user_de/0"
            self.root_shell(
                serial,
                f"tar -xf {remote} -C {base} && rm -f {remote}")
        if uid_out.isdigit():
            self.root_shell(
                serial,
                f"chown -R {uid_out}:{uid_out} /data/data/{package} "
                f"/data/user_de/0/{package} 2>/dev/null; "
                f"restorecon -R /data/data/{package} "
                f"/data/user_de/0/{package} 2>/dev/null; echo OK")
        if data_archives:
            notes.append("Data obnovena vč. vlastníka a SELinux kontextu.")
        return notes

    # -- soubory (přírůstkově) ---------------------------------------------------
    def list_remote_files(self, serial: str, remote: str) -> list[dict]:
        out = self.shell(
            serial,
            f"find {remote} -type f -exec stat -c '%s %Y %n' {{}} + "
            "2>/dev/null", timeout=900)
        return parse_find_listing(out)

    def backup_files(self, serial: str, folders: list[str],
                     target: Path) -> BackupResult:
        target.mkdir(parents=True, exist_ok=True)
        index_path = target / "soubory-index.json"
        known = {}
        if index_path.is_file():
            known = json.loads(index_path.read_text(encoding="utf-8"))
        pulled, total_bytes, notes = 0, 0, []
        for label in folders:
            remote_root = MEDIA_FOLDERS.get(label, label)
            entries = self.list_remote_files(serial, remote_root)
            todo = changed_files(entries, known)
            for entry in todo:
                relative = entry["path"].removeprefix("/sdcard/")
                local = target / relative
                self.pull(serial, entry["path"], local)
                known[entry["path"]] = {
                    "size": entry["size"], "mtime": entry["mtime"],
                    "sha256": sha256_file(local)}
                pulled += 1
                total_bytes += entry["size"]
            notes.append(f"{label}: {len(todo)} nových/změněných "
                         f"z {len(entries)} souborů")
        index_path.write_text(json.dumps(known, ensure_ascii=False, indent=1),
                              encoding="utf-8")
        return BackupResult(str(target), pulled, total_bytes, notes)

    # -- přenosový balíček ---------------------------------------------------------
    @staticmethod
    def write_manifest(folder: Path, manifest: dict) -> Path:
        manifest.setdefault("format", PACKAGE_FORMAT)
        manifest.setdefault("version", PACKAGE_VERSION)
        manifest.setdefault("created", datetime.now(timezone.utc).isoformat())
        path = folder / MANIFEST_NAME
        path.write_text(json.dumps(manifest, ensure_ascii=False, indent=1),
                        encoding="utf-8")
        return path

    @staticmethod
    def read_manifest(folder: Path) -> dict:
        path = folder / MANIFEST_NAME
        if not path.is_file():
            raise PhoneBackupError("Ve složce chybí manifest.json zálohy.")
        manifest = json.loads(path.read_text(encoding="utf-8"))
        if manifest.get("format") != PACKAGE_FORMAT:
            raise PhoneBackupError("Neznámý formát zálohy.")
        return manifest

    @staticmethod
    def verify_package(folder: Path) -> list[str]:
        """Ověří SHA-256 všech souborů z manifestu; vrací problémy."""
        manifest = PhoneBackup.read_manifest(folder)
        problems = []
        for app in manifest.get("apps", []):
            for file_info in app.get("files", []):
                path = folder / "aplikace" / app["package"] / file_info["name"]
                if not path.is_file():
                    problems.append(f"chybí {app['package']}/{file_info['name']}")
                elif sha256_file(path) != file_info["sha256"]:
                    problems.append(
                        f"poškozený {app['package']}/{file_info['name']}")
        return problems

    @staticmethod
    def pack_package(folder: Path, password: str | None = None) -> Path:
        """ZIP balíček, volitelně šifrovaný heslem (.acidbak)."""
        zip_path = folder.with_suffix(".zip")
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(folder.rglob("*")):
                if path.is_file():
                    archive.write(path, path.relative_to(folder))
        if not password:
            return zip_path
        encrypted = folder.with_suffix(ENCRYPTED_SUFFIX)
        encrypted.write_bytes(encrypt_bytes(zip_path.read_bytes(), password))
        zip_path.unlink()
        return encrypted

    @staticmethod
    def unpack_package(package: Path, target: Path,
                       password: str | None = None) -> Path:
        target.mkdir(parents=True, exist_ok=True)
        if package.suffix == ENCRYPTED_SUFFIX:
            if not password:
                raise PhoneBackupError("Balíček je šifrovaný, zadej heslo.")
            blob = decrypt_bytes(package.read_bytes(), password)
            zip_path = target / "_balicek.zip"
            zip_path.write_bytes(blob)
        else:
            zip_path = package
        with zipfile.ZipFile(zip_path) as archive:
            for member in archive.namelist():
                if ".." in Path(member).parts:
                    raise PhoneBackupError("Balíček obsahuje nebezpečnou cestu.")
            archive.extractall(target)
        if zip_path.parent == target and zip_path.name == "_balicek.zip":
            zip_path.unlink()
        return target

    # -- celková záloha a historie -------------------------------------------------
    def full_backup(self, serial: str, folder: Path, parts: dict,
                    packages: list[str] | None = None,
                    password: str | None = None,
                    encrypt_package: bool = False,
                    progress=None) -> BackupResult:
        """Celková záloha. Šifrování balíčku je volitelné a výchozí
        vypnuté (encrypt_package=False); heslo se pak použije jen pro
        části, které si šifrování výslovně vyžádají (wifi_sifrovat)."""
        folder.mkdir(parents=True, exist_ok=True)
        root = self.has_root(serial)
        manifest = {"device": {**self.device_info(serial), "root": root},
                    "parts": sorted(k for k, v in parts.items() if v),
                    "apps": []}
        notes = [f"Root: {'ano' if root else 'ne'}"]
        steps = []
        if parts.get("kontakty"):
            steps.append(("Kontakty", lambda: self.backup_contacts(
                serial, folder / "kontakty")))
        if parts.get("zpravy"):
            steps.append(("Zprávy a hovory", lambda: self.backup_messages(
                serial, folder / "zpravy")))
        if parts.get("nastaveni"):
            steps.append(("Nastavení a účty", lambda: self.backup_settings(
                serial, folder / "nastaveni", root)))
        if parts.get("wifi"):
            steps.append(("Wi-Fi hesla", lambda: self.backup_wifi(
                serial, folder / "wifi", root,
                password if parts.get("wifi_sifrovat") else None)))
        if parts.get("soubory"):
            steps.append(("Soubory", lambda: self.backup_files(
                serial, list(MEDIA_FOLDERS), folder / "soubory")))
        for label, action in steps:
            if progress:
                progress(label)
            try:
                notes += [f"{label}: {n}" for n in action().notes]
            except PhoneBackupError as exc:
                notes.append(f"{label}: SELHALO – {exc}")
        if parts.get("aplikace"):
            selected = packages or [a["package"]
                                    for a in self.list_apps(serial)]
            for package in selected:
                if progress:
                    progress(f"Aplikace {package}")
                try:
                    manifest["apps"].append(self.backup_app(
                        serial, package, folder / "aplikace", root))
                except PhoneBackupError as exc:
                    notes.append(f"{package}: SELHALO – {exc}")
            notes.append(f"Aplikací zálohováno: {len(manifest['apps'])}"
                         + ("" if root else " (bez dat, není root)"))
        self.write_manifest(folder, manifest)
        result_path = folder
        if encrypt_package and password:
            result_path = self.pack_package(folder, password)
            notes.append("Balíček zašifrován heslem (.acidbak).")
        else:
            notes.append("Balíček nešifrovaný – ulož ho na bezpečné "
                         "místo, obsahuje osobní data.")
        self.record_history(folder.parent, {
            "created": manifest["created"], "path": str(result_path),
            "device": manifest["device"].get("model", ""),
            "parts": manifest["parts"],
            "apps": len(manifest["apps"])})
        total = sum(p.stat().st_size for p in folder.rglob("*") if p.is_file())
        return BackupResult(str(result_path), len(manifest["apps"]),
                            total, notes)

    @staticmethod
    def record_history(base: Path, entry: dict) -> None:
        path = base / "acid-flash-zalohy-historie.json"
        history = []
        if path.is_file():
            try:
                history = json.loads(path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                history = []
        history.append(entry)
        path.write_text(json.dumps(history, ensure_ascii=False, indent=1),
                        encoding="utf-8")

    @staticmethod
    def read_history(base: Path) -> list[dict]:
        path = base / "acid-flash-zalohy-historie.json"
        if not path.is_file():
            return []
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return []

    # -- Wi-Fi hesla -------------------------------------------------------------
    def list_wifi_networks(self, serial: str, root: bool) -> list[dict]:
        """Všechna uložená Wi-Fi hesla – jen vlastní zařízení a jen s rootem."""
        if not root:
            raise PhoneBackupError(
                "Bez rootu Wi-Fi hesla přečíst nelze. Android 10+ umí "
                "u uložené sítě zobrazit QR kód (Nastavení > Síť > Wi-Fi > "
                "uložená síť > Sdílet), heslo pod ním jde opsat; sítě také "
                "přenáší Google záloha/Seedvault – viz návod CZ.")
        for remote in WIFI_CONFIG_PATHS:
            out = self.root_shell(
                serial, f"cat {remote} 2>/dev/null")
            if "<Network>" in out:
                return parse_wifi_config(out)
        raise PhoneBackupError(
            "WifiConfigStore.xml se nepodařilo přečíst (jiná cesta výrobce "
            "nebo root přístup odepřen).")

    @staticmethod
    def export_wifi(networks: list[dict], folder: Path,
                    password: str | None = None) -> Path:
        """Export Wi-Fi hesel: volitelně šifrovaný, jinak čitelný JSON/CSV.

        Uživatel si volí; výchozí je nešifrovaný export s varováním v UI.
        """
        folder.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(networks, ensure_ascii=False, indent=1)
        if password:
            target = folder / ("wifi-site" + ENCRYPTED_SUFFIX)
            target.write_bytes(encrypt_bytes(payload.encode("utf-8"),
                                             password))
            return target
        (folder / "wifi-site.json").write_text(payload, encoding="utf-8")
        (folder / "wifi-site.csv").write_text(
            rows_to_csv(networks), encoding="utf-8")
        return folder / "wifi-site.json"

    @staticmethod
    def import_wifi(path: Path, password: str | None = None) -> list[dict]:
        if path.suffix == ENCRYPTED_SUFFIX:
            if not password:
                raise PhoneBackupError("Export je šifrovaný, zadej heslo.")
            return json.loads(decrypt_bytes(path.read_bytes(), password))
        return json.loads(path.read_text(encoding="utf-8"))

    @staticmethod
    def store_secret_export(source: Path, folder: Path,
                            password: str | None = None) -> Path:
        """Uloží export správce hesel/authenticatoru do balíčku.

        Šifrování je volitelné a výchozí vypnuté: bez hesla se export
        zkopíruje tak, jak je (plnohodnotná volba), s heslem se uloží
        šifrovaně (.acidbak).
        """
        folder.mkdir(parents=True, exist_ok=True)
        if password:
            target = folder / (source.stem + ENCRYPTED_SUFFIX)
            target.write_bytes(encrypt_bytes(source.read_bytes(), password))
            return target
        target = folder / source.name
        if source.resolve() != target.resolve():
            shutil.copyfile(source, target)
        return target

    def backup_wifi(self, serial: str, folder: Path, root: bool,
                    password: str | None = None) -> BackupResult:
        networks = self.list_wifi_networks(serial, root)
        target = self.export_wifi(networks, folder, password)
        notes = [f"Wi-Fi sítí: {len(networks)}",
                 "Export šifrovaný heslem." if password else
                 "Export NEŠIFROVANÝ – hesla sítí jsou v čitelném souboru, "
                 "ulož ho bezpečně."]
        return BackupResult(str(target), 1, target.stat().st_size, notes)

    @staticmethod
    def wifi_restore_plan(networks: list[dict], root: bool) -> str:
        lines = ["Obnova Wi-Fi sítí do jiného telefonu:"]
        if root:
            lines.append(
                "S rootem lze WifiConfigStore.xml zapsat zpět (stejná verze "
                "Androidu, pak restart) – rizikové, formát se mezi verzemi "
                "liší. Bezpečnější je ruční přidání nebo QR kódy níže.")
        lines.append("Ruční přidání / QR kód pro každou síť:")
        for network in networks:
            lines.append(f"- {network['ssid']} ({network['security']}): "
                         f"{wifi_qr_payload(network)}")
        return "\n".join(lines)

    # -- bez rootu ------------------------------------------------------------
    def package_installed(self, serial: str, package: str) -> bool:
        out = self.shell(serial, f"pm path {package}")
        return "package:" in out

    def no_root_report(self, serial: str) -> dict:
        """Stav a matice možností zálohy bez rootu pro toto zařízení."""
        root = self.has_root(serial)
        shizuku = self.package_installed(serial, SHIZUKU_PACKAGE)
        seedvault = any(self.package_installed(serial, pkg)
                        for pkg in SEEDVAULT_PACKAGES)
        companion = self.package_installed(serial, COMPANION_PACKAGE)
        return {"root": root, "shizuku": shizuku, "seedvault": seedvault,
                "companion": companion,
                "device": self.device_info(serial),
                "matrix": no_root_matrix(root, shizuku, seedvault,
                                         companion)}

    def start_shizuku(self, serial: str) -> str:
        """Spustí Shizuku službu přes ADB (bez rootu, do restartu)."""
        if not self.package_installed(serial, SHIZUKU_PACKAGE):
            raise PhoneBackupError(
                "Shizuku není nainstalované – nainstaluj ho ze záložky "
                "Shizuku a pak spusť službu odtud.")
        out = self.shell(
            serial,
            f"sh /sdcard/Android/data/{SHIZUKU_PACKAGE}/start.sh",
            timeout=60)
        return ("Shizuku spuštěno přes ADB (platí do restartu telefonu). "
                + out.strip()).strip()

    def backup_status(self, serial: str) -> dict:
        """Stav Auto Backup/Seedvault přes bmgr (jen čtení)."""
        enabled = self.shell(serial, "bmgr enabled").strip()
        transports = parse_bmgr_transports(
            self.shell(serial, "bmgr list transports"))
        return {"enabled": "enabled" in enabled.lower()
                and "not" not in enabled.lower(),
                "transports": transports, "raw": enabled}

    def trigger_app_backup(self, serial: str, package: str) -> str:
        """Vyžádá Auto Backup jedné aplikace (bmgr backupnow)."""
        if not _PACKAGE_RE.match(package):
            raise PhoneBackupError(f"Neplatný název balíčku: {package}")
        out = self.shell(serial, f"bmgr backupnow {package}", timeout=300)
        return out.strip() or f"Záloha {package} vyžádána."

    def app_allow_backup(self, serial: str, package: str) -> bool:
        out = self.shell(serial, f"dumpsys package {package}")
        return "ALLOW_BACKUP" in out

    def backup_app_data_adb(self, serial: str, package: str,
                            folder: Path) -> BackupResult:
        """Pokus o data aplikace přes adb backup (bez rootu).

        Funguje jen u aplikací s allowBackup=true a na starších
        Androidech; telefon zobrazí potvrzení. Prázdný/malý soubor
        znamená, že aplikace data nevydala.
        """
        if not _PACKAGE_RE.match(package):
            raise PhoneBackupError(f"Neplatný název balíčku: {package}")
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / f"{package}.ab"
        self._run(["-s", serial, "backup", "-f", str(target),
                   "-noapk", package], timeout=900)
        size = target.stat().st_size if target.exists() else 0
        if size < 1024:
            raise PhoneBackupError(
                f"{package}: adb backup nevydal data (allowBackup=false "
                "nebo Android 12+). Použij Seedvault/Auto Backup, "
                "vlastní zálohu aplikace, nebo root.")
        return BackupResult(str(target), 1, size,
                            [f"{package}: data přes adb backup "
                             f"({human_size(size)}), obnova adb restore."])

    def pull_companion_export(self, serial: str,
                              folder: Path) -> BackupResult:
        """Stáhne export companion aplikace z telefonu přes USB/ADB."""
        if not self.package_installed(serial, COMPANION_PACKAGE):
            raise PhoneBackupError(
                "Companion ACID FLASH není v telefonu nainstalovaný "
                "(zdroj v companion/, APK se sestavuje s Android SDK).")
        folder.mkdir(parents=True, exist_ok=True)
        self.pull(serial, COMPANION_EXPORT_DIR, folder / "companion")
        files = [p for p in (folder / "companion").rglob("*") if p.is_file()]
        return BackupResult(str(folder / "companion"), len(files),
                            sum(p.stat().st_size for p in files),
                            [f"Companion export: {len(files)} souborů."])

    def no_root_backup(self, serial: str, folder: Path,
                       parts: dict | None = None) -> BackupResult:
        """Maximum bez rootu jedním kliknutím (kontakty, zprávy,
        nastavení, APK bez dat, soubory, účty, companion export)."""
        parts = parts or {"kontakty": True, "zpravy": True,
                          "nastaveni": True, "aplikace": True,
                          "soubory": True}
        result = self.full_backup(serial, folder, parts)
        notes = list(result.notes)
        notes.append("Bez rootu: soukromá data aplikací zálohována "
                     "nebyla (sandbox) – alternativy Seedvault/Auto "
                     "Backup, vlastní zálohy aplikací, Shizuku.")
        try:
            companion = self.pull_companion_export(serial, folder)
            notes += companion.notes
        except PhoneBackupError:
            notes.append("Companion export přeskočen (není nainstalován).")
        return BackupResult(result.path, result.files, result.bytes, notes)

    @staticmethod
    def schedule_plan(time_hhmm: str, folder: str) -> str:
        """Plán pravidelné zálohy – příkazy k ručnímu potvrzení."""
        return (
            "Plán zálohování (spouštěj jen po kontrole):\n"
            f"- Windows (Správce úloh): schtasks /Create /SC WEEKLY /D SUN "
            f"/TN \"ACID FLASH záloha\" /TR \"\\\"ACID-Flash.exe\\\" --cli "
            f"backup --folder \\\"{folder}\\\"\" /ST {time_hhmm}\n"
            f"- Linux (cron): 0 {time_hhmm.split(':')[0]} * * 0 "
            f"acid-flash --cli backup --folder \"{folder}\"\n"
            "Telefon musí být při záloze připojený a odemčený; jinak se "
            "záloha přeskočí a zapíše do historie.")


# --- Wi-Fi hesla ---------------------------------------------------------------

WIFI_CONFIG_PATHS = (
    "/data/misc/apexdata/com.android.wifi/WifiConfigStore.xml",
    "/data/misc/wifi/WifiConfigStore.xml",
)


def parse_wifi_config(xml_text: str) -> list[dict]:
    """Z WifiConfigStore.xml vytáhne SSID, heslo a zabezpečení sítí."""
    networks = []
    for block in re.findall(r"<Network>(.*?)</Network>", xml_text, re.S):
        def field(name):
            match = re.search(
                rf'<string name="{name}">(.*?)</string>', block, re.S)
            return match.group(1).strip().strip('"') if match else ""
        ssid = field("SSID")
        if not ssid:
            continue
        password = field("PreSharedKey")
        security = "WPA/WPA2/WPA3" if password else "otevřená"
        if "SAE" in block:
            security = "WPA3"
        networks.append({"ssid": ssid, "password": password,
                         "security": security,
                         "hidden": 'name="HiddenSSID" value="true"' in block})
    return networks


def wifi_qr_payload(network: dict) -> str:
    """Payload pro QR kód sdílení Wi-Fi (Android 10+ ho umí naskenovat)."""
    def esc(value):
        return re.sub(r"([\\;,:\\\"])", r"\\\1", value or "")
    security = "WPA" if network.get("password") else "nopass"
    hidden = "H:true;" if network.get("hidden") else ""
    return (f"WIFI:T:{security};S:{esc(network['ssid'])};"
            f"P:{esc(network.get('password', ''))};{hidden};")
