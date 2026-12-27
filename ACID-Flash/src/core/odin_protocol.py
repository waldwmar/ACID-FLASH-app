"""Samsung Odin / Download Mode (LOKE) protokol – vlastní implementace.

Komunikace přes virtuální COM port (Samsung USB CDC), na kterém zařízení
v Download Mode vystupuje. ``pyserial`` není v requirements projektu,
proto je transport injektovatelný (objekt s ``write(bytes)`` a
``read(n) -> bytes``); pokud je pyserial nainstalovaný, použije ho
:func:`open_serial_transport`.

Protokol (veřejně popsaný, mj. open-source Heimdall – MIT – a další
klienti; tento kód je psaný samostatně podle popisu, nic není převzaté):

* handshake: host pošle ``ODIN``, zařízení odpoví ``LOKE``,
* příkazy jsou 1024bajtové struktury (id, subcommand, intData[9],
  charData[128], md5[32], padding), odpověď 8 bajtů (id, ack),
* 0x64 session, 0x65 PIT, 0x66 přenos souboru, 0x67 konec/reboot.

Bezpečnost:
* flash vyžaduje ``confirmed=True`` a předem validovaný plán
  (MD5 v názvu .tar.md5, slot BL/AP/CP/CSC/HOME_CSC, shoda s PIT,
  kontrola binary/SW REV proti zařízení – downgrade se blokuje),
* CSC (wipe) a HOME_CSC (bez wipe) nesmí být v plánu současně a obě
  volby nesou explicitní varování,
* žádný re-partition (zápis PIT) se neprovádí – PIT se jen čte,
* žádný FRP/zámek se neobchází; zařízení samo odmítne nepodepsaný
  nebo starší bootloader.

POZOR: přesné pořadí subpříkazů přenosu souboru je potřeba ověřit na
reálném zařízení v Download Mode (mock testy ověřují tvar paketů a
plánování, ne chování konkrétního bootloaderu).
"""
from __future__ import annotations

import hashlib
import re
import struct
import tarfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Protocol, Sequence

SAMSUNG_VID = 0x04E8
DOWNLOAD_MODE_PIDS = {0x685D, 0x6860, 0x6601, 0x68C3, 0x68EF}

CMD_SESSION = 0x64
CMD_PIT = 0x65
CMD_FILE = 0x66
CMD_END = 0x67

PIT_MAGIC = 0x12349876
PIT_ENTRY_SIZE = 132
PACKET_SIZE = 1024
DEFAULT_PART_SIZE = 128 * 1024          # protokol v1/v2
PART_SIZE_V3 = 1024 * 1024              # protokol v3
SEQUENCE_SIZE = 30 * 1024 * 1024        # max. sekvence na jeden „part“

SLOTS = ("BL", "AP", "CP", "CSC", "HOME_CSC")


class OdinError(RuntimeError):
    pass


class Transport(Protocol):
    def write(self, data: bytes) -> int: ...
    def read(self, size: int) -> bytes: ...


def open_serial_transport(port: str, baudrate: int = 115200):
    """Otevře COM port přes pyserial, pokud je k dispozici."""
    try:
        import serial  # type: ignore
    except ImportError as exc:
        raise OdinError(
            "pyserial není nainstalovaný – nainstaluj ho, nebo předej "
            "vlastní transport (write/read).") from exc
    return serial.Serial(port, baudrate=baudrate, timeout=10,
                         write_timeout=10)


def is_download_mode_device(vid: int | None, pid: int | None,
                            name: str = "") -> bool:
    if vid == SAMSUNG_VID and pid in DOWNLOAD_MODE_PIDS:
        return True
    lowered = (name or "").casefold()
    return "samsung" in lowered and ("download" in lowered or "odin" in lowered)


# --- PIT -------------------------------------------------------------------
@dataclass(frozen=True)
class PitEntry:
    binary_type: int
    device_type: int
    identifier: int
    attributes: int
    update_attributes: int
    block_size_or_offset: int
    block_count: int
    file_offset: int
    file_size: int
    partition_name: str
    flash_filename: str
    fota_filename: str


