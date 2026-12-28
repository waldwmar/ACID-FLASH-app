"""Servisní workflow, důvěra a bezpečnost (balíček 1).

Offline-first pomocníci: kontrola aktualizací, semafor rizika, Undo
centrum, historie zařízení s hashovaným otiskem, servisní protokol
HTML/PDF, diagnostický balíček, průvodce připojením, globální
vyhledávání, režimy uživatele, lidská vysvětlení chyb a QR štítky.
"""
from __future__ import annotations

import hashlib
import html
import json
import platform
import re
import sys
import time
import urllib.request
import zipfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

from src import __version__

GITHUB_RELEASES_API = "https://api.github.com/repos/waldwmar/ACID-FLASH-app/releases/latest"
USER_MODES = ("beginner", "expert", "service")
MODE_LABELS = {"beginner": "Začátečník", "expert": "Expert", "service": "Servis"}
# Stránky skryté v režimu začátečník (destruktivní / expertní).
EXPERT_ONLY_SECTIONS = {
    "Flash Engine", "Flash ROM", "Pokročilé mazání", "Bootloader & Root",
    "Magisk & Zygisk", "Root Platform Manager", "Dynamické oddíly",
    "Service Token Center", "Android Platform AIDL / GBL",
}


def _version_tuple(value: str) -> tuple[int, ...]:
    parts = re.findall(r"\d+", str(value or ""))
    return tuple(int(p) for p in parts[:4]) or (0,)


@dataclass(frozen=True)
class UpdateInfo:
    current: str
    latest: str
    update_available: bool
    url: str = ""
    notes: str = ""

    def to_text(self) -> str:
        if self.update_available:
            return (f"K dispozici je novější verze {self.latest} "
                    f"(nainstalovaná {self.current}).\n{self.url}")
        return f"ACID FLASH {self.current} je aktuální verze."


def check_for_update(current: str = __version__, opener=None, timeout: float = 10.0) -> UpdateInfo:
    """Dotaz na GitHub Releases API; volá se jen po akci uživatele."""
    request = urllib.request.Request(
        GITHUB_RELEASES_API,
        headers={"Accept": "application/vnd.github+json",
                 "User-Agent": f"ACID-FLASH/{current}"})
    open_fn = opener or (lambda req: urllib.request.urlopen(req, timeout=timeout))
    with open_fn(request) as response:
        payload = json.loads(response.read().decode("utf-8"))
    latest = str(payload.get("tag_name", "")).lstrip("vV")
    return UpdateInfo(
        current=current, latest=latest or current,
        update_available=bool(latest) and _version_tuple(latest) > _version_tuple(current),
        url=str(payload.get("html_url", "")),
        notes=str(payload.get("body", ""))[:4000])


def verify_catalog_hashes(data_dir: Path, manifest_name: str = "manifest.json") -> list[dict]:
    """Ověří SHA-256 souborů uvedených v manifestu katalogu (offline)."""
    data_dir = Path(data_dir)
    results = []
    manifest = data_dir / manifest_name
    if not manifest.is_file():
        return [{"file": manifest_name, "ok": False, "detail": "manifest chybí"}]
    try:
        payload = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return [{"file": manifest_name, "ok": False, "detail": str(exc)}]
    entries = payload.get("files") or payload.get("animations") or []
    if isinstance(entries, dict):
        entries = [{"file": k, "sha256": v} for k, v in entries.items()]
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        name = entry.get("file") or entry.get("name") or ""
        expected = (entry.get("sha256") or "").lower()
        if not name or not expected:
            continue
        path = data_dir / name
        if not path.is_file():
            results.append({"file": name, "ok": False, "detail": "soubor chybí"})
            continue
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        results.append({"file": name, "ok": digest == expected,
                        "detail": "OK" if digest == expected else "hash nesouhlasí"})
    return results


@dataclass(frozen=True)
class SafetyAssessment:
    level: str  # green / yellow / red
    label: str
    reasons: tuple[str, ...]

    @property
    def requires_confirmation(self) -> bool:
        return self.level != "green"


_DESTRUCTIVE = ("wipe", "format", "erase", "flash", "mazat", "smazat",
                "factory reset", "downgrade", "unlock bootloader")
_CAUTION = ("install", "backup", "záloh", "update", "restart", "reboot",
            "disable", "odebrat", "remove")


