import base64
import binascii
import hashlib
import io
import struct
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path

from src.core import samsung_fus as fus
from src.core import odin_protocol as odin
from src.core import edl_protocol as edl
from src.core import spflash_protocol as spf


# ---------------------------------------------------------------- FUS mock
NONCE = "0123456789abcdef"
VERSION = "S911BXXU3AXAA/S911BOXM3AXAA/S911BXXU3AXAA/S911BXXU3AXAA"
LOGIC_FACTORY = "a1b2c3d4e5f6g7h8"


def make_zip_bytes() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name in ("BL_S911BXXU3AXAA.tar.md5", "AP_S911BXXU3AXAA.tar.md5",
                     "CP_S911BXXU3AXAA.tar.md5",
                     "CSC_OMC_OXM_S911BOXM3AXAA.tar.md5",
                     "HOME_CSC_OMC_OXM_S911BOXM3AXAA.tar.md5"):
            zf.writestr(name, b"x" * 64)
    return buf.getvalue()


def encrypt_ecb(data: bytes, key: bytes) -> bytes:
    pad = 16 - len(data) % 16
    data = data + bytes([pad]) * pad
    return fus._aes_ecb(key, data, encrypt=True)


class MockFusHttp:
    def __init__(self, enc: bytes, crc: int, size: int):
        self.enc = enc
        self.crc = crc
        self.size = size
        self.requests = []

    def request(self, method, url, headers=None, body=None):
        self.requests.append((method, url, headers or {}, body))
        if url.endswith("/version.xml"):
            xml = (f"<versioninfo><firmware><version>"
                   f"<latest>{VERSION}</latest></version></firmware>"
                   f"</versioninfo>").encode()
            return fus.HttpResponse(200, {}, xml)
        if "DownloadGenerateNonce" in url:
            raw = fus._aes_cbc(fus._KEY1, fus._KEY1[:16],
                               fus._pkcs7_pad(NONCE.encode()), encrypt=True)
            return fus.HttpResponse(
                200, {"NONCE": base64.b64encode(raw).decode(),
                      "Set-Cookie": "JSESSIONID=abc; Path=/"}, b"<FUSMsg/>")
        if "DownloadBinaryInform" in url:
            xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<FUSMsg><FUSBody><Results><Status>200</Status>
