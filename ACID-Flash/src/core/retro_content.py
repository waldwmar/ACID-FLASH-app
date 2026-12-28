"""Checks and generators for retro-phone content files.

- Firmware package checks: Sony Ericsson MAIN/FS/CDA triads and Nokia
  MCU/PPM/CNT sets (with RM-code consistency).
- Java ME: JAR manifest inspection (incl. dangerous-permission warnings)
  and JAD descriptor generation.
- Themes: Nokia ``.nth`` (ZIP + ``theme.xml``), Sony Ericsson ``.thm``
  (TAR + ``Theme.xml``), wallpaper resizing via Pillow.
- Ringtones: RTTTL validation/generation and a small self-contained
  RTTTL -> Standard MIDI File (SMF format 0) converter.
- Contact export to vCard 3.0 / CSV (e.g. from AT phonebook reads).

All functions are offline and deterministic; generators write only to the
explicit output path they are given.
"""
from __future__ import annotations

import csv
import hashlib
import io
import re
import struct
import tarfile
import zipfile
from pathlib import Path
from typing import Any, Iterable
from xml.sax.saxutils import escape as _xml_escape

# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

def sha256_file(path: Path | str) -> str:
    """Hex SHA-256 of a file, streamed in chunks."""
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 256), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _file_list(files: Any) -> list[Path]:
    """Accept a directory, a single path, or an iterable of paths/names."""
    if files is None:
        return []
    if isinstance(files, (str, Path)):
        path = Path(files)
        if path.is_dir():
            return sorted(p for p in path.iterdir() if p.is_file())
        return [path]
    return [Path(item) for item in files]


def _describe(path: Path, role: str) -> dict:
    info = {"name": path.name, "path": str(path), "role": role}
    try:
        info["size"] = path.stat().st_size
    except OSError:
        info["size"] = None
    return info


# --------------------------------------------------------------------------
# Firmware package checks
# --------------------------------------------------------------------------

def check_se_firmware(files: Any) -> dict:
    """Check a Sony Ericsson firmware set: MAIN (.mbn) + FS (.fbn) + CDA.

    ``files`` is a directory, one path, or an iterable of paths/names.
    CDA/custom packs are recognised by ``cda``/``custom`` in the name
    (usually a ``.zip``).  Returns ``ok``/``complete``, per-role file
    lists, ``missing`` roles, ``warnings`` and a flat ``files`` listing.
    This validates package *shape* only, never CID/model compatibility.
    """
    roles: dict[str, list[dict]] = {"main": [], "fs": [], "cda": [],
                                    "other": []}
    for path in _file_list(files):
        name = path.name.casefold()
        if name.endswith(".mbn"):
            role = "main"
        elif name.endswith(".fbn"):
            role = "fs"
        elif "cda" in name or "custom" in name:
            role = "cda"
        else:
            role = "other"
        roles[role].append(_describe(path, role))
    missing = [role for role in ("main", "fs", "cda") if not roles[role]]
    warnings = []
    for role, label in (("main", "MAIN"), ("fs", "FS"), ("cda", "CDA")):
        if len(roles[role]) > 1:
            warnings.append(
                f"Více souborů {label} ({len(roles[role])}) – ověř, který "
                "patří k modelu a CID telefonu.")
    if roles["other"]:
        warnings.append("Nerozpoznané soubory v balíčku: "
                        + ", ".join(f["name"] for f in roles["other"]))
    if missing:
        warnings.append("Chybí: " + ", ".join(m.upper() for m in missing)
                        + ". Kompletní SE firmware = MAIN + FS + CDA.")
    return {
        "ok": not missing,
        "complete": not missing,
        "main": roles["main"], "fs": roles["fs"], "cda": roles["cda"],
        "other": roles["other"],
        "missing": missing,
        "warnings": warnings,
        "files": [item for role in ("main", "fs", "cda", "other")
                  for item in roles[role]],
    }


_RM_RE = re.compile(r"rm[-_]?(\d{3,4})", re.IGNORECASE)


def _nokia_role(name: str) -> str:
    lower = name.casefold()
    if lower.endswith((".mcusw", ".mcu")) or "_mcu" in lower or ".c0" in lower:
        return "mcu"
    if ".ppm" in lower or lower.endswith(".ppm"):
        return "ppm"
    if (".image" in lower or lower.endswith((".cnt", ".image"))
            or "_cnt" in lower or "image_c" in lower):
        return "cnt"
    return "other"


