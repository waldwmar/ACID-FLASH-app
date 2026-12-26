import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.core import bundled_tools
from src.core.platform_tools import PlatformToolsManager


class BundledToolsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "tools"
        for relative in (
            "platform-tools/adb.exe", "platform-tools/adb",
            "platform-tools/fastboot.exe", "platform-tools/fastboot",
            "scrcpy/scrcpy.exe",
            "payload-dumper-go/payload-dumper-go.exe",
            "bundletool/bundletool-all-1.18.3.jar",
            "jre/bin/java.exe",
            "python/python.exe",
            "build-tools/aapt.exe",
            "build-tools/apksigner.bat",
            "aosp/unpack_bootimg.py",
            "aosp/avbtool.py",
            "libimobiledevice/ideviceinfo.exe",
            "libimobiledevice/idevicescreenshot.exe",
        ):
            path = self.root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"tool")
        self.env = patch.dict(os.environ, {bundled_tools.ENV_OVERRIDE: str(self.root)})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_tools_root_env_override(self):
        self.assertEqual(bundled_tools.tools_root(), self.root.resolve())

    def test_tool_paths_resolve(self):
        for name in ("adb", "fastboot", "scrcpy", "payload-dumper-go",
                     "bundletool", "java", "python", "aapt", "apksigner",
                     "unpack_bootimg", "avbtool", "ideviceinfo",
                     "idevicescreenshot"):
            path = bundled_tools.tool_path(name)
            self.assertIsNotNone(path, name)
            self.assertTrue(Path(path).is_file(), name)

    def test_missing_tool_returns_none(self):
        self.assertIsNone(bundled_tools.tool_path("lpdump"))
        self.assertIsNone(bundled_tools.tool_path("ideviceinstaller"))
        self.assertIsNone(bundled_tools.tool_path("nonexistent"))

    def test_tool_dirs(self):
        self.assertEqual(
            bundled_tools.tool_dir("platform-tools"),
            str((self.root / "platform-tools").resolve()),
        )
        self.assertEqual(
            bundled_tools.tool_dir("ios"),
            str((self.root / "libimobiledevice").resolve()),
        )
        self.assertIsNone(bundled_tools.tool_dir("partition-tools"))

    def test_user_setting_takes_precedence(self):
        self.assertEqual(bundled_tools.prefer("C:/custom/adb.exe", "adb"),
                         "C:/custom/adb.exe")
        self.assertEqual(bundled_tools.prefer("", "adb"),
                         bundled_tools.tool_path("adb"))
        self.assertEqual(bundled_tools.prefer(None, "adb"),
                         bundled_tools.tool_path("adb"))
        self.assertEqual(bundled_tools.prefer_dir("D:/ios", "ios"), "D:/ios")

    def test_platform_tools_manager_recognizes_bundled(self):
        manager = PlatformToolsManager(bundled_tools.tool_dir("platform-tools"))
        with patch.object(PlatformToolsManager, "_run_version", return_value="test"):
            status = manager.status()
        self.assertTrue(status.ready)
        self.assertIn("adb", Path(status.adb_path).name)
        self.assertIn("fastboot", Path(status.fastboot_path).name)

    def test_repository_tools_are_present(self):
        # The repository ships the binaries; in a source checkout the
        # bundled adb must be discoverable without the env override.
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop(bundled_tools.ENV_OVERRIDE, None)
            root = bundled_tools.tools_root()
            if root is None:
                self.skipTest("tools/ not present in this checkout")
            self.assertIsNotNone(bundled_tools.tool_path("adb"))


if __name__ == "__main__":
    unittest.main()
