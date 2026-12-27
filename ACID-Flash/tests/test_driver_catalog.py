import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from src.core.driver_catalog import DriverCatalog, DriverCatalogError, parse_catalog, sony_model_link
from src.core.driver_installer import DriverInstallError, DriverInstaller
from src.core.driver_manager import WindowsDriverManager
from src.core.usb_diagnostics import UsbDevice, UsbDiagnostics


def device(name="Android", vid="18d1", pid="4ee7", status="OK", problem=None,
           inf="", provider="", mode="Android ADB"):
    return UsbDevice(name, status, "USB", f"USB\\VID_{vid.upper()}&PID_{pid.upper()}\\1",
                     service_mode=mode, vid=vid, pid=pid, problem_code=problem,
                     driver_inf=inf, driver_provider=provider)


class CatalogDecisionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = DriverCatalog()

    def test_catalog_has_all_matrix_entries(self):
        ids = {entry.id for entry in self.catalog.entries}
        self.assertTrue({
            "windows-inbox", "google-usb", "samsung-usb", "qualcomm-qud",
            "mediatek-vcom", "unisoc-spd", "sony-xperia", "huawei-hisuite",
            "motorola-mobile", "apple-devices", "lg-mobile", "zadig-winusb",
        } <= ids)
        # Proprietary drivers must never be marked as bundled offline.
        for entry in self.catalog.entries:
            if entry.id not in {"qualcomm-qud", "zadig-winusb", "windows-inbox"}:
                self.assertNotEqual(entry.acquisition, "offline", entry.id)

    def test_mtp_and_working_adb_stay_on_inbox(self):
        rec = self.catalog.assess(device(name="MTP USB Device", vid="2717", pid="ff40",
                                         mode="Xiaomi MTP", inf="wpdmtp.inf"))
        self.assertEqual((rec.state, rec.action, rec.entry.id), ("ok", "none", "windows-inbox"))
        rec = self.catalog.assess(device(inf="winusb.inf", provider="Microsoft"))
        self.assertEqual((rec.state, rec.action), ("ok", "none"))

    def test_missing_adb_fastboot_gets_google(self):
        rec = self.catalog.assess(device(status="Error", problem=28))
        self.assertEqual((rec.state, rec.action, rec.entry.id), ("missing", "install", "google-usb"))
        rec = self.catalog.assess(device(name="Android Bootloader Interface", mode="Android Fastboot",
                                         status="Error", problem=28))
        self.assertEqual(rec.entry.id, "google-usb")

    def test_service_modes_get_special_drivers(self):
        cases = [
            (device(name="SAMSUNG Mobile USB CDC", vid="04e8", pid="685d",
                    mode="Samsung Download Mode", status="Error", problem=28), "samsung-usb"),
            (device(name="QHSUSB_BULK", vid="05c6", pid="9008", mode="Qualcomm EDL / 9008",
                    status="Error", problem=28), "qualcomm-qud"),
            (device(name="MediaTek PreLoader", vid="0e8d", pid="2000",
                    mode="MediaTek Preloader / BROM", status="Error", problem=28), "mediatek-vcom"),
            (device(name="SPRD U2S Diag", vid="1782", pid="4d00", mode="Unisoc",
                    status="Error", problem=28), "unisoc-spd"),
            (device(name="Apple Mobile Device (DFU)", vid="05ac", pid="1227",
                    mode="Apple Recovery / DFU", status="Error", problem=28), "apple-devices"),
            (device(name="S1Boot", vid="0fce", pid="b00b", mode="Sony Flashmode",
                    status="Error", problem=28), "sony-xperia"),
            (device(name="HUAWEI USB COM", vid="12d1", pid="3609", mode="Huawei",
                    status="Error", problem=28), "huawei-hisuite"),
        ]
        for dev, expected in cases:
            with self.subTest(expected=expected):
                rec = self.catalog.assess(dev)
                self.assertEqual(rec.entry.id, expected)
                self.assertEqual(rec.state, "missing")

    def test_unisoc_and_lg_are_import_only(self):
        rec = self.catalog.assess(device(vid="1782", pid="4d00", status="Error", problem=28))
        self.assertEqual(rec.action, "import")
        rec = self.catalog.assess(device(name="LG Android", vid="1004", pid="6000",
                                         status="Error", problem=28))
        self.assertEqual((rec.entry.id, rec.action), ("lg-mobile", "import"))

    def test_problem_codes_change_action(self):
        rec = self.catalog.assess(device(status="Error", problem=52, inf="oem1.inf"))
        self.assertEqual((rec.state, rec.action), ("signature", "reinstall"))
        self.assertIn("nikdy nenabízí vypnutí", rec.detail)
        rec = self.catalog.assess(device(status="Error", problem=10, inf="oem1.inf"))
        self.assertEqual((rec.state, rec.action), ("start_error", "restart"))
        rec = self.catalog.assess(device(status="Error", problem=22))
        self.assertEqual((rec.state, rec.action), ("disabled", "restart"))

    def test_wrong_binding_is_conflict(self):
        rec = self.catalog.assess(device(
            name="SAMSUNG Mobile USB CDC", vid="04e8", pid="685d",
            mode="Samsung Download Mode", inf="winusb.inf", provider="Microsoft"))
        self.assertEqual((rec.state, rec.action), ("conflict", "reinstall"))
        rec = self.catalog.assess(device(
            name="Qualcomm HS-USB QDLoader 9008", vid="05c6", pid="9008",
            mode="Qualcomm EDL / 9008", inf="qcwdfser.inf", provider="Qualcomm"))
        self.assertEqual(rec.state, "ok")

    def test_service_kit_order_and_expert_excluded(self):
        kit = [entry.id for entry in self.catalog.service_kit()]
        self.assertEqual(kit[0], "qualcomm-qud")
        self.assertNotIn("zadig-winusb", kit)
        self.assertIn("zadig-winusb",
                      [e.id for e in self.catalog.service_kit(include_expert=True)])

    def test_catalog_validation_rejects_bad_entries(self):
        with self.assertRaises(DriverCatalogError):
            parse_catalog({"schema": 2, "entries": []})
        with self.assertRaises(DriverCatalogError):
            parse_catalog({"schema": 1, "entries": [
                {"id": "x-driver", "name": "X", "download_url": "http://evil.example/x.exe"}]})

    def test_sony_model_link(self):
        self.assertIn("developer.sony.com", sony_model_link("Xperia 1 V"))