@dataclass(frozen=True)
class PitFile:
    entries: tuple[PitEntry, ...]
    gang: str = ""
    project: str = ""

    def by_flash_filename(self, filename: str) -> PitEntry | None:
        base = Path(filename).name.casefold()
        for entry in self.entries:
            if entry.flash_filename.casefold() == base:
                return entry
        return None

    def by_partition_name(self, name: str) -> PitEntry | None:
        for entry in self.entries:
            if entry.partition_name.casefold() == name.casefold():
                return entry
        return None


def _cstr(raw: bytes) -> str:
    return raw.split(b"\x00", 1)[0].decode("ascii", "replace").strip()


def parse_pit(data: bytes) -> PitFile:
    """Parsuje PIT (hlavička 28 nebo 32 B + záznamy po 132 B)."""
    if len(data) < 28:
        raise OdinError("PIT je příliš krátký.")
    magic, count = struct.unpack_from("<II", data, 0)
    if magic != PIT_MAGIC:
        raise OdinError(f"Neplatná PIT magic: 0x{magic:08X} (čekám 0x{PIT_MAGIC:08X}).")
    header = None
    for candidate in (28, 32):
        if len(data) >= candidate + count * PIT_ENTRY_SIZE:
            header = candidate
            break
    if header is None:
        raise OdinError(
            f"PIT deklaruje {count} záznamů, ale má jen {len(data)} bajtů.")
    gang = _cstr(data[12:20]) if header >= 20 else ""
    project = _cstr(data[20:28]) if header >= 28 else ""
    entries = []
    offset = header
    for _ in range(count):
        ints = struct.unpack_from("<9I", data, offset)
        entries.append(PitEntry(
            *ints,
            partition_name=_cstr(data[offset + 36:offset + 68]),
            flash_filename=_cstr(data[offset + 68:offset + 100]),
            fota_filename=_cstr(data[offset + 100:offset + 132])))
        offset += PIT_ENTRY_SIZE
    return PitFile(entries=tuple(entries), gang=gang, project=project)


def build_pit(entries: Sequence[PitEntry], gang: str = "", project: str = "") -> bytes:
    """Sestaví PIT (hlavně pro testy/fixtures)."""
    out = bytearray(struct.pack("<III", PIT_MAGIC, len(entries), 0))
    out += gang.encode("ascii")[:8].ljust(8, b"\x00")
    out += project.encode("ascii")[:8].ljust(8, b"\x00")
    assert len(out) == 28
    for e in entries:
        out += struct.pack(
            "<9I", e.binary_type, e.device_type, e.identifier, e.attributes,
            e.update_attributes, e.block_size_or_offset, e.block_count,
            e.file_offset, e.file_size)
        for text in (e.partition_name, e.flash_filename, e.fota_filename):
            out += text.encode("ascii")[:32].ljust(32, b"\x00")
    return bytes(out)


# --- plán flashe -------------------------------------------------------------
@dataclass
class FlashFile:
    slot: str
    path: Path
    members: tuple[str, ...] = ()
    md5_verified: bool = False
    sw_rev: int | None = None
    model_hint: str = ""


@dataclass
class FlashPlan:
    files: tuple[FlashFile, ...]
    warnings: tuple[str, ...] = ()
    pit: PitFile | None = None

    @property
    def wipes_data(self) -> bool:
        return any(f.slot == "CSC" for f in self.files)


def classify_slot(filename: str) -> str | None:
    base = Path(filename).name.upper()
    if base.startswith("HOME_CSC"):
        return "HOME_CSC"
    for slot in ("BL", "AP", "CP", "CSC"):
        if base.startswith((slot + "_", slot + "-")):
            return slot
    return None


_SW_REV_RE = re.compile(r"[A-Z]{2}U(\d)|[A-Z]U(\d)|REV0*(\d+)", re.IGNORECASE)


def extract_sw_rev(name_or_version: str) -> int | None:
    """Binary/SW REV z názvu souboru/verze (např. S911BXXU3... -> 3,
    ..._REV00_... -> 0). Vrací None, když ho nelze určit."""
    text = Path(name_or_version).name.upper()
    match = re.search(r"REV0*(\d+)", text)
    if match:
        return int(match.group(1))
    # tvar ...XXU3AXxx / ...XXS3... : písmeno U/S + číslice revize
    match = re.search(r"[A-Z0-9]{4,}[US](\d)[A-Z]{2}", text)
    if match:
        return int(match.group(1))
    return None


