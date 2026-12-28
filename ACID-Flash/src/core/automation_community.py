"""Automatizace, simulátor a komunita (balíček 3).

Recepty, simulace flash plánu, pravidlový expert, simulátor zařízení,
datové balíčky komunity, lokalizace, přístupnost, servisní USB,
podepsané pluginy, katalog postupů a týmový režim.
"""
from __future__ import annotations

import hashlib
import json
import time
import zipfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

from src.core.workflow_center import JsonStore, safety_assessment

# ---------------------------------------------------------------- recepty
ALLOWED_RECIPE_ACTIONS = {
    "identify", "backup", "diagnostics", "install_apk", "debloat_preview",
    "screenshot", "logcat_snapshot", "export_report", "check_update",
    "boot_animation_preview", "retro_identify",
}


@dataclass
class RecipeStep:
    action: str
    params: dict = field(default_factory=dict)


@dataclass
class Recipe:
    name: str
    steps: list[RecipeStep] = field(default_factory=list)

    def validate(self) -> list[str]:
        errors = []
        for step in self.steps:
            if step.action not in ALLOWED_RECIPE_ACTIONS:
                errors.append(f"Nepovolená akce receptu: {step.action}")
        return errors

    def dry_run(self) -> list[dict]:
        return [{"step": i + 1, "action": s.action, "params": s.params,
                 "safety": safety_assessment(s.action, backup_done=True).level}
                for i, s in enumerate(self.steps)]


class ActionRecorder:
    def __init__(self):
        self.steps: list[RecipeStep] = []

    def record(self, action: str, **params) -> None:
        if action in ALLOWED_RECIPE_ACTIONS:
            self.steps.append(RecipeStep(action, params))

    def to_recipe(self, name: str) -> Recipe:
        return Recipe(name, list(self.steps))