class PnpParsingTests(unittest.TestCase):
    def test_parse_problem_code_and_bound_driver(self):
        devices = UsbDiagnostics.parse_pnp_items([{
            "Name": "Android Composite ADB Interface", "Status": "Error",
            "DeviceClass": "USB", "InstanceId": "USB\\VID_18D1&PID_4EE7\\1",
            "ProblemCode": 28, "DriverInf": "", "DriverVersion": "",
            "DriverProvider": "", "DriverDate": "",
        }, {
            "Name": "Qualcomm HS-USB QDLoader 9008", "Status": "OK",
            "DeviceClass": "Ports", "InstanceId": "USB\\VID_05C6&PID_9008\\1",
            "ProblemCode": 0, "DriverInf": "qcwdfser.inf",
            "DriverVersion": "1.0.4.1", "DriverProvider": "Qualcomm",
        }])
        self.assertEqual(devices[0].problem_code, 28)
        self.assertFalse(devices[0].healthy)
        self.assertEqual(devices[1].driver_inf, "qcwdfser.inf")
        self.assertTrue(devices[1].healthy)
        self.assertIn("DEVPKEY_Device_ProblemCode", UsbDiagnostics.POWERSHELL_QUERY)
        self.assertIn("DEVPKEY_Device_DriverInfPath", UsbDiagnostics.POWERSHELL_QUERY)


