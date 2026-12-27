"""Qualcomm EDL (Emergency Download, QDLoader 9008): Sahara + Firehose.

Bezpečný rozsah:
* detekce 9008 zařízení a Sahara handshake (diagnostika bez loaderu),
* nahrání Firehose loaderu (programmeru), který dodá a ověří uživatel –
  modul žádný loader nepřibaluje, nestahuje a neobchází autorizaci
  výrobce (u zařízení s povinnou autorizací loader bez ní stejně
  nepoběží a modul to oznámí),
* Firehose XML příkazy: configure, getstorageinfo, read, program.
  Zápis (program) vyžaduje ``confirmed=True``.

Transport je injektovatelný (``write(bytes)`` / ``read(n) -> bytes``,
read smí vrátit méně); na Windows to typicky bude COM port QDLoaderu,
případně USB bulk přes libusb – to řeší volající.

Protokol je veřejně popsaný (mj. open-source linux-msm/qdl, BSD-3-Clause);
tento kód je psaný samostatně podle popisu. Chování konkrétního loaderu
je potřeba ověřit na reálném zařízení.
"""
from __future__ import annotations

import hashlib
import re
import struct
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Protocol

QUALCOMM_VID = 0x05C6
EDL_PID = 0x9008
EDL_PIDS = {0x9008, 0x900E, 0x901D}

# Sahara příkazy
SAHARA_HELLO = 0x01
SAHARA_HELLO_RESP = 0x02
SAHARA_READ_DATA = 0x03
SAHARA_END_IMAGE_TX = 0x04
SAHARA_DONE = 0x05
SAHARA_DONE_RESP = 0x06
SAHARA_RESET = 0x07
SAHARA_MEMORY_DEBUG = 0x0A
SAHARA_MEMORY_READ = 0x0B
SAHARA_CMD_READY = 0x0C
SAHARA_CMD_SWITCH_MODE = 0x0D
SAHARA_CMD_EXECUTE = 0x0E
SAHARA_CMD_EXECUTE_RESP = 0x0F
SAHARA_CMD_EXECUTE_DATA = 0x10

SAHARA_MODE_IMAGE_TX_PENDING = 0x00
SAHARA_MODE_IMAGE_TX_COMPLETE = 0x01
SAHARA_MODE_MEMORY_DEBUG = 0x02
SAHARA_MODE_COMMAND = 0x03

FIREHOSE_PROGRAMMER_IMAGE_ID = 13   # běžné ID Firehose programmeru


class EdlError(RuntimeError):
    pass


class Transport(Protocol):
    def write(self, data: bytes) -> int: ...
    def read(self, size: int) -> bytes: ...


def is_edl_device(vid: int | None, pid: int | None, name: str = "") -> bool:
    if vid == QUALCOMM_VID and pid in EDL_PIDS:
        return True
    lowered = (name or "").casefold()
    return "qdloader 9008" in lowered or "qualcomm hs-usb qdloader" in lowered


# --- Sahara ------------------------------------------------------------------
@dataclass(frozen=True)
class SaharaHello:
    version: int
    version_supported: int
    max_command_length: int
    mode: int


def parse_sahara_hello(packet: bytes) -> SaharaHello:
    if len(packet) < 48:
        raise EdlError(f"Sahara Hello je příliš krátký ({len(packet)} B).")
    cmd, length, version, supported, max_len, mode = struct.unpack_from(
        "<6I", packet, 0)
    if cmd != SAHARA_HELLO:
        raise EdlError(
            f"Očekával jsem Sahara Hello (0x01), přišel příkaz 0x{cmd:02X}. "
            "Zařízení možná není v EDL, nebo už běží Firehose loader.")
    return SaharaHello(version=version, version_supported=supported,
                       max_command_length=max_len, mode=mode)


