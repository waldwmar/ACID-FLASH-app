"""MediaTek BROM / Preloader (SP Flash Tool protokol) – bezpečný rozsah.

Umí:
* detekci MTK BROM/Preloader zařízení (VID 0x0E8D),
* BROM handshake a čtení základních informací (diagnostika),
* parsování scatter souboru (MTxxxx_Android_scatter.txt) a sestavení
  plánu „Download Only“ – nikdy Format All, nikdy mazání NVRAM/NVDATA,
  preloader a userdata jen na výslovné přání.

Neumí a záměrně nedělá:
* Format All / Format All + Download (ničí IMEI/kalibrace),
* obcházení SLA/DAA autorizace výrobce – pokud zařízení vyžaduje
  podepsaný Download Agent / auth soubor, musí ho dodat uživatel
  z oficiálního firmware balíčku; modul žádný DA nepřibaluje.

Samotný zápis přes DA protokol není implementovaný: bez ověření na
reálném zařízení by byl nebezpečný. Modul připraví ověřený plán, který
může UI předat oficiálnímu SP Flash Tool, případně budoucí implementaci
zápisu. Transport je injektovatelný pro mock testy.
"""
from __future__ import annotations

import re
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, Sequence

MEDIATEK_VID = 0x0E8D
BROM_PIDS = {0x0003}                 # MTK USB Port (BROM)
PRELOADER_PIDS = {0x2000, 0x2001}    # MTK Preloader USB VCOM

# BROM handshake: host posílá, zařízení odpovídá bitovou negací
HANDSHAKE = ((0xA0, 0x5F), (0x0A, 0xF5), (0x50, 0xAF), (0x05, 0xFA))

# BROM příkazy (veřejně popsané)
CMD_GET_HW_CODE = 0xFD
CMD_GET_HW_SW_VER = 0xFC
CMD_GET_TARGET_CONFIG = 0xD8
CMD_SEND_DA = 0xD7
CMD_JUMP_DA = 0xD5

PROTECTED_PARTITIONS = {"nvram", "nvdata", "nvcfg", "protect1", "protect2",
                        "seccfg", "otp", "frp", "persistent"}
RISKY_PARTITIONS = {"preloader", "userdata", "metadata"}


class SpFlashError(RuntimeError):
    pass


class Transport(Protocol):
    def write(self, data: bytes) -> int: ...
    def read(self, size: int) -> bytes: ...


def is_mtk_device(vid: int | None, pid: int | None, name: str = "") -> str:
    """Vrací 'brom', 'preloader', nebo ''."""
    if vid == MEDIATEK_VID:
        if pid in BROM_PIDS:
            return "brom"
        if pid in PRELOADER_PIDS:
            return "preloader"
    lowered = (name or "").casefold()
    if "mediatek" in lowered or "mtk" in lowered:
        if "preloader" in lowered:
            return "preloader"
        if "brom" in lowered or "usb port" in lowered:
            return "brom"
    return ""


# --- scatter -----------------------------------------------------------------
@dataclass(frozen=True)
class ScatterPartition:
    index: str
    name: str
    file_name: str
    is_download: bool
    type: str
    linear_start_addr: int
    physical_start_addr: int
    partition_size: int
    region: str
    operation_type: str = ""
    storage: str = ""


@dataclass(frozen=True)
class ScatterFile:
    platform: str
    project: str
    storage: str
    partitions: tuple[ScatterPartition, ...]
    config_version: str = ""

    def partition(self, name: str) -> ScatterPartition | None:
        for part in self.partitions:
            if part.name.casefold() == name.casefold():
                return part
        return None


def _parse_int(value: str) -> int:
    value = value.strip().strip("'\"")
    if not value or value.upper() == "NONE":
        return 0
    return int(value, 0)


def _parse_bool(value: str) -> bool:
    return value.strip().casefold() in ("true", "yes", "1")


