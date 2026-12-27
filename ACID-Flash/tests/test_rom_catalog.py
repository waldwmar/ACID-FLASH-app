"""Testy ROM větve část A: katalog, adaptéry (mock fetcher), downloader, klasifikátor."""
import hashlib
import json
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path

from src.core.rom_catalog import (
    DeviceProfile, RomBuild, compatibility_warnings, filter_builds, load_sources,
    sort_builds, xiaomi_region_from_build,
)
from src.core.rom_classifier import classify, codename_from_filename
from src.core.rom_downloader import DownloadCancelled, RomDownloadError, RomDownloader
from src.core.rom_providers import PROVIDERS, RomProviderError, get_provider

SHA = "a" * 64


def build(**kw):
    base = dict(provider="lineageos", codename="panther",
                url="https://example.com/rom.zip", sha256=SHA)
    return RomBuild(**{**base, **kw})


class CatalogTests(unittest.TestCase):
    def test_sources_snapshot_loads_all_providers(self):
        sources = load_sources()
        self.assertEqual({s.provider for s in sources}, set(PROVIDERS))
        for s in sources:
            self.assertTrue(s.url_patterns and s.attribution and s.license)

    def test_validation(self):
        self.assertTrue(build().is_valid)
        self.assertFalse(build(url="http://x/y.zip").is_valid)
        self.assertFalse(build(sha256="xyz").is_valid)
        self.assertFalse(build(region="XX").is_valid)
        self.assertEqual(DeviceProfile(codename="husky", mode="fastboot").validate(), [])
        self.assertTrue(DeviceProfile(mode="bogus").validate())

    def test_xiaomi_region(self):
        self.assertEqual(xiaomi_region_from_build("OS1.0.5.0.UMAEUXM"), "EU")
        self.assertEqual(xiaomi_region_from_build("V14.0.1.0.TMIXM"), "Global")
        self.assertEqual(xiaomi_region_from_build("???"), "unknown")

    def test_filter_and_sort(self):
        builds = [
            build(provider="xiaomi", official=True, region="EU", date="2026-01-01"),
            build(provider="lineageos", channel="beta", date="2026-06-01"),
            build(provider="grapheneos", channel="stable", date="2026-03-01"),
        ]
        self.assertEqual(len(filter_builds(builds, official=True)), 1)
        self.assertEqual(len(filter_builds(builds, include_beta=False)), 2)
        self.assertEqual(len(filter_builds(builds, regions=("EU",))), 1)
        ordered = sort_builds(builds, prefer_region="EU")
        self.assertEqual(ordered[0].provider, "xiaomi")  # oficiální první

    def test_compatibility_warnings(self):
        profile = DeviceProfile(codename="husky", region="EU", unlocked=False)
        warnings = compatibility_warnings(profile, build(region="CN", sha256=""))
        self.assertGreaterEqual(len(warnings), 3)


# --- zaznamenané vzorky indexů (zkrácené, ověřeno 2026-12-27) ---
LINEAGE = json.dumps([{"date": "2026-12-25", "type": "nightly", "files": [
    {"filename": "lineage-24.0-20261225-nightly-panther-signed.zip",
     "url": "https://mirrorbits.lineageos.org/full/panther/20261225/lineage-24.0-20261225-nightly-panther-signed.zip",
     "sha256": SHA, "size": 1560632542, "os_patch_level": "2026-12-01", "date": "2026-12-25"},
    {"filename": "boot.img", "url": "https://mirrorbits.lineageos.org/full/panther/20261225/boot.img",
     "sha256": "b" * 64, "size": 67108864}]}]).encode()
CRDROID = json.dumps({"response": [{
    "filename": "crDroidAndroid-14.0-20241117-husky-v10.10.zip",
    "download": "https://sourceforge.net/projects/crdroid/files/husky/10.x/x.zip/download",
    "timestamp": 1731834072, "md5": "c" * 32, "sha256": SHA, "size": 1680567422,
    "version": "10.10", "buildtype": "Final", "firmware": ""}]}).encode()