def safety_assessment(action: str, *, backup_done: bool = False,
                      device_known: bool = True,
                      battery_percent: int | None = None) -> SafetyAssessment:
    text = str(action or "").casefold()
    reasons: list[str] = []
    level = "green"
    if any(word in text for word in _DESTRUCTIVE):
        level = "red"
        reasons.append("Akce může nevratně změnit zařízení nebo smazat data.")
    elif any(word in text for word in _CAUTION):
        level = "yellow"
        reasons.append("Akce mění stav zařízení; ověř cíl a zálohu.")
    if level != "green" and not backup_done:
        reasons.append("Není evidovaná předzásahová záloha.")
        if level == "yellow":
            level = "red"
    if not device_known:
        reasons.append("Zařízení není jednoznačně rozpoznané.")
        level = "red" if level != "green" else "yellow"
    if battery_percent is not None and battery_percent < 30 and level != "green":
        reasons.append(f"Nízká baterie ({battery_percent} %); před zásahem nabij.")
        level = "red"
    labels = {"green": "🟢 Bezpečné", "yellow": "🟡 Opatrně", "red": "🔴 Rizikové"}
    return SafetyAssessment(level, labels[level], tuple(reasons))


def device_fingerprint(serial: str, model: str = "", salt: str = "acid-flash") -> str:
    """Hashovaný otisk zařízení; sériové číslo se neukládá v plaintextu."""
    raw = f"{salt}|{str(serial).strip()}|{str(model).strip()}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:24]


class JsonStore:
    def __init__(self, path: Path):
        self.path = Path(path)

    def load(self, default):
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return default

    def save(self, payload) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        tmp.replace(self.path)


@dataclass
class UndoEntry:
    entry_id: str
    created: float
    action: str
    device_fingerprint: str
    backup_path: str
    restore_hint: str
    undone: bool = False


class UndoCenter:
    """Evidence předzásahových záloh a návratů (Undo centrum)."""

    def __init__(self, store_path: Path):
        self.store = JsonStore(store_path)

    def entries(self) -> list[UndoEntry]:
        return [UndoEntry(**item) for item in self.store.load([])]

    def register(self, action: str, serial: str, backup_path: str,
                 restore_hint: str = "", model: str = "") -> UndoEntry:
        entry = UndoEntry(
            entry_id=hashlib.sha256(
                f"{time.time()}|{action}|{backup_path}".encode()).hexdigest()[:12],
            created=time.time(), action=action,
            device_fingerprint=device_fingerprint(serial, model),
            backup_path=str(backup_path), restore_hint=restore_hint)
        items = self.entries()
        items.append(entry)
        self.store.save([asdict(i) for i in items])
        return entry

    def mark_undone(self, entry_id: str) -> bool:
        items = self.entries()
        found = False
        for item in items:
            if item.entry_id == entry_id:
                item.undone = True
                found = True
        if found:
            self.store.save([asdict(i) for i in items])
        return found

    def pending(self) -> list[UndoEntry]:
        return [i for i in self.entries() if not i.undone]


class DeviceHistory:
    def __init__(self, store_path: Path):
        self.store = JsonStore(store_path)

    def record(self, serial: str, model: str, event: str) -> dict:
        items = self.store.load([])
        item = {"fingerprint": device_fingerprint(serial, model),
                "model": model, "event": event, "time": time.time()}
        items.append(item)
        self.store.save(items[-500:])
        return item

    def for_device(self, serial: str, model: str = "") -> list[dict]:
        fp = device_fingerprint(serial, model)
        return [i for i in self.store.load([]) if i.get("fingerprint") == fp]


def next_steps(device_state: str, mode: str = "") -> list[str]:
    """Panel „Připojeno / Co dál?“ – doporučené další kroky."""
    state = str(device_state or "").casefold()
    mode = str(mode or "").casefold()
    if not state or state in {"none", "žádné"}:
        return ["Připoj telefon kabelem USB.",
                "Zapni USB ladění (Nastavení → Možnosti pro vývojáře).",
                "Pokud se telefon neobjeví, otevři průvodce „Telefon se nepřipojuje“ "
                "a stránku Ovladače USB."]
    if state == "unauthorized":
        return ["Na telefonu potvrď dialog „Povolit USB ladění?“ (RSA otisk).",
                "Pokud dialog chybí, odpoj a znovu připoj kabel."]
    if state == "offline":
        return ["Restartuj ADB server a znovu připoj kabel.",
                "Vyzkoušej jiný USB port/kabel (datový, ne jen nabíjecí)."]
    if "fastboot" in mode:
        return ["Ověř model a slot (getvar product / current-slot).",
                "Před flashem udělej zálohu kritických oddílů a simulaci plánu.",
                "Nikdy neflashuj cizí ROM ani downgrade bez kontroly anti-rollback."]
    if "recovery" in mode:
        return ["Zálohuj data, pokud to recovery umožňuje.",
                "Pro instalaci ZIP použij ADB Sideload."]
    return ["Načti Device Intelligence a zkontroluj stav baterie/úložiště.",
            "Před zásahem vytvoř předzásahovou zálohu (Undo centrum).",
            "Vyber akci podle cíle: Debloater, APK Manager, ROM, Boot animace."]


