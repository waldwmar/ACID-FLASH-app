import hashlib
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from src.core import emulator_setup
from src.core.emulator_setup import (
    EmulatorSetup, EmulatorSetupError, java_home_from_java_path,
)


def _make_cmdline_zip(path: Path, extra_entries=()):
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("cmdline-tools/bin/sdkmanager.bat", "@echo off")
        archive.writestr("cmdline-tools/bin/sdkmanager", "#!/bin/sh")
        archive.writestr("cmdline-tools/bin/avdmanager.bat", "@echo off")
        archive.writestr("cmdline-tools/source.properties", "Pkg.Revision=22.0")
        for name, data in extra_entries:
            archive.writestr(name, data)


class EmulatorSetupTests(unittest.TestCase):
    def test_packages_for_default_api(self):
        self.assertEqual(
            EmulatorSetup.packages_for("37.0"),
            ["platform-tools", "emulator", "platforms;android-37.0",
             "system-images;android-37.0;google_apis;x86_64"],
        )
        self.assertIn("system-images;android-36;google_apis_playstore;x86_64",
                      EmulatorSetup.packages_for("36", "google_apis_playstore"))

    def test_packages_reject_invalid_input(self):
        for args in [("37;rm",), ("37.0", "evil"), ("37.0", "google_apis", "mips")]:
            with self.assertRaises(EmulatorSetupError):
                EmulatorSetup.packages_for(*args)

    def test_java_home_derivation(self):
        with tempfile.TemporaryDirectory() as temp:
            java = Path(temp) / "jre" / "bin" / "java.exe"
            java.parent.mkdir(parents=True)
            java.touch()
            self.assertEqual(java_home_from_java_path(java), Path(temp) / "jre")
        self.assertIsNone(java_home_from_java_path(None))
        self.assertIsNone(java_home_from_java_path("/usr/bin/java"))

    def test_run_requires_license_confirmation(self):
        setup = EmulatorSetup(sdk_root="/nonexistent-acid-test")
        with self.assertRaises(EmulatorSetupError):
            setup.run(accept_licenses=False)

    def test_ensure_cmdline_tools_downloads_verifies_and_installs(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "android-sdk"

            def fake_download(url, destination, progress):
                self.assertEqual(url, emulator_setup.CMDLINE_TOOLS_URL)
                _make_cmdline_zip(destination)

            setup = EmulatorSetup(sdk_root=root, downloader=fake_download)
            archive = Path(temp) / "probe.zip"
            _make_cmdline_zip(archive)
            with mock.patch.object(emulator_setup, "CMDLINE_TOOLS_SIZE", archive.stat().st_size), \
                    mock.patch.object(emulator_setup, "CMDLINE_TOOLS_SHA256",
                                      hashlib.sha256(archive.read_bytes()).hexdigest()):
                message = setup.ensure_cmdline_tools()
            self.assertIn("nainstalovány", message)
            self.assertTrue((root / "cmdline-tools" / "latest" / "bin" / "sdkmanager.bat").is_file())
            # Second run is a no-op.
            self.assertIn("už jsou", setup.ensure_cmdline_tools())

    def test_ensure_cmdline_tools_rejects_bad_checksum(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "android-sdk"
            setup = EmulatorSetup(
                sdk_root=root,
                downloader=lambda url, dest, progress: _make_cmdline_zip(dest),
            )
            with self.assertRaises(EmulatorSetupError):
                setup.ensure_cmdline_tools()
            self.assertFalse((root / "cmdline-tools" / "latest").exists())

    def test_safe_extract_rejects_path_traversal(self):
        with tempfile.TemporaryDirectory() as temp:
            archive = Path(temp) / "evil.zip"
            _make_cmdline_zip(archive, [("cmdline-tools/../../evil.txt", "x")])
            with self.assertRaises(EmulatorSetupError):
                EmulatorSetup._safe_extract(archive, Path(temp) / "staging")
            self.assertFalse((Path(temp) / "evil.txt").exists())

    def test_missing_pieces_on_empty_root(self):
        with tempfile.TemporaryDirectory() as temp:
            setup = EmulatorSetup(sdk_root=Path(temp) / "sdk")
            missing = setup.missing_pieces()
            self.assertTrue(any("Command-line Tools" in item for item in missing))
            self.assertTrue(any("systémový image" in item for item in missing))

    def test_run_orchestrates_install_avd_and_start(self):
        with tempfile.TemporaryDirectory() as temp:
            setup = EmulatorSetup(sdk_root=Path(temp) / "sdk")
            manager = mock.Mock()
            manager.list_avds.return_value = []
            manager.wait_for_emulator.return_value = "emulator-5554"
            with mock.patch.object(setup, "ensure_cmdline_tools", return_value="tools ok"), \
                    mock.patch.object(setup, "manager", return_value=manager):
                result = setup.run(accept_licenses=True)
            manager.install_packages.assert_called_once()
            packages = manager.install_packages.call_args.args[0]
            self.assertIn("system-images;android-37.0;google_apis;x86_64", packages)
            self.assertTrue(manager.install_packages.call_args.kwargs["accept_licenses"])
            manager.create_avd.assert_called_once()
            manager.start_emulator.assert_called_once()
            self.assertEqual(result.serial, "emulator-5554")
            self.assertIn("emulator-5554", result.render_text())


if __name__ == "__main__":
    unittest.main()