def parse_scatter(text: str) -> ScatterFile:
    """Parsuje YAML-podobný scatter bez závislosti na PyYAML."""
    general: dict[str, str] = {}
    partitions: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    in_general = False
    for raw_line in text.splitlines():
        line = raw_line.split("#", 1)[0].rstrip()
        if not line.strip():
            continue
        stripped = line.strip()
        if stripped.startswith("- "):
            stripped = stripped[2:].strip()
            current = {}
            partitions.append(current)
            in_general = False
            if not stripped:
                continue
        if ":" not in stripped:
            continue
        key, _, value = stripped.partition(":")
        key, value = key.strip(), value.strip()
        if key == "general" and not value:
            in_general = True
            current = None
            continue
        if key == "partition_index" and current is None:
            current = {}
            partitions.append(current)
            in_general = False
        if in_general:
            general[key] = value
        elif current is not None:
            current[key] = value
    if not partitions:
        raise SpFlashError(
            "Scatter soubor neobsahuje žádné oddíly – není to platný "
            "MTxxxx_Android_scatter.txt?")
    parsed = []
    for raw in partitions:
        name = raw.get("partition_name", "").strip()
        if not name:
            continue
        parsed.append(ScatterPartition(
            index=raw.get("partition_index", ""),
            name=name,
            file_name=raw.get("file_name", "NONE").strip(),
            is_download=_parse_bool(raw.get("is_download", "false")),
            type=raw.get("type", ""),
            linear_start_addr=_parse_int(raw.get("linear_start_addr", "0")),
            physical_start_addr=_parse_int(raw.get("physical_start_addr", "0")),
            partition_size=_parse_int(raw.get("partition_size", "0")),
            region=raw.get("region", ""),
            operation_type=raw.get("operation_type", ""),
            storage=raw.get("storage", "")))
    if not parsed:
        raise SpFlashError("Scatter soubor neobsahuje pojmenované oddíly.")
    return ScatterFile(
        platform=general.get("platform", ""),
        project=general.get("project", ""),
        storage=general.get("storage", ""),
        partitions=tuple(parsed),
        config_version=general.get("config_version", ""))


def load_scatter(path: str | Path) -> ScatterFile:
    path = Path(path).expanduser()
    if not path.is_file():
        raise SpFlashError(f"Scatter soubor neexistuje: {path}")
    return parse_scatter(path.read_text(encoding="utf-8", errors="replace"))


# --- plán Download Only ---------------------------------------------------------
@dataclass
class PlanItem:
    partition: ScatterPartition
    file_path: Path
    file_size: int


@dataclass
class DownloadOnlyPlan:
    scatter: ScatterFile
    items: tuple[PlanItem, ...]
    skipped: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    mode: str = "Download Only"

    @property
    def total_bytes(self) -> int:
        return sum(i.file_size for i in self.items)


def build_download_only_plan(scatter: ScatterFile, firmware_dir: str | Path,
                             include_preloader: bool = False,
                             include_userdata: bool = False,
                             only: Sequence[str] = ()) -> DownloadOnlyPlan:
    """Sestaví a validuje plán Download Only. Nic nezapisuje do zařízení.

    Chráněné oddíly (nvram/nvdata/seccfg/frp…) se nikdy nezařazují.
    Preloader a userdata jen na výslovné přání volajícího.
    """
    base = Path(firmware_dir).expanduser()
    if not base.is_dir():
        raise SpFlashError(f"Složka firmware neexistuje: {base}")
    only_set = {name.casefold() for name in only}
    items: list[PlanItem] = []
    skipped: list[str] = []
    warnings: list[str] = []
    ranges: list[tuple[int, int, str]] = []
    for part in scatter.partitions:
        name_cf = part.name.casefold()
        if only_set and name_cf not in only_set:
            skipped.append(f"{part.name}: mimo výběr")
            continue
        if name_cf in PROTECTED_PARTITIONS:
            skipped.append(f"{part.name}: chráněný oddíl – nikdy se nepřepisuje")
            continue
        if not part.is_download or part.file_name.upper() == "NONE":
            skipped.append(f"{part.name}: scatter ho neoznačuje ke stažení")
            continue
        if name_cf == "preloader" and not include_preloader:
            skipped.append("preloader: přeskočen (špatný preloader = brick; "
                           "zařaď jen vědomě)")
            continue
        if name_cf == "userdata" and not include_userdata:
            skipped.append("userdata: přeskočen (zachování dat)")
            continue
        file_path = base / part.file_name
        if not file_path.is_file():
            raise SpFlashError(
                f"Chybí soubor {part.file_name} pro oddíl {part.name} "
                f"ve složce {base}.")
        size = file_path.stat().st_size
        if part.partition_size and size > part.partition_size:
            raise SpFlashError(
                f"{part.file_name} ({size} B) je větší než oddíl "
                f"{part.name} ({part.partition_size} B) – firmware "
                "pravděpodobně patří jinému modelu.")
        start = part.physical_start_addr or part.linear_start_addr
        if part.partition_size:
            for other_start, other_end, other_name in ranges:
                if start < other_end and other_start < start + part.partition_size:
                    raise SpFlashError(
                        f"Oddíly {other_name} a {part.name} se ve scatteru "
                        "překrývají – scatter je poškozený.")
            ranges.append((start, start + part.partition_size, part.name))
        if name_cf in RISKY_PARTITIONS:
            warnings.append(
                f"{part.name} je rizikový oddíl – ověř, že soubor patří "
                "přesnému modelu a verzi.")
        items.append(PlanItem(partition=part, file_path=file_path,
                              file_size=size))
    if not items:
        raise SpFlashError("Plán Download Only je prázdný – není co zapisovat.")
    warnings.append(
        "Režim je vždy Download Only. Format All se nikdy nepoužívá "
        "(mazal by NVRAM/IMEI a kalibrace).")
    return DownloadOnlyPlan(scatter=scatter, items=tuple(items),
                            skipped=tuple(skipped),
                            warnings=tuple(warnings))