def check_nokia_firmware(files: Any, expected_rm: str = "") -> dict:
    """Check a Nokia firmware set: MCU + PPM + CNT with one RM code.

    ``expected_rm`` accepts ``"RM-123"``, ``"rm123"`` or just ``"123"``.
    Returns ``ok``/``complete``, per-role lists, ``rm_codes`` found in
    file names, ``missing`` roles and ``warnings`` (mixed RM codes,
    mismatch with ``expected_rm``, duplicates, unknown files).
    """
    roles: dict[str, list[dict]] = {"mcu": [], "ppm": [], "cnt": [],
                                    "other": []}
    rm_codes: set[str] = set()
    for path in _file_list(files):
        role = _nokia_role(path.name)
        roles[role].append(_describe(path, role))
        match = _RM_RE.search(path.name)
        if match:
            rm_codes.add(f"RM-{match.group(1)}")
    missing = [role for role in ("mcu", "ppm", "cnt") if not roles[role]]
    warnings = []
    if missing:
        warnings.append("Chybí: " + ", ".join(m.upper() for m in missing)
                        + ". Kompletní Nokia firmware = MCU + PPM + CNT.")
    if len(rm_codes) > 1:
        warnings.append("Soubory mají různé RM kódy ("
                        + ", ".join(sorted(rm_codes))
                        + ") – nemíchej firmware různých modelů!")
    expected = ""
    if expected_rm:
        match = _RM_RE.search(str(expected_rm)) or re.search(
            r"(\d{3,4})", str(expected_rm))
        if match:
            expected = f"RM-{match.group(1)}"
    if expected and rm_codes and expected not in rm_codes:
        warnings.append(f"Očekáván {expected}, v názvech je "
                        + ", ".join(sorted(rm_codes)) + ".")
    if expected and not rm_codes:
        warnings.append(f"V názvech souborů není RM kód; nelze ověřit "
                        f"shodu s {expected}.")
    for role in ("mcu", "ppm", "cnt"):
        if len(roles[role]) > 1:
            warnings.append(f"Více souborů {role.upper()} "
                            f"({len(roles[role])}) – ověř verze/jazyky.")
    if roles["other"]:
        warnings.append("Nerozpoznané soubory: "
                        + ", ".join(f["name"] for f in roles["other"]))
    ok = not missing and len(rm_codes) <= 1 and (
        not expected or expected in rm_codes)
    return {
        "ok": ok,
        "complete": not missing,
        "mcu": roles["mcu"], "ppm": roles["ppm"], "cnt": roles["cnt"],
        "other": roles["other"],
        "missing": missing,
        "rm_codes": sorted(rm_codes),
        "expected_rm": expected,
        "warnings": warnings,
        "files": [item for role in ("mcu", "ppm", "cnt", "other")
                  for item in roles[role]],
    }


# --------------------------------------------------------------------------
# Java ME: JAR inspection + JAD generation
# --------------------------------------------------------------------------

#: MIDlet permissions that deserve an explicit warning, with Czech reason.
_RISKY_PERMISSIONS = {
    "javax.wireless.messaging.sms.send": "odesílání SMS (může stát peníze)",
    "javax.wireless.messaging.sms.receive": "příjem SMS",
    "javax.wireless.messaging.mms.send": "odesílání MMS (může stát peníze)",
    "javax.microedition.io.connector.sms": "přístup k SMS",
    "javax.microedition.io.connector.http": "síťové připojení (HTTP)",
    "javax.microedition.io.connector.https": "síťové připojení (HTTPS)",
    "javax.microedition.io.connector.socket": "síťové připojení (socket)",
    "javax.microedition.io.connector.file.read": "čtení souborů v telefonu",
    "javax.microedition.io.connector.file.write": "zápis souborů v telefonu",
    "javax.microedition.pim.contactlist.read": "čtení kontaktů",
    "javax.microedition.pim.contactlist.write": "zápis kontaktů",
    "javax.microedition.location.location": "zjišťování polohy",
    "javax.microedition.io.pushregistry": "push spouštění na pozadí",
}


def parse_manifest(text: str) -> dict[str, str]:
    """Parse a JAR/JAD manifest (handles RFC822-style continuation lines)."""
    result: dict[str, str] = {}
    key = None
    for raw in str(text).replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if raw.startswith(" ") and key:
            result[key] += raw[1:]
            continue
        if ":" in raw:
            key, _, value = raw.partition(":")
            key = key.strip()
            result[key] = value.strip()
        else:
            key = None
    return result


