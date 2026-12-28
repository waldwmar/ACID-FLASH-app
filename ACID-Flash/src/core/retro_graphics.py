"""Offline retro-phone graphics catalogue for the UI.

Reads ``src/core/data/retro_graphics/manifest.json`` produced by
``scripts/build_retro_graphics.py`` (own Pillow drawings only – phone
illustrations by brand/platform/form factor, animated button sequences
for service/boot modes, cable/connector schematics, platform icons).

Everything is defensive: a missing/corrupt manifest or missing image
files yield empty lists / ``None``, never an exception, so the Retro
page keeps working without the graphics bundle.

Policy: sequences only show service menus, lock *status*, factory
resets (with warnings) and boot modes.  Nothing here generates or
computes an unlock code; :data:`ALLOWED_SEQUENCE_POLICIES` is enforced
at load time regardless of what the manifest contains.
"""
from __future__ import annotations

import copy
import json
import unicodedata
from pathlib import Path
from typing import Any, Optional

_DATA_DIR = Path(__file__).resolve().parent / "data"
GRAPHICS_DIRNAME = "retro_graphics"
MANIFEST_NAME = "manifest.json"

#: Sequence policies allowed to reach the UI.
ALLOWED_SEQUENCE_POLICIES = frozenset({
    "service_menu",
    "shows_status",
    "factory_reset",
    "boot_mode",
})

#: Graphic kinds stored in the manifest (sequences live separately).
GRAPHIC_KINDS = ("phone", "diagram", "icon")

GENERIC_PHONE_ID = "generic_retro"

# Brand spellings seen in catalogues -> brand used in the manifest.
_BRAND_ALIASES = {
    "sony ericsson": "sony ericsson", "se": "sony ericsson",
    "semc": "sony ericsson", "sony": "sony ericsson",
    "nokia": "nokia", "motorola": "motorola", "moto": "motorola",
    "samsung": "samsung", "siemens": "siemens",
    "benq-siemens": "siemens", "benq siemens": "siemens",
    "lg": "",  # no dedicated LG drawing "alcatel": "", "tcl": "", "huawei": "", "zte": "",
    "philips": "", "sharp": "", "sagem": "", "nec": "",
}

# Form-factor spellings (Czech + English, diacritics folded) -> form tag.
_FORM_ALIASES = (
    ("communicator", ("communicator", "qwerty")),
    ("touch", ("touch", "dotyk", "touchscreen")),
    ("flip", ("flip", "vecko", "clamshell", "oteviraci")),
    ("slider", ("slider", "vysouvaci", "vysuvny", "slide")),
    ("candybar", ("candybar", "klasicky", "bar", "feature", "monoblok")),
)

# Model-name hints that beat generic brand/platform matching.
_MODEL_HINTS = (
    (("5800", "5530", "5230", "x6", "n97"), "nokia_touch_symbian"),
    (("9300", "9500", "e90", "e61", "e71", "e72"), "nokia_communicator"),
    (("razr", "v3", "krzr"), "motorola_razr_flip"),
    (("w580", "w595", "w760", "w910", "walkman"),
     "sony_ericsson_walkman_slider"),
)

_manifest_cache: dict[tuple[str, int], dict] = {}


def _fold(value: Any) -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return " ".join(text.casefold().split())


def graphics_dir(data_dir: str | Path | None = None) -> Path:
    """Directory holding the graphics; ``data_dir`` is injectable for tests.

    ``data_dir`` may point either at ``src/core/data`` (the usual case)
    or directly at the ``retro_graphics`` directory.
    """
    if data_dir is None:
        return _DATA_DIR / GRAPHICS_DIRNAME
    path = Path(data_dir)
    if path.name == GRAPHICS_DIRNAME:
        return path
    return path / GRAPHICS_DIRNAME


def manifest_path(data_dir: str | Path | None = None) -> Path:
    return graphics_dir(data_dir) / MANIFEST_NAME


def load_manifest(data_dir: str | Path | None = None) -> dict:
    """Parsed manifest dict; empty dict when missing/corrupt."""
    path = manifest_path(data_dir)
    try:
        stamp = path.stat().st_mtime_ns
    except OSError:
        return {}
    key = (str(path), stamp)
    cached = _manifest_cache.get(key)
    if cached is not None:
        return copy.deepcopy(cached)
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(manifest, dict):
        return {}
    _manifest_cache.clear()
    _manifest_cache[key] = manifest
    return copy.deepcopy(manifest)