class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.calls = []

        def runner(command, **kwargs):
            self.calls.append(list(command))
            return subprocess.CompletedProcess(command, 0, stdout="ok", stderr="")

        self.manager = WindowsDriverManager("pnputil.exe", runner=runner, is_windows=True)
        self.installer = DriverInstaller(
            manager=self.manager, cache_dir=Path(self.temp.name),
            runner=runner, is_windows=True, architecture="x64",
            opener=lambda url: self.calls.append(["open", url]),
            scanner=lambda: type("R", (), {"devices": ()})())

    def test_install_requires_confirmation(self):
        entry = self.installer.catalog.get("qualcomm-qud")
        with self.assertRaises(DriverInstallError):
            self.installer.install(entry, confirmed=False)

    def test_offline_qualcomm_install_is_journaled(self):
        entry = self.installer.catalog.get("qualcomm-qud")
        result = self.installer.install(entry, confirmed=True)
        self.assertTrue(result.ok)
        script = Path(self.temp.name) / "elevated-driver-batch.ps1"
        self.assertTrue(any("/add-driver" in call for call in self.calls)
                        or (script.is_file() and "/add-driver" in script.read_text(encoding="utf-8")))
        self.assertEqual(self.installer.history()[-1]["entry"], "qualcomm-qud")

    def test_download_verifies_pinned_hash(self):
        entry = self.installer.catalog.get("samsung-usb")

        def bad_downloader(url, target):
            Path(target).write_bytes(b"not the samsung installer")

        installer = DriverInstaller(manager=self.manager, cache_dir=Path(self.temp.name),
                                    runner=self.installer.runner, downloader=bad_downloader,
                                    is_windows=True)
        with self.assertRaisesRegex(DriverInstallError, "SHA-256"):
            installer.download(entry, confirmed=True)

    def test_google_requires_sdk_license_consent(self):
        entry = self.installer.catalog.get("google-usb")
        with self.assertRaisesRegex(DriverInstallError, "licence Android SDK"):
            self.installer.install(entry, confirmed=True, accept_sdk_license=False)

    def test_zadig_requires_expert_confirmation(self):
        with self.assertRaises(DriverInstallError):
            self.installer.launch_zadig(confirmed_expert=False)

    def test_architecture_guard(self):
        installer = DriverInstaller(manager=self.manager, cache_dir=Path(self.temp.name),
                                    runner=self.installer.runner, is_windows=True,
                                    architecture="arm64")
        with self.assertRaisesRegex(DriverInstallError, "arm64"):
            installer.install(installer.catalog.get("mediatek-vcom"), confirmed=True)

    def test_elevated_script_quoting(self):
        script = DriverInstaller.elevated_script([["pnputil.exe", "/add-driver", "C:\\a'b.inf"]])
        self.assertIn("C:\\a''b.inf", script)

    def test_catalog_update_validation_and_version(self):
        payload = {"schema": 1, "catalog_version": "2999-01-01", "entries": [
            {"id": "google-usb", "name": "Google USB Driver", "acquisition": "online",
             "install_kind": "sdkmanager"}]}

        def downloader(url, target):
            Path(target).write_text(json.dumps(payload), encoding="utf-8")

        installer = DriverInstaller(manager=self.manager, cache_dir=Path(self.temp.name),
                                    runner=self.installer.runner, downloader=downloader,
                                    is_windows=True)
        message = installer.update_catalog(confirmed=True)
        self.assertIn("2999-01-01", message)
        self.assertEqual(installer.catalog.version, "2999-01-01")

    def test_rollback_requires_backup(self):
        history_id = self.installer._record({"entry": "samsung-usb", "action": "install"})
        with self.assertRaisesRegex(DriverInstallError, "záloha"):
            self.installer.rollback(history_id, confirmed=True)


if __name__ == "__main__":
    unittest.main()
