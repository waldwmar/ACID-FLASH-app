import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from src.core import app_update
from src.core.device_service import Device
from src.core.device_state import (
    ScanMerger, adb_environment, classify, status_hint)


class DeviceStateTests(unittest.TestCase):
    def test_classify(self):
        self.assertEqual(classify("device"), "ready")
        self.assertEqual(classify("unauthorized"), "waiting")
        self.assertEqual(classify("offline"), "waiting")
        self.assertEqual(classify("bootloader"), "other")

    def test_hint_unauthorized(self):
        hint = status_hint([Device("ABC", "ADB", "unauthorized")])
        self.assertIn("Povolit ladění USB", hint)
        self.assertIn("Vždy povolit", hint)

    def test_grace_keeps_device_then_drops(self):
        merger = ScanMerger(grace=12)
        dev = Device("ABC", "ADB", "device")
        self.assertEqual(len(merger.merge([dev], now=100)), 1)
        kept = merger.merge([], now=105)
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0].state, "offline")
        self.assertTrue(merger.needs_retry(kept))
        self.assertEqual(merger.merge([], now=200), [])

    def test_environment_stable_key_home(self):
        env = adb_environment({"USERPROFILE": r"C:\Users\test"})
        self.assertEqual(env["HOME"], r"C:\Users\test")
        self.assertEqual(env["ANDROID_SDK_HOME"], r"C:\Users\test")
        self.assertEqual(env["ANDROID_ADB_SERVER_PORT"], "5037")


class AppUpdateTests(unittest.TestCase):
    def payload(self):
        return {"tag_name": "v0.69.0", "html_url": "https://github.com/x",
                "body": "notes", "assets": [
                    {"name": "ACID-FLASH-Setup-0.69.0-x64.exe",
                     "browser_download_url": "https://github.com/a/b.exe",
                     "size": 10},
                    {"name": "ACID-FLASH-Portable-0.69.0-x64.zip",
                     "browser_download_url": "https://github.com/a/b.zip",
                     "size": 10},
                    {"name": "SHA256SUMS.txt",
                     "browser_download_url": "https://github.com/a/s.txt",
                     "size": 10}]}

    def test_parse_any_old_version(self):
        for old in ("0.55.0", "0.66.0", "0.68.0"):
            update = app_update.parse_release(self.payload(), old)
            self.assertTrue(update.available)
            self.assertIsNotNone(update.installer)
        self.assertFalse(app_update.parse_release(
            self.payload(), "0.69.0").available)

    def test_download_verifies_checksum(self):
        data = b"installer-bytes"
        digest = hashlib.sha256(data).hexdigest()
        sums = f"{digest}  ACID-FLASH-Setup-0.69.0-x64.exe\n".encode()

        class Resp(io.BytesIO):
            headers = {}
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False

        def opener(req):
            return Resp(sums if req.full_url.endswith("s.txt") else data)

        update = app_update.parse_release(self.payload(), "0.66.0")
        with tempfile.TemporaryDirectory() as tmp:
            path = app_update.download_installer(update, tmp, opener=opener)
            self.assertEqual(path.read_bytes(), data)

    def test_bad_checksum_rejected_and_host_guard(self):
        with self.assertRaises(ValueError):
            app_update._check_url("https://evil.example/x.exe")
        self.assertEqual(
            app_update.parse_checksums("a" * 64 + "  file.exe"),
            {"file.exe": "a" * 64})


if __name__ == "__main__":
    unittest.main()
