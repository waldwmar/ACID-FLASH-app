"""Jednotný průvodce všemi záložkami ACID FLASH.

Každá záložka má offline český návod, přímé odkazy na oficiální zdroje,
popis katalogu/modulů, nastavení a automatizace – ve stejném stylu jako
záložky TWRP/Magisk/OrangeFox. Data jsou v ``data/guide_catalog.json``
(přibalená v aplikaci, fungují offline).
"""
from __future__ import annotations

import json
from pathlib import Path

DATA_PATH = Path(__file__).resolve().parent / "data" / "guide_catalog.json"
REQUIRED_FIELDS = ("description", "steps", "concepts", "troubleshooting",
                   "links", "catalog", "settings", "automation")


class GuideCenterError(RuntimeError):
    pass


def load_catalog(path: Path | None = None) -> dict:
    target = path or DATA_PATH
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise GuideCenterError(f"Katalog návodů nelze načíst: {exc}") from exc
    if not isinstance(data.get("guides"), dict) or not data["guides"]:
        raise GuideCenterError("Katalog návodů je prázdný.")
    return data


def guide_for(catalog: dict, section: str) -> dict:
    guide = catalog.get("guides", {}).get(section)
    if not guide:
        raise GuideCenterError(f"Pro záložku {section} chybí návod.")
    return guide


def validate_catalog(catalog: dict, sections) -> list[str]:
    """Vrať seznam problémů: chybějící záložky a prázdná pole."""
    problems = []
    guides = catalog.get("guides", {})
    for section in sections:
        guide = guides.get(section)
        if guide is None:
            problems.append(f"chybí návod: {section}")
            continue
        for field_name in REQUIRED_FIELDS:
            value = guide.get(field_name)
            if not value:
                problems.append(f"{section}: prázdné pole {field_name}")
        for link in guide.get("links", []):
            if not str(link.get("url", "")).startswith("https://"):
                problems.append(f"{section}: odkaz není https: {link}")
    return problems


def guide_text(guide: dict, section: str) -> str:
    lines = [section, "", guide["description"], "", "Postup krok za krokem:"]
    lines += [f"{i}. {step}" for i, step in enumerate(guide["steps"], 1)]
    lines += ["", "Pojmy a vysvětlivky:", guide["concepts"], "",
              "Řešení problémů:", guide["troubleshooting"], "",
              "Moduly a katalog:", guide["catalog"], "",
              "Nastavení:", guide["settings"], "",
              "Automatizace:", guide["automation"], "",
              "Oficiální odkazy:"]
    lines += [f"- {link['label']}: {link['url']}" for link in guide["links"]]
    return "\n".join(lines)
