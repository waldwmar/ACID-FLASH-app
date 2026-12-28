import hashlib
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path

from src.core.retro_content import (
    check_jar,
    check_nokia_firmware,
    check_se_firmware,
    export_contacts_csv,
    export_contacts_vcard,
    make_jad,
    make_nokia_theme,
    make_rtttl,
    make_se_theme,
    parse_rtttl,
    resize_wallpaper,
    rtttl_to_midi,
    sha256_file,
)


def _make_jar(path: Path, permissions: str = "") -> Path:
    manifest = (
        "Manifest-Version: 1.0\n"
        "MIDlet-Name: Test Hra\n"
        "MIDlet-Version: 1.2\n"
        "MIDlet-Vendor: Tester\n"
        "MIDlet-1: Test Hra,,TestMidlet\n"
        "MicroEdition-Profile: MIDP-2.0\n"
        "MicroEdition-Configuration: CLDC-1.1\n"
    )
    if permissions:
        manifest += f"MIDlet-Permissions: {permissions}\n"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("META-INF/MANIFEST.MF", manifest)
        archive.writestr("TestMidlet.class", b"\xca\xfe\xba\xbe")
    return path


def _make_image(path: Path, size=(400, 300)) -> Path:
    from PIL import Image
    Image.new("RGB", size, (20, 80, 160)).save(path)
    return path


class FirmwareCheckTests(unittest.TestCase):
    def test_se_complete_and_incomplete(self):
        complete = check_se_firmware([
            "K750_R1DB001_MAIN_EU.mbn", "K750_R1DB001_FS_EU.fbn",
            "K750i_CDA102337.zip"])
        self.assertTrue(complete["ok"])
        self.assertEqual(complete["missing"], [])
        incomplete = check_se_firmware(["main.mbn"])
        self.assertFalse(incomplete["ok"])
        self.assertEqual(incomplete["missing"], ["fs", "cda"])
        duplicated = check_se_firmware(
            ["a.mbn", "b.mbn", "c.fbn", "cda.zip", "readme.txt"])
        self.assertTrue(any("Více souborů MAIN" in w
                            for w in duplicated["warnings"]))
        self.assertEqual(len(duplicated["other"]), 1)

    def test_nokia_rm_consistency(self):
        files = ["rm-123__07.21.mcusw", "rm-123__07.21.ppm_c",
                 "rm-123__07.21.image_c"]
        result = check_nokia_firmware(files, expected_rm="RM-123")
        self.assertTrue(result["ok"])
        self.assertEqual(result["rm_codes"], ["RM-123"])
        mixed = check_nokia_firmware(
            ["rm-123__07.21.mcusw", "rm-456__07.21.ppm_c",
             "rm-123__07.21.image_c"])
        self.assertFalse(mixed["ok"])
        self.assertTrue(any("různé RM" in w for w in mixed["warnings"]))
        wrong = check_nokia_firmware(files, expected_rm="456")
        self.assertFalse(wrong["ok"])
        missing = check_nokia_firmware(["rm-123.mcusw"])
        self.assertEqual(missing["missing"], ["ppm", "cnt"])

    def test_directory_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("a.mbn", "b.fbn", "cda_pack.zip"):
                Path(tmp, name).write_bytes(b"x")
            self.assertTrue(check_se_firmware(tmp)["ok"])