_CONNECTION_GUIDE = {
    "adb": [
        "Použij datový USB kabel a port přímo v počítači (ne hub).",
        "V telefonu zapni Možnosti pro vývojáře a USB ladění.",
        "Potvrď RSA dialog na displeji; případně zruš autorizace a připoj znovu.",
        "Ve Windows zkontroluj Správce zařízení – chybí-li ovladač, použij stránku Ovladače USB.",
        "Restartuj ADB: adb kill-server, poté znovu připoj telefon."],
    "fastboot": [
        "Telefon musí být v režimu bootloader/fastboot (obvykle Power + Volume−).",
        "Ovladač fastboot se liší od ADB – zkontroluj stránku Ovladače USB.",
        "Vyzkoušej USB 2.0 port; některé USB 3 řadiče fastboot ruší.",
        "Ověř kabel na jiném zařízení."],
    "edl": [
        "Qualcomm EDL 9008 vyžaduje správný ovladač (QUD) a testovací režim Windows.",
        "Zkontroluj VID/PID 05C6:9008 ve Správci zařízení.",
        "Bez správného firehose loaderu pro konkrétní model nepokračuj."],
    "ios": [
        "Odemkni iPhone a potvrď „Důvěřovat tomuto počítači“.",
        "Nainstaluj Apple Devices / iTunes kvůli ovladači USB.",
        "Vyzkoušej originální kabel a jiný port."],
    "retro": [
        "Ověř správný kabel pro platformu (DKU-2 vs CA-42, FastPort, DCA-510).",
        "USB-serial kabely s klonem PL2303 na Windows 10/11 často nefungují.",
        "Zkontroluj COM port a rychlost; AT probing neposílej do flash portů."],
}


def connection_guide(kind: str = "adb") -> list[str]:
    return list(_CONNECTION_GUIDE.get(str(kind).casefold(), _CONNECTION_GUIDE["adb"]))


_ERROR_EXPLANATIONS = [
    (r"unauthorized", "Telefon zatím nepovolil USB ladění. Potvrď dialog na displeji."),
    (r"device offline|offline", "Zařízení je offline. Restartuj ADB a znovu připoj kabel."),
    (r"no devices|not found|no device", "Nebylo nalezeno žádné zařízení. Zkontroluj kabel, režim a ovladače."),
    (r"permission denied|insufficient permissions", "Chybí oprávnění. Na telefonu potvrď přístup, ve Windows spusť aplikaci jako správce jen pokud je to nutné."),
    (r"remote object .* does not exist|no such file", "Soubor/cesta na zařízení neexistuje. Ověř název a oddíl."),
    (r"FAILED \(remote: .*not allowed|flashing is not allowed", "Bootloader flashování nepovoluje (zamčený bootloader nebo špatný režim)."),
    (r"anti-?rollback|rollback", "Anti-rollback ochrana: instalovaná verze je novější než flashovaná. Downgrade může zařízení poškodit."),
    (r"partition .*doesn.t exist|unknown partition", "Oddíl s tímto názvem na zařízení neexistuje. Zkontroluj schéma oddílů modelu."),
    (r"insufficient storage|no space", "Na zařízení není dost místa. Uvolni úložiště a zkus znovu."),
    (r"verification failed|signature", "Ověření podpisu selhalo. Balíček není určen pro toto zařízení nebo je poškozený."),
    (r"waiting for (any )?device", "Čeká se na zařízení – telefon není v požadovaném režimu nebo chybí ovladač."),
]


def explain_error(message: str) -> str:
    text = str(message or "")
    for pattern, explanation in _ERROR_EXPLANATIONS:
        if re.search(pattern, text, re.IGNORECASE):
            return explanation
    return "Neznámá chyba. Zkopíruj přesný text do diagnostického balíčku a zkontroluj kabel, režim a ovladače."


@dataclass(frozen=True)
class SearchHit:
    title: str
    section: str
    detail: str = ""


def global_search(query: str, sections: list[str],
                  extra: list[SearchHit] | None = None) -> list[SearchHit]:
    q = str(query or "").strip().casefold()
    if not q:
        return []
    hits = [SearchHit(name, name, "stránka aplikace")
            for name in sections if q in name.casefold()]
    for hit in extra or []:
        if q in hit.title.casefold() or q in hit.detail.casefold():
            hits.append(hit)
    return hits[:100]