def check_jar(path: Path | str) -> dict:
    """Inspect a Java ME ``.jar``: manifest, permissions, warnings.

    Never executes anything.  ``ok`` means: readable ZIP, manifest with
    MIDlet-Name/Version present.  SMS/network/file permissions and push
    registrations are reported in ``warnings`` even for a valid JAR.
    """
    jar = Path(path)
    result: dict[str, Any] = {
        "path": str(jar), "name": jar.name, "ok": False,
        "manifest": {}, "midlet_name": "", "midlet_version": "",
        "midlet_vendor": "", "permissions": [], "warnings": [],
        "entries": 0, "size": None, "sha256": "",
    }
    try:
        result["size"] = jar.stat().st_size
        result["sha256"] = sha256_file(jar)
    except OSError as exc:
        result["warnings"].append(f"Soubor nelze přečíst: {exc}")
        return result
    try:
        archive = zipfile.ZipFile(jar)
    except (OSError, zipfile.BadZipFile):
        result["warnings"].append("Není platný JAR/ZIP archiv.")
        return result
    with archive:
        names = archive.namelist()
        result["entries"] = len(names)
        manifest_name = next(
            (n for n in names if n.casefold() == "meta-inf/manifest.mf"),
            None)
        if manifest_name is None:
            result["warnings"].append("Chybí META-INF/MANIFEST.MF.")
            return result
        try:
            raw = archive.read(manifest_name)
        except (OSError, KeyError, zipfile.BadZipFile) as exc:
            result["warnings"].append(f"Manifest nelze přečíst: {exc}")
            return result
    manifest = parse_manifest(raw.decode("utf-8", errors="replace"))
    result["manifest"] = manifest
    result["midlet_name"] = manifest.get("MIDlet-Name", "")
    result["midlet_version"] = manifest.get("MIDlet-Version", "")
    result["midlet_vendor"] = manifest.get("MIDlet-Vendor", "")
    permissions = []
    for key in ("MIDlet-Permissions", "MIDlet-Permissions-Opt"):
        permissions.extend(p.strip() for p in
                           manifest.get(key, "").split(",") if p.strip())
    result["permissions"] = permissions
    for permission in permissions:
        reason = _RISKY_PERMISSIONS.get(permission.casefold())
        if reason:
            result["warnings"].append(
                f"Oprávnění {permission}: {reason}.")
    if any(key.startswith("MIDlet-Push-") for key in manifest):
        result["warnings"].append(
            "MIDlet-Push registrace: aplikace se může spouštět na pozadí.")
    if not result["midlet_name"]:
        result["warnings"].append("V manifestu chybí MIDlet-Name.")
    if not result["midlet_version"]:
        result["warnings"].append("V manifestu chybí MIDlet-Version.")
    if not any(key.startswith("MIDlet-1") for key in manifest):
        result["warnings"].append(
            "V manifestu chybí MIDlet-1 (vstupní třída aplikace).")
    result["ok"] = bool(result["midlet_name"] and result["midlet_version"])
    return result


def make_jad(jar_path: Path | str, out_path: Path | str | None = None, *,
             name: str | None = None, version: str | None = None,
             vendor: str | None = None, jar_url: str | None = None) -> Path:
    """Write a ``.jad`` descriptor next to (or at ``out_path``) for a JAR.

    Name/version/vendor default to the JAR manifest; ``MIDlet-Jar-Size``
    is the real file size and ``MIDlet-Jar-URL`` defaults to the JAR file
    name.  Returns the written path.
    """
    jar = Path(jar_path)
    info = check_jar(jar)
    manifest = info["manifest"]
    fields = [
        ("MIDlet-Name", name or info["midlet_name"] or jar.stem),
        ("MIDlet-Version", version or info["midlet_version"] or "1.0"),
        ("MIDlet-Vendor", vendor or info["midlet_vendor"] or "ACID FLASH"),
        ("MIDlet-Jar-URL", jar_url or jar.name),
        ("MIDlet-Jar-Size", str(jar.stat().st_size)),
    ]
    for key in ("MIDlet-1", "MIDlet-Description", "MIDlet-Icon",
                "MIDlet-Permissions", "MIDlet-Permissions-Opt",
                "MicroEdition-Profile", "MicroEdition-Configuration"):
        if manifest.get(key):
            fields.append((key, manifest[key]))
    out = Path(out_path) if out_path else jar.with_suffix(".jad")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("".join(f"{k}: {v}\n" for k, v in fields),
                   encoding="utf-8")
    return out