class JarTests(unittest.TestCase):
    def test_check_jar_and_sms_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            jar = _make_jar(
                Path(tmp) / "hra.jar",
                permissions="javax.wireless.messaging.sms.send, "
                            "javax.microedition.io.Connector.http")
            info = check_jar(jar)
            self.assertTrue(info["ok"])
            self.assertEqual(info["midlet_name"], "Test Hra")
            self.assertEqual(info["midlet_version"], "1.2")
            self.assertEqual(len(info["permissions"]), 2)
            self.assertTrue(any("SMS" in w for w in info["warnings"]))
            self.assertEqual(info["sha256"], sha256_file(jar))
            self.assertEqual(
                info["sha256"],
                hashlib.sha256(jar.read_bytes()).hexdigest())

    def test_broken_jar(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.jar"
            bad.write_bytes(b"tohle neni zip")
            info = check_jar(bad)
            self.assertFalse(info["ok"])
            self.assertTrue(info["warnings"])
            self.assertFalse(check_jar(Path(tmp) / "chybi.jar")["ok"])

    def test_make_jad(self):
        with tempfile.TemporaryDirectory() as tmp:
            jar = _make_jar(Path(tmp) / "hra.jar")
            jad = make_jad(jar)
            self.assertEqual(jad.name, "hra.jad")
            text = jad.read_text(encoding="utf-8")
            self.assertIn("MIDlet-Name: Test Hra", text)
            self.assertIn("MIDlet-Jar-URL: hra.jar", text)
            self.assertIn(f"MIDlet-Jar-Size: {jar.stat().st_size}", text)
            custom = make_jad(jar, Path(tmp) / "sub" / "x.jad",
                              jar_url="https://example.invalid/hra.jar")
            self.assertIn("example.invalid",
                          custom.read_text(encoding="utf-8"))


class ThemeAndWallpaperTests(unittest.TestCase):
    def test_nokia_and_se_themes(self):
        with tempfile.TemporaryDirectory() as tmp:
            image = _make_image(Path(tmp) / "obrazek.png")
            nth = make_nokia_theme(image, Path(tmp) / "tema.nth",
                                   name="Moje téma", width=240, height=320)
            with zipfile.ZipFile(nth) as archive:
                self.assertIn("theme.xml", archive.namelist())
                self.assertIn("wallpaper.jpg", archive.namelist())
                self.assertIn("Moje téma",
                              archive.read("theme.xml").decode("utf-8"))
            thm = make_se_theme(image, Path(tmp) / "tema.thm")
            with tarfile.open(thm) as archive:
                self.assertIn("Theme.xml", archive.getnames())
                self.assertIn("standby.jpg", archive.getnames())

    def test_resize_wallpaper(self):
        with tempfile.TemporaryDirectory() as tmp:
            from PIL import Image
            image = _make_image(Path(tmp) / "velky.png", size=(800, 600))
            out = resize_wallpaper(image, Path(tmp) / "tapeta.jpg", 240, 320)
            with Image.open(out) as resized:
                self.assertEqual(resized.size, (240, 320))
            with self.assertRaises(ValueError):
                resize_wallpaper(image, Path(tmp) / "x.jpg", 0, 320)


class RtttlMidiTests(unittest.TestCase):
    def test_make_and_parse_rtttl(self):
        text = make_rtttl("Test", "4c,4d,8e6,4p,2g#")
        self.assertEqual(text, "Test:d=4,o=5,b=120:4c,4d,8e6,4p,2g#")
        parsed = parse_rtttl(text)
        self.assertEqual(len(parsed["notes"]), 5)
        self.assertIsNone(parsed["notes"][3]["midi"])  # rest
        self.assertEqual(parsed["notes"][0]["midi"], 72)  # C5
        with tempfile.TemporaryDirectory() as tmp:
            out = make_rtttl("Test", ["4c", "4d"], Path(tmp) / "t.rtttl")
            self.assertTrue(out.read_text(encoding="utf-8")
                            .startswith("Test:"))

    def test_invalid_rtttl(self):
        for bad in ("Test:d=4,o=5,b=120:4x", "Test:d=3,o=5,b=120:4c",
                    "Test:d=4,o=9,b=120:4c", "bez dvojtecek",
                    "Test:d=4,o=5,b=120:"):
            with self.assertRaises(ValueError, msg=bad):
                parse_rtttl(bad)

    def test_rtttl_to_midi(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = rtttl_to_midi("Test:d=4,o=5,b=120:4c,4p,8e.,2g",
                                Path(tmp) / "test.mid")
            data = out.read_bytes()
            self.assertTrue(data.startswith(b"MThd"))
            self.assertIn(b"MTrk", data)
            # Note-on for C5 (72) and note-off must be present.
            self.assertIn(bytes([0x90, 72, 100]), data)
            self.assertIn(bytes([0x80, 72, 0]), data)
            self.assertTrue(data.endswith(b"\xff\x2f\x00"))


class ContactExportTests(unittest.TestCase):
    CONTACTS = [{"name": "Máma; doma", "number": "+420777123456"},
                {"name": "Petr", "number": "777000111"}]

    def test_vcard_and_csv(self):
        vcard = export_contacts_vcard(self.CONTACTS)
        self.assertIn("BEGIN:VCARD", vcard)
        self.assertIn("FN:Máma\\; doma", vcard)
        self.assertIn("TEL;TYPE=CELL:+420777123456", vcard)
        csv_text = export_contacts_csv(self.CONTACTS)
        self.assertTrue(csv_text.startswith("name,number"))
        self.assertIn("Petr,777000111", csv_text)
        with tempfile.TemporaryDirectory() as tmp:
            out = export_contacts_vcard(self.CONTACTS,
                                        Path(tmp) / "kontakty.vcf")
            self.assertTrue(out.is_file())
            self.assertIn(b"\r\n", out.read_bytes())


if __name__ == "__main__":
    unittest.main()
