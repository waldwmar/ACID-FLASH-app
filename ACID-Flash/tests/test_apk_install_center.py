import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock

from src.core.apk_install_center import APKInstallCenter, InstallOptions, explain_install_error
from src.core.apk_manager import APKManagerError


class FakeManager:
    def __init__(self):
        self.calls = []
        self.props = {"ro.product.brand": "Xiaomi", "ro.product.model": "Redmi Note 11 Pro",
                      "ro.build.version.release": "14", "ro.miui.ui.version.name": "V14"}

    def inspect_apk(self, source):
        return Mock(sha256="abc")

    def read_apk_manifest(self, source):
        return Mock(package="com.example.app")

    def install_apk(self, serial, source, **kwargs):
        self.calls.append((serial, source, kwargs))
        if "bad" in str(source):
            raise APKManagerError("Failure [INSTALL_FAILED_VERSION_DOWNGRADE]")
        return "Success"

    def _require_device(self, serial):
        pass

    def _adb(self):
        return "adb"

    def _run(self, args, timeout=20):
        if "getprop" in args:
            return self.props.get(args[-1], ""), "", 0
        if "dumpsys" in args:
            return "device owner: none", "", 0
        if "pm" in args and "path" in args:
            return "", "", 1
        if "install-create" in args:
            return "Success: created install session [42]", "", 0
        return "Success", "", 0


class InstallCenterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.manager = FakeManager()
        self.center = APKInstallCenter(self.manager, self.root / "history.json")

    def tearDown(self):
        self.tmp.cleanup()

    def _apk(self, name):
        path = self.root / name
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("AndroidManifest.xml", b"x")
        return path

    def test_queue_continues_after_failure_and_history(self):
        good, bad = self._apk("good.apk"), self._apk("bad.apk")
        self.assertEqual(self.center.add_files([str(good), str(bad), str(good)]), 2)
        results = self.center.run_queue("SERIAL", InstallOptions(grant_permissions=True))
        self.assertEqual([r.status for r in results], ["hotovo", "chyba"])
        self.assertIn("novější", results[1].message)
        self.assertTrue(self.manager.calls[0][2]["grant_permissions"])
        self.assertEqual(len(json.loads((self.root / "history.json").read_text(encoding="utf-8"))), 2)
        self.assertEqual(self.center.retry_failed(), 1)

    def test_pasted_paths(self):
        apk = self._apk("a.apk")
        self.assertEqual(self.center.add_pasted_paths(f'"{apk}"'), 1)

    def test_error_translation(self):
        text = explain_install_error("Failure [INSTALL_FAILED_UPDATE_INCOMPATIBLE: signatures differ]")
        self.assertIn("jiný podpis", text)
        self.assertIn("INSTALL_FAILED_UPDATE_INCOMPATIBLE", text)

    def test_download_url(self):
        payload = b"PK" + b"x" * 100
        opener = lambda request, timeout=60: io.BytesIO(payload)
        item = self.center.download_apk("https://example.com/app.apk", self.root, opener=opener)
        self.assertTrue(Path(item.source).is_file())
        self.assertEqual(len(item.sha256), 64)
        with self.assertRaises(APKManagerError):
            self.center.download_apk("file:///etc/passwd", self.root, opener=opener)

    def test_xiaomi_diagnosis(self):
        report = self.center.diagnose_confirmation("SERIAL")
        self.assertIn("Instalace přes USB", report.render())
        self.assertIn("neobchází", report.render())

    def test_session_install(self):
        apk = self._apk("s.apk")
        # inspect_apk on fake manager is mocked; stat size is real.
        result = self.center.install_session("SERIAL", [str(apk)], InstallOptions())
        self.assertIn("Success", result)

    def test_silent_routes(self):
        text = self.center.silent_install_routes("SERIAL")
        self.assertIn("Device Owner", text)
        self.assertIn("Shizuku: nenalezeno", text)


if __name__ == "__main__":
    unittest.main()