# --------------------------------------------------------------------------
# Wallpapers and themes
# --------------------------------------------------------------------------

#: Common retro display sizes (width, height).
WALLPAPER_SIZES = {
    "128x128": (128, 128), "128x160": (128, 160), "176x220": (176, 220),
    "240x320": (240, 320), "320x240": (320, 240), "240x400": (240, 400),
    "360x640": (360, 640), "480x800": (480, 800),
}


def resize_wallpaper(image_path: Path | str, out_path: Path | str,
                     width: int, height: int) -> Path:
    """Centre-crop + resize an image to ``width``x``height`` via Pillow."""
    try:
        from PIL import Image
    except Exception as exc:  # pragma: no cover - Pillow is a dependency
        raise RuntimeError("Pillow není nainstalované.") from exc
    width, height = int(width), int(height)
    if width <= 0 or height <= 0:
        raise ValueError("Rozlišení musí být kladné.")
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(image_path) as image:
        image = image.convert("RGB")
        scale = max(width / image.width, height / image.height)
        resized = image.resize(
            (max(width, round(image.width * scale)),
             max(height, round(image.height * scale))),
            Image.LANCZOS)
        left = (resized.width - width) // 2
        top = (resized.height - height) // 2
        cropped = resized.crop((left, top, left + width, top + height))
        fmt = "PNG" if out.suffix.casefold() == ".png" else "JPEG"
        cropped.save(out, fmt, quality=90)
    return out


make_wallpaper = resize_wallpaper


def _theme_image_bytes(image_path: Path, width: int, height: int) -> bytes:
    """JPEG bytes of the (optionally resized) theme wallpaper."""
    try:
        from PIL import Image
    except Exception:
        return image_path.read_bytes()
    buffer = io.BytesIO()
    with Image.open(image_path) as image:
        image = image.convert("RGB")
        if width and height and (image.width, image.height) != (width, height):
            scale = max(width / image.width, height / image.height)
            resized = image.resize(
                (max(width, round(image.width * scale)),
                 max(height, round(image.height * scale))), Image.LANCZOS)
            left = (resized.width - width) // 2
            top = (resized.height - height) // 2
            image = resized.crop((left, top, left + width, top + height))
        image.save(buffer, "JPEG", quality=90)
    return buffer.getvalue()


def make_nokia_theme(image_path: Path | str, out_path: Path | str, *,
                     name: str = "ACID FLASH", width: int = 240,
                     height: int = 320) -> Path:
    """Create a Nokia Series 40 ``.nth`` theme (ZIP + ``theme.xml``)."""
    image = Path(image_path)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    safe_name = _xml_escape(str(name), {'"': "&quot;"})
    descriptor = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<theme name="{safe_name}" version="1.0">\n'
        '  <wallpaper main_display_graphics="wallpaper.jpg"/>\n'
        '  <idle_status_area background="wallpaper.jpg"/>\n'
        '  <grid_menu background="wallpaper.jpg"/>\n'
        '</theme>\n'
    )
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("theme.xml", descriptor)
        archive.writestr("wallpaper.jpg",
                         _theme_image_bytes(image, width, height))
    return out


def make_se_theme(image_path: Path | str, out_path: Path | str, *,
                  name: str = "ACID FLASH", width: int = 240,
                  height: int = 320) -> Path:
    """Create a Sony Ericsson ``.thm`` theme (TAR + ``Theme.xml``)."""
    image = Path(image_path)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    safe_name = _xml_escape(str(name), {'"': "&quot;"})
    descriptor = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<Sony_Ericsson_theme version="4.0">\n'
        f'  <Theme_name Name="{safe_name}"/>\n'
        '  <Standby_image Source="standby.jpg"/>\n'
        '  <Desktop_image Source="standby.jpg"/>\n'
        '  <Standby_text Color="0xFFFFFF"/>\n'
        '  <Desktop_title_text Color="0xFFFFFF"/>\n'
        '</Sony_Ericsson_theme>\n'
    )
    payloads = [("Theme.xml", descriptor.encode("utf-8")),
                ("standby.jpg", _theme_image_bytes(image, width, height))]
    with tarfile.open(out, "w") as archive:
        for arcname, data in payloads:
            info = tarfile.TarInfo(arcname)
            info.size = len(data)
            info.mtime = 0
            archive.addfile(info, io.BytesIO(data))
    return out