def visible_sections(sections: list[str], mode: str) -> list[str]:
    if mode == "beginner":
        return [s for s in sections if s not in EXPERT_ONLY_SECTIONS]
    return list(sections)


def service_protocol_html(title: str, fields: dict, items: list[str],
                          footer: str = "") -> str:
    rows = "".join(
        f"<tr><th>{html.escape(str(k))}</th><td>{html.escape(str(v))}</td></tr>"
        for k, v in fields.items())
    lis = "".join(f"<li>{html.escape(str(i))}</li>" for i in items)
    return (f"<!doctype html><html lang=\"cs\"><meta charset=\"utf-8\">"
            f"<title>{html.escape(title)}</title>"
            "<style>body{font-family:sans-serif;margin:2em}th{text-align:left;"
            "padding-right:1em}table{border-collapse:collapse}td,th{border-bottom:1px solid #ccc;padding:.3em}</style>"
            f"<h1>{html.escape(title)}</h1><table>{rows}</table>"
            f"<h2>Provedené kroky</h2><ul>{lis}</ul>"
            f"<p>{html.escape(footer)}</p></html>")


def _pdf_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def service_protocol_pdf(title: str, fields: dict, items: list[str]) -> bytes:
    """Jednoduché jedno-stránkové PDF bez externích závislostí.

    Text se převádí do WinAnsi; znaky mimo rozsah se nahradí '?'.
    """
    lines = [title, ""]
    lines += [f"{k}: {v}" for k, v in fields.items()]
    lines += ["", "Provedene kroky:"] + [f"- {i}" for i in items]
    stream_lines = ["BT /F1 13 Tf 56 800 Td"]
    for index, line in enumerate(lines[:48]):
        safe = _pdf_escape(line.encode("cp1250", "replace").decode("cp1250"))
        if index:
            stream_lines.append("0 -16 Td")
        stream_lines.append(f"({safe}) Tj")
    stream_lines.append("ET")
    stream = "\n".join(stream_lines).encode("cp1250", "replace")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref}\n%%EOF\n").encode()
    return bytes(out)


def diagnostic_bundle(destination: Path, log_paths: list[Path] | None = None,
                      extra: dict | None = None) -> Path:
    """Zip s verzemi a logy; citlivé identifikátory se redigují."""
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    info = {"app": "ACID FLASH", "version": __version__,
            "python": sys.version, "platform": platform.platform(),
            "time": time.time(), **(extra or {})}
    with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("info.json", json.dumps(info, ensure_ascii=False, indent=2))
        for log_path in log_paths or []:
            path = Path(log_path)
            if path.is_file():
                text = path.read_text(encoding="utf-8", errors="replace")[-200_000:]
                text = re.sub(r"\b\d{15}\b", "[IMEI]", text)
                archive.writestr(f"logs/{path.name}", text)
    return destination


def qr_png(payload: str, destination: Path, scale: int = 8) -> Path:
    """QR štítek zakázky přes lehkou závislost segno (čistý Python)."""
    import segno  # lokální import: volitelná závislost
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    segno.make(str(payload), error="m").save(str(destination), scale=scale, border=2)
    return destination


def ticket_label_payload(ticket_id: str, model: str, status: str) -> str:
    return f"ACID-FLASH|{ticket_id}|{model}|{status}"


def release_checklist(repo_root: Path) -> list[dict]:
    """Checklist před vydáním: konzistence verzí a povinných souborů."""
    repo_root = Path(repo_root)
    checks = []

    def add(name: str, ok: bool, detail: str = ""):
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    init = repo_root / "ACID-Flash/src/__init__.py"
    version = ""
    if init.is_file():
        match = re.search(r'__version__\s*=\s*"([^"]+)"',
                          init.read_text(encoding="utf-8", errors="replace"))
        version = match.group(1) if match else ""
    add("verze v __init__.py", bool(version), version)
    for rel in ("ACID-Flash/installer/ACIDFlash.iss",
                ".github/workflows/release.yml",
                ".github/workflows/windows-build.yml",
                "ACID-Flash/CHANGELOG.md", "ACID-Flash/README.md"):
        path = repo_root / rel
        ok = path.is_file() and version in path.read_text(
            encoding="utf-8", errors="replace")
        add(f"verze v {rel}", ok)
    notes = repo_root / f".github/release-notes-{version}.md"
    add("release notes", notes.is_file(), str(notes.name))
    add("ikona aplikace",
        (repo_root / "ACID-Flash/assets/acid-flash.ico").is_file())
    return checks
