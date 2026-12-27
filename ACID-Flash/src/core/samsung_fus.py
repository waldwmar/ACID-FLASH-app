"""Samsung FUS (Firmware Update Server) client – vlastní implementace.

Stahuje oficiální firmware přímo ze serverů Samsungu stejně, jako to dělá
Smart Switch: dotaz na nejnovější verzi pro model+CSC, BinaryInform,
stažení šifrovaného balíčku (.enc4/.enc2) s navázáním (resume) a ověřením
CRC32/MD5 a dešifrování na ZIP obsahující BL/AP/CP/CSC(.tar.md5).

Protokol je veřejně popsaný (např. samsung-loki/samsung-docs „FUS“) a
implementují ho open-source projekty Bifrost (MIT, zacharee/Bifrost) a
samloader (Apache-2.0, topjohnwu/samloader-rs; původní Python samloader).
Tento modul je napsaný samostatně podle popisu protokolu – žádný kód z
těchto projektů není převzatý; protokolové konstanty (endpointy, klíče
pro odvození session tokenu, tvar XML) jsou fakta protokolu, ne tvůrčí
kód. Atribuce inspirace viz výše.

Bezpečnostní pravidla:
* pouze HTTPS na oficiální hosty Samsungu (allowlist níže),
* stažení i dešifrování vyžadují ``confirmed=True`` (UI předem ukáže
  model, CSC, verzi a velikost),
* žádný IMEI/serial se neposílá, pokud ho uživatel výslovně nezadá
  (některé modely ho pro BinaryInform vyžadují – pak server bez něj
  vrátí chybu a modul to jasně oznámí),
* firmware se nepřibaluje k aplikaci; stahuje se až na vyžádání.

Živé ověření (2026-12-27, jen metadata): version.xml funguje,
GenerateNonce vrací plaintext nonce; BinaryInform bez IMEI/serial
server vrací status 401 – Samsung od roku 2026 vyžaduje identifikátor
zařízení shodný s modelem/CSC. Modul proto IMEI/serial přijímá jako
volitelný vstup od uživatele a bez něj chybu jasně oznámí; žádný
identifikátor nevymýšlí ani neobchází.

HTTP klient je injektovatelný (protokol :class:`HttpClient`), takže testy
běží s mock odpověďmi bez sítě. Výchozí klient používá ``urllib``.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Protocol

# --- protokolové konstanty (veřejně popsaný FUS protokol) -----------------
FUS_BASE = "https://neofussvr.sslcs.cdngc.net"
FOTA_BASE = "https://fota-cloud-dn.ospserver.net"
ALLOWED_HOSTS = {"neofussvr.sslcs.cdngc.net", "fota-cloud-dn.ospserver.net"}
USER_AGENT = "Kies2.0_FUS"

# Klíče pro odvození session tokenu z nonce (součást protokolu).
_KEY1 = b"vicopx7dqu06emacgpnpy8j8zwhduwlh"
_KEY2 = b"9u7qab84rpc16gvk"
# Nový (2026) pevný klíč pro podpis plaintext nonce: AES-128-ECB, hex.
_AUTH_AES_KEY = bytes([0x42, 0x2E, 0x73, 0x73, 0x36, 0x17, 0xAE, 0x2B,
                       0x19, 0x89, 0x40, 0xFD, 0x4E, 0x32, 0xB0, 0xA5])

DEFAULT_CSC = "EUX"
_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9\-]{2,30}$")
_CSC_RE = re.compile(r"^[A-Za-z0-9]{3}$")


class FusError(RuntimeError):
    """Chyba FUS komunikace nebo neplatný vstup."""


class FusNotFound(FusError):
    """Model/CSC kombinace na serveru Samsungu neexistuje."""


class FusRejected(FusError):
    """Server požadavek odmítl (status != 200, chybí IMEI apod.)."""


# --- HTTP vrstva -----------------------------------------------------------
@dataclass
class HttpResponse:
    status: int
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b""
    chunks: Iterable[bytes] | None = None

    def iter_bytes(self) -> Iterable[bytes]:
        if self.chunks is not None:
            yield from self.chunks
        elif self.body:
            yield self.body

    def header(self, name: str) -> str:
        for key, value in self.headers.items():
            if key.casefold() == name.casefold():
                return value
        return ""


class HttpClient(Protocol):
    def request(self, method: str, url: str,
                headers: dict[str, str] | None = None,
                body: bytes | None = None) -> HttpResponse:
        ...


class UrllibHttpClient:
    """Výchozí klient nad urllib; tělo stahuje proudově po blocích."""

    def __init__(self, timeout: float = 60.0, chunk_size: int = 1024 * 1024):
        self.timeout = timeout
        self.chunk_size = chunk_size

    def request(self, method, url, headers=None, body=None):
        _require_allowed_host(url)
        req = urllib.request.Request(url, data=body, method=method)
        for key, value in (headers or {}).items():
            req.add_header(key, value)
        try:
            resp = urllib.request.urlopen(req, timeout=self.timeout)
        except urllib.error.HTTPError as exc:  # 4xx/5xx i s tělem
            return HttpResponse(exc.code, dict(exc.headers.items()),
                                exc.read() if exc.fp else b"")
        except (urllib.error.URLError, OSError) as exc:
            raise FusError(f"Spojení se serverem Samsungu selhalo: {exc}") from exc

        def _chunks():
            with resp:
                while True:
                    block = resp.read(self.chunk_size)
                    if not block:
                        break
                    yield block

        return HttpResponse(resp.status, dict(resp.headers.items()),
                            chunks=_chunks())


def _require_allowed_host(url: str) -> None:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in ALLOWED_HOSTS:
        raise FusError(f"Odmítnutý neoficiální FUS host: {url!r}")


# --- kryptografie protokolu ------------------------------------------------
# Primárně se používá balíček ``cryptography`` (je v requirements projektu).
# Když chybí (např. minimální testovací prostředí), nastoupí malá čistě
# pythonní implementace AES níže – funkční, ale pomalá; pro gigabajtový
# firmware je cryptography nutná.
def _gf_mul(a: int, b: int) -> int:
    result = 0
    while b:
        if b & 1:
            result ^= a
        a = ((a << 1) ^ (0x1B if a & 0x80 else 0)) & 0xFF
        b >>= 1
    return result


def _build_sboxes() -> tuple[list[int], list[int]]:
    sbox = []
    for i in range(256):
        inv = 0
        if i:
            inv = next(j for j in range(1, 256) if _gf_mul(i, j) == 1)
        s = inv
        for shift in (1, 2, 3, 4):
            s ^= ((inv << shift) | (inv >> (8 - shift))) & 0xFF
        sbox.append((s ^ 0x63) & 0xFF)
    inv_sbox = [0] * 256
    for i, value in enumerate(sbox):
        inv_sbox[value] = i
    return sbox, inv_sbox


_SBOX, _INV_SBOX = _build_sboxes()
_RCON = [0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36,
         0x6C, 0xD8, 0xAB, 0x4D]


def _expand_key(key: bytes) -> list[list[int]]:
    nk = len(key) // 4
    if nk not in (4, 6, 8):
        raise FusError("AES klíč musí mít 16, 24 nebo 32 bajtů.")
    words = [list(key[i:i + 4]) for i in range(0, len(key), 4)]
    for i in range(nk, 4 * (nk + 7)):
        temp = list(words[i - 1])
        if i % nk == 0:
            temp = [_SBOX[temp[1]] ^ _RCON[i // nk - 1], _SBOX[temp[2]],
                    _SBOX[temp[3]], _SBOX[temp[0]]]
        elif nk > 6 and i % nk == 4:
            temp = [_SBOX[b] for b in temp]
        words.append([words[i - nk][j] ^ temp[j] for j in range(4)])
    return words


def _aes_block_pure(key: bytes, block: bytes, encrypt: bool) -> bytes:
    words = _expand_key(key)
    rounds = len(words) // 4 - 1
    state = [block[4 * c + r] for c in range(4) for r in range(4)]

    def add_round_key(rnd: int) -> None:
        for c in range(4):
            for r in range(4):
                state[4 * c + r] ^= words[4 * rnd + c][r]

    def sub_bytes(box: list[int]) -> None:
        for i in range(16):
            state[i] = box[state[i]]

    def shift_rows(inverse: bool) -> None:
        old = list(state)
        for r in range(4):
            for c in range(4):
                src = (c - r) % 4 if inverse else (c + r) % 4
                state[4 * c + r] = old[4 * src + r]

    def mix_columns(inverse: bool) -> None:
        for c in range(4):
            col = state[4 * c:4 * c + 4]
            if inverse:
                state[4 * c:4 * c + 4] = [
                    _gf_mul(col[0], 14) ^ _gf_mul(col[1], 11)
                    ^ _gf_mul(col[2], 13) ^ _gf_mul(col[3], 9),
                    _gf_mul(col[0], 9) ^ _gf_mul(col[1], 14)
                    ^ _gf_mul(col[2], 11) ^ _gf_mul(col[3], 13),
                    _gf_mul(col[0], 13) ^ _gf_mul(col[1], 9)
                    ^ _gf_mul(col[2], 14) ^ _gf_mul(col[3], 11),
                    _gf_mul(col[0], 11) ^ _gf_mul(col[1], 13)
                    ^ _gf_mul(col[2], 9) ^ _gf_mul(col[3], 14)]
            else:
                state[4 * c:4 * c + 4] = [
                    _gf_mul(col[0], 2) ^ _gf_mul(col[1], 3) ^ col[2] ^ col[3],
                    col[0] ^ _gf_mul(col[1], 2) ^ _gf_mul(col[2], 3) ^ col[3],
                    col[0] ^ col[1] ^ _gf_mul(col[2], 2) ^ _gf_mul(col[3], 3),
                    _gf_mul(col[0], 3) ^ col[1] ^ col[2] ^ _gf_mul(col[3], 2)]

    if encrypt:
        add_round_key(0)
        for rnd in range(1, rounds):
            sub_bytes(_SBOX); shift_rows(False); mix_columns(False)
            add_round_key(rnd)
        sub_bytes(_SBOX); shift_rows(False); add_round_key(rounds)
    else:
        add_round_key(rounds)
        for rnd in range(rounds - 1, 0, -1):
            shift_rows(True); sub_bytes(_INV_SBOX); add_round_key(rnd)
            mix_columns(True)
        shift_rows(True); sub_bytes(_INV_SBOX); add_round_key(0)
    return bytes(state)


def _aes_ecb(key: bytes, data: bytes, encrypt: bool) -> bytes:
    try:
        from cryptography.hazmat.primitives.ciphers import (
            Cipher, algorithms, modes)
    except ImportError:
        return b"".join(
            _aes_block_pure(key, data[i:i + 16], encrypt)
            for i in range(0, len(data), 16))
    cipher = Cipher(algorithms.AES(key), modes.ECB())
    ctx = cipher.encryptor() if encrypt else cipher.decryptor()
    return ctx.update(data) + ctx.finalize()


def _aes_cbc(key: bytes, iv: bytes, data: bytes, encrypt: bool) -> bytes:
    try:
        from cryptography.hazmat.primitives.ciphers import (
            Cipher, algorithms, modes)
    except ImportError:
        out = bytearray()
        prev = iv
        for i in range(0, len(data), 16):
            block = data[i:i + 16]
            if encrypt:
                mixed = bytes(a ^ b for a, b in zip(block, prev))
                prev = _aes_block_pure(key, mixed, True)
                out += prev
            else:
                plain = _aes_block_pure(key, block, False)
                out += bytes(a ^ b for a, b in zip(plain, prev))
                prev = block
        return bytes(out)
    cipher = Cipher(algorithms.AES(key), modes.CBC(iv))
    ctx = cipher.encryptor() if encrypt else cipher.decryptor()
    return ctx.update(data) + ctx.finalize()


def _pkcs7_pad(data: bytes, block: int = 16) -> bytes:
    pad = block - (len(data) % block)
    return data + bytes([pad]) * pad


def _pkcs7_unpad(data: bytes) -> bytes:
    if not data:
        raise FusError("Prázdná data při odstraňování PKCS#7 paddingu.")
    pad = data[-1]
    if pad < 1 or pad > 16 or data[-pad:] != bytes([pad]) * pad:
        raise FusError("Neplatný PKCS#7 padding (špatný klíč nebo poškozená data).")
    return data[:-pad]


def logic_check(source: str, selector: str) -> str:
    """FUS „logic check“: znaky ze ``source`` vybírané dolními 4 bity
    znaků ``selector``."""
    if not source:
        raise FusError("Logic check: prázdný zdrojový řetězec.")
    return "".join(source[ord(ch) & 0x0F] for ch in selector)


def decrypt_nonce(encrypted_nonce_b64: str) -> str:
    """Dešifruje serverovou nonce (AES-256-CBC, klíč/IV z protokolové
    konstanty) na prostý text.

    Novější odpovědi serveru posílají nonce rovnou jako 16znakový prostý
    text (ověřeno živým metadata dotazem 2026-12-27) – ten se pozná
    podle délky, která po Base64 dekódování není násobkem 16.
    """
    value = encrypted_nonce_b64.strip()
    if len(value) == 16 and value.isascii() and value.isalnum():
        return value
    try:
        raw = base64.b64decode(value, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise FusError("Server vrátil neplatnou (ne-Base64) nonce.") from exc
    if len(raw) % 16:
        raise FusError("Server vrátil nonce v neočekávaném tvaru.")
    plain = _pkcs7_unpad(_aes_cbc(_KEY1, _KEY1[:16], raw, encrypt=False))
    try:
        return plain.decode("ascii")
    except UnicodeDecodeError as exc:
        raise FusError("Dešifrovaná nonce není ASCII – protokol se mohl změnit.") from exc


def nonce_signature(decrypted_nonce: str) -> str:
    """Podpis nonce pro Authorization hlavičku.

    Nový protokol (2026, plaintext nonce): AES-128-ECB pevným klíčem,
    výsledek jako hex. Starý protokol (šifrovaná nonce): klíč odvozený
    z prvních 16 znaků nonce + Key2, AES-256-CBC, Base64 – viz
    :func:`_nonce_signature_legacy`.
    """
    block = decrypted_nonce.encode("ascii").ljust(16, b"0")[:16]
    return _aes_ecb(_AUTH_AES_KEY, block, encrypt=True).hex()


def _nonce_signature_legacy(decrypted_nonce: str) -> str:
    if len(decrypted_nonce) < 16:
        raise FusError("Nonce je kratší než 16 znaků – protokol se mohl změnit.")
    derived = bytes(_KEY1[ord(ch) % 16] for ch in decrypted_nonce[:16]) + _KEY2
    token = _aes_cbc(derived, derived[:16],
                     _pkcs7_pad(decrypted_nonce.encode("ascii")), encrypt=True)
    return base64.b64encode(token).decode("ascii")


def enc4_key(latest_fw_version: str, logic_value: str) -> bytes:
    """AES-128 klíč pro .enc4: MD5(logic_check(verze, LOGIC_VALUE_*))."""
    return hashlib.md5(
        logic_check(latest_fw_version, logic_value).encode("ascii")).digest()


def enc2_key(csc: str, model: str, version: str) -> bytes:
    """AES-128 klíč pro starší .enc2: MD5("CSC:MODEL:verze")."""
    return hashlib.md5(f"{csc}:{model}:{version}".encode("ascii")).digest()


def decrypt_firmware_bytes(data: bytes, key: bytes) -> bytes:
    """AES-128-ECB dešifrování celého balíčku v paměti (malé soubory/testy)."""
    if len(data) % 16:
        raise FusError("Šifrovaný balíček nemá délku násobku 16 bajtů.")
    return _pkcs7_unpad(_aes_ecb(key, data, encrypt=False))


# --- datové typy -----------------------------------------------------------
@dataclass(frozen=True)
class FirmwareInfo:
    model: str
    csc: str
    version: str                 # LATEST_FW_VERSION (AP/CSC/CP/AP)
    filename: str                # BINARY_NAME, např. SM-..._fac.zip.enc4
    model_path: str              # MODEL_PATH na serveru
    size: int                    # BINARY_BYTE_SIZE
    crc32: int | None = None     # BINARY_CRC (CRC32 šifrovaného souboru)
    logic_value_factory: str = ""
    logic_value_home: str = ""
    binary_nature: int = 1       # 1 = factory, 0 = home
    files: dict[str, str] = field(default_factory=dict)  # BL/AP/CP/CSC názvy
    description_url: str = ""
    last_modified: str = ""
    raw: dict[str, str] = field(default_factory=dict)

    @property
    def is_enc4(self) -> bool:
        return self.filename.casefold().endswith(".enc4")

    @property
    def is_enc2(self) -> bool:
        return self.filename.casefold().endswith(".enc2")

    @property
    def version_parts(self) -> tuple[str, ...]:
        return tuple(self.version.split("/"))

    def decryption_key(self) -> bytes:
        if self.is_enc4:
            logic = (self.logic_value_factory if self.binary_nature == 1
                     else self.logic_value_home) or self.logic_value_factory
            if not logic:
                raise FusError(
                    "BinaryInform neobsahuje LOGIC_VALUE – nelze odvodit "
                    "dešifrovací klíč .enc4.")
            return enc4_key(self.version, logic)
        if self.is_enc2:
            return enc2_key(self.csc, self.model, self.version_parts[0])
        raise FusError(f"Neznámý typ šifrování balíčku: {self.filename}")


@dataclass
class DownloadResult:
    path: Path
    size: int
    crc32: int
    md5: str
    resumed_from: int = 0


# --- parsování -------------------------------------------------------------
def _xml_fields(xml_bytes: bytes) -> dict[str, str]:
    """Z FUSMsg XML vytáhne {TAG: text z <Data>} včetně Status."""
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        raise FusError(f"Server vrátil neplatné XML: {exc}") from exc
    fields: dict[str, str] = {}
    for elem in root.iter():
        tag = elem.tag.rsplit("}", 1)[-1]
        if tag == "Status" and elem.text:
            fields.setdefault("Status", elem.text.strip())
            continue
        for child in elem:
            if child.tag.rsplit("}", 1)[-1].casefold() == "data":
                fields.setdefault(tag, (child.text or "").strip())
    return fields


def parse_version_xml(xml_bytes: bytes) -> str:
    """Z fota version.xml vytáhne nejnovější verzi (AP/CSC/CP/AP)."""
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        raise FusError(f"Neplatné version.xml: {exc}") from exc
    for elem in root.iter():
        if elem.tag.rsplit("}", 1)[-1] == "latest" and elem.text:
            version = elem.text.strip()
            if version:
                return version
    raise FusNotFound("version.xml neobsahuje nejnovější verzi "
                      "(model/CSC pravděpodobně neexistuje).")


def parse_binary_inform(xml_bytes: bytes, model: str, csc: str) -> FirmwareInfo:
    fields = _xml_fields(xml_bytes)
    status = fields.get("Status", "")
    if status and status not in ("200", "S00"):
        raise FusRejected(
            f"Samsung FUS odmítl BinaryInform pro {model}/{csc} "
            f"(status {status}). Zkontroluj model a CSC; některé modely "
            "vyžadují IMEI/serial.")
    filename = fields.get("BINARY_NAME", "")
    version = fields.get("LATEST_FW_VERSION", "")
    if not filename or not version:
        raise FusNotFound(
            f"Pro model {model} a CSC {csc} server nevrátil firmware. "
            "Zkontroluj přesný model (např. SM-S911B) a regionální CSC "
            "(např. EUX, XEZ, OXM).")
    try:
        size = int(fields.get("BINARY_BYTE_SIZE") or fields.get("BINARY_SIZE") or 0)
    except ValueError:
        size = 0
    crc_raw = fields.get("BINARY_CRC", "")
    crc = int(crc_raw) & 0xFFFFFFFF if crc_raw.isdigit() else None
    files = {}
    for slot, tag in (("BL", "DEVICE_BOOT_FILE"), ("AP", "DEVICE_PDA_CODE1_FILE"),
                      ("CP", "DEVICE_PHONE_FONT_FILE"), ("CSC", "DEVICE_CSC_FILE")):
        if fields.get(tag):
            files[slot] = fields[tag]
    try:
        nature = int(fields.get("BINARY_NATURE") or 1)
    except ValueError:
        nature = 1
    return FirmwareInfo(
        model=fields.get("DEVICE_MODEL_NAME") or model,
        csc=fields.get("DEVICE_LOCAL_CODE") or csc,
        version=version, filename=filename,
        model_path=fields.get("MODEL_PATH", ""), size=size, crc32=crc,
        logic_value_factory=fields.get("LOGIC_VALUE_FACTORY", ""),
        logic_value_home=fields.get("LOGIC_VALUE_HOME", ""),
        binary_nature=nature, files=files,
        description_url=fields.get("DESCRIPTION", ""),
        last_modified=fields.get("LAST_MODIFIED", ""), raw=fields)


def validate_model_csc(model: str, csc: str = DEFAULT_CSC) -> tuple[str, str]:
    model = (model or "").strip().upper()
    csc = (csc or DEFAULT_CSC).strip().upper()
    if not _MODEL_RE.match(model):
        raise FusError(f"Neplatný model Samsungu: {model!r} (čekám např. SM-S911B).")
    if not _CSC_RE.match(csc):
        raise FusError(f"Neplatné CSC: {csc!r} (čekám 3 znaky, např. EUX).")
    return model, csc


# --- klient ----------------------------------------------------------------
class SamsungFusClient:
    def __init__(self, http: HttpClient | None = None,
                 fus_base: str = FUS_BASE, fota_base: str = FOTA_BASE):
        self.http = http or UrllibHttpClient()
        self.fus_base = fus_base.rstrip("/")
        self.fota_base = fota_base.rstrip("/")
        self._encrypted_nonce = ""
        self._nonce = ""
        self._cookie = ""

    # session ---------------------------------------------------------------
    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers = {"User-Agent": USER_AGENT, "Cache-Control": "no-cache"}
        if self._encrypted_nonce:
            headers["Authorization"] = (
                f'FUS nonce="{self._encrypted_nonce}", '
                f'signature="{nonce_signature(self._nonce)}", '
                'nc="", type="", realm="", newauth="1"')
        if self._cookie:
            headers["Cookie"] = self._cookie
        headers.update(extra or {})
        return headers

    def open_session(self) -> str:
        """Získá nonce/session. Vrací dešifrovanou nonce."""
        resp = self.http.request(
            "POST", f"{self.fus_base}/NF_SmartDownloadGenerateNonce.do",
            headers={"User-Agent": USER_AGENT, "Cache-Control": "no-cache"},
            body=b"")
        if resp.status != 200:
            raise FusRejected(
                f"Samsung FUS odmítl vytvoření session (HTTP {resp.status}).")
        # tělo může být proudové – dočti ho, ať se spojení korektně uzavře
        b"".join(resp.iter_bytes())
        nonce = resp.header("NONCE")
        if not nonce:
            raise FusRejected("Server nevrátil NONCE hlavičku – protokol se mohl změnit.")
        self._encrypted_nonce = nonce
        self._nonce = decrypt_nonce(nonce)
        cookie = resp.header("Set-Cookie")
        if cookie:
            self._cookie = cookie.split(";", 1)[0]
        return self._nonce

    def _ensure_session(self) -> None:
        if not self._nonce:
            self.open_session()

    # dotazy ------------------------------------------------------------------
    def latest_version(self, model: str, csc: str = DEFAULT_CSC) -> str:
        model, csc = validate_model_csc(model, csc)
        url = f"{self.fota_base}/firmware/{csc}/{model}/version.xml"
        resp = self.http.request("GET", url,
                                 headers={"User-Agent": USER_AGENT})
        body = b"".join(resp.iter_bytes())
        if resp.status == 404:
            raise FusNotFound(
                f"Model {model} s CSC {csc} na serveru Samsungu neexistuje.")
        if resp.status != 200:
            raise FusRejected(
                f"Dotaz na verzi pro {model}/{csc} selhal (HTTP {resp.status}).")
        return parse_version_xml(body)

    def binary_inform(self, model: str, csc: str = DEFAULT_CSC,
                      version: str | None = None,
                      imei_or_serial: str = "") -> FirmwareInfo:
        model, csc = validate_model_csc(model, csc)
        if version is None:
            version = self.latest_version(model, csc)
        parts = version.split("/")
        if len(parts) == 3:      # version.xml vrací AP/CSC/CP
            version = "/".join(parts + [parts[0]])
        self._ensure_session()
        puts = [
            ("ACCESS_MODE", "2"), ("CLIENT_PRODUCT", "Smart Switch"),
            ("BINARY_NATURE", "1"), ("REQUEST_TYPE", "2"),
            ("DEVICE_FW_VERSION", version),
            ("DEVICE_LOCAL_CODE", csc), ("DEVICE_MODEL_NAME", model),
            ("LOGIC_CHECK", logic_check(version, self._nonce)),
        ]
        if imei_or_serial.strip():
            puts.append(("DEVICE_IMEI_NUMBER", imei_or_serial.strip()))
        body = _fus_msg_xml(puts)
        resp = self.http.request(
            "POST", f"{self.fus_base}/NF_SmartDownloadBinaryInform.do",
            headers=self._headers({"Content-Type": "text/xml; charset=UTF-8"}),
            body=body)
        payload = b"".join(resp.iter_bytes())
        if resp.status != 200:
            raise FusRejected(
                f"BinaryInform pro {model}/{csc} odmítnut (HTTP {resp.status}).")
        return parse_binary_inform(payload, model, csc)

    def _binary_init(self, info: FirmwareInfo) -> None:
        self._ensure_session()
        puts = [
            ("BINARY_FILE_NAME", info.filename),
            ("LOGIC_CHECK", logic_check(
                info.filename[-25:-9] if len(info.filename) > 25
                else info.filename, self._nonce)),
        ]
        resp = self.http.request(
            "POST", f"{self.fus_base}/NF_SmartDownloadBinaryInitForMass.do",
            headers=self._headers({"Content-Type": "text/xml; charset=UTF-8"}),
            body=_fus_msg_xml(puts))
        payload = b"".join(resp.iter_bytes())
        if resp.status != 200:
            raise FusRejected(
                f"BinaryInit odmítnut (HTTP {resp.status}) – stažení nelze zahájit.")
        status = _xml_fields(payload).get("Status", "200") if payload else "200"
        if status not in ("200", "S00"):
            raise FusRejected(f"BinaryInit odmítnut serverem (status {status}).")

    # stažení + dešifrování ---------------------------------------------------
    def download(self, info: FirmwareInfo, dest_dir: str | Path,
                 confirmed: bool = False,
                 progress: Callable[[int, int], None] | None = None,
                 resume: bool = True) -> DownloadResult:
        """Stáhne .enc4/.enc2 s navázáním a ověří velikost + CRC32."""
        if not confirmed:
            raise FusError(
                "Stažení firmware bylo zastaveno: chybí potvrzení uživatele "
                f"({info.model}/{info.csc}, verze {info.version}, "
                f"{info.size} bajtů).")
        self._binary_init(info)
        dest = Path(dest_dir).expanduser()
        dest.mkdir(parents=True, exist_ok=True)
        final = dest / info.filename
        part = dest / (info.filename + ".part")
        offset = part.stat().st_size if (resume and part.exists()) else 0
        if info.size and offset > info.size:
            offset = 0
        if info.size and offset == info.size and part.exists():
            part.replace(final)
            return self._verify_download(final, info, resumed_from=offset)
        url = (f"{self.fus_base}/NF_DownloadBinaryForMass.do?file="
               + urllib.parse.quote(info.model_path + info.filename, safe="/"))
        headers = self._headers()
        if offset:
            headers["Range"] = f"bytes={offset}-"
        resp = self.http.request("GET", url, headers=headers)
        if resp.status not in (200, 206):
            b"".join(resp.iter_bytes())
            raise FusRejected(
                f"Stažení firmware odmítnuto (HTTP {resp.status}).")
        resumed_from = offset if resp.status == 206 else 0
        mode = "ab" if resumed_from else "wb"
        done = resumed_from
        with part.open(mode) as fh:
            for chunk in resp.iter_bytes():
                if not chunk:
                    continue
                fh.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done, info.size)
        if info.size and done != info.size:
            raise FusError(
                f"Stažení neúplné: {done} z {info.size} bajtů. "
                f"Částečný soubor zůstal v {part} pro navázání.")
        part.replace(final)
        return self._verify_download(final, info, resumed_from=resumed_from)

    def _verify_download(self, path: Path, info: FirmwareInfo,
                         resumed_from: int = 0) -> DownloadResult:
        crc = 0
        md5 = hashlib.md5()
        size = 0
        with path.open("rb") as fh:
            while block := fh.read(1024 * 1024):
                crc = binascii.crc32(block, crc)
                md5.update(block)
                size += len(block)
        crc &= 0xFFFFFFFF
        if info.crc32 is not None and crc != info.crc32:
            raise FusError(
                f"CRC32 staženého balíčku nesouhlasí: {crc} != {info.crc32}. "
                "Soubor je poškozený, stáhni znovu.")
        return DownloadResult(path=path, size=size, crc32=crc,
                              md5=md5.hexdigest(), resumed_from=resumed_from)

    def decrypt(self, info: FirmwareInfo, encrypted_path: str | Path,
                dest_dir: str | Path | None = None,
                confirmed: bool = False,
                progress: Callable[[int, int], None] | None = None) -> Path:
        """Dešifruje .enc4/.enc2 na ZIP (proudově, AES-128-ECB)."""
        if not confirmed:
            raise FusError("Dešifrování bylo zastaveno: chybí potvrzení uživatele.")
        src = Path(encrypted_path).expanduser()
        if not src.is_file():
            raise FusError(f"Šifrovaný balíček neexistuje: {src}")
        out_dir = Path(dest_dir).expanduser() if dest_dir else src.parent
        out_dir.mkdir(parents=True, exist_ok=True)
        name = info.filename
        for suffix in (".enc4", ".enc2"):
            if name.casefold().endswith(suffix):
                name = name[: -len(suffix)]
                break
        out = out_dir / name
        key = info.decryption_key()
        total = src.stat().st_size
        if total % 16:
            raise FusError("Šifrovaný balíček nemá délku násobku 16 bajtů.")
        done = 0
        pending = b""
        with src.open("rb") as fin, out.open("wb") as fout:
            while block := fin.read(1024 * 1024):
                done += len(block)
                plain = _aes_ecb(key, block, encrypt=False)
                # poslední blok drž stranou kvůli PKCS#7 paddingu
                data = pending + plain
                if len(data) > 16:
                    fout.write(data[:-16])
                    pending = data[-16:]
                else:
                    pending = data
                if progress:
                    progress(done, total)
            fout.write(_pkcs7_unpad(pending))
        if not zipfile.is_zipfile(out):
            raise FusError(
                "Dešifrovaný soubor není platný ZIP – špatný klíč, verze "
                "nebo poškozený balíček.")
        return out

    def download_and_decrypt(self, model: str, csc: str, dest_dir: str | Path,
                             confirmed: bool = False,
                             progress: Callable[[int, int], None] | None = None,
                             imei_or_serial: str = "") -> tuple[FirmwareInfo, Path]:
        info = self.binary_inform(model, csc, imei_or_serial=imei_or_serial)
        result = self.download(info, dest_dir, confirmed=confirmed,
                               progress=progress)
        zip_path = self.decrypt(info, result.path, dest_dir,
                                confirmed=confirmed, progress=progress)
        return info, zip_path


def _fus_msg_xml(puts: list[tuple[str, str]]) -> bytes:
    root = ET.Element("FUSMsg")
    hdr = ET.SubElement(root, "FUSHdr")
    ET.SubElement(hdr, "ProtoVer").text = "1.0"
    body = ET.SubElement(root, "FUSBody")
    put = ET.SubElement(body, "Put")
    for tag, value in puts:
        elem = ET.SubElement(put, tag)
        ET.SubElement(elem, "Data").text = value
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def list_firmware_zip(zip_path: str | Path) -> dict[str, list[str]]:
    """Rozdělí obsah dešifrovaného ZIPu do slotů BL/AP/CP/CSC/HOME_CSC."""
    slots: dict[str, list[str]] = {"BL": [], "AP": [], "CP": [], "CSC": [],
                                   "HOME_CSC": [], "OTHER": []}
    with zipfile.ZipFile(zip_path) as zf:
        for name in zf.namelist():
            base = Path(name).name.upper()
            if base.startswith("HOME_CSC"):
                slots["HOME_CSC"].append(name)
            elif base.startswith("CSC"):
                slots["CSC"].append(name)
            elif base.startswith(("BL_", "BL-")):
                slots["BL"].append(name)
            elif base.startswith(("AP_", "AP-")):
                slots["AP"].append(name)
            elif base.startswith(("CP_", "CP-")):
                slots["CP"].append(name)
            else:
                slots["OTHER"].append(name)
    return slots
