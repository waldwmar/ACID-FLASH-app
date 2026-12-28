import hashlib
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace

from src.core import recovery_center as rc
from src.core import tool_center as tc


def fake_runner(responses):
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        joined = " ".join(command)
        for pattern, (code, out, err) in responses.items():
            if pattern in joined:
                return SimpleNamespace(returncode=code, stdout=out, stderr=err)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    run.calls = calls
    return run


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.catalog = tc.load_catalog()

    def test_all_tools_have_versions_items_guides(self):
        for tool in tc.TOOLS:
            self.assertTrue(tc.offline_versions(self.catalog, tool), tool)
            self.assertTrue(tc.catalog_items(self.catalog, tool), tool)
            self.assertGreaterEqual(len(tc.guides(self.catalog, tool)), 5, tool)

    def test_download_host_allowlist(self):
        tc.check_download_host(
            self.catalog, "kernelsu",
            "https://github.com/tiann/KernelSU/releases/download/v1/KernelSU.apk")
        with self.assertRaises(tc.ToolCenterError):
            tc.check_download_host(self.catalog, "kernelsu",
                                   "https://evil.example/KernelSU.apk")
        with self.assertRaises(tc.ToolCenterError):
            tc.check_download_host(self.catalog, "gapps",
                                   "http://nikgapps.com/x.zip")

    def test_no_play_integrity_fix_anywhere(self):
        text = json.dumps(self.catalog, ensure_ascii=False).casefold()
        self.assertNotIn("play integrity fix", text.replace(
            "žádné play integrity fix", ""))


class ParsingTests(unittest.TestCase):
    def test_parse_github_releases_with_digest(self):
        payload = json.dumps([{"tag_name": "v1.0", "name": "Release", "assets": [
            {"name": "KernelSU.apk", "browser_download_url": "https://github.com/x.apk",
             "digest": "sha256:" + "a" * 64},
            {"name": "notes.txt", "browser_download_url": "https://github.com/n.txt"}]}])
        entries = tc.parse_github_releases(payload)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].sha256, "a" * 64)

    def test_parse_lsposed_modules(self):
        payload = json.dumps({"modules": [
            {"packageName": "com.example.mod", "name": "Mod", "versionName": "1.0",
             "description": "d", "author": "a", "downloadUrl": "https://x/mod.apk"},
            {"description": "bez názvu"}]})
        modules = tc.parse_lsposed_modules(payload)
        self.assertEqual(len(modules), 1)
        self.assertEqual(modules[0]["id"], "com.example.mod")

    def test_kernel_gki_and_non_gki(self):
        gki = tc.parse_kernel_release("6.1.75-android14-11-gabc123")
        self.assertTrue(gki.gki)
        self.assertEqual(gki.kmi, "android14-6.1")
        old = tc.parse_kernel_release("4.19.191-perf")
        self.assertFalse(old.gki)
        with self.assertRaises(tc.ToolCenterError):
            tc.parse_kernel_release("neznámý")


class GappsTests(unittest.TestCase):
    def setUp(self):
        self.catalog = tc.load_catalog()

    def test_recommendation_filters_and_fits(self):
        recs = tc.recommend_gapps(self.catalog, "14", "arm64-v8a", 300)
        self.assertTrue(recs)
        self.assertTrue(recs[0].fits)
        self.assertTrue(any(not r.fits for r in recs))
        self.assertTrue(all(r.url.startswith("https://") for r in recs))

    def test_recommendation_unknown_android_empty(self):
        self.assertEqual(tc.recommend_gapps(self.catalog, "9", "arm64-v8a"), [])


class DeviceTests(unittest.TestCase):
    def center(self, responses):
        runner = fake_runner(responses)
        return tc.ToolCenter("adb", "fastboot", runner=runner), runner

    def test_root_status_and_modules(self):
        center, _ = self.center({
            "ksud -V": (0, "ksud 1.0\n", ""),
            "/data/adb/modules": (0, "==/data/adb/modules/zygisksu/\n"
                                     "id=zygisksu\nname=Zygisk Next\nversion=1.0\n", ""),
        })
        status = center.root_status("SER1", "kernelsu")
        self.assertTrue(status["installed"])
        self.assertEqual(status["modules"][0]["id"], "zygisksu")
        self.assertTrue(status["modules"][0]["enabled"])

    def test_install_root_module_requires_confirmation(self):
        center, _ = self.center({})
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "mod.zip"
            archive.write_bytes(b"PK")
            with self.assertRaises(tc.ToolCenterError):
                center.install_root_module("SER1", "apatch", str(archive))

    def test_shizuku_start_requires_installed(self):
        center, _ = self.center({"pm path": (1, "", "")})
        with self.assertRaises(tc.ToolCenterError):
            center.start_shizuku("SER1", confirmed=True)

    def test_shizuku_start_runs_script(self):
        center, runner = self.center({
            "pm path": (0, "package:/data/app/shizuku.apk\n", ""),
            "ps -A": (0, "", ""),
            "start.sh": (0, "info: shizuku started\n", ""),
        })
        out = center.start_shizuku("SER1", confirmed=True)
        self.assertIn("shizuku started", out)

    def test_sideload_requires_state_and_confirmation(self):
        center, _ = self.center({"get-state": (0, "device\n", "")})
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "gapps.zip"
            archive.write_bytes(b"PK")
            with self.assertRaises(tc.ToolCenterError):
                center.sideload_zip("SER1", str(archive), confirmed=True,
                                    typed_confirmation="SIDELOAD")
            with self.assertRaises(tc.ToolCenterError):
                center.sideload_zip("SER1", str(archive), confirmed=True,
                                    typed_confirmation="ano")

    def test_integrity_diagnostics_read_only(self):
        center, _ = self.center({
            "getprop": (0, "[ro.boot.verifiedbootstate]: [orange]\n"
                           "[ro.build.fingerprint]: [google/panther]\n", ""),
            "media.drm": (0, "Widevine CDM\n", ""),
        })
        diag = center.integrity_diagnostics("SER1")
        self.assertEqual(diag["verified_boot_state"], "orange")
        self.assertIn("žádné Play Integrity Fix", diag["explanation"])