def _with_path(entry: dict, directory: Path, file_key: str = "file") -> dict:
    result = copy.deepcopy(entry)
    name = str(entry.get(file_key) or "")
    result["path"] = directory / name if name else None
    return result


def _existing(entry: dict) -> bool:
    path = entry.get("path")
    return bool(path) and Path(path).is_file()


def list_graphics(kind: str = "",
                  data_dir: str | Path | None = None) -> list[dict]:
    """Graphics entries (phones/diagrams/icons, or sequence GIFs).

    ``kind`` filters by ``phone`` / ``diagram`` / ``icon`` /
    ``sequence``; empty means everything.  Each entry gains a ``path``
    (:class:`pathlib.Path`); entries whose file is missing are dropped.
    """
    manifest = load_manifest(data_dir)
    directory = graphics_dir(data_dir)
    wanted = _fold(kind)
    entries: list[dict] = []
    if wanted in ("", "sequence", "sequences"):
        for seq in manifest.get("sequences") or []:
            if not isinstance(seq, dict) or not _sequence_allowed(seq):
                continue
            gif = seq.get("gif") if isinstance(seq.get("gif"), dict) else {}
            entry = dict(gif)
            entry.update(id=seq.get("id", ""), kind="sequence",
                         title=seq.get("title", ""),
                         description=seq.get("intro", ""),
                         brand=seq.get("brand", ""),
                         platforms=[seq.get("platform", "")],
                         risk=seq.get("risk"), policy=seq.get("policy"),
                         code=seq.get("code", ""))
            entries.append(_with_path(entry, directory))
    if wanted != "sequence" and wanted != "sequences":
        for item in manifest.get("graphics") or []:
            if not isinstance(item, dict):
                continue
            if wanted and _fold(item.get("kind")) != wanted:
                continue
            entries.append(_with_path(item, directory))
    return [entry for entry in entries if _existing(entry)]


def _sequence_allowed(seq: dict) -> bool:
    return _fold(seq.get("policy")) in ALLOWED_SEQUENCE_POLICIES


def list_sequences(data_dir: str | Path | None = None) -> list[dict]:
    """All allowed button sequences with GIF/step paths resolved."""
    manifest = load_manifest(data_dir)
    directory = graphics_dir(data_dir)
    result = []
    for seq in manifest.get("sequences") or []:
        if not isinstance(seq, dict) or not _sequence_allowed(seq):
            continue
        result.append(_resolve_sequence(seq, directory))
    return [seq for seq in result if seq["gif_path"] is not None]


def _resolve_sequence(seq: dict, directory: Path) -> dict:
    result = copy.deepcopy(seq)
    gif = seq.get("gif") if isinstance(seq.get("gif"), dict) else {}
    gif_name = str(gif.get("file") or "")
    gif_path = directory / gif_name if gif_name else None
    result["gif_path"] = gif_path if gif_path and gif_path.is_file() else None
    steps = []
    for step in seq.get("steps") or []:
        if not isinstance(step, dict):
            continue
        resolved = copy.deepcopy(step)
        name = str(step.get("file") or "")
        path = directory / name if name else None
        resolved["path"] = path if path and path.is_file() else None
        steps.append(resolved)
    result["steps"] = steps
    return result


def sequence(name: str,
             data_dir: str | Path | None = None) -> Optional[dict]:
    """One sequence by id (or title substring); ``None`` when unknown.

    The returned dict carries ``gif_path`` and ``steps`` (each step with
    ``n``, ``keys``, ``token``, ``label`` and PNG ``path``), plus
    ``risk`` / ``policy`` / ``warning`` for the UI.
    """
    wanted = _fold(name)
    if not wanted:
        return None
    sequences = list_sequences(data_dir)
    for seq in sequences:
        if _fold(seq.get("id")) == wanted:
            return seq
    for seq in sequences:
        if wanted in _fold(seq.get("title")) or wanted in _fold(seq.get("code")):
            return seq
    return None


def _normalise_form(form: str) -> str:
    folded = _fold(form)
    for canonical, aliases in _FORM_ALIASES:
        if any(alias in folded for alias in aliases):
            return canonical
    return ""


