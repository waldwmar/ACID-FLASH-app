import hashlib
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace

from src.core import recovery_center as rc


def fake_runner(responses):
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        key = " ".join(command[3:]) if len(command) > 3 else " ".join(command)
        for pattern, (code, out, err) in responses.items():
            if pattern in key or pattern in " ".join(command):
                return SimpleNamespace(returncode=code, stdout=out, stderr=err)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    run.calls = calls
    return run


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.catalog = rc.load_catalog()

    def test_all_tools_have_versions_guides_and_links(self):
        for tool in rc.TOOLS:
            info = rc.tool_info(self.catalog, tool)
            self.assertTrue(info["official"].startswith("https://"))
            self.assertTrue(rc.offline_versions(self.catalog, tool))
            self.assertGreaterEqual(len(rc.guides(self.catalog, tool)), 5)

    def test_device_page_urls(self):
        self.assertEqual(rc.device_page_url(self.catalog, "twrp", "alioth"),
                         "https://eu.dl.twrp.me/alioth/")
        self.assertEqual(rc.device_page_url(self.catalog, "orangefox", "alioth"),
                         "https://orangefox.download/device/alioth")
        with self.assertRaises(rc.RecoveryCenterError):
            rc.device_page_url(self.catalog, "twrp", "../etc")

    def test_download_host_allowlist(self):
        rc.check_download_host(self.catalog, "twrp",
                               "https://eu.dl.twrp.me/alioth/twrp.img")
        with self.assertRaises(rc.RecoveryCenterError):
            rc.check_download_host(self.catalog, "twrp",
                                   "https://evil.example/twrp.img")
        with self.assertRaises(rc.RecoveryCenterError):
            rc.check_download_host(self.catalog, "orangefox",
                                   "http://orangefox.download/x.zip")


class ParsingTests(unittest.TestCase):
    def test_parse_twrp_listing(self):
        html = ('<a href="twrp-3.7.1_12-0-alioth.img">x</a>'
                '<a href="twrp-3.7.0_12-0-other.img">y</a>')
        entries = rc.parse_twrp_listing(html, "alioth")
        self.assertEqual(len(entries), 1)
        self.assertIn("3.7.1", entries[0].version)

    def test_parse_orangefox_page(self):
        html = '<a href="/files/OrangeFox-R12.0-Stable-alioth.zip">x</a>'
        entries = rc.parse_orangefox_page(html, "alioth")
        self.assertEqual(len(entries), 1)
        self.assertIn("R12.0", entries[0].version)

    def test_parse_magisk_releases(self):
        payload = json.dumps([{"tag_name": "v28.1", "name": "Magisk v28.1",
                               "assets": [{"name": "Magisk-v28.1.apk",
                                           "browser_download_url": "https://github.com/x.apk"},
                                          {"name": "notes.txt",
                                           "browser_download_url": "https://github.com/n"}]}])
        entries = rc.parse_magisk_releases(payload)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].version, "v28.1")


class DownloadTests(unittest.TestCase):
    def test_download_with_hash(self):
        catalog = rc.load_catalog()
        data = b"recovery-image"
        digest = hashlib.sha256(data).hexdigest()

        def opener(request):
            return io.BytesIO(data)

        with tempfile.TemporaryDirectory() as tmp:
            result = rc.download_file(
                catalog, "twrp", "https://eu.dl.twrp.me/alioth/twrp.img",
                Path(tmp) / "twrp.img", digest, opener=opener)
            self.assertTrue(result["hash_verified"])
            with self.assertRaises(rc.RecoveryCenterError):
                rc.download_file(catalog, "twrp",
                                 "https://eu.dl.twrp.me/alioth/twrp.img",
                                 Path(tmp) / "bad.img", "0" * 64, opener=opener)

    def test_extract_recovery_image(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "OrangeFox.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("recovery.img", b"img")
                zf.writestr("META-INF/update-binary", b"x")
            extracted = rc.extract_recovery_image(archive, Path(tmp) / "out")
            self.assertEqual(extracted.read_bytes(), b"img")


class InstallPlanTests(unittest.TestCase):
    def setUp(self):
        self.center = rc.RecoveryCenter("adb", "fastboot", runner=fake_runner({}))
        self.tmp = tempfile.TemporaryDirectory()
        self.image = Path(self.tmp.name) / "twrp-3.7.1-alioth.img"
        self.image.write_bytes(b"img")
        self.device = rc.DeviceInfo(serial="ABC123", mode="fastboot",
                                    codename="alioth", slot="a", unlocked=True,
                                    partitions=("recovery", "boot"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_boot_plan(self):
        plan = self.center.build_install_plan("twrp", self.device, str(self.image))
        self.assertEqual(plan.mode, "boot")
        self.assertEqual(plan.commands[0][0], "boot")

    def test_wrong_codename_rejected(self):
        other = Path(self.tmp.name) / "twrp-3.7.1-vayu.img"
        other.write_bytes(b"img")
        with self.assertRaises(rc.RecoveryCenterError):
            self.center.build_install_plan("twrp", self.device, str(other))

    def test_locked_bootloader_rejected(self):
        locked = rc.DeviceInfo(serial="ABC123", mode="fastboot",
                               codename="alioth", unlocked=False)
        with self.assertRaises(rc.RecoveryCenterError):
            self.center.build_install_plan("orangefox", locked, str(self.image))

    def test_flash_requires_typed_confirmation(self):
        plan = self.center.build_install_plan(
            "twrp", self.device, str(self.image), mode="flash")
        with self.assertRaises(rc.RecoveryCenterError):
            self.center.execute_install_plan(plan, confirmed=True)
        with self.assertRaises(rc.RecoveryCenterError):
            self.center.execute_install_plan(plan, confirmed=False,
                                             typed_confirmation="FLASH")


class MagiskSettingsTests(unittest.TestCase):
    def test_settings_and_denylist(self):
        runner = fake_runner({
            "SELECT key,value": (0, "key=zygisk|value=1\nkey=denylist|value=0\n", ""),
            "--denylist status": (0, "Denylist is enforced", ""),
            "--denylist ls": (0, "com.example.app\n", ""),
        })
        center = rc.RecoveryCenter("adb", "fastboot", runner=runner)
        settings = center.magisk_settings("ABC123")
        self.assertEqual(settings["zygisk"], "1")
        self.assertEqual(center.denylist("ABC123"), ["com.example.app"])
        with self.assertRaises(rc.RecoveryCenterError):
            center.set_magisk_setting("ABC123", "evil", True)
        with self.assertRaises(rc.RecoveryCenterError):
            center.denylist_change("ABC123", "not a package", True)

    def test_module_install_requires_confirmation(self):
        center = rc.RecoveryCenter("adb", "fastboot", runner=fake_runner({}))
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "module.zip"
            archive.write_bytes(b"zip")
            with self.assertRaises(rc.RecoveryCenterError):
                center.install_magisk_module("ABC123", str(archive))


if __name__ == "__main__":
    unittest.main()