def verify_tar_md5(path: str | Path) -> bool:
    """Ověří MD5 uložené na konci .tar.md5 (posledních 32 hex znaků)."""
    path = Path(path)
    data_tail = b""
    md5 = hashlib.md5()
    with path.open("rb") as fh:
        while block := fh.read(1024 * 1024):
            data_tail = (data_tail + block)[-4096:]
    match = re.search(rb"([0-9a-fA-F]{32})\s*$", data_tail.strip())
    if not match:
        raise OdinError(
            f"{path.name}: na konci souboru není MD5 – není to platný .tar.md5.")
    expected = match.group(1).decode("ascii").casefold()
    # MD5 se počítá z tar části (vše před hex řetězcem a případným názvem)
    tar_len = path.stat().st_size - (len(data_tail) - match.start())
    # běžný tvar: "<md5>  <název>\n" – pak je MD5 před názvem; řešíme oba
    alt = re.search(rb"([0-9a-fA-F]{32})\s+\S+\s*$", data_tail.strip())
    candidates = []
    if alt:
        candidates.append(path.stat().st_size - (len(data_tail.strip()) - alt.start()))
    candidates.append(tar_len)
    for length in candidates:
        md5 = hashlib.md5()
        remaining = length
        with path.open("rb") as fh:
            while remaining > 0:
                block = fh.read(min(1024 * 1024, remaining))
                if not block:
                    break
                md5.update(block)
                remaining -= len(block)
        if md5.hexdigest() == expected:
            return True
    raise OdinError(
        f"{path.name}: MD5 nesouhlasí – soubor je poškozený nebo neúplný.")


def tar_members(path: str | Path) -> tuple[str, ...]:
    try:
        with tarfile.open(path, "r:*") as tar:
            return tuple(m.name for m in tar.getmembers() if m.isfile())
    except tarfile.TarError as exc:
        raise OdinError(f"{Path(path).name} není čitelný tar archiv: {exc}") from exc


def build_flash_plan(paths: Sequence[str | Path], pit: PitFile | None = None,
                     device_sw_rev: int | None = None,
                     device_model: str = "",
                     verify_md5: bool = True) -> FlashPlan:
    """Validuje sadu BL/AP/CP/CSC/HOME_CSC před flashem. Nic nezapisuje."""
    if not paths:
        raise OdinError("Flash plán je prázdný – vyber aspoň jeden soubor.")
    files: list[FlashFile] = []
    warnings: list[str] = []
    seen_slots: set[str] = set()
    for raw in paths:
        path = Path(raw).expanduser()
        if not path.is_file():
            raise OdinError(f"Soubor neexistuje: {path}")
        slot = classify_slot(path.name)
        if slot is None:
            raise OdinError(
                f"{path.name}: nelze určit slot (čekám BL_/AP_/CP_/CSC_/"
                "HOME_CSC_).")
        if slot in seen_slots:
            raise OdinError(f"Slot {slot} je v plánu dvakrát.")
        seen_slots.add(slot)
        verified = False
        if path.name.casefold().endswith(".tar.md5"):
            if verify_md5:
                verify_tar_md5(path)
                verified = True
        elif path.name.casefold().endswith(".tar"):
            warnings.append(
                f"{path.name} je .tar bez MD5 – integritu nelze ověřit.")
        else:
            raise OdinError(f"{path.name}: čekám .tar.md5 (nebo .tar).")
        rev = extract_sw_rev(path.name)
        if (device_sw_rev is not None and rev is not None
                and slot in ("BL", "AP") and rev < device_sw_rev):
            raise OdinError(
                f"{path.name}: SW REV {rev} je nižší než revize zařízení "
                f"{device_sw_rev} – downgrade bootloaderu zařízení odmítne "
                "(anti-rollback). Flash zastaven.")
        if device_model:
            model_core = device_model.upper().removeprefix("SM-")
            if model_core and model_core not in path.name.upper():
                warnings.append(
                    f"{path.name} neobsahuje model {device_model} – ověř, "
                    "že firmware patří k tomuto zařízení.")
        members = tar_members(path)
        if pit is not None:
            unmatched = [m for m in members
                         if pit.by_flash_filename(m) is None
                         and not m.casefold().endswith(".pit")]
            if unmatched:
                raise OdinError(
                    f"{path.name}: tyto obrazy nejsou v PIT zařízení: "
                    + ", ".join(unmatched[:8])
                    + " – firmware pravděpodobně patří jinému modelu.")
        files.append(FlashFile(slot=slot, path=path, members=members,
                               md5_verified=verified, sw_rev=rev))
    if "CSC" in seen_slots and "HOME_CSC" in seen_slots:
        raise OdinError(
            "CSC a HOME_CSC nesmí být v plánu současně – vyber jedno: "
            "CSC = čistá instalace s wipe, HOME_CSC = zachování dat.")
    if "CSC" in seen_slots:
        warnings.append(
            "CSC provede WIPE: uživatelská data budou smazána a zařízení "
            "se vrátí do továrního nastavení (FRP zámek zůstává – bude "
            "nutné přihlášení původním Google účtem).")
    if "HOME_CSC" in seen_slots:
        warnings.append(
            "HOME_CSC zachová uživatelská data, ale při změně regionu/CSC "
            "nebo větším skoku verze může zařízení nenabootovat – zálohuj.")
    order = {slot: i for i, slot in enumerate(SLOTS)}
    files.sort(key=lambda f: order[f.slot])
    return FlashPlan(files=tuple(files), warnings=tuple(warnings), pit=pit)


