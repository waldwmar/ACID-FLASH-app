"""Queue, diagnostics and human guidance for confirmation-light APK installs.

ADB installs normally need no tap on stock Android once the computer is
authorized.  OEM USB-install gates and Play Protect remain device policy:
this module explains them and helps configure them, never bypasses them.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Iterable

from src.core.apk_manager import APKManager, APKManagerError

ERROR_GUIDE = {
    "INSTALL_FAILED_ALREADY_EXISTS": ("Aplikace už je nainstalovaná.", "Zapni nahrazení (-r), nebo nejdřív odinstaluj stávající verzi."),
    "INSTALL_FAILED_INVALID_APK": ("APK je poškozené nebo nejde o platný balíček.", "Stáhni soubor znovu a ověř SHA-256."),
    "INSTALL_FAILED_INVALID_URI": ("Zařízení nenašlo instalační soubor.", "Zkontroluj připojení a zkus instalaci znovu."),
    "INSTALL_FAILED_INSUFFICIENT_STORAGE": ("V telefonu není dost místa.", "Uvolni úložiště; u split sad počítej i s dočasným prostorem."),
    "INSTALL_FAILED_DUPLICATE_PACKAGE": ("Balíček je v sadě duplicitní.", "Vyber jen jeden base APK a unikátní split části."),
    "INSTALL_FAILED_NO_SHARED_USER": ("Aplikace požaduje sdílené UID, které v zařízení není.", "Použij verzi určenou pro tento firmware."),
    "INSTALL_FAILED_UPDATE_INCOMPATIBLE": ("Nainstalovaná verze má jiný podpis.", "Aktualizace musí být podepsaná stejným klíčem; jinak aplikaci nejdřív odinstaluj (data se mohou smazat)."),
    "INSTALL_FAILED_SHARED_USER_INCOMPATIBLE": ("Sdílené UID není kompatibilní s podpisem.", "Použij správně podepsanou verzi pro tento firmware."),
    "INSTALL_FAILED_MISSING_SHARED_LIBRARY": ("Chybí sdílená knihovna požadovaná aplikací.", "Nainstaluj chybějící framework/knihovnu od výrobce, pokud existuje."),
    "INSTALL_FAILED_REPLACE_COULDNT_DELETE": ("Starou verzi se nepodařilo nahradit.", "Zavři aplikaci, restartuj telefon a zkus znovu."),
    "INSTALL_FAILED_DEXOPT": ("Optimalizace kódu aplikace selhala.", "Uvolni místo a ověř kompatibilitu s verzí Androidu."),
    "INSTALL_FAILED_OLDER_SDK": ("Aplikace vyžaduje novější Android.", "Použij starší verzi aplikace nebo aktualizuj systém."),
    "INSTALL_FAILED_CONFLICTING_PROVIDER": ("Konflikt poskytovatele obsahu s jinou aplikací.", "Odinstaluj konfliktní aplikaci, nebo použij jinou verzi."),
    "INSTALL_FAILED_NEWER_SDK": ("Aplikace cílí na novější SDK, než zařízení podporuje.", "Použij verzi pro tento Android."),
    "INSTALL_FAILED_TEST_ONLY": ("Jde o testovací APK.", "Zapni volbu Test APK (-t), pokud zdroji důvěřuješ."),
    "INSTALL_FAILED_CPU_ABI_INCOMPATIBLE": ("Nativní kód aplikace není pro procesor tohoto telefonu.", "Stáhni správnou ABI variantu (obvykle arm64-v8a)."),
    "INSTALL_FAILED_MISSING_FEATURE": ("Telefon nemá funkci požadovanou aplikací.", "Použij verzi bez této hardwarové funkce."),
    "INSTALL_FAILED_CONTAINER_ERROR": ("Chyba instalačního kontejneru/úložiště.", "Uvolni místo a restartuj telefon."),
    "INSTALL_FAILED_INVALID_INSTALL_LOCATION": ("Neplatné cílové úložiště.", "Instaluj do interního úložiště."),
    "INSTALL_FAILED_MEDIA_UNAVAILABLE": ("Cílové úložiště není dostupné.", "Připoj/odemkni úložiště a zkus znovu."),
    "INSTALL_FAILED_VERIFICATION_TIMEOUT": ("Ověření instalace vypršelo.", "Odemkni telefon, zkontroluj připojení a Play Protect dialog."),
    "INSTALL_FAILED_VERIFICATION_FAILURE": ("Ověření balíčku selhalo.", "Nepokračuj, dokud neověříš zdroj a podpis APK."),
    "INSTALL_FAILED_PACKAGE_CHANGED": ("Balíček se během instalace změnil.", "Zopakuj instalaci z ověřeného souboru."),
    "INSTALL_FAILED_UID_CHANGED": ("Změnilo se UID aplikace.", "Odinstaluj starou verzi a nainstaluj znovu; data se mohou smazat."),
    "INSTALL_FAILED_VERSION_DOWNGRADE": ("Instalovaná verze je novější než tato.", "Zapni downgrade (-d) jen pokud víš, že starší verze je bezpečná a kompatibilní."),
    "INSTALL_FAILED_PERMISSION_MODEL_DOWNGRADE": ("Downgrade by změnil model oprávnění.", "Odinstaluj novější verzi a nainstaluj starší; data se mohou smazat."),
    "INSTALL_FAILED_SANDBOX_INVALID": ("Neplatná sandbox verze.", "Použij běžnou instalační sadu pro toto zařízení."),
    "INSTALL_FAILED_MISSING_SPLIT": ("Chybí povinná split část.", "Vyber base APK i všechny split části ze stejné sady."),
    "INSTALL_FAILED_USER_RESTRICTED": ("Instalaci blokuje omezení uživatele/profilu.", "Zkontroluj pracovní profil, rodičovskou kontrolu nebo Device Owner politiku."),
    "INSTALL_PARSE_FAILED_NOT_APK": ("Soubor není APK.", "Vyber správný .apk soubor."),
    "INSTALL_PARSE_FAILED_BAD_MANIFEST": ("Manifest APK je poškozený.", "Stáhni balíček znovu z důvěryhodného zdroje."),
    "INSTALL_PARSE_FAILED_UNEXPECTED_EXCEPTION": ("Manifest se nepodařilo zpracovat.", "Ověř soubor a kompatibilitu."),
    "INSTALL_PARSE_FAILED_NO_CERTIFICATES": ("APK nemá platný podpis.", "Nepodepsané APK Android nenainstaluje; použij podepsanou verzi."),
    "INSTALL_PARSE_FAILED_INCONSISTENT_CERTIFICATES": ("Split části mají různé podpisy.", "Použij kompletní sadu podepsanou stejným klíčem."),
    "INSTALL_PARSE_FAILED_CERTIFICATE_ENCODING": ("Podpis APK je poškozený.", "Stáhni balíček znovu."),
    "INSTALL_PARSE_FAILED_BAD_PACKAGE_NAME": ("Neplatný název balíčku.", "Použij správně sestavené APK."),
    "INSTALL_PARSE_FAILED_BAD_SHARED_USER_ID": ("Neplatné sdílené UID.", "Použij verzi určenou pro tento firmware."),
    "INSTALL_PARSE_FAILED_MANIFEST_MALFORMED": ("Manifest je poškozený.", "Stáhni balíček znovu."),
    "INSTALL_PARSE_FAILED_MANIFEST_EMPTY": ("Manifest je prázdný.", "Stáhni balíček znovu."),
    "INSTALL_FAILED_ABORTED": ("Instalace byla zrušena, často nepotvrzením na telefonu.", "Odemkni telefon a potvrď dialog výrobce/Play Protect; pak nastav průvodce níže."),
    "INSTALL_FAILED_INTERNAL_ERROR": ("Vnitřní chyba Package Manageru.", "Restartuj telefon, uvolni místo a zkus znovu."),
}


def explain_install_error(raw: str) -> str:
    text = str(raw or "")
    for code, (meaning, fix) in ERROR_GUIDE.items():
        if code in text:
            return f"{meaning}\nŘešení: {fix}\nPůvodní hlášení: {text}"
    low = text.casefold()
    if "install canceled by user" in low or "installation canceled" in low:
        return ("Instalace byla zrušena na telefonu (potvrzení výrobce nebo Play Protect).\n"
                "Řešení: odemkni telefon, potvrď dialog a podle značky zapni instalaci přes USB.\n"
                f"Původní hlášení: {text}")
    if "unauthorized" in low:
        return ("Počítač není v telefonu autorizovaný pro ADB.\nŘešení: odemkni telefon a potvrď RSA otisk počítače.\n"
                f"Původní hlášení: {text}")
    if "device offline" in low or "no devices" in low:
        return ("Telefon není dostupný přes ADB.\nŘešení: zkontroluj datový kabel, USB ladění a autorizaci.\n"
                f"Původní hlášení: {text}")
    return text


@dataclass(frozen=True)
class InstallOptions:
    replace: bool = True
    allow_downgrade: bool = False
    grant_permissions: bool = False
    allow_test: bool = False
    user_id: str = "all"
    session_install: bool = False

    def flags(self) -> list[str]:
        out = []
        if self.replace: out.append("-r")
        if self.allow_downgrade: out.append("-d")
        if self.grant_permissions: out.append("-g")
        if self.allow_test: out.append("-t")
        return out


@dataclass
class QueueItem:
    source: str
    status: str = "čeká"
    message: str = ""
    package: str = ""
    sha256: str = ""
    finished_at: float = 0.0


@dataclass(frozen=True)
class ConfirmationDiagnosis:
    brand: str
    model: str
    android: str
    findings: tuple[str, ...]
    steps: tuple[str, ...]

    def render(self) -> str:
        return "\n".join([
            f"Zařízení: {self.brand} {self.model} (Android {self.android})",
            "", "Proč může vyskakovat potvrzení:",
            *[f"- {x}" for x in self.findings],
            "", "Nastavení, aby příště pokud možno nevyskakovalo:",
            *[f"{i}. {x}" for i, x in enumerate(self.steps, 1)],
            "", "Play Protect a bezpečnostní dialogy výrobce aplikace neobchází; po jednorázovém nastavení "
                "běžná ADB instalace na většině telefonů potvrzení nevyžaduje.",
        ])


BRAND_GUIDES = {
    "xiaomi": ("Xiaomi/Redmi/POCO (MIUI/HyperOS) obvykle vyžaduje zvláštní povolení instalace přes USB a někdy ověření Mi účtu.",
               ("Nastavení → Další nastavení → Možnosti pro vývojáře → zapni Ladění USB.",
                "Ve stejné nabídce zapni Instalace přes USB (Install via USB) a potvrď varování; může chtít přihlášení k Mi účtu a SIM.",
                "Zapni Ladění USB (Nastavení zabezpečení), pokud ho nabídka ukazuje.",
                "Při první instalaci nech telefon odemčený a potvrď dialog; další ADB instalace pak obvykle běží bez potvrzení.")),
    "oppo": ("OPPO/realme/OnePlus (ColorOS/OxygenOS) mohou při instalaci přes USB zobrazovat ověření účtu nebo bezpečnostní dialog.",
             ("Nastavení → Další nastavení → Možnosti pro vývojáře → zapni Ladění USB.",
              "Pokud je dostupné, zapni Instalace přes USB / Ověření instalace přes USB podle pokynů na obrazovce.",
              "Při první instalaci potvrď dialog na odemčeném telefonu; další instalace obvykle bez potvrzení.")),
    "samsung": ("Samsung obvykle ADB instalaci po autorizaci počítače nepotvrzuje; dialog může pocházet z Play Protect nebo Auto Blockeru.",
                ("Nastavení → Zabezpečení a soukromí → Auto Blocker: pro instalaci z počítače ho můžeš dočasně vypnout, po práci zapni zpět.",
                 "Potvrď RSA otisk počítače při prvním připojení.",
                 "Play Protect dialog potvrď jen u důvěryhodného APK.")),
    "huawei": ("Huawei/Honor může vyžadovat povolení instalace přes ADB v možnostech pro vývojáře.",
               ("Nastavení → Systém → Možnosti pro vývojáře → zapni Ladění USB a Povolit instalaci aplikací přes ADB (Allow ADB install), pokud je položka dostupná.",
                "Při první instalaci potvrď dialog na odemčeném telefonu.")),
    "vivo": ("vivo/iQOO může zobrazovat bezpečnostní ověření instalace přes USB.",
             ("Možnosti pro vývojáře → zapni Ladění USB.",
              "Pokud je dostupné, povol instalaci přes USB a potvrď první dialog na odemčeném telefonu.")),
}
DEFAULT_GUIDE = ("Na čistém Androidu ADB instalace po autorizaci počítače potvrzení nevyžaduje; dialog obvykle dělá Play Protect nebo politika profilu.",
                 ("Potvrď RSA otisk počítače při prvním připojení a nech telefon odemčený.",
                  "V Play Store → Play Protect zkontroluj nastavení ověřování; vypnutí nedoporučujeme.",
                  "U pracovního profilu rozhoduje Device Owner politika správce."))


class APKInstallCenter:
    def __init__(self, manager: APKManager, history_path: str | Path | None = None):
        self.manager = manager
        self.history_path = Path(history_path) if history_path else self._default_history()
        self.queue: list[QueueItem] = []

    @staticmethod
    def _default_history() -> Path:
        base = os.environ.get("APPDATA") or str(Path.home() / ".local" / "share")
        return Path(base) / "ACIDFlash" / "apk-install-history.json"

    # -- queue -------------------------------------------------------------
    def add_files(self, sources: Iterable[str]) -> int:
        added = 0
        known = {item.source.casefold() for item in self.queue if item.status in {"čeká", "instaluje se"}}
        for source in sources:
            path = Path(str(source).strip().strip('"')).expanduser()
            if path.suffix.casefold() not in {".apk", ".xapk", ".apks", ".apex"} or not path.is_file():
                continue
            resolved = str(path.resolve())
            if resolved.casefold() in known:
                continue
            self.queue.append(QueueItem(resolved))
            known.add(resolved.casefold())
            added += 1
        return added

    def add_pasted_paths(self, text: str) -> int:
        parts = re.split(r"[\r\n;]+", text or "")
        # Explorer drag data may be space separated quoted paths.
        quoted = re.findall(r'"([^"]+)"', text or "")
        return self.add_files(quoted or parts)

    def clear_finished(self) -> None:
        self.queue = [i for i in self.queue if i.status in {"čeká", "instaluje se"}]

    def retry_failed(self) -> int:
        count = 0
        for item in self.queue:
            if item.status == "chyba":
                item.status, item.message = "čeká", ""
                count += 1
        return count

    def run_queue(self, serial: str, options: InstallOptions | None = None,
                  progress: Callable[[QueueItem], None] | None = None) -> tuple[QueueItem, ...]:
        options = options or InstallOptions()
        results = []
        for item in list(self.queue):
            if item.status != "čeká":
                continue
            item.status = "instaluje se"
            if progress: progress(item)
            try:
                suffix = Path(item.source).suffix.casefold()
                if suffix == ".apk":
                    inspection = self.manager.inspect_apk(item.source)
                    item.sha256 = inspection.sha256
                    item.package = self.manager.read_apk_manifest(item.source).package
                    if options.session_install:
                        item.message = self.install_session(serial, [item.source], options)
                    else:
                        item.message = self.manager.install_apk(
                            serial, item.source, user_id=options.user_id,
                            allow_downgrade=options.allow_downgrade,
                            grant_permissions=options.grant_permissions,
                            allow_test=options.allow_test, replace=options.replace)
                elif suffix == ".xapk":
                    item.message = self.manager.install_xapk(serial, item.source)
                elif suffix == ".apex":
                    item.message = self.install_apex(serial, item.source)
                else:
                    raise APKManagerError("Soubor .apks nainstaluj tlačítkem Bundletool (vybere varianty pro zařízení).")
                item.status = "hotovo"
            except Exception as exc:  # queue must continue with next file
                item.status = "chyba"
                item.message = explain_install_error(str(exc))
            item.finished_at = time.time()
            results.append(item)
            self._append_history(serial, item)
            if progress: progress(item)
        return tuple(results)

    def install_session(self, serial: str, sources: list[str], options: InstallOptions) -> str:
        """install-create/write/commit session (single or split), with abandon on failure."""
        self.manager._require_device(serial)
        paths = [Path(s).resolve() for s in sources]
        for p in paths:
            self.manager.inspect_apk(p)
        total = sum(p.stat().st_size for p in paths)
        adb = [self.manager._adb(), "-s", serial]
        create = [*adb, "shell", "pm", "install-create", "-S", str(total), *options.flags()]
        if options.user_id not in {"", "all", "all-users"}:
            create += ["--user", str(int(options.user_id))]
        out, err, code = self.manager._run(create, timeout=60)
        text = (out + "\n" + err).strip()
        match = re.search(r"\[(\d+)\]", text)
        if code != 0 or not match:
            raise APKManagerError(explain_install_error(text or "install-create selhalo."))
        session = match.group(1)
        try:
            for index, path in enumerate(paths):
                remote = f"/data/local/tmp/acid-session-{session}-{index}.apk"
                push = self.manager._run([*adb, "push", str(path), remote], timeout=900)
                if push[2] != 0:
                    raise APKManagerError(explain_install_error((push[0] + push[1]).strip()))
                try:
                    write = self.manager._run(
                        [*adb, "shell", "pm", "install-write", "-S", str(path.stat().st_size),
                         session, path.name, remote], timeout=300)
                    if write[2] != 0 or "success" not in (write[0] + write[1]).casefold():
                        raise APKManagerError(explain_install_error((write[0] + write[1]).strip()))
                finally:
                    self.manager._run([*adb, "shell", "rm", "-f", remote], timeout=30)
            commit = self.manager._run([*adb, "shell", "pm", "install-commit", session], timeout=900)
            result = (commit[0] + "\n" + commit[1]).strip()
            if commit[2] != 0 or "success" not in result.casefold():
                raise APKManagerError(explain_install_error(result or "install-commit selhalo."))
            return result
        except Exception:
            self.manager._run([*adb, "shell", "pm", "install-abandon", session], timeout=60)
            raise

    def install_apex(self, serial: str, source: str) -> str:
        self.manager._require_device(serial)
        path = Path(source).expanduser()
        if not path.is_file() or path.suffix.casefold() != ".apex" or path.stat().st_size <= 0:
            raise APKManagerError("Vyber existující neprázdný .apex soubor.")
        out, err, code = self.manager._run(
            [self.manager._adb(), "-s", serial, "install", "--apex", str(path.resolve())], timeout=900)
        result = (out + "\n" + err).strip()
        if code != 0 or "success" not in result.casefold():
            raise APKManagerError(explain_install_error(
                result or "APEX instalace selhala; vyžaduje podporu APEX a obvykle restart."))
        return result + "\nAPEX se obvykle aktivuje po restartu zařízení."

    # -- URL ---------------------------------------------------------------
    def download_apk(self, url: str, destination_dir: str | Path | None = None,
                     opener: Callable | None = None, max_bytes: int = 2 * 1024**3) -> QueueItem:
        parsed = urllib.parse.urlparse((url or "").strip())
        if parsed.scheme not in {"https", "http"} or not parsed.netloc:
            raise APKManagerError("Zadej platnou http(s) URL APK souboru.")
        name = Path(urllib.parse.unquote(parsed.path)).name
        if not name.casefold().endswith((".apk", ".xapk", ".apks", ".apex")):
            name = "download.apk"
        dest_dir = Path(destination_dir) if destination_dir else Path(tempfile.gettempdir()) / "acid-flash-apk"
        dest_dir.mkdir(parents=True, exist_ok=True)
        destination = dest_dir / re.sub(r"[^A-Za-z0-9._-]", "_", name)
        request = urllib.request.Request(url, headers={"User-Agent": "ACID-FLASH"})
        open_fn = opener or urllib.request.urlopen
        digest, total = hashlib.sha256(), 0
        with open_fn(request, timeout=60) as response, destination.open("wb") as handle:
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    handle.close(); destination.unlink(missing_ok=True)
                    raise APKManagerError("Stahovaný soubor překračuje limit 2 GiB.")
                digest.update(chunk); handle.write(chunk)
        if total <= 0:
            destination.unlink(missing_ok=True)
            raise APKManagerError("Stažený soubor je prázdný.")
        item = QueueItem(str(destination.resolve()), message=f"Staženo z {parsed.netloc}, SHA-256 {digest.hexdigest()}")
        item.sha256 = digest.hexdigest()
        self.queue.append(item)
        return item

    # -- diagnosis / silent routes ----------------------------------------
    def _prop(self, serial: str, name: str) -> str:
        out, _err, code = self.manager._run(
            [self.manager._adb(), "-s", serial, "shell", "getprop", name], timeout=20)
        return out.strip() if code == 0 else ""

    def diagnose_confirmation(self, serial: str) -> ConfirmationDiagnosis:
        self.manager._require_device(serial)
        brand = self._prop(serial, "ro.product.brand") or self._prop(serial, "ro.product.manufacturer")
        model = self._prop(serial, "ro.product.model")
        android = self._prop(serial, "ro.build.version.release")
        key = brand.casefold()
        guide_key = next((k for k in BRAND_GUIDES if k in key or
                          (k == "xiaomi" and any(x in key for x in ("redmi", "poco"))) or
                          (k == "oppo" and any(x in key for x in ("realme", "oneplus"))) or
                          (k == "huawei" and "honor" in key) or
                          (k == "vivo" and "iqoo" in key)), "")
        finding, steps = BRAND_GUIDES.get(guide_key, DEFAULT_GUIDE)
        findings = [finding]
        # Read-only policy hints; absence is not proof.
        for prop, label in (("ro.miui.ui.version.name", "MIUI/HyperOS"),
                            ("ro.build.version.oplusrom", "ColorOS/OxygenOS"),
                            ("ro.build.version.oneui", "One UI")):
            if self._prop(serial, prop):
                findings.append(f"Rozpoznáno prostředí {label}.")
        out, _e, _c = self.manager._run(
            [self.manager._adb(), "-s", serial, "shell", "dumpsys", "device_policy"], timeout=30)
        if "device owner" in out.casefold() and "none" not in out.casefold().split("device owner", 1)[1][:80]:
            findings.append("Je nastaven Device Owner; instalace může řídit politika správce (tichá instalace jen přes jeho aplikaci).")
        return ConfirmationDiagnosis(brand or "neznámá značka", model or "neznámý model",
                                     android or "?", tuple(dict.fromkeys(findings)), steps)

    def silent_install_routes(self, serial: str) -> str:
        self.manager._require_device(serial)
        checks = []
        for package, label in (("moe.shizuku.privileged.api", "Shizuku"),
                               ("com.topjohnwu.magisk", "Magisk/root")):
            out, _e, code = self.manager._run(
                [self.manager._adb(), "-s", serial, "shell", "pm", "path", package], timeout=20)
            checks.append(f"{label}: {'nainstalováno' if code == 0 and out.strip() else 'nenalezeno'}")
        return "\n".join([
            "Legitimní cesty bez potvrzení u každé instalace:",
            "- ADB po autorizaci počítače: standardní cesta; na většině telefonů bez dialogu.",
            "- Wireless ADB: stejná instalace bez kabelu po jednorázovém párování.",
            "- Device Owner / pracovní profil: tichou instalaci smí dělat jen správcovská aplikace nastavená vlastníkem zařízení.",
            "- Shizuku: oprávnění uděluje uživatel; instalaci pak provádí aplikace s tímto oprávněním, ne ACID FLASH skrytě.",
            "- Root: jen na vlastním odemčeném zařízení; ACID FLASH root tiše nepoužívá k obcházení dialogů.",
            "", *checks,
        ])

    # -- history -----------------------------------------------------------
    def _append_history(self, serial: str, item: QueueItem) -> None:
        try:
            self.history_path.parent.mkdir(parents=True, exist_ok=True)
            history = self.load_history()
            history.append({"serial": serial, **asdict(item)})
            self.history_path.write_text(json.dumps(history[-200:], ensure_ascii=False, indent=1),
                                         encoding="utf-8")
        except OSError:
            pass

    def load_history(self) -> list[dict]:
        try:
            data = json.loads(self.history_path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except (OSError, ValueError):
            return []

    def render_history(self, limit: int = 30) -> str:
        rows = self.load_history()[-limit:]
        if not rows:
            return "Historie instalací je zatím prázdná."
        lines = ["HISTORIE INSTALACÍ APK"]
        for row in reversed(rows):
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(row.get("finished_at") or 0))
            lines.append(f"[{row.get('status','?')}] {when} {Path(row.get('source','')).name} "
                         f"{row.get('package','')} → {row.get('serial','')}")
        return "\n".join(lines)