XIAOMI_YML = b"""- android: '14'
  branch: Stable
  codename: marble
  date: 2026-01-02
  link: https://cdnorg.d.miui.com/OS1.0.5.0.UMAEUXM/miui_MARBLEEUXM_OS1.0.5.0.UMAEUXM_abc_14.0.zip
  md5: dddddddddddddddddddddddddddddddd
  method: Recovery
  name: POCO F5 EEA
  size: 5.1 GB
  version: OS1.0.5.0.UMAEUXM
- android: '14'
  branch: Stable
  codename: other
  date: 2026-01-02
  link: https://cdnorg.d.miui.com/x.zip
  md5: eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee
  method: Fastboot
  name: Other
  size: 1 GB
  version: V1
"""


class ProviderTests(unittest.TestCase):
    def fetch(self, name, payload, codename="panther"):
        return get_provider(name, fetcher=lambda url: payload).fetch(codename)

    def test_lineageos(self):
        builds = self.fetch("lineageos", LINEAGE)
        self.assertEqual(len(builds), 1)  # boot.img vynechán
        self.assertEqual(builds[0].version, "24.0")
        self.assertEqual(builds[0].patch_level, "2026-12-01")
        self.assertTrue(builds[0].is_valid)

    def test_crdroid_and_evolutionx_and_iode(self):
        for name in ("crdroid", "evolutionx", "iodeos"):
            builds = self.fetch(name, CRDROID, "husky")
            self.assertEqual(builds[0].version, "10.10", name)
            self.assertEqual(builds[0].date, "2024-11-17", name)

    def test_grapheneos_channel_file_and_overview(self):
        builds = self.fetch("grapheneos", b"2026121600 1797388172 husky stable\n", "husky")
        self.assertEqual({b.package_type for b in builds}, {"factory_zip", "ota_ab"})
        self.assertIn("husky-factory-2026121600.zip", builds[0].url)
        overview = json.dumps({"husky": {"stable": "2026121600", "beta": "2026122000"}}).encode()
        builds = self.fetch("grapheneos", overview, "husky")
        self.assertEqual({b.channel for b in builds}, {"stable", "beta"})

    def test_pixel_parse(self):
        html = (f'<a href="https://dl.google.com/dl/android/aosp/'
                f'husky-ap2a.240905.003-factory-1234abcd.zip">Download</a> {SHA}').encode()
        builds = self.fetch("pixel", html, "husky")
        self.assertEqual(len(builds), 1)
        self.assertTrue(builds[0].official)
        self.assertEqual(builds[0].sha256, SHA)
        self.assertEqual(self.fetch("pixel", b"<html>js</html>", "husky"), [])

    def test_xiaomi_yaml_region_eu(self):
        builds = self.fetch("xiaomi", XIAOMI_YML, "marble")
        self.assertEqual(len(builds), 1)
        self.assertEqual(builds[0].region, "EU")
        self.assertTrue(builds[0].official)
        self.assertGreater(builds[0].size, 5 * 1024 ** 3)

    def test_eos_calyx_fairphone_asus_nothing(self):
        eos = self.fetch("eos", b'<a href="e-2.0-20260101-stable-FP4.zip">x</a>', "FP4")
        self.assertEqual(eos[0].date, "2026-01-01")
        calyx = self.fetch("calyxos",
                           b"https://release.calyxinstitute.org/husky-factory-6.1.0.zip", "husky")
        self.assertEqual(calyx[0].version, "6.1.0")
        fp = self.fetch("fairphone", b"https://example.com/FP5-Factory.zip", "FP5")
        self.assertEqual(fp[0].region, "EU")
        asus = self.fetch("asus", b"https://example.com/UL-AI2401-WW-34.zip", "AI2401")
        self.assertTrue(asus[0].official)
        nothing = self.fetch("nothing", b"https://example.com/Pong-beta-ota.zip", "Pong")
        self.assertEqual(nothing[0].channel, "beta")

    def test_xiaomi_eu_rss_and_cache(self):
        rss = b"""<rss><channel><item><title>/xiaomi.eu/HyperOS/marble.zip</title>
        <link>https://sourceforge.net/projects/x/files/marble.zip/download</link></item>
        <item><title>/xiaomi.eu/other.zip</title><link>https://example.com/o.zip</link></item>
        </channel></rss>"""
        calls = []
        provider = get_provider("xiaomi_eu", fetcher=lambda u: calls.append(u) or rss)
        self.assertEqual(len(provider.fetch("marble")), 1)
        provider.fetch("marble")
        self.assertEqual(len(calls), 1)  # cache

    def test_gsi_trebledroid(self):
        payload = json.dumps([{"tag_name": "ci-20250617", "published_at": "2025-06-17T00:00:00Z",
                               "assets": [
                                   {"name": "system-td-arm64-vanilla.img.xz", "size": 774420196,
                                    "browser_download_url": "https://github.com/x/system.img.xz"},
                                   {"name": "manifest.xml", "size": 1,
                                    "browser_download_url": "https://github.com/x/manifest.xml"}]}]).encode()
        builds = self.fetch("gsi_trebledroid", payload, "gsi")
        self.assertEqual(len(builds), 1)
        self.assertEqual(builds[0].package_type, "gsi_system")

    def test_provider_errors(self):
        with self.assertRaises(RomProviderError):
            self.fetch("lineageos", b"not json")
        def boom(url):
            raise OSError("offline")
        with self.assertRaises(RomProviderError):
            get_provider("lineageos", fetcher=boom).fetch("panther")
        with self.assertRaises(RomProviderError):
            get_provider("nope")


