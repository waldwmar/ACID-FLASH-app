"""Offline catalogue for the retro / feature-phone branch.

Data files live in ``src/core/data/`` and are generated separately:

- ``retro_models.json.gz``  ``{"version": 1, "models": [{brand, model, type,
  year, platform, display, java, connector, battery, bands,
  firmware_latest, firmware_format, firmware_tool, risks, links}, ...]}``
- ``retro_codes.json``      ``{"version": 1, "codes": [{brand, platforms,
  code, title, function, category, risk, data_loss, lock_effect, policy,
  confidence, sources}, ...]}``
- ``retro_catalogs.json``   ``{"version": 1, "tools": [], "firmware_sources":
  [], "content_sources": [], "cables_drivers": [], "custom_mods": [],
  "guides": [], "other_os": []}``
- ``retro.meta.json``       ``{"counts": {...}, "sha256": {...}, ...}``

Everything is read lazily and defensively: a missing or corrupt file yields
empty lists, never an exception, so the UI can show the branch (with an
"offline data not bundled" note) even before the data files land.

Policy enforcement happens here, at load time, regardless of what the data
file contains: a dial/service code is dropped unless its ``lock_effect`` is
one of :data:`ALLOWED_LOCK_EFFECTS` and its ``policy`` is one of
:data:`ALLOWED_POLICIES`.  In particular anything that would *generate* an
unlock code (``lock_effect == "generates_unlock_code"`` or similar) can
never reach the UI through this catalogue.
"""
from __future__ import annotations

import copy
import gzip
import json
import unicodedata
from pathlib import Path
from typing import Any, Iterable

_DATA_DIR = Path(__file__).resolve().parent / "data"

MODELS_FILE = "retro_models.json.gz"
CODES_FILE = "retro_codes.json"
CATALOGS_FILE = "retro_catalogs.json"
META_FILE = "retro.meta.json"

#: Lock-related effects a catalogued code may have.  ``official_code_entry``
#: means the code only opens the phone's own official entry prompt for a
#: code the user already legitimately has; it never computes one.
ALLOWED_LOCK_EFFECTS = frozenset({
    "none",
    "shows_status",
    "official_code_entry",
    "factory_reset",
})

#: Editorial policies a catalogued code may carry.
ALLOWED_POLICIES = frozenset({
    "allow",
    "allow_with_warning",
    "warning_only",
})

#: Sections of ``retro_catalogs.json`` exposed by this module.
CATALOG_SECTIONS = (
    "tools",
    "firmware_sources",
    "content_sources",
    "cables_drivers",
    "custom_mods",
    "guides",
    "other_os",
)

#: Risk labels (English + Czech spellings) mapped to an ordinal level.
RISK_LEVELS = {
    "": 0,
    "none": 0, "žádné": 0, "zadne": 0, "info": 0,
    "low": 1, "nízké": 1, "nizke": 1, "nízká": 1,
    "medium": 2, "moderate": 2, "střední": 2, "stredni": 2,
    "high": 3, "vysoké": 3, "vysoke": 3, "vysoká": 3,
    "critical": 4, "kritické": 4, "kriticke": 4, "extreme": 4,
}


def _fold(value: Any) -> str:
    """Case- and diacritics-insensitive normalisation for searching."""
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return " ".join(text.casefold().split())


def risk_level(risk: Any) -> int:
    """Ordinal level for a risk value given as int, digit string or label."""
    if isinstance(risk, bool):
        return int(risk)
    if isinstance(risk, (int, float)):
        return int(risk)
    text = _fold(risk)
    if text.isdigit():
        return int(text)
    return RISK_LEVELS.get(text, 2)  # unknown label: treat as medium


def code_is_allowed(entry: Any) -> bool:
    """True when a raw code entry passes the lock/policy gate."""
    if not isinstance(entry, dict):
        return False
    lock_effect = str(entry.get("lock_effect") or "").strip().casefold()
    policy = str(entry.get("policy") or "").strip().casefold()
    return lock_effect in ALLOWED_LOCK_EFFECTS and policy in ALLOWED_POLICIES


def _as_list(value: Any) -> list[dict]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