# --- klient ------------------------------------------------------------------
@dataclass
class SessionInfo:
    protocol_version: int = 0
    part_size: int = DEFAULT_PART_SIZE
    raw_ack: int = 0
    supports_lz4: bool = False


class OdinClient:
    def __init__(self, transport: Transport):
        self.transport = transport
        self.session = SessionInfo()
        self._handshaken = False

    # nízkoúrovňové IO ---------------------------------------------------------
    def _read_exact(self, size: int) -> bytes:
        buf = bytearray()
        while len(buf) < size:
            chunk = self.transport.read(size - len(buf))
            if not chunk:
                raise OdinError(
                    f"Zařízení přestalo odpovídat ({len(buf)}/{size} bajtů). "
                    "Zkontroluj kabel, ovladač a Download Mode.")
            buf += chunk
        return bytes(buf)

    def _send_packet(self, cmd: int, sub: int,
                     int_data: Sequence[int] = (),
                     char_data: bytes = b"") -> tuple[int, int]:
        ints = list(int_data) + [0] * (9 - len(int_data))
        packet = struct.pack("<II9i", cmd, sub, *ints[:9])
        packet += char_data[:128].ljust(128, b"\x00")
        packet += b"\x00" * 32                       # md5 pole (rezervováno)
        packet = packet.ljust(PACKET_SIZE, b"\x00")
        self.transport.write(packet)
        resp_id, ack = struct.unpack("<II", self._read_exact(8))
        if resp_id == 0xFFFFFFFF:
            raise OdinError(
                f"Zařízení odmítlo příkaz 0x{cmd:02X}/{sub} (FAIL). "
                "Časté příčiny: špatný model, nižší SW REV, OEM zámek "
                "nebo poškozený soubor.")
        return resp_id, ack

    # session ------------------------------------------------------------------
    def handshake(self) -> None:
        self.transport.write(b"ODIN")
        reply = self._read_exact(4)
        if reply != b"LOKE":
            raise OdinError(
                f"Zařízení neodpovědělo LOKE (dostal jsem {reply!r}) – "
                "není v Download Mode, nebo port patří jinému zařízení.")
        self._handshaken = True

    def begin_session(self) -> SessionInfo:
        if not self._handshaken:
            self.handshake()
        _, ack = self._send_packet(CMD_SESSION, 0, [0x7FFFFFFF])
        version = (ack >> 16) & 0xFFFF
        # starší zařízení vrací ack 0/1 – pak zůstává protokol v1
        if version == 0:
            version = 1
        self.session = SessionInfo(
            protocol_version=version,
            part_size=PART_SIZE_V3 if version >= 3 else DEFAULT_PART_SIZE,
            raw_ack=ack, supports_lz4=bool(ack & 0x8000))
        return self.session

    def device_type(self) -> int:
        """Kód typu zařízení (subpříkaz session 1); 0 = neznámé."""
        _, ack = self._send_packet(CMD_SESSION, 1)
        return ack

    def read_pit(self) -> PitFile:
        if not self._handshaken:
            self.begin_session()
        _, size = self._send_packet(CMD_PIT, 1)      # dump: celková velikost
        if size <= 0 or size > 16 * 1024 * 1024:
            raise OdinError(f"Zařízení ohlásilo nesmyslnou velikost PIT: {size}.")
        data = bytearray()
        block_index = 0
        while len(data) < size:
            packet = struct.pack("<II9i", CMD_PIT, 2, block_index,
                                 *([0] * 8))
            packet = (packet + b"\x00" * 128 + b"\x00" * 32)
            self.transport.write(packet.ljust(PACKET_SIZE, b"\x00"))
            want = min(500, size - len(data))
            data += self._read_exact(want)
            block_index += 1
        self._send_packet(CMD_PIT, 3)                # end dump
        return parse_pit(bytes(data))

    # flash ----------------------------------------------------------------------
    def flash(self, plan: FlashPlan, confirmed: bool = False,
              progress: Callable[[str, int, int], None] | None = None) -> None:
        if not confirmed:
            raise OdinError(
                "Flash byl zastaven: chybí potvrzení uživatele. "
                + (" ".join(plan.warnings) or ""))
        if plan.pit is None:
            raise OdinError(
                "Flash bez PIT zařízení je zakázaný – nejdřív načti PIT "
                "(read_pit) a postav plán s ním.")
        if not self._handshaken:
            self.begin_session()
        total = sum(f.path.stat().st_size for f in plan.files)
        sent_total = 0
        for flash_file in plan.files:
            sent_total += self._flash_tar(
                flash_file, plan.pit,
                lambda done, _t, slot=flash_file.slot:
                    progress(slot, sent_total + done, total) if progress else None)

    def _flash_tar(self, flash_file: FlashFile, pit: PitFile,
                   progress: Callable[[int, int], None] | None) -> int:
        sent = 0
        with tarfile.open(flash_file.path, "r:*") as tar:
            for member in tar.getmembers():
                if not member.isfile():
                    continue
                if member.name.casefold().endswith(".pit"):
                    continue  # re-partition nikdy neprovádíme
                entry = pit.by_flash_filename(member.name)
                if entry is None:
                    raise OdinError(
                        f"{member.name} není v PIT – flash zastaven před "
                        "zápisem tohoto obrazu.")
                fh = tar.extractfile(member)
                if fh is None:
                    raise OdinError(f"Nelze číst {member.name} z archivu.")
                self._flash_member(entry, fh, member.size)
                sent += member.size
                if progress:
                    progress(sent, 0)
        return sent

    def _flash_member(self, entry: PitEntry, fh, size: int) -> None:
        # zahájení přenosu souboru
        self._send_packet(CMD_FILE, 0)
        remaining = size
        while remaining > 0:
            sequence = min(remaining, SEQUENCE_SIZE)
            self._send_packet(CMD_FILE, 2, [sequence])
            seq_remaining = sequence
            while seq_remaining > 0:
                block = fh.read(min(self.session.part_size, seq_remaining))
                if not block:
                    raise OdinError("Archiv skončil dřív, než deklaroval.")
                if len(block) < self.session.part_size:
                    block = block.ljust(self.session.part_size, b"\x00")
                self.transport.write(block)
                resp_id, _ack = struct.unpack("<II", self._read_exact(8))
                if resp_id == 0xFFFFFFFF:
                    raise OdinError(
                        f"Zařízení odmítlo data pro {entry.partition_name} (FAIL).")
                seq_remaining -= min(len(block), seq_remaining)
            remaining -= sequence
        # konec souboru: identifikace oddílu z PIT
        self._send_packet(CMD_FILE, 3, [
            0, entry.identifier, entry.binary_type, entry.device_type, size])

    def end_session(self, reboot: bool = True) -> None:
        # 0x67/0 = konec, 0x67/1 = reboot (dle veřejného popisu protokolu)
        self._send_packet(CMD_END, 1 if reboot else 0)
        self._handshaken = False