def build_hello_response(hello: SaharaHello,
                         mode: int = SAHARA_MODE_IMAGE_TX_PENDING) -> bytes:
    # cmd, délka, verze, podporovaná verze, status(0), režim, 6x rezervováno
    return struct.pack("<12I", SAHARA_HELLO_RESP, 48, hello.version,
                       hello.version_supported, 0, mode, 0, 0, 0, 0, 0, 0)


@dataclass
class SaharaResult:
    hello: SaharaHello
    image_id: int = 0
    bytes_sent: int = 0
    status: int = 0


class EdlClient:
    def __init__(self, transport: Transport):
        self.transport = transport
        self._buffer = bytearray()
        self.hello: SaharaHello | None = None
        self.loader_loaded = False

    def _read_exact(self, size: int) -> bytes:
        while len(self._buffer) < size:
            chunk = self.transport.read(max(size - len(self._buffer), 4096))
            if not chunk:
                raise EdlError(
                    "EDL zařízení přestalo odpovídat. Zkontroluj kabel, "
                    "ovladač QDLoader 9008 a zda je zařízení stále v EDL.")
            self._buffer += chunk
        out = bytes(self._buffer[:size])
        del self._buffer[:size]
        return out

    def _read_sahara_packet(self) -> tuple[int, bytes]:
        header = self._read_exact(8)
        cmd, length = struct.unpack("<II", header)
        if length < 8 or length > 1024 * 1024:
            raise EdlError(f"Nesmyslná délka Sahara paketu: {length}.")
        rest = self._read_exact(length - 8) if length > 8 else b""
        return cmd, header + rest

    # diagnostika / handshake ---------------------------------------------------
    def sahara_handshake(self) -> SaharaHello:
        """Přečte Hello a odpoví. Bez loaderu je to čistá diagnostika."""
        cmd, packet = self._read_sahara_packet()
        if cmd != SAHARA_HELLO:
            raise EdlError(
                f"Očekával jsem Sahara Hello, přišel příkaz 0x{cmd:02X}.")
        self.hello = parse_sahara_hello(packet)
        self.transport.write(build_hello_response(self.hello))
        return self.hello

    def upload_loader(self, loader_path: str | Path,
                      expected_sha256: str = "",
                      confirmed: bool = False,
                      progress: Callable[[int, int], None] | None = None
                      ) -> SaharaResult:
        """Nahraje uživatelem dodaný Firehose loader přes Sahara.

        Loader musí dodat uživatel (z oficiálního firmware balíčku pro
        přesný model); pokud je zadaný očekávaný SHA-256, ověří se před
        odesláním jediného bajtu.
        """
        if not confirmed:
            raise EdlError(
                "Nahrání EDL loaderu bylo zastaveno: chybí potvrzení "
                "uživatele. Loader musí pocházet z firmware pro přesný model.")
        path = Path(loader_path).expanduser()
        if not path.is_file():
            raise EdlError(f"Loader neexistuje: {path}")
        data = path.read_bytes()
        if expected_sha256:
            digest = hashlib.sha256(data).hexdigest()
            if digest != expected_sha256.strip().casefold():
                raise EdlError(
                    f"SHA-256 loaderu nesouhlasí ({digest}) – loader nebyl "
                    "odeslán. Použij loader pro přesný model z ověřeného zdroje.")
        if self.hello is None:
            self.sahara_handshake()
        result = SaharaResult(hello=self.hello)
        while True:
            cmd, packet = self._read_sahara_packet()
            if cmd == SAHARA_READ_DATA:
                if len(packet) < 20:
                    raise EdlError("Poškozený Sahara ReadData paket.")
                _c, _l, image_id, offset, length = struct.unpack_from(
                    "<5I", packet, 0)
                result.image_id = image_id
                chunk = data[offset:offset + length]
                if len(chunk) < length:
                    chunk = chunk.ljust(length, b"\x00")
                self.transport.write(chunk)
                result.bytes_sent += len(chunk)
                if progress:
                    progress(min(offset + length, len(data)), len(data))
            elif cmd == SAHARA_END_IMAGE_TX:
                _c, _l, image_id, status = struct.unpack_from("<4I", packet, 0)
                result.image_id = image_id
                result.status = status
                if status != 0:
                    raise EdlError(
                        f"Zařízení odmítlo loader (Sahara status {status}). "
                        "Loader pravděpodobně není podepsaný pro toto "
                        "zařízení/model, nebo vyžaduje autorizaci výrobce – "
                        "tu ACID FLASH neobchází.")
                self.transport.write(struct.pack("<II", SAHARA_DONE, 8))
            elif cmd == SAHARA_DONE_RESP:
                _c, _l, status = struct.unpack_from("<3I", packet, 0)
                result.status = status
                self.loader_loaded = True
                return result
            else:
                raise EdlError(
                    f"Neočekávaný Sahara příkaz 0x{cmd:02X} při nahrávání loaderu.")

    # Firehose --------------------------------------------------------------------
    def _require_loader(self) -> None:
        if not self.loader_loaded:
            raise EdlError(
                "Firehose příkazy vyžadují nahraný loader. Bez loaderu je "
                "dostupná jen Sahara diagnostika (handshake).")

    def _read_firehose_response(self) -> tuple[bool, list[str], dict[str, str]]:
        """Čte XML odpovědi, dokud nepřijde ACK/NAK. Vrací (ok, logy, attrs)."""
        logs: list[str] = []
        data = bytes(self._buffer)
        self._buffer.clear()
        while True:
            for match in re.finditer(rb"<log\s+value=\"([^\"]*)\"\s*/>", data):
                line = match.group(1).decode("utf-8", "replace")
                if line not in logs:
                    logs.append(line)
            ack = re.search(rb"<response\s+value=\"(ACK|NAK)\"([^>]*)/>", data)
            if ack:
                attrs = {k.decode(): v.decode("utf-8", "replace")
                         for k, v in re.findall(rb'(\w+)="([^"]*)"', ack.group(2))}
                # zbytek za ACK patří dalšímu čtení (raw data / další ACK)
                tail = data[ack.end():]
                # přeskoč uzavírací </data> patřící k této odpovědi
                tail = re.sub(rb"^\s*</data>\s*", b"", tail, count=1)
                if tail:
                    self._buffer += tail
                return ack.group(1) == b"ACK", logs, attrs
            chunk = self.transport.read(4096)
            if not chunk:
                raise EdlError(
                    "Firehose loader neodpovídá (žádné ACK/NAK). Loader "
                    "možná neběží, nebo zařízení vyžaduje autorizaci.")
            data += chunk
            if len(data) > 4 * 1024 * 1024:
                raise EdlError("Firehose odpověď je příliš dlouhá bez ACK/NAK.")

    def firehose_command(self, xml_inner: str) -> tuple[list[str], dict[str, str]]:
        self._require_loader()
        payload = (f'<?xml version="1.0" encoding="UTF-8" ?>'
                   f"<data>{xml_inner}</data>").encode("utf-8")
        self.transport.write(payload)
        ok, logs, attrs = self._read_firehose_response()
        if not ok:
            raise EdlError(
                "Firehose loader příkaz odmítl (NAK)"
                + (f": {'; '.join(logs[-3:])}" if logs else "."))
        return logs, attrs

    def configure(self, memory_name: str = "ufs",
                  max_payload: int = 1024 * 1024) -> dict[str, str]:
        if memory_name not in ("ufs", "emmc", "nand", "spinor"):
            raise EdlError(f"Neznámý typ úložiště: {memory_name!r}")
        _logs, attrs = self.firehose_command(
            f'<configure MemoryName="{memory_name}" '
            f'MaxPayloadSizeToTargetInBytes="{max_payload}" '
            'ZlpAwareHost="1" SkipStorageInit="0" />')
        return attrs

    def get_storage_info(self, lun: int = 0) -> dict:
        logs, _attrs = self.firehose_command(
            f'<getstorageinfo physical_partition_number="{lun}" />')
        info: dict = {"lun": lun, "log": logs}
        for line in logs:
            # loader často vrací JSON v logu
            start, end = line.find("{"), line.rfind("}")
            if start >= 0 and end > start:
                try:
                    import json
                    info.update(json.loads(line[start:end + 1]))
                except ValueError:
                    pass
            for key in ("block_size", "total_blocks", "num_physical",
                        "SECTOR_SIZE_IN_BYTES"):
                match = re.search(rf"{key}\D+(\d+)", line)
                if match:
                    info[key] = int(match.group(1))
        return info

    def read_sectors(self, lun: int, start_sector: int, num_sectors: int,
                     sector_size: int = 4096) -> bytes:
        if num_sectors <= 0 or start_sector < 0:
            raise EdlError("Neplatný rozsah čtení.")
        self._require_loader()
        payload = (
            '<?xml version="1.0" encoding="UTF-8" ?><data>'
            f'<read SECTOR_SIZE_IN_BYTES="{sector_size}" '
            f'num_partition_sectors="{num_sectors}" '
            f'physical_partition_number="{lun}" '
            f'start_sector="{start_sector}" /></data>').encode("utf-8")
        self.transport.write(payload)
        want = num_sectors * sector_size
        data = bytearray()
        # raw data mohou přijít proložená XML logy – mock i běžný loader
        # posílají nejdřív ACK, pak raw; zde čteme přesně want bajtů raw
        # po ACK, pokud ACK přišlo před daty.
        ok, _logs, _attrs = self._read_firehose_response()
        if not ok:
            raise EdlError("Firehose read odmítnut (NAK).")
        while len(data) < want:
            if self._buffer:
                take = min(want - len(data), len(self._buffer))
                data += self._buffer[:take]
                del self._buffer[:take]
                continue
            chunk = self.transport.read(min(1024 * 1024, want - len(data)))
            if not chunk:
                raise EdlError(
                    f"Firehose read neúplný: {len(data)}/{want} bajtů.")
            data += chunk
        return bytes(data)

    def program_sectors(self, lun: int, start_sector: int, data: bytes,
                        sector_size: int = 4096, confirmed: bool = False,
                        label: str = "",
                        progress: Callable[[int, int], None] | None = None
                        ) -> None:
        """Zapíše data na sektory. Vyžaduje potvrzení; žádný erase/format."""
        if not confirmed:
            raise EdlError(
                "Firehose zápis byl zastaven: chybí potvrzení uživatele "
                f"(LUN {lun}, sektor {start_sector}, {len(data)} bajtů"
                + (f", {label}" if label else "") + ").")
        if not data:
            raise EdlError("Není co zapisovat (prázdná data).")
        self._require_loader()
        num_sectors = (len(data) + sector_size - 1) // sector_size
        padded = data.ljust(num_sectors * sector_size, b"\x00")
        payload = (
            '<?xml version="1.0" encoding="UTF-8" ?><data>'
            f'<program SECTOR_SIZE_IN_BYTES="{sector_size}" '
            f'num_partition_sectors="{num_sectors}" '
            f'physical_partition_number="{lun}" '
            f'start_sector="{start_sector}" '
            f'label="{label or "acidflash"}" /></data>').encode("utf-8")
        self.transport.write(payload)
        ok, logs, _attrs = self._read_firehose_response()
        if not ok:
            raise EdlError(
                "Firehose program odmítnut (NAK)"
                + (f": {'; '.join(logs[-3:])}" if logs else "."))
        sent = 0
        while sent < len(padded):
            block = padded[sent:sent + 1024 * 1024]
            self.transport.write(block)
            sent += len(block)
            if progress:
                progress(sent, len(padded))
        ok, logs, _attrs = self._read_firehose_response()
        if not ok:
            raise EdlError(
                "Firehose zápis selhal (NAK po datech)"
                + (f": {'; '.join(logs[-3:])}" if logs else "."))