class CriticalPartitionTests(unittest.TestCase):
    def _center_with_backup(self, tmp, serial="SER1", codename="alioth"):
        image = Path(tmp) / "alioth-efs-20261228.img"
        image.write_bytes(b"EFS-DATA" * 100)
        manifest = {"partition": "efs", "file": image.name,
                    "size": image.stat().st_size,
                    "sha256": hashlib.sha256(image.read_bytes()).hexdigest(),
                    "serial": serial, "codename": codename}
        image.with_suffix(".json").write_text(json.dumps(manifest), encoding="utf-8")
        runner = fake_runner({
            "getprop": (0, f"[ro.product.device]: [{codename}]\n", ""),
        })
        return tc.ToolCenter("adb", "fastboot", runner=runner), image, runner

    def test_restore_refuses_foreign_serial(self):
        with tempfile.TemporaryDirectory() as tmp:
            center, image, _ = self._center_with_backup(tmp, serial="OTHER")
            with self.assertRaises(tc.ToolCenterError):
                center.restore_partition("SER1", str(image), confirmed=True,
                                         typed_confirmation="OBNOVIT")

    def test_restore_refuses_tampered_image(self):
        with tempfile.TemporaryDirectory() as tmp:
            center, image, _ = self._center_with_backup(tmp)
            image.write_bytes(b"POZMENENO")
            with self.assertRaises(tc.ToolCenterError):
                center.restore_partition("SER1", str(image), confirmed=True,
                                         typed_confirmation="OBNOVIT")

    def test_restore_requires_typed_confirmation(self):
        with tempfile.TemporaryDirectory() as tmp:
            center, image, _ = self._center_with_backup(tmp)
            with self.assertRaises(tc.ToolCenterError):
                center.restore_partition("SER1", str(image), confirmed=True,
                                         typed_confirmation="ano")

    def test_backup_partition_allowlist(self):
        center = tc.ToolCenter("adb", "fastboot", runner=fake_runner({}))
        with self.assertRaises(tc.ToolCenterError):
            center.backup_partition("SER1", "system", "/tmp", confirmed=True)


class PixelPlanTests(unittest.TestCase):
    def test_pixel_plan_requires_image_zip(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "factory.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("flash-all.sh", "echo hi")
            with self.assertRaises(tc.ToolCenterError):
                tc.pixel_flash_plan(str(archive))
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("panther/image-panther.zip", "x")
                zf.writestr("flash-all.sh", "echo hi")
            plan = tc.pixel_flash_plan(str(archive))
            self.assertTrue(plan["has_flash_all"])
            self.assertTrue(any("nikdy nespouští" in s for s in plan["steps"]))


class NewRecoveryTests(unittest.TestCase):
    def test_new_recoveries_in_catalog(self):
        catalog = rc.load_catalog()
        for tool in ("shrp", "pitchblack", "lineage_recovery"):
            self.assertTrue(rc.offline_versions(catalog, tool), tool)
            self.assertGreaterEqual(len(rc.guides(catalog, tool)), 5, tool)
            url = rc.device_page_url(catalog, tool, "alioth")
            self.assertIn("alioth", url)

    def test_parse_generic_listing(self):
        html = ('<a href="SHRP_v3_alioth.zip">x</a>'
                '<a href="other-device.zip">y</a>'
                '<a href="recovery.img">z</a>')
        entries = rc.parse_generic_listing(
            html, "alioth", "https://sourceforge.net/projects/shrp/files/alioth/")
        names = [e.filename for e in entries]
        self.assertIn("SHRP_v3_alioth.zip", names)
        self.assertIn("recovery.img", names)
        self.assertNotIn("other-device.zip", names)


if __name__ == "__main__":
    unittest.main()
