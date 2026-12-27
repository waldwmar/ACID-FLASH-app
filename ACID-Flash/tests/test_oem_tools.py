import unittest

from src.core import oem_tools


class OemToolsTests(unittest.TestCase):
    def setUp(self):
        self.catalog = oem_tools.OemToolsCatalog(environ={
            "ProgramFiles": r"C:\Program Files",
            "ProgramFiles(x86)": r"C:\Program Files (x86)",
        })

    def test_catalog_contains_all_vendors(self):
        keys = {t.key for t in self.catalog.list()}
        self.assertEqual(keys, {
            "samsung-smart-switch", "samsung-odin",
            "sony-xperia-companion", "motorola-software-fix",
            "huawei-hisuite", "oneplus-oxygenos-local-upgrade"})
        for tool in self.catalog.list():
            with self.subTest(key=tool.key):
                self.assertTrue(tool.official_url.startswith("https://"))
                self.assertTrue(tool.summary)
                self.assertTrue(tool.license)
                self.assertTrue(tool.capabilities)

    def test_samsung_odin_and_msm_are_not_public(self):
        for key in ("samsung-odin", "oneplus-oxygenos-local-upgrade"):
            tool = self.catalog.get(key)
            if key == "samsung-odin":
                self.assertFalse(tool.is_public)
                with self.assertRaises(oem_tools.OemToolsError):
                    self.catalog.acquisition_plan(tool)
            else:
                self.assertIn("MSM", tool.summary)
                plan = self.catalog.acquisition_plan(tool)
                self.assertEqual(plan.kind, "link")
        self.assertIn("Smart Switch",
                      self.catalog.get("samsung-odin").summary
                      + " ".join(self.catalog.get("samsung-odin").caveats))

    def test_winget_plan_for_smart_switch(self):
        plan = self.catalog.acquisition_plan(
            self.catalog.get("samsung-smart-switch"))
        self.assertEqual(plan.kind, "winget")
        self.assertIn("Samsung.SmartSwitch", plan.command)
        self.assertTrue(any("Authenticode" in v for v in plan.verify))

    def test_download_plans_and_hisuite_hash(self):
        for key in ("sony-xperia-companion", "motorola-software-fix",
                    "huawei-hisuite"):
            plan = self.catalog.acquisition_plan(self.catalog.get(key))
            self.assertEqual(plan.kind, "download")
            self.assertTrue(plan.url.startswith("https://"))
            self.assertTrue(plan.verify)
        hisuite = self.catalog.get("huawei-hisuite")
        self.assertEqual(len(hisuite.sha256), 64)
        plan = self.catalog.acquisition_plan(hisuite)
        self.assertTrue(any(hisuite.sha256 in v for v in plan.verify))

    def test_detect_and_launch_with_fake_fs(self):
        installed = {r"C:\Program Files (x86)\HiSuite\HiSuite.exe"}
        detection = self.catalog.detect(
            self.catalog.get("huawei-hisuite"),
            exists=lambda p: p in installed)
        self.assertTrue(detection.installed)
        self.assertEqual(self.catalog.launch_command(detection),
                         (r"C:\Program Files (x86)\HiSuite\HiSuite.exe",))
        missing = self.catalog.detect(
            self.catalog.get("sony-xperia-companion"),
            exists=lambda p: False)
        self.assertFalse(missing.installed)
        with self.assertRaises(oem_tools.OemToolsError):
            self.catalog.launch_command(missing)

    def test_module_level_helpers(self):
        self.assertTrue(oem_tools.list_tools("samsung"))
        self.assertEqual(oem_tools.get_tool("huawei-hisuite").vendor, "Huawei")
        self.assertEqual(oem_tools.download_plan("samsung-smart-switch").kind,
                         "winget")
        with self.assertRaises(oem_tools.OemToolsError):
            oem_tools.get_tool("neexistuje")


if __name__ == "__main__":
    unittest.main()