def save_recipe(recipe: Recipe, path: Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(
        {"name": recipe.name, "steps": [asdict(s) for s in recipe.steps]},
        ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def load_recipe(path: Path) -> Recipe:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    recipe = Recipe(payload.get("name", "recept"),
                    [RecipeStep(s["action"], s.get("params", {}))
                     for s in payload.get("steps", [])])
    errors = recipe.validate()
    if errors:
        raise ValueError("; ".join(errors))
    return recipe


# ------------------------------------------------------- simulace flashe
def simulate_flash_plan(partitions: list[str], *, bootloader_locked: bool,
                        backup_done: bool, battery_percent: int = 100,
                        anti_rollback_ok: bool = True) -> dict:
    problems = []
    if bootloader_locked:
        problems.append("Bootloader je zamčený – flashování oddílů není povoleno.")
    if not backup_done:
        problems.append("Chybí záloha kritických oddílů (boot/vbmeta/persist).")
    if battery_percent < 50:
        problems.append(f"Baterie {battery_percent} % – před flashem nabij aspoň na 50 %.")
    if not anti_rollback_ok:
        problems.append("Anti-rollback: cílová verze je starší než povolená.")
    critical = [p for p in partitions if p in {"boot", "vbmeta", "super", "system"}]
    return {
        "ok": not problems,
        "problems": problems,
        "partitions": partitions,
        "critical": critical,
        "recovery_plan": [
            "Nepanikař a neodpojuj kabel během zápisu.",
            "Pokud zařízení nenaběhne, vstup do fastboot (Power + Volume−).",
            "Obnov zálohované boot/vbmeta z Undo centra.",
            "Pokud selže i to, použij oficiální nástroj výrobce / EDL s loaderem modelu.",
            "Nikdy neflashuj cizí persist/EFS – hrozí ztráta IMEI a kalibrací."],
    }


# -------------------------------------------------------- pravidlový expert
_FAULT_RULES = [
    (("nenabíjí", "nabíjení", "charging"),
     "Zkontroluj kabel/konektor, vyčisti USB-C, změř proud; vyluč baterii a nabíjecí IC."),
    (("bootloop", "restartuje", "logo"),
     "Záloha dat pokud jde, wipe cache, bezpečný režim, až pak factory reset; ověř baterii."),
    (("černá obrazovka", "black screen", "nerozsvítí"),
     "Tvrdý restart (Power 10–20 s), nabíjení 30 min, ověř vibrace/zvuk – displej vs deska."),
    (("signál", "síť", "sim"),
     "Vyzkoušej jinou SIM, ověř IMEI (*#06#), pásma a baseband verzi."),
    (("přehřívá", "hřeje", "thermal"),
     "Zkontroluj baterii (nafouknutí), aplikace na pozadí, teplovodivou pastu/pad."),
    (("wifi", "wi-fi"),
     "Zapomenout síť, ověř pásmo 2,4/5 GHz, reset síťových nastavení."),
    (("dotyk", "touch"),
     "Sundej sklo/obal, HW test dotyku, ověř konektor displeje."),
    (("kamera", "fotoaparát"),
     "Vyčisti čočku, ověř oprávnění, HW test; mechanické poškození OIS."),
]


def fault_expert(symptom: str) -> list[str]:
    text = str(symptom or "").casefold()
    return [advice for keys, advice in _FAULT_RULES
            if any(key in text for key in keys)] or [
        "Popiš příznak přesněji, udělej HW testovací sadu a diagnostický balíček."]


# ------------------------------------------------------------- simulátor
SIMULATOR_SCENARIOS = [
    {"id": "unauthorized", "title": "Neautorizované USB ladění",
     "device": {"serial": "SIM001", "mode": "ADB", "state": "unauthorized"},
     "lesson": "Potvrzení RSA dialogu na displeji."},
    {"id": "fastboot_locked", "title": "Fastboot se zamčeným bootloaderem",
     "device": {"serial": "SIM002", "mode": "Fastboot", "state": "connected",
                "locked": True},
     "lesson": "Flashování není povoleno; nejdřív oficiální odemčení."},
    {"id": "low_battery", "title": "Nízká baterie před flashem",
     "device": {"serial": "SIM003", "mode": "ADB", "state": "device",
                "battery": 12},
     "lesson": "Před zásahem nabít; semafor je červený."},
    {"id": "retro_nokia", "title": "Retro Nokia přes CA-42 klon",
     "device": {"serial": "COM7", "mode": "Retro", "state": "connected"},
     "lesson": "PL2303 klony na Windows 11 často nefungují."},
]


class DeviceSimulator:
    def __init__(self, scenario_id: str):
        self.scenario = next((s for s in SIMULATOR_SCENARIOS
                              if s["id"] == scenario_id), SIMULATOR_SCENARIOS[0])

    def device(self) -> dict:
        return dict(self.scenario["device"])


# ------------------------------------------------------ datové balíčky
def verify_data_pack(path: Path) -> dict:
    """Komunitní datový balíček bez kódu: zip s manifestem a hashi."""
    path = Path(path)
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        forbidden = [n for n in names
                     if n.endswith((".py", ".exe", ".dll", ".bat", ".ps1", ".sh"))]
        if forbidden:
            return {"ok": False, "detail": f"Balíček obsahuje kód: {forbidden}"}
        if "manifest.json" not in names:
            return {"ok": False, "detail": "Chybí manifest.json"}
        manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
        problems = []
        for name, expected in (manifest.get("files") or {}).items():
            if name not in names:
                problems.append(f"chybí {name}")
            elif hashlib.sha256(archive.read(name)).hexdigest() != expected:
                problems.append(f"hash nesouhlasí: {name}")
        return {"ok": not problems, "problems": problems,
                "name": manifest.get("name", ""), "version": manifest.get("version", "")}


def import_data_pack(path: Path, destination: Path) -> dict:
    result = verify_data_pack(path)
    if not result["ok"]:
        return result
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path) as archive:
        for name in archive.namelist():
            target = (destination / name).resolve()
            if not str(target).startswith(str(destination.resolve())):
                return {"ok": False, "detail": f"Nebezpečná cesta: {name}"}
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.read(name))
    return {**result, "imported_to": str(destination)}


# ------------------------------------------------------------- lokalizace
LANGUAGES = ("cs", "en", "sk", "pl", "de", "uk")
TRANSLATIONS: dict[str, dict[str, str]] = {
    "Přehled": {"en": "Overview", "sk": "Prehľad", "pl": "Przegląd",
                "de": "Übersicht", "uk": "Огляд"},
    "Nastavení": {"en": "Settings", "sk": "Nastavenia", "pl": "Ustawienia",
                  "de": "Einstellungen", "uk": "Налаштування"},
    "Retro telefony": {"en": "Retro phones", "sk": "Retro telefóny",
                       "pl": "Telefony retro", "de": "Retro-Telefone",
                       "uk": "Ретро телефони"},
    "Boot animace": {"en": "Boot animation", "sk": "Boot animácia",
                     "pl": "Animacja startowa", "de": "Boot-Animation",
                     "uk": "Анімація завантаження"},
    "Servisní centrum": {"en": "Service center", "sk": "Servisné centrum",
                         "pl": "Centrum serwisowe", "de": "Servicecenter",
                         "uk": "Сервісний центр"},
    "Ovladače USB": {"en": "USB drivers", "sk": "Ovládače USB",
                     "pl": "Sterowniki USB", "de": "USB-Treiber",
                     "uk": "USB-драйвери"},
    "Připojeno / Co dál?": {"en": "Connected / What's next?",
                            "sk": "Pripojené / Čo ďalej?",
                            "pl": "Połączono / Co dalej?",
                            "de": "Verbunden / Wie weiter?",
                            "uk": "Підключено / Що далі?"},
}


