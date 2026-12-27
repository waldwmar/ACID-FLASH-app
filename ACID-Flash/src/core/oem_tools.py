"""Katalog oficiálních nástrojů výrobců (Samsung, Sony, Motorola, Huawei,
OnePlus/OPPO/realme).

Proprietární nástroje se k ACID FLASH nepřibalují. Modul umí:
* vypsat katalog (data/oem_tools.json),
* detekovat nainstalovaný nástroj na Windows (injektovatelný filesystem),
* sestavit plán získání (winget příkaz / oficiální stránka ke stažení /
  pouhý odkaz) včetně požadavku na ověření podpisu/hashe,
* sestavit spouštěcí příkaz pro detekovanou instalaci.

Nic sám nestahuje, neinstaluje ani nespouští – to dělá UI až po potvrzení
uživatele (vzor: driver_installer). Nástroje, které výrobce veřejně
nedistribuuje (Samsung Odin, OnePlus MSM), jsou v katalogu jen jako
vysvětlení s oficiální alternativou; plán pro ně stažení odmítne.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

DATA_PATH = Path(__file__).resolve().parent / "data" / "oem_tools.json"

ACQUISITIONS = {"winget", "download", "store", "link", "not-public"}


class OemToolsError(RuntimeError):
    pass


@dataclass(frozen=True)
class OemTool:
    key: str
    name: str
    vendor: str
    platforms: tuple[str, ...]
    summary: str
    capabilities: tuple[str, ...]
    official_url: str
    acquisition: str               # winget | download | store | link | not-public
    winget_id: str = ""
    download_url: str = ""
    install_paths_windows: tuple[str, ...] = ()
    launch_args: tuple[str, ...] = ()
    license: str = ""
    publisher: str = ""
    sha256: str = ""
    sha256_note: str = ""
    caveats: tuple[str, ...] = ()

    @property
    def is_public(self) -> bool:
        return self.acquisition != "not-public"


@dataclass(frozen=True)
class Detection:
    tool: OemTool
    installed: bool
    path: str = ""


@dataclass(frozen=True)
class AcquisitionPlan:
    tool: OemTool
    kind: str                      # winget | download | link
    command: tuple[str, ...] = ()  # winget příkaz, jinak prázdné
    url: str = ""                  # oficiální stránka / přímý odkaz
    verify: tuple[str, ...] = ()   # kroky ověření před spuštěním
    notes: tuple[str, ...] = ()


def _tool_from_dict(raw: dict) -> OemTool:
    acquisition = str(raw.get("acquisition", "link"))
    if acquisition not in ACQUISITIONS:
        raise OemToolsError(
            f"Nástroj {raw.get('key')!r}: neznámý způsob získání {acquisition!r}.")
    url = str(raw.get("official_url", ""))
    if not url.startswith("https://"):
        raise OemToolsError(
            f"Nástroj {raw.get('key')!r}: oficiální URL musí být HTTPS.")
    return OemTool(
        key=str(raw["key"]), name=str(raw["name"]),
        vendor=str(raw.get("vendor", "")),
        platforms=tuple(raw.get("platforms", ())),
        summary=str(raw.get("summary", "")),
        capabilities=tuple(raw.get("capabilities", ())),
        official_url=url, acquisition=acquisition,
        winget_id=str(raw.get("winget_id", "")),
        download_url=str(raw.get("download_url", "")),
        install_paths_windows=tuple(raw.get("install_paths_windows", ())),
        launch_args=tuple(raw.get("launch_args", ())),
        license=str(raw.get("license", "")),
        publisher=str(raw.get("publisher", "")),
        sha256=str(raw.get("sha256", "")).casefold(),
        sha256_note=str(raw.get("sha256_note", "")),
        caveats=tuple(raw.get("caveats", ())))


def load_catalog(path: str | Path | None = None) -> tuple[OemTool, ...]:
    source = Path(path) if path else DATA_PATH
    try:
        data = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise OemToolsError(f"Katalog OEM nástrojů nelze načíst: {exc}") from exc
    tools = tuple(_tool_from_dict(raw) for raw in data.get("tools", ()))
    keys = [t.key for t in tools]
    if len(keys) != len(set(keys)):
        raise OemToolsError("Katalog OEM nástrojů obsahuje duplicitní klíče.")
    return tools


class OemToolsCatalog:
    def __init__(self, tools: Iterable[OemTool] | None = None,
                 environ: dict[str, str] | None = None):
        self.tools = tuple(tools) if tools is not None else load_catalog()
        self.environ = dict(os.environ if environ is None else environ)

    def list(self, vendor: str = "") -> tuple[OemTool, ...]:
        if not vendor:
            return self.tools
        needle = vendor.casefold()
        return tuple(t for t in self.tools
                     if needle in t.vendor.casefold()
                     or needle in t.name.casefold())

    def get(self, key: str) -> OemTool:
        for tool in self.tools:
            if tool.key == key:
                return tool
        raise OemToolsError(f"Neznámý OEM nástroj: {key!r}")

    # detekce ---------------------------------------------------------------
    def expand_path(self, template: str) -> str:
        def repl(match: re.Match) -> str:
            return self.environ.get(match.group(1), match.group(0))
        return re.sub(r"%([^%]+)%", repl, template)

    def detect(self, tool: OemTool,
               exists: Callable[[str], bool] | None = None) -> Detection:
        """Hledá instalaci na známých Windows cestách. ``exists`` je
        injektovatelný pro testy; výchozí je Path.is_file."""
        check = exists or (lambda p: Path(p).is_file())
        for template in tool.install_paths_windows:
            expanded = self.expand_path(template)
            if "%" not in expanded and check(expanded):
                return Detection(tool=tool, installed=True, path=expanded)
        return Detection(tool=tool, installed=False)

    def detect_all(self, exists: Callable[[str], bool] | None = None
                   ) -> tuple[Detection, ...]:
        return tuple(self.detect(t, exists=exists) for t in self.tools)

    # získání -----------------------------------------------------------------
    def acquisition_plan(self, tool: OemTool) -> AcquisitionPlan:
        """Plán získání nástroje z oficiálního zdroje. Nic nestahuje."""
        if tool.acquisition == "not-public":
            raise OemToolsError(
                f"{tool.name} výrobce veřejně nedistribuuje, takže ho "
                "ACID FLASH nestáhne. " + tool.summary)
        verify = []
        if tool.publisher:
            verify.append(
                f"Ověř Authenticode podpis vydavatele: {tool.publisher}.")
        if tool.sha256:
            verify.append(
                f"Ověř SHA-256 instalátoru: {tool.sha256} "
                "(platí pro verzi uvedenou v poznámce; u novější verze "
                "porovnej s hodnotou na stránce výrobce).")
        elif tool.sha256_note:
            verify.append(tool.sha256_note)
        if tool.acquisition == "winget" and tool.winget_id:
            return AcquisitionPlan(
                tool=tool, kind="winget",
                command=("winget", "install", "-e", "--id", tool.winget_id,
                         "--accept-package-agreements",
                         "--accept-source-agreements"),
                url=tool.official_url, verify=tuple(verify),
                notes=("winget sám ověří hash balíčku z manifestu.",
                       *tool.caveats))
        if tool.acquisition == "download":
            return AcquisitionPlan(
                tool=tool, kind="download",
                url=tool.download_url or tool.official_url,
                verify=tuple(verify),
                notes=("Stáhni instalátor jen z oficiální stránky výrobce "
                       "a před spuštěním ověř podpis/hash.",
                       *tool.caveats))
        return AcquisitionPlan(
            tool=tool, kind="link", url=tool.official_url,
            verify=tuple(verify), notes=tool.caveats)

    # spuštění ------------------------------------------------------------------
    def launch_command(self, detection: Detection) -> tuple[str, ...]:
        if not detection.installed or not detection.path:
            raise OemToolsError(
                f"{detection.tool.name} není nainstalovaný – nejdřív ho "
                "získej z oficiálního zdroje.")
        return (detection.path, *detection.tool.launch_args)


# pohodlné funkce na úrovni modulu -------------------------------------------
_default: OemToolsCatalog | None = None


def _catalog() -> OemToolsCatalog:
    global _default
    if _default is None:
        _default = OemToolsCatalog()
    return _default


def list_tools(vendor: str = "") -> tuple[OemTool, ...]:
    return _catalog().list(vendor)


def get_tool(key: str) -> OemTool:
    return _catalog().get(key)


def detect_tool(key: str, exists: Callable[[str], bool] | None = None) -> Detection:
    catalog = _catalog()
    return catalog.detect(catalog.get(key), exists=exists)


def download_plan(key: str) -> AcquisitionPlan:
    catalog = _catalog()
    return catalog.acquisition_plan(catalog.get(key))


def launch_command(key: str, exists: Callable[[str], bool] | None = None
                   ) -> tuple[str, ...]:
    catalog = _catalog()
    return catalog.launch_command(
        catalog.detect(catalog.get(key), exists=exists))
