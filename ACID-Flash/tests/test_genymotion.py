import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from src.core.genymotion import GenymotionDevice, GenymotionError, GenymotionManager

LIST_JSON = json.dumps({"instances": [
    {"name": "Pixel 8", "uuid": "844b2f88-c9a0-4f4b-b18c-a722496b4f81",
     "state": "on", "adb_serial": "127.0.0.1:6555", "adb_serial_port": 6555},
    {"name": "Galaxy S24", "uuid": "11111111-2222-3333-4444-555555555555",
     "state": "off", "adb_serial": "127.0.0.1:6554", "adb_serial_port": 6554},
]})


def fake_runner_factory(calls):
    def runner(args, **kwargs):
        calls.append(args)
        joined = " ".join(args)
        if args[-1] == "version":
            return subprocess.CompletedProcess(args, 0, "Version  : 3.12.0\n", "")
        if "admin list" in joined:
            return subprocess.CompletedProcess(args, 0, LIST_JSON, "")
        if "admin start" in joined or "admin stop" in joined:
            return subprocess.CompletedProcess(args, 0, "{}", "")
        if "connect" in args:
            return subprocess.CompletedProcess(args, 0, f"connected to {args[-1]}\n", "")
        return subprocess.CompletedProcess(args, 1, "", "unknown")
    return runner


class GenymotionTests(unittest.TestCase):
    def _manager(self, temp, calls):
        gmtool = Path(temp) / "gmtool.exe"
        gmtool.touch()
        return GenymotionManager(gmtool, adb_path="adb", runner=fake_runner_factory(calls))

    def test_status_lists_devices(self):
        with tempfile.TemporaryDirectory() as temp:
            calls = []
            status = self._manager(temp, calls).status()
            self.assertTrue(status.installed)
            self.assertEqual(status.version, "3.12.0")
            self.assertEqual([d.name for d in status.devices], ["Galaxy S24", "Pixel 8"])
            pixel = status.devices[1]
            self.assertTrue(pixel.running)
            self.assertEqual(pixel.adb_serial, "127.0.0.1:6555")
            self.assertIn(["--format", "json", "admin", "list"],
                          [c[1:] for c in calls])

    def test_missing_installation(self):
        manager = GenymotionManager("/nonexistent/gmtool.exe",
                                    runner=fake_runner_factory([]))
        # Default candidates / PATH may exist on a dev machine; force missing.
        manager.gmtool = lambda: None
        status = manager.status()
        self.assertFalse(status.installed)
        self.assertIn("Personal Use", status.message)
        with self.assertRaises(GenymotionError):
            manager.list_devices()

    def test_start_stop_use_uuid_and_free_admin_commands(self):
        with tempfile.TemporaryDirectory() as temp:
            calls = []
            manager = self._manager(temp, calls)
            device = GenymotionDevice("Galaxy S24", "11111111-2222-3333-4444-555555555555",
                                      "off", "127.0.0.1:6554")
            fresh = manager.start_device(device)
            self.assertEqual(fresh.name, "Galaxy S24")
            self.assertIn("admin start 11111111-2222-3333-4444-555555555555",
                          " ".join(calls[-2]))
            message = manager.stop_device(device)
            self.assertIn("zastaveno", message)
            self.assertNotIn("adbconnect", " ".join(" ".join(c) for c in calls))

    def test_connect_adb_uses_plain_adb_connect(self):
        with tempfile.TemporaryDirectory() as temp:
            calls = []
            manager = self._manager(temp, calls)
            device = GenymotionDevice("Pixel 8", "844b2f88-c9a0-4f4b-b18c-a722496b4f81",
                                      "on", "127.0.0.1:6555")
            self.assertEqual(manager.connect_adb(device), "127.0.0.1:6555")
            self.assertEqual(calls[-1], ["adb", "connect", "127.0.0.1:6555"])

    def test_connect_adb_rejects_bad_serial(self):
        with tempfile.TemporaryDirectory() as temp:
            manager = self._manager(temp, [])
            device = GenymotionDevice("Pixel 8", "uuid", "on", "evil; rm -rf")
            with self.assertRaises(GenymotionError):
                manager.connect_adb(device)

    def test_gmtool_json_error_is_surfaced(self):
        def runner(args, **kwargs):
            return subprocess.CompletedProcess(
                args, 16, json.dumps({"message": "Device not found",
                                      "exit_code_desc": "DEVICE_NOT_FOUND"}), "")
        with tempfile.TemporaryDirectory() as temp:
            gmtool = Path(temp) / "gmtool.exe"
            gmtool.touch()
            manager = GenymotionManager(gmtool, runner=runner)
            with self.assertRaises(GenymotionError) as ctx:
                manager.list_devices()
            self.assertIn("Device not found", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