# --------------------------------------------------------------------------
# RTTTL ringtones + MIDI conversion
# --------------------------------------------------------------------------

_NOTE_SEMITONES = {"c": 0, "d": 2, "e": 4, "f": 5, "g": 7, "a": 9, "b": 11}
_VALID_DURATIONS = (1, 2, 4, 8, 16, 32)
_RTTTL_NOTE_RE = re.compile(r"^(\d{1,2})?([a-gp])(#)?(\d)?(\.*)$")


def _parse_rtttl_notes(notes_text: str, defaults: dict) -> list[dict]:
    notes = []
    for token in str(notes_text).split(","):
        token = token.strip().casefold().replace(" ", "")
        if not token:
            continue
        match = _RTTTL_NOTE_RE.match(token)
        if not match:
            raise ValueError(f"Neplatná RTTTL nota: {token!r}")
        duration = int(match.group(1)) if match.group(1) else defaults["d"]
        if duration not in _VALID_DURATIONS:
            raise ValueError(
                f"Neplatná délka noty {duration} (povoleno "
                f"{', '.join(map(str, _VALID_DURATIONS))}).")
        letter, sharp = match.group(2), bool(match.group(3))
        octave = int(match.group(4)) if match.group(4) else defaults["o"]
        if not 4 <= octave <= 7:
            raise ValueError(f"Oktáva {octave} mimo rozsah 4–7.")
        dots = len(match.group(5))
        if letter == "p":
            midi = None
        else:
            midi = 12 * (octave + 1) + _NOTE_SEMITONES[letter] + (1 if sharp else 0)
        notes.append({
            "token": token, "note": letter, "sharp": sharp,
            "duration": duration, "octave": octave, "dots": dots,
            "midi": midi,
            "frequency": (round(440.0 * 2 ** ((midi - 69) / 12), 2)
                          if midi is not None else None),
        })
    if not notes:
        raise ValueError("Melodie neobsahuje žádné noty.")
    return notes


def parse_rtttl(text: str) -> dict:
    """Parse/validate an RTTTL string ``name:d=4,o=5,b=120:notes``."""
    parts = str(text).strip().split(":")
    if len(parts) != 3:
        raise ValueError("RTTTL musí mít tvar 'název:d=4,o=5,b=120:noty'.")
    name, defaults_text, notes_text = (p.strip() for p in parts)
    if not name:
        raise ValueError("RTTTL chybí název.")
    defaults = {"d": 4, "o": 5, "b": 120}
    for item in defaults_text.split(","):
        item = item.strip().casefold()
        if not item:
            continue
        match = re.fullmatch(r"([dob])\s*=\s*(\d+)", item)
        if not match:
            raise ValueError(f"Neplatná RTTTL výchozí hodnota: {item!r}")
        defaults[match.group(1)] = int(match.group(2))
    if defaults["d"] not in _VALID_DURATIONS:
        raise ValueError("Výchozí délka d musí být 1/2/4/8/16/32.")
    if not 4 <= defaults["o"] <= 7:
        raise ValueError("Výchozí oktáva o musí být 4–7.")
    if not 20 <= defaults["b"] <= 400:
        raise ValueError("Tempo b musí být 20–400 BPM.")
    return {"name": name, "defaults": defaults,
            "notes": _parse_rtttl_notes(notes_text, defaults)}


def make_rtttl(name: str, notes: Any, out_path: Path | str | None = None, *,
               duration: int = 4, octave: int = 5, bpm: int = 120):
    """Build (and optionally save) an RTTTL ringtone.

    ``notes`` is an RTTTL note string (``"4c,4d,8e6"``) or an iterable of
    note tokens.  Without ``out_path`` returns the RTTTL string; with it,
    writes the file (``.rtttl``/``.txt``) and returns the :class:`Path`.
    Invalid notes raise :class:`ValueError`.
    """
    safe_name = re.sub(r"[:\r\n]", " ", str(name)).strip() or "ACID FLASH"
    if isinstance(notes, (list, tuple)):
        notes_text = ",".join(str(n).strip() for n in notes if str(n).strip())
    else:
        notes_text = str(notes).strip()
    text = f"{safe_name}:d={int(duration)},o={int(octave)},b={int(bpm)}:{notes_text}"
    parse_rtttl(text)  # validation
    if out_path is None:
        return text
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text + "\n", encoding="utf-8")
    return out