class FakeResponse:
    def __init__(self, data, status=200, headers=None):
        self._data, self.status, self.headers = data, status, headers or {}

    def read(self, n):
        chunk, self._data = self._data[:n], self._data[n:]
        return chunk

    def close(self):
        pass


class DownloaderTests(unittest.TestCase):
    def test_download_resume_hash_progress(self):
        data = b"x" * 5000
        sha = hashlib.sha256(data).hexdigest()
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "rom.zip"
            Path(str(target) + ".part").write_bytes(data[:2000])
            seen_headers = {}

            def opener(url, headers):
                seen_headers.update(headers)
                return FakeResponse(data[2000:], status=206,
                                    headers={"Content-Range": "bytes 2000-4999/5000"})
            progress = []
            result = RomDownloader(opener=opener, sleep=lambda s: None).download(
                "https://example.com/rom.zip", target, expected_size=5000, sha256=sha,
                progress=progress.append, confirm=lambda u, s: True)
            self.assertEqual(seen_headers.get("Range"), "bytes=2000-")
            self.assertEqual(result.resumed_bytes, 2000)
            self.assertTrue(result.hash_verified)
            self.assertEqual(target.read_bytes(), data)
            self.assertTrue(progress and progress[-1].fraction == 1.0)

    def test_https_only_confirm_cancel_and_hash_mismatch(self):
        dl = RomDownloader(opener=lambda u, h: FakeResponse(b"data"), sleep=lambda s: None)
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(RomDownloadError):
                dl.download("http://example.com/x.zip", Path(tmp) / "x.zip")
            with self.assertRaises(DownloadCancelled):
                dl.download("https://example.com/x.zip", Path(tmp) / "x.zip",
                            confirm=lambda u, s: False)
            with self.assertRaises(RomDownloadError):
                dl.download("https://example.com/x.zip", Path(tmp) / "x.zip", sha256=SHA)
            with self.assertRaises(DownloadCancelled):
                dl.download("https://example.com/y.zip", Path(tmp) / "y.zip",
                            cancelled=lambda: True)

    def test_retry_then_success_and_space_check(self):
        attempts = {"n": 0}

        def flaky(url, headers):
            attempts["n"] += 1
            if attempts["n"] == 1:
                raise OSError("reset")
            return FakeResponse(b"ok", headers={"Content-Length": "2"})
        with tempfile.TemporaryDirectory() as tmp:
            result = RomDownloader(opener=flaky, sleep=lambda s: None).download(
                "https://example.com/ok.zip", Path(tmp) / "ok.zip")
            self.assertEqual(result.size, 2)
            with self.assertRaises(RomDownloadError):
                RomDownloader(opener=flaky, sleep=lambda s: None).download(
                    "https://example.com/big.zip", Path(tmp) / "big.zip",
                    expected_size=10 ** 18)