<LATEST_FW_VERSION><Data>{VERSION}</Data></LATEST_FW_VERSION></Results>
<Put><CmdID>1</CmdID>
<BINARY_CRC><Data>{self.crc}</Data></BINARY_CRC>
<BINARY_NAME><Data>SM-S911B_3_20260101000000_abcdef_fac.zip.enc4</Data></BINARY_NAME>
<BINARY_BYTE_SIZE><Data>{self.size}</Data></BINARY_BYTE_SIZE>
<DEVICE_MODEL_NAME><Data>SM-S911B</Data></DEVICE_MODEL_NAME>
<DEVICE_LOCAL_CODE><Data>EUX</Data></DEVICE_LOCAL_CODE>
<MODEL_PATH><Data>/neofus/910/</Data></MODEL_PATH>
<BINARY_NATURE><Data>1</Data></BINARY_NATURE>
<LOGIC_VALUE_FACTORY><Data>{LOGIC_FACTORY}</Data></LOGIC_VALUE_FACTORY>
<DEVICE_BOOT_FILE><Data>BL_S911BXXU3AXAA.tar.md5</Data></DEVICE_BOOT_FILE>
<DEVICE_PDA_CODE1_FILE><Data>AP_S911BXXU3AXAA.tar.md5</Data></DEVICE_PDA_CODE1_FILE>
<DEVICE_PHONE_FONT_FILE><Data>CP_S911BXXU3AXAA.tar.md5</Data></DEVICE_PHONE_FONT_FILE>
<DEVICE_CSC_FILE><Data>CSC_OMC_OXM_S911BOXM3AXAA.tar.md5</Data></DEVICE_CSC_FILE>
</Put></FUSBody></FUSMsg>""".encode()
            return fus.HttpResponse(200, {}, xml)
        if "DownloadBinaryInitForMass" in url:
            return fus.HttpResponse(
                200, {}, b"<FUSMsg><FUSBody><Results><Status>200</Status>"
                         b"</Results></FUSBody></FUSMsg>")
        if "DownloadBinaryForMass" in url:
            range_header = (headers or {}).get("Range", "")
            if range_header.startswith("bytes="):
                offset = int(range_header[6:].rstrip("-"))
                return fus.HttpResponse(206, {}, self.enc[offset:])
            return fus.HttpResponse(200, {}, self.enc)
        return fus.HttpResponse(404, {}, b"")


class SamsungFusTests(unittest.TestCase):
    def setUp(self):
        self.zip_bytes = make_zip_bytes()
        self.key = fus.enc4_key(VERSION, LOGIC_FACTORY)
        self.enc = encrypt_ecb(self.zip_bytes, self.key)
        self.crc = binascii.crc32(self.enc) & 0xFFFFFFFF
        self.http = MockFusHttp(self.enc, self.crc, len(self.enc))
        self.client = fus.SamsungFusClient(http=self.http)

    def test_aes_pure_python_known_vector(self):
        key = bytes.fromhex("000102030405060708090a0b0c0d0e0f")
        plain = bytes.fromhex("00112233445566778899aabbccddeeff")
        cipher = fus._aes_block_pure(key, plain, encrypt=True)
        self.assertEqual(cipher.hex(), "69c4e0d86a7b0430d8cdb78070b4c55a")
        self.assertEqual(fus._aes_block_pure(key, cipher, encrypt=False),
                         plain)
        key256 = bytes(range(32))
        cipher256 = fus._aes_block_pure(key256, plain, encrypt=True)
        self.assertEqual(
            fus._aes_block_pure(key256, cipher256, encrypt=False), plain)

    def test_logic_check_and_nonce_roundtrip(self):
        self.assertEqual(fus.logic_check("abcdefghijklmnop", "\x00\x11\x22"),
                         "abc")
        raw = fus._aes_cbc(fus._KEY1, fus._KEY1[:16],
                           fus._pkcs7_pad(NONCE.encode()), encrypt=True)
        self.assertEqual(
            fus.decrypt_nonce(base64.b64encode(raw).decode()), NONCE)
        self.assertTrue(fus.nonce_signature(NONCE))

    def test_latest_version_and_binary_inform(self):
        self.assertEqual(self.client.latest_version("SM-S911B"), VERSION)
        info = self.client.binary_inform("SM-S911B")  # výchozí CSC EUX
        self.assertEqual(info.csc, "EUX")
        self.assertEqual(info.version, VERSION)
        self.assertEqual(info.size, len(self.enc))
        self.assertEqual(info.crc32, self.crc)
        self.assertEqual(set(info.files), {"BL", "AP", "CP", "CSC"})
        self.assertTrue(info.is_enc4)
        # Authorization hlavička se poslala a obsahuje nonce+signature
        inform = [r for r in self.http.requests
                  if "BinaryInform" in r[1]][0]
        self.assertIn("FUS nonce=", inform[2]["Authorization"])
        self.assertIn(b"LOGIC_CHECK", inform[3])

    def test_download_resume_verify_and_decrypt(self):
        info = self.client.binary_inform("SM-S911B", "EUX")
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(fus.FusError):
                self.client.download(info, tmp)  # bez potvrzení
            part = Path(tmp) / (info.filename + ".part")
            half = len(self.enc) // 2
            part.write_bytes(self.enc[:half])
            progress = []
            result = self.client.download(
                info, tmp, confirmed=True,
                progress=lambda d, t: progress.append((d, t)))
            self.assertEqual(result.resumed_from, half)
            self.assertEqual(result.crc32, self.crc)
            self.assertEqual(result.md5, hashlib.md5(self.enc).hexdigest())
            self.assertTrue(progress)
            zip_path = self.client.decrypt(info, result.path, tmp,
                                           confirmed=True)
            self.assertEqual(zip_path.read_bytes(), self.zip_bytes)
            slots = fus.list_firmware_zip(zip_path)
            self.assertEqual(len(slots["BL"]), 1)
            self.assertEqual(len(slots["HOME_CSC"]), 1)

    def test_not_found_and_validation(self):
        class NotFound:
            def request(self, method, url, headers=None, body=None):
                return fus.HttpResponse(404, {}, b"")
        client = fus.SamsungFusClient(http=NotFound())
        with self.assertRaises(fus.FusNotFound):
            client.latest_version("SM-XXXX", "EUX")
        with self.assertRaises(fus.FusError):
            fus.validate_model_csc("SM S911B", "EUX")
        with self.assertRaises(fus.FusError):
            fus.validate_model_csc("SM-S911B", "EUROPE")
        self.assertEqual(fus.validate_model_csc("sm-s911b"), ("SM-S911B", "EUX"))

    def test_rejected_binary_inform(self):
        xml = (b"<FUSMsg><FUSBody><Results><Status>408</Status>"
               b"</Results></FUSBody></FUSMsg>")
        with self.assertRaises(fus.FusRejected):
            fus.parse_binary_inform(xml, "SM-S911B", "EUX")

    def test_enc2_key_and_decrypt_bytes(self):
        key = fus.enc2_key("EUX", "SM-S911B", "S911BXXU3AXAA")
        enc = encrypt_ecb(b"hello firmware!!", key)
        self.assertEqual(fus.decrypt_firmware_bytes(enc, key),
                         b"hello firmware!!")


# ---------------------------------------------------------------- Odin mock
class MockTransport:
    """Fronta bajtů od zařízení; zápisy se zaznamenávají."""

    def __init__(self, incoming: bytes = b""):
        self.incoming = bytearray(incoming)
        self.written = bytearray()

    def write(self, data: bytes) -> int:
        self.written += data
        return len(data)

    def read(self, size: int) -> bytes:
        chunk = bytes(self.incoming[:size])
        del self.incoming[:size]
        return chunk


def ack(cmd: int, value: int = 0) -> bytes:
    return struct.pack("<II", cmd, value)


def make_pit() -> bytes:
    entry = odin.PitEntry(
        binary_type=0, device_type=8, identifier=42, attributes=0,
        update_attributes=0, block_size_or_offset=0, block_count=100,
        file_offset=0, file_size=0, partition_name="BOOT",
        flash_filename="boot.img", fota_filename="")
    return odin.build_pit([entry], gang="COM_TAR2", project="SM8650")


def make_tar_md5(path: Path, member: str = "boot.img",
                 data: bytes = b"B" * 1000) -> Path:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        info = tarfile.TarInfo(member)
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    tar_bytes = buf.getvalue()
    path.write_bytes(tar_bytes + hashlib.md5(tar_bytes).hexdigest().encode())
    return path


class OdinTests(unittest.TestCase):
    def test_pit_parse_roundtrip(self):
        pit = odin.parse_pit(make_pit())
        self.assertEqual(pit.gang, "COM_TAR2")
        self.assertEqual(pit.entries[0].partition_name, "BOOT")
        self.assertEqual(pit.by_flash_filename("boot.img").identifier, 42)
        with self.assertRaises(odin.OdinError):
            odin.parse_pit(b"\x00" * 64)

    def test_handshake_session_and_read_pit(self):
        pit_bytes = make_pit()
        incoming = b"LOKE" + ack(odin.CMD_SESSION, 0x38000)
        incoming += ack(odin.CMD_PIT, len(pit_bytes))
        for offset in range(0, len(pit_bytes), 500):
            incoming += pit_bytes[offset:offset + 500]
        incoming += ack(odin.CMD_PIT, 0)
        client = odin.OdinClient(MockTransport(incoming))
        session = client.begin_session()
        self.assertEqual(session.protocol_version, 3)
        self.assertEqual(session.part_size, odin.PART_SIZE_V3)
        self.assertTrue(session.supports_lz4)
        pit = client.read_pit()
        self.assertEqual(pit.entries[0].flash_filename, "boot.img")
        self.assertTrue(client.transport.written.startswith(b"ODIN"))

    def test_flash_plan_validation(self):
        pit = odin.parse_pit(make_pit())
        with tempfile.TemporaryDirectory() as tmp:
            ap = make_tar_md5(Path(tmp) / "AP_S911BXXU3AXAA.tar.md5")
            csc = make_tar_md5(Path(tmp) / "CSC_OMC_OXM_S911BOXM3AXAA.tar.md5")
            home = make_tar_md5(
                Path(tmp) / "HOME_CSC_OMC_OXM_S911BOXM3AXAA.tar.md5")
            plan = odin.build_flash_plan([ap, csc], pit=pit, device_sw_rev=3)
            self.assertTrue(plan.wipes_data)
            self.assertTrue(any("WIPE" in w for w in plan.warnings))
            self.assertTrue(all(f.md5_verified for f in plan.files))
            with self.assertRaises(odin.OdinError):  # CSC + HOME_CSC
                odin.build_flash_plan([csc, home], pit=pit)
            with self.assertRaises(odin.OdinError):  # downgrade SW REV
                odin.build_flash_plan([ap], pit=pit, device_sw_rev=5)
            plan_home = odin.build_flash_plan([ap, home], pit=pit)
            self.assertFalse(plan_home.wipes_data)
            self.assertTrue(any("HOME_CSC" in w for w in plan_home.warnings))
            bad = Path(tmp) / "AP_S911BXXU3AXAA_bad.tar.md5"
            bad.write_bytes(ap.read_bytes()[:-1] + b"0")
            with self.assertRaises(odin.OdinError):  # MD5 nesouhlasí
                odin.build_flash_plan([bad], pit=pit)

    def test_flash_with_mock_transport(self):
        pit = odin.parse_pit(make_pit())
        with tempfile.TemporaryDirectory() as tmp:
            ap = make_tar_md5(Path(tmp) / "AP_S911BXXU3AXAA.tar.md5")
            plan = odin.build_flash_plan([ap], pit=pit)
            incoming = b"LOKE" + ack(odin.CMD_SESSION, 0x20000)
            # 0x66/0, 0x66/2, datový blok, 0x66/3
            incoming += ack(odin.CMD_FILE) * 4
            client = odin.OdinClient(MockTransport(incoming))
            with self.assertRaises(odin.OdinError):
                client.flash(plan)  # bez potvrzení
            progress = []
            client.flash(plan, confirmed=True,
                         progress=lambda s, d, t: progress.append((s, d, t)))
            self.assertTrue(progress)
            self.assertIn(b"B" * 100, bytes(client.transport.written))

    def test_sw_rev_and_slot(self):
        self.assertEqual(odin.extract_sw_rev("BL_S911BXXU3AXAA.tar.md5"), 3)
        self.assertEqual(odin.classify_slot("HOME_CSC_x.tar.md5"), "HOME_CSC")
        self.assertIsNone(odin.classify_slot("random.tar.md5"))
        self.assertTrue(odin.is_download_mode_device(0x04E8, 0x685D))


# ---------------------------------------------------------------- EDL mock
def sahara_packet(cmd: int, *ints: int) -> bytes:
    length = 8 + 4 * len(ints)
    return struct.pack(f"<{2 + len(ints)}I", cmd, length, *ints)


class EdlTests(unittest.TestCase):
    def test_detection(self):
        self.assertTrue(edl.is_edl_device(0x05C6, 0x9008))
        self.assertTrue(edl.is_edl_device(None, None,
                                          "Qualcomm HS-USB QDLoader 9008"))
        self.assertFalse(edl.is_edl_device(0x05C6, 0x1234))

    def test_sahara_upload_and_firehose(self):
        loader = b"L" * 100
        hello = sahara_packet(edl.SAHARA_HELLO, 2, 1, 0, 0, 0, 0, 0, 0, 0, 0)
        incoming = hello
        incoming += sahara_packet(edl.SAHARA_READ_DATA, 13, 0, 100)
        incoming += sahara_packet(edl.SAHARA_END_IMAGE_TX, 13, 0)
        incoming += sahara_packet(edl.SAHARA_DONE_RESP, 1)
        incoming += (b'<?xml version="1.0"?><data>'
                     b'<response value="ACK" MaxPayloadSizeToTargetInBytes="1048576"/>'
                     b"</data>")
        incoming += (b'<?xml version="1.0"?><data>'
                     b'<log value="{&quot;block_size&quot;: 4096}"/>'
                     b'<log value="block_size: 4096 total_blocks: 1000"/>'
                     b'<response value="ACK"/></data>')
        incoming += (b'<?xml version="1.0"?><data><response value="ACK"/>'
                     b"</data>") * 2  # program: ACK + ACK po datech
        transport = MockTransport(incoming)
        client = edl.EdlClient(transport)
        with tempfile.TemporaryDirectory() as tmp:
            loader_path = Path(tmp) / "prog_firehose_ddr.elf"
            loader_path.write_bytes(loader)
            with self.assertRaises(edl.EdlError):
                client.upload_loader(loader_path)  # bez potvrzení
            with self.assertRaises(edl.EdlError):
                client.upload_loader(loader_path, confirmed=True,
                                     expected_sha256="0" * 64)
            result = client.upload_loader(
                loader_path, confirmed=True,
                expected_sha256=hashlib.sha256(loader).hexdigest())
            self.assertEqual(result.bytes_sent, 100)
            self.assertTrue(client.loader_loaded)
        self.assertIn(loader, bytes(transport.written))
        attrs = client.configure("ufs")
        self.assertEqual(attrs.get("MaxPayloadSizeToTargetInBytes"), "1048576")
        info = client.get_storage_info(0)
        self.assertEqual(info["block_size"], 4096)
        with self.assertRaises(edl.EdlError):
            client.program_sectors(0, 0, b"x" * 4096)  # bez potvrzení
        client.program_sectors(0, 0, b"x" * 4096, confirmed=True,
                               label="boot")
        self.assertIn(b"<program", bytes(transport.written))

    def test_firehose_requires_loader(self):
        client = edl.EdlClient(MockTransport())
        with self.assertRaises(edl.EdlError):
            client.configure()


# ---------------------------------------------------------------- SP Flash
SCATTER = """general:
  config_version: V1.1.2
  platform: MT6765
  project: testproj
  storage: EMMC