class RetroCatalog:
    """Lazy, read-only view over the bundled retro data files.

    ``data_dir`` is injectable for tests; by default the bundled
    ``src/core/data/`` directory is used.  All accessors return fresh
    copies (list of dicts, JSON-shaped) so callers cannot mutate the cache.
    """

    def __init__(self, data_dir: Path | str | None = None) -> None:
        self._data_dir = Path(data_dir) if data_dir else _DATA_DIR
        self._models: list[dict] | None = None
        self._codes: list[dict] | None = None
        self._catalogs: dict[str, list[dict]] | None = None
        self._meta: dict | None = None
        #: Codes dropped by the policy gate at load time (for diagnostics).
        self.dropped_codes = 0

    # -- loading ---------------------------------------------------------
    def _read_json(self, name: str) -> dict:
        path = self._data_dir / name
        try:
            if name.endswith(".gz"):
                with gzip.open(path, "rt", encoding="utf-8") as stream:
                    payload = json.load(stream)
            else:
                payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return payload if isinstance(payload, dict) else {}

    def reload(self) -> None:
        """Drop all caches; files are re-read on next access."""
        self._models = self._codes = self._catalogs = self._meta = None
        self.dropped_codes = 0

    @property
    def data_dir(self) -> Path:
        return self._data_dir

    def available(self) -> bool:
        """True when at least the models file is present and non-empty."""
        return bool(self.models())

    # -- models ----------------------------------------------------------
    def models(self) -> list[dict]:
        if self._models is None:
            payload = self._read_json(MODELS_FILE)
            # Tolerate a bare list payload as well as {"models": [...]}.
            raw = payload.get("models") if payload else None
            self._models = _as_list(raw)
        return copy.deepcopy(self._models)

    def search_models(self, query: str = "", brand: str = "",
                      platform: str = "") -> list[dict]:
        """Substring search over brand/model/platform/type/display.

        ``brand`` and ``platform`` are additional substring filters.
        Matching is case- and diacritics-insensitive; every whitespace
        separated word of ``query`` must match somewhere.
        """
        words = _fold(query).split()
        brand_f, platform_f = _fold(brand), _fold(platform)
        result = []
        for item in self.models():
            if brand_f and brand_f not in _fold(item.get("brand")):
                continue
            if platform_f and platform_f not in _fold(item.get("platform")):
                continue
            haystack = _fold(" ".join(str(item.get(key) or "") for key in (
                "brand", "model", "type", "platform", "display",
                "connector", "firmware_format", "firmware_tool", "year",
            )))
            if all(word in haystack for word in words):
                result.append(item)
        return result

    def brands(self) -> list[str]:
        return sorted({str(m.get("brand")).strip() for m in self.models()
                       if str(m.get("brand") or "").strip()},
                      key=str.casefold)

    def platforms(self) -> list[str]:
        return sorted({str(m.get("platform")).strip() for m in self.models()
                       if str(m.get("platform") or "").strip()},
                      key=str.casefold)

    # -- codes -----------------------------------------------------------
    def _load_codes(self) -> list[dict]:
        if self._codes is None:
            raw = _as_list(self._read_json(CODES_FILE).get("codes"))
            self._codes = [entry for entry in raw if code_is_allowed(entry)]
            self.dropped_codes = len(raw) - len(self._codes)
        return self._codes

    def codes(self, brand: str = "", query: str = "",
              max_risk: Any = None, platform: str = "") -> list[dict]:
        """Policy-filtered service/dial codes.

        ``max_risk`` accepts an int level or a label ("low"/"medium"/...);
        codes above it are excluded.  ``platform`` matches against the
        entry's ``platforms`` list (or a plain ``platform`` string).
        """
        brand_f, platform_f = _fold(brand), _fold(platform)
        words = _fold(query).split()
        limit = None if max_risk is None else risk_level(max_risk)
        result = []
        for entry in self._load_codes():
            if brand_f and brand_f not in _fold(entry.get("brand")):
                continue
            if platform_f:
                platforms = entry.get("platforms") or entry.get("platform") or []
                if isinstance(platforms, str):
                    platforms = [platforms]
                if not any(platform_f in _fold(p) for p in platforms):
                    continue
            if limit is not None and risk_level(entry.get("risk")) > limit:
                continue
            haystack = _fold(" ".join(str(entry.get(key) or "") for key in (
                "brand", "code", "title", "function", "category",
            )))
            if all(word in haystack for word in words):
                result.append(copy.deepcopy(entry))
        return result

    # -- catalogue sections ----------------------------------------------
    def _load_catalogs(self) -> dict[str, list[dict]]:
        if self._catalogs is None:
            payload = self._read_json(CATALOGS_FILE)
            self._catalogs = {section: _as_list(payload.get(section))
                              for section in CATALOG_SECTIONS}
        return self._catalogs

    def _section(self, name: str) -> list[dict]:
        return copy.deepcopy(self._load_catalogs().get(name, []))

    def tools(self) -> list[dict]:
        return self._section("tools")

    def firmware_sources(self) -> list[dict]:
        return self._section("firmware_sources")

    def content_sources(self) -> list[dict]:
        return self._section("content_sources")

    def cables_drivers(self) -> list[dict]:
        return self._section("cables_drivers")

    def custom_mods(self) -> list[dict]:
        return self._section("custom_mods")

    def other_os(self) -> list[dict]:
        return self._section("other_os")

    def guides(self, platform: str = "") -> list[dict]:
        """Guides, optionally filtered by a platform/brand substring.

        The filter checks the usual ``platform``/``platforms``/``brand``/
        ``title`` fields so either data shape works.
        """
        items = self._section("guides")
        needle = _fold(platform)
        if not needle:
            return items
        result = []
        for item in items:
            fields: list[Any] = [item.get("platform"), item.get("brand"),
                                 item.get("title")]
            platforms = item.get("platforms")
            if isinstance(platforms, Iterable) and not isinstance(platforms, str):
                fields.extend(platforms)
            elif platforms:
                fields.append(platforms)
            if any(needle in _fold(field) for field in fields if field):
                result.append(item)
        return result

    # -- meta / stats ------------------------------------------------------
    def meta(self) -> dict:
        if self._meta is None:
            self._meta = self._read_json(META_FILE)
        return copy.deepcopy(self._meta)

    def stats(self) -> dict:
        """Counts of everything actually loaded, plus bundled meta counts."""
        catalogs = self._load_catalogs()
        stats = {
            "models": len(self.models()),
            "codes": len(self._load_codes()),
            "codes_dropped_by_policy": self.dropped_codes,
            "brands": len(self.brands()),
            "platforms": len(self.platforms()),
        }
        for section in CATALOG_SECTIONS:
            stats[section] = len(catalogs.get(section, []))
        meta = self.meta()
        if isinstance(meta.get("counts"), dict):
            stats["meta_counts"] = dict(meta["counts"])
        return stats