def phone_image(brand: str = "", platform: str = "", form: str = "",
                model: str = "",
                data_dir: str | Path | None = None) -> Optional[dict]:
    """Best phone illustration for a catalogue record.

    Scoring: form factor outweighs brand (a Nokia flip shows the flip
    drawing, not a Nokia candybar), platform keywords and model hints
    refine the choice, and the generic retro phone is the fallback.
    Returns the manifest entry with ``path``, or ``None`` when no
    graphics are bundled at all.
    """
    phones = list_graphics("phone", data_dir)
    if not phones:
        return None
    brand_folded = _fold(brand)
    brand_key = _BRAND_ALIASES.get(brand_folded, brand_folded)
    platform_folded = _fold(platform)
    form_key = _normalise_form(form)
    model_folded = _fold(model)
    hint_id = ""
    for needles, phone_id in _MODEL_HINTS:
        if any(needle in model_folded for needle in needles):
            hint_id = phone_id
            break

    def score(entry: dict) -> int:
        total = 0
        if hint_id and entry.get("id") == hint_id:
            total += 90
        forms = [_fold(f) for f in entry.get("forms") or []]
        if form_key and form_key in forms:
            total += 65
        entry_brand = _fold(entry.get("brand"))
        if brand_key and entry_brand == brand_key:
            total += 40
        elif not brand_key and entry_brand:
            total -= 5  # unknown brand: prefer the generic drawing
        haystacks = [_fold(p) for p in entry.get("platforms") or []]
        haystacks += [_fold(t) for t in entry.get("tags") or []]
        tokens = set(platform_folded.replace("/", " ").split())
        tokens |= set(model_folded.replace("/", " ").split())
        matched = {h for h in haystacks
                   if h and (h in tokens
                             or (" " in h and (h in platform_folded
                                               or h in model_folded)))}
        total += min(45, 15 * len(matched))
        # Chipset platforms beat the (often unknown) brand of cheap
        # feature phones, but not an explicit form-factor match.
        if entry.get("id") in ("mtk_feature", "spreadtrum_feature"):
            total += 20 if matched else -10
        if entry.get("id") == GENERIC_PHONE_ID:
            total += 2  # win ties against equally generic drawings
        return total

    best = max(phones, key=score)
    if score(best) <= 0:
        for entry in phones:
            if entry.get("id") == GENERIC_PHONE_ID:
                return entry
        return phones[0]
    return best


def diagram(name: str,
            data_dir: str | Path | None = None) -> Optional[dict]:
    """One cable/connector schematic by id or title/tag substring."""
    wanted = _fold(name)
    if not wanted:
        return None
    diagrams = list_graphics("diagram", data_dir)
    for entry in diagrams:
        if _fold(entry.get("id")) == wanted:
            return entry
    for entry in diagrams:
        haystack = " ".join([_fold(entry.get("title"))]
                            + [_fold(t) for t in entry.get("tags") or []])
        if wanted in haystack:
            return entry
    return None


def icon(platform: str = "",
         data_dir: str | Path | None = None) -> Optional[dict]:
    """Platform icon by platform/brand keyword; ``None`` when unknown."""
    wanted = _fold(platform)
    if not wanted:
        return None
    best, best_score = None, 0
    wanted_tokens = set(wanted.replace("/", " ").split())
    for entry in list_graphics("icon", data_dir):
        haystacks = [_fold(entry.get("id")).replace("_", " "),
                     _fold(entry.get("title"))]
        haystacks += [_fold(p) for p in entry.get("platforms") or []]
        score = 0
        for haystack in haystacks:
            if haystack and (haystack in wanted or wanted in haystack):
                score += 10
            score += len(wanted_tokens
                         & set(haystack.replace("/", " ").split()))
        if score > best_score:
            best, best_score = entry, score
    return best


def graphics_stats(data_dir: str | Path | None = None) -> dict:
    """Counts + total size of the bundled graphics (for UI subtitle)."""
    manifest = load_manifest(data_dir)
    counts = manifest.get("counts") if isinstance(
        manifest.get("counts"), dict) else {}
    return dict(
        phones=int(counts.get("phones") or 0),
        diagrams=int(counts.get("diagrams") or 0),
        icons=int(counts.get("icons") or 0),
        sequences=int(counts.get("sequences") or 0),
        sequence_steps=int(counts.get("sequence_steps") or 0),
        total_bytes=int(manifest.get("total_bytes") or 0),
        available=bool(manifest),
    )