def translate(text: str, language: str) -> str:
    if language == "cs":
        return text
    return TRANSLATIONS.get(text, {}).get(language, text)


def write_gettext_catalogs(root: Path) -> list[Path]:
    """Zapíše .po katalogy z vestavěných překladů (infrastruktura gettext)."""
    written = []
    for language in LANGUAGES[1:]:
        path = Path(root) / language / "LC_MESSAGES" / "acid_flash.po"
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = ['msgid ""', 'msgstr "Content-Type: text/plain; charset=UTF-8\\n"', ""]
        for source, variants in TRANSLATIONS.items():
            lines += [f'msgid "{source}"',
                      f'msgstr "{variants.get(language, source)}"', ""]
        path.write_text("\n".join(lines), encoding="utf-8")
        written.append(path)
    return written


# ------------------------------------------------------------- přístupnost
@dataclass
class AccessibilitySettings:
    font_scale: float = 1.0
    high_contrast: bool = False
    reduce_motion: bool = False

    def scaled_font(self, base: int) -> int:
        return max(8, round(base * max(0.8, min(1.6, self.font_scale))))


# ---------------------------------------------------------- servisní USB
def portable_usb_script() -> str:
    return ("@echo off\r\n"
            "rem ACID FLASH portable / servisni USB\r\n"
            "set ACID_FLASH_HOME=%~dp0acid-flash-data\r\n"
            "if not exist \"%ACID_FLASH_HOME%\" mkdir \"%ACID_FLASH_HOME%\"\r\n"
            "start \"\" \"%~dp0ACID-Flash\\ACID-Flash.exe\"\r\n")


def write_portable_usb(destination: Path) -> Path:
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    script = destination / "START-ACID-FLASH.bat"
    script.write_text(portable_usb_script(), encoding="utf-8")
    (destination / "README.txt").write_text(
        "Zkopíruj složku ACID-Flash (portable build) vedle tohoto souboru.\n"
        "Data aplikace se ukládají do acid-flash-data na USB.\n",
        encoding="utf-8")
    return script


# ---------------------------------------------------------------- pluginy
def verify_plugin(path: Path, public_key_pem: bytes) -> dict:
    """Ověří Ed25519 podpis pluginu; bez platného podpisu se nespouští."""
    path = Path(path)
    signature_path = path.with_suffix(path.suffix + ".sig")
    if not signature_path.is_file():
        return {"ok": False, "detail": "Chybí podpis (.sig)"}
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import (
            Ed25519PublicKey)
        from cryptography.hazmat.primitives.serialization import load_pem_public_key
        key = load_pem_public_key(public_key_pem)
        if not isinstance(key, Ed25519PublicKey):
            return {"ok": False, "detail": "Klíč není Ed25519"}
        key.verify(signature_path.read_bytes(), path.read_bytes())
    except Exception as exc:  # podpis nesouhlasí / špatný klíč
        return {"ok": False, "detail": f"Podpis neplatný: {exc}"}
    return {"ok": True, "detail": "Podpis ověřen"}


# ------------------------------------------------------- katalog postupů
COMMUNITY_PROCEDURES = [
    {"title": "Záloha před flashem", "tags": ["backup", "flash"],
     "steps": ["Nabij nad 50 %", "Zálohuj boot/vbmeta/persist",
               "Simuluj plán", "Teprve pak flashuj"]},
    {"title": "Telefon se nepřipojuje", "tags": ["usb", "adb"],
     "steps": ["Datový kabel", "USB ladění", "RSA dialog", "Ovladače USB"]},
    {"title": "Retro telefon – první připojení", "tags": ["retro"],
     "steps": ["Urči platformu", "Správný kabel", "COM port", "AT identifikace"]},
]


def search_procedures(query: str) -> list[dict]:
    q = str(query or "").casefold()
    return [p for p in COMMUNITY_PROCEDURES
            if q in p["title"].casefold()
            or any(q in tag for tag in p["tags"])]


# ------------------------------------------------------------ týmový režim
TEAM_ROLES = {"technician": {"diagnostics", "backup", "report"},
              "senior": {"diagnostics", "backup", "report", "flash", "undo"},
              "admin": {"diagnostics", "backup", "report", "flash", "undo",
                        "settings", "team"}}


def role_can(role: str, action: str) -> bool:
    return action in TEAM_ROLES.get(role, set())


class TeamAuditLog:
    def __init__(self, store_path: Path):
        self.store = JsonStore(store_path)

    def log(self, user: str, role: str, action: str, detail: str = "") -> dict:
        items = self.store.load([])
        item = {"time": time.time(), "user": user, "role": role,
                "action": action, "detail": detail,
                "allowed": role_can(role, action)}
        items.append(item)
        self.store.save(items[-1000:])
        return item