def _vlq(value: int) -> bytes:
    """MIDI variable-length quantity encoding."""
    if value < 0:
        raise ValueError("VLQ nesmí být záporné.")
    encoded = [value & 0x7F]
    value >>= 7
    while value:
        encoded.append(0x80 | (value & 0x7F))
        value >>= 7
    return bytes(reversed(encoded))


def rtttl_to_midi(rtttl: str, out_path: Path | str) -> Path:
    """Convert an RTTTL melody to a Standard MIDI File (format 0).

    Self-contained SMF writer: one track, 480 ticks per quarter note,
    tempo from the RTTTL ``b=`` value, rests become gaps.  ``rtttl`` may
    also be a path to a ``.rtttl``/``.txt`` file.
    """
    text = str(rtttl).strip()
    candidate = Path(text)
    if ":" not in text and candidate.is_file():
        text = candidate.read_text(encoding="utf-8").strip()
    parsed = parse_rtttl(text)
    ticks_per_quarter = 480
    track = bytearray()
    tempo_us = int(60_000_000 / parsed["defaults"]["b"])
    track += _vlq(0) + b"\xff\x51\x03" + tempo_us.to_bytes(3, "big")
    name_bytes = parsed["name"].encode("utf-8", errors="replace")[:64]
    track += _vlq(0) + b"\xff\x03" + _vlq(len(name_bytes)) + name_bytes
    pending_gap = 0
    for note in parsed["notes"]:
        ticks = ticks_per_quarter * 4 // note["duration"]
        dotted, extra = ticks, ticks // 2
        for _ in range(note["dots"]):
            dotted += extra
            extra //= 2
        if note["midi"] is None:
            pending_gap += dotted
            continue
        track += _vlq(pending_gap) + bytes([0x90, note["midi"], 100])
        pending_gap = 0
        track += _vlq(dotted) + bytes([0x80, note["midi"], 0])
    track += _vlq(pending_gap) + b"\xff\x2f\x00"
    header = (b"MThd" + struct.pack(">IHHH", 6, 0, 1, ticks_per_quarter)
              + b"MTrk" + struct.pack(">I", len(track)))
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(header + bytes(track))
    return out


# --------------------------------------------------------------------------
# Contact export
# --------------------------------------------------------------------------

def _contact_rows(contacts: Iterable[Any]) -> list[dict]:
    rows = []
    for contact in contacts or []:
        if isinstance(contact, dict):
            name = str(contact.get("name") or "").strip()
            number = str(contact.get("number") or contact.get("phone")
                         or "").strip()
        elif isinstance(contact, (list, tuple)) and len(contact) >= 2:
            name, number = str(contact[0]).strip(), str(contact[1]).strip()
        else:
            continue
        if name or number:
            rows.append({"name": name, "number": number})
    return rows


def _vcard_escape(value: str) -> str:
    return (value.replace("\\", "\\\\").replace(";", "\\;")
            .replace(",", "\\,").replace("\n", "\\n"))


def export_contacts_vcard(contacts: Iterable[Any],
                          out_path: Path | str | None = None):
    """vCard 3.0 text for contacts; writes + returns Path if asked."""
    cards = []
    for row in _contact_rows(contacts):
        name = row["name"] or row["number"]
        cards.append(
            "BEGIN:VCARD\r\nVERSION:3.0\r\n"
            f"FN:{_vcard_escape(name)}\r\n"
            f"N:{_vcard_escape(name)};;;;\r\n"
            f"TEL;TYPE=CELL:{_vcard_escape(row['number'])}\r\n"
            "END:VCARD\r\n")
    text = "".join(cards)
    if out_path is None:
        return text
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8", newline="")
    return out


def export_contacts_csv(contacts: Iterable[Any],
                        out_path: Path | str | None = None):
    """CSV text (``name,number``) for contacts; Path if ``out_path``."""
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow(["name", "number"])
    for row in _contact_rows(contacts):
        writer.writerow([row["name"], row["number"]])
    text = buffer.getvalue()
    if out_path is None:
        return text
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8", newline="")
    return out