- partition_index: SYS0
  partition_name: preloader
  file_name: preloader.bin
  is_download: true
  type: SV5_BL_BIN
  linear_start_addr: 0x0
  physical_start_addr: 0x0
  partition_size: 0x40000
  region: EMMC_BOOT_1
- partition_index: SYS1
  partition_name: boot
  file_name: boot.img
  is_download: true
  type: NORMAL_ROM
  linear_start_addr: 0x40000
  physical_start_addr: 0x40000
  partition_size: 0x2000000
  region: EMMC_USER
- partition_index: SYS2
  partition_name: nvram
  file_name: nvram.img
  is_download: true
  type: NORMAL_ROM
  linear_start_addr: 0x2040000
  physical_start_addr: 0x2040000
  partition_size: 0x500000
  region: EMMC_USER
- partition_index: SYS3
  partition_name: userdata
  file_name: userdata.img
  is_download: true
  type: NORMAL_ROM
  linear_start_addr: 0x2540000
  physical_start_addr: 0x2540000
  partition_size: 0x10000000
  region: EMMC_USER
"""


class SpFlashTests(unittest.TestCase):
    def test_detection_and_scatter_parse(self):
        self.assertEqual(spf.is_mtk_device(0x0E8D, 0x0003), "brom")
        self.assertEqual(spf.is_mtk_device(0x0E8D, 0x2000), "preloader")
        scatter = spf.parse_scatter(SCATTER)
        self.assertEqual(scatter.platform, "MT6765")
        self.assertEqual(len(scatter.partitions), 4)
        self.assertEqual(scatter.partition("boot").partition_size, 0x2000000)

    def test_download_only_plan_skips_protected(self):
        scatter = spf.parse_scatter(SCATTER)
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("preloader.bin", "boot.img", "nvram.img",
                         "userdata.img"):
                (Path(tmp) / name).write_bytes(b"x" * 128)
            plan = spf.build_download_only_plan(scatter, tmp)
            names = [i.partition.name for i in plan.items]
            self.assertEqual(names, ["boot"])  # preloader/nvram/userdata ven
            self.assertEqual(plan.mode, "Download Only")
            plan2 = spf.build_download_only_plan(
                scatter, tmp, include_preloader=True)
            self.assertIn("preloader",
                          [i.partition.name for i in plan2.items])
            self.assertNotIn("nvram",
                             [i.partition.name for i in plan2.items])
        with self.assertRaises(spf.SpFlashError):
            spf.format_all()

    def test_brom_handshake_and_info(self):
        incoming = bytes([0x5F, 0xF5, 0xAF, 0xFA])
        incoming += bytes([spf.CMD_GET_HW_CODE])
        incoming += struct.pack(">HHHH", 0x6765, 0x8A00, 0xCA00, 0x0000)
        incoming += bytes([spf.CMD_GET_TARGET_CONFIG])
        incoming += struct.pack(">I", 0x3) + b"\x00\x00"
        client = spf.BromClient(MockTransport(incoming))
        info = client.read_info()
        self.assertEqual(info.hw_code, 0x6765)
        self.assertTrue(info.secure_boot)
        self.assertTrue(info.sla_enabled)
        with self.assertRaises(spf.SpFlashError):
            client.send_da()


if __name__ == "__main__":
    unittest.main()
