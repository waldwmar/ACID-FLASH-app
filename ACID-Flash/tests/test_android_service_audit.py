"""BusyBox / Device Policy audit tests (restored from 0.47.0).

Converted from the original pytest-style tests to unittest so they run
under ``python -m unittest discover -s tests`` like the rest of the suite.
"""
import unittest
from types import SimpleNamespace

from src.core.android_service_audit import AndroidServiceAudit, ServiceAuditError


def make_runner(outputs):
    calls = []

    def runner(command, **kwargs):
        calls.append(command)
        value = outputs.pop(0)
        if isinstance(value, Exception):
            raise value
        return SimpleNamespace(stdout=value[0], stderr=value[1], returncode=value[2])

    return runner, calls


class AndroidServiceAuditTests(unittest.TestCase):
    def test_busybox_detected_and_root_checked(self):
        runner, calls = make_runner([
            ("/system/xbin/busybox", "", 0),
            ("/system/xbin/busybox", "", 0),
            ("BusyBox v1.36.1 (multi-call binary)\n  ls\n  sh\n  tar\n", "", 0),
        ])
        report = AndroidServiceAudit("adb", runner).inspect_busybox("serial-1")
        self.assertEqual(report.system_path, "/system/xbin/busybox")
        self.assertTrue(report.root_available)
        self.assertTrue(report.version.startswith("BusyBox"))
        self.assertTrue({"ls", "sh", "tar"}.issubset(set(report.applets)))
        self.assertEqual(len(calls), 3)

    def test_busybox_missing_is_reported_without_install(self):
        runner, _ = make_runner([("", "", 0), ("", "", 0)])
        report = AndroidServiceAudit("adb", runner).inspect_busybox("serial-1")
        self.assertEqual(report.version, "Nenainstalováno")
        self.assertTrue(any("nebyl nalezen" in note for note in report.notes))

    def test_device_owner_and_profile_owner_are_parsed(self):
        raw = """Device Owner: ComponentInfo{com.example.dpc/.AdminReceiver}
Profile Owner (User 10): ComponentInfo{com.example.work/.Admin}
Policy controller: com.example.dpc
"""
        runner, _ = make_runner([(raw, "", 0)])
        report = AndroidServiceAudit("adb", runner).inspect_device_policy("serial-1")
        self.assertIn("com.example.dpc", report.device_owner)
        self.assertEqual(len(report.profile_owners), 1)
        self.assertIn("com.example.work", report.profile_owners[0])
        self.assertIn("není důkaz", report.frp_status)

    def test_frp_is_not_claimed_from_device_owner_state(self):
        runner, _ = make_runner([("Device Owner: none\n", "", 0)])
        report = AndroidServiceAudit("adb", runner).inspect_device_policy("serial-1")
        self.assertEqual(report.device_owner, "Nenalezen")
        self.assertTrue(report.frp_status.startswith("Nezjištěno"))

    def test_invalid_serial_is_rejected_before_adb(self):
        calls = []

        def runner(*args, **kwargs):
            calls.append(args)
            raise AssertionError("runner must not be called")

        with self.assertRaises(ServiceAuditError):
            AndroidServiceAudit("adb", runner).inspect_device_policy("serial; su")
        self.assertEqual(calls, [])

    def test_adb_failure_is_reported(self):
        runner, _ = make_runner([("", "device offline", 1)])
        with self.assertRaisesRegex(ServiceAuditError, "offline"):
            AndroidServiceAudit("adb", runner).inspect_device_policy("serial-1")


if __name__ == "__main__":
    unittest.main()