def format_all(*_args, **_kwargs):
    """Format All je v ACID FLASH zakázaný – vždy chyba."""
    raise SpFlashError(
        "Format All je zakázaný: maže NVRAM/NVDATA (IMEI, kalibrace) a "
        "může zařízení trvale poškodit. Použij Download Only plán.")


# --- BROM klient (diagnostika) --------------------------------------------------
@dataclass
class BromInfo:
    hw_code: int | None = None
    hw_sub_code: int | None = None
    hw_version: int | None = None
    sw_version: int | None = None
    target_config: int | None = None

    @property
    def secure_boot(self) -> bool | None:
        if self.target_config is None:
            return None
        return bool(self.target_config & 0x1)

    @property
    def sla_enabled(self) -> bool | None:
        if self.target_config is None:
            return None
        return bool(self.target_config & 0x2)


class BromClient:
    """BROM handshake + čtení informací. Zápis přes DA není implementovaný."""

    def __init__(self, transport: Transport):
        self.transport = transport
        self._handshaken = False

    def _read_exact(self, size: int) -> bytes:
        buf = bytearray()
        while len(buf) < size:
            chunk = self.transport.read(size - len(buf))
            if not chunk:
                raise SpFlashError(
                    "MTK zařízení přestalo odpovídat. BROM port je k "
                    "dispozici jen krátce po připojení vypnutého zařízení – "
                    "odpoj, podrž tlačítka dle modelu a připoj znovu.")
            buf += chunk
        return bytes(buf)

    def handshake(self) -> None:
        for send, expect in HANDSHAKE:
            self.transport.write(bytes([send]))
            reply = self._read_exact(1)[0]
            if reply != expect:
                raise SpFlashError(
                    f"BROM handshake selhal: na 0x{send:02X} přišlo "
                    f"0x{reply:02X} místo 0x{expect:02X}. Zařízení možná "
                    "není v BROM režimu, nebo port patří preloaderu.")
        self._handshaken = True

    def _command(self, cmd: int) -> None:
        if not self._handshaken:
            self.handshake()
        self.transport.write(bytes([cmd]))
        echo = self._read_exact(1)[0]
        if echo != cmd:
            raise SpFlashError(
                f"BROM příkaz 0x{cmd:02X} nebyl potvrzen (echo 0x{echo:02X}).")

    def read_info(self) -> BromInfo:
        """HW kód/verze a target config (secure boot / SLA příznaky)."""
        info = BromInfo()
        self._command(CMD_GET_HW_CODE)
        info.hw_code, info.hw_sub_code, info.hw_version, info.sw_version = \
            struct.unpack(">HHHH", self._read_exact(8))
        try:
            self._command(CMD_GET_TARGET_CONFIG)
            (info.target_config,) = struct.unpack(
                ">I", self._read_exact(4))
            # status word následuje u většiny BROMů; přečti, pokud přijde
            status = self.transport.read(2)
            _ = status
        except SpFlashError:
            info.target_config = None
        return info

    def send_da(self, *_args, **_kwargs):
        raise SpFlashError(
            "Zápis přes Download Agent není v této verzi implementovaný "
            "(neověřeno na reálném zařízení). Použij ověřený Download Only "
            "plán v oficiálním SP Flash Tool, nebo zařízení vyžadující "
            "autorizaci předej servisu výrobce.")