class ClassifierTests(unittest.TestCase):
    def make_zip(self, tmp, name, entries):
        path = Path(tmp) / name
        with zipfile.ZipFile(path, "w") as z:
            for entry, content in entries.items():
                z.writestr(entry, content)
        return path

    def test_types(self):
        with tempfile.TemporaryDirectory() as tmp:
            ab = self.make_zip(tmp, "ota.zip", {
                "payload.bin": "x",
                "META-INF/com/android/metadata": "pre-device=panther\npost-build=abc\n"})
            r = classify(ab)
            self.assertEqual(r.package_type, "ota_ab")
            self.assertEqual(r.pre_device, ["panther"])

            hybrid = self.make_zip(tmp, "h.zip", {
                "payload.bin": "x", "META-INF/com/google/android/updater-script": "ui_print"})
            self.assertEqual(classify(hybrid).package_type, "ota_hybrid")

            non_ab = self.make_zip(tmp, "n.zip", {
                "META-INF/com/google/android/updater-script":
                    "getprop(\"ro.product.device\") == \"marble\""})
            r = classify(non_ab)
            self.assertEqual(r.package_type, "ota_non_ab")
            self.assertIn("marble", r.codenames)

            factory = self.make_zip(tmp, "husky-factory-x.zip", {
                "flash-all.sh": "", "image-husky-ap2a.zip": "x", "bootloader.img": "x"})
            self.assertEqual(classify(factory).package_type, "factory_zip")

            fastboot = self.make_zip(tmp, "fb.zip", {"flash-all.bat": "", "boot.img": "x"})
            self.assertEqual(classify(fastboot).package_type, "fastboot_zip")

            initial = self.make_zip(tmp, "init.zip",
                                    {"boot.img": "x", "dtbo.img": "x", "vbmeta.img": "x"})
            self.assertEqual(classify(initial).package_type, "initial_images")

            scatter = self.make_zip(tmp, "mtk.zip", {"MT6789_Android_scatter.txt": "x"})
            self.assertEqual(classify(scatter).package_type, "sp_flash")

            tgz = Path(tmp) / "marble_images.tgz"
            with tarfile.open(tgz, "w:gz") as tar:
                for entry in ("flash_all.sh", "images/boot.img"):
                    info = tarfile.TarInfo(entry)
                    info.size = 1
                    import io
                    tar.addfile(info, io.BytesIO(b"x"))
            self.assertEqual(classify(tgz).package_type, "fastboot_tgz")

            odin = Path(tmp) / "AP_S918B.tar.md5"
            odin.write_bytes(b"x")
            self.assertEqual(classify(odin).package_type, "odin_tar")

            gsi = Path(tmp) / "system-td-arm64-vanilla.img.xz"
            gsi.write_bytes(b"x")
            self.assertEqual(classify(gsi).package_type, "gsi_system")

    def test_codename_from_filename(self):
        self.assertEqual(codename_from_filename(
            "lineage-24.0-20261225-nightly-panther-signed.zip"), ["panther"])
        self.assertEqual(codename_from_filename("husky-factory-2026121600.zip"), ["husky"])


if __name__ == "__main__":
    unittest.main()
