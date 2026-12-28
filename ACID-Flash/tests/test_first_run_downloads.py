"""Testy nabídky stažení všech dodatečných souborů při prvním spuštění."""
import hashlib
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from src.core import first_run_downloads as frd


class FirstRunDownloadsTests(unittest.TestCase):
    def test_collect_covers_tools_data_drivers_emulator(self):
        items = frd.collect_items()
        categories = {i.category for i in items}
        self.assertIn("Externí nástroje", categories)
        self.assertIn("Databáze a katalogy", categories)
        self.assertIn("Ovladače (balíčky ke stažení)", categories)
        self.assertIn("Emulátor", categories)
        ids = {i.item_id for i in items}
        for expected in ("platform-tools", "ffmpeg", "cmdline-tools",
                         "data-devices.json.gz", "data-uad_lists.json"):
            self.assertIn(expected, ids)
        for item in items:
            self.assertGreater(item.size_mb, 0)
            if item.url:
                self.assertTrue(item.url.startswith("https://"), item.url)

    def test_tools_have_official_urls_and_hashes(self):
        for item in frd.collect_items():
            if item.category == "Externí nástroje" and item.url:
                self.assertEqual(len(item.sha256), 64, item.item_id)

    def test_verify_rejects_bad_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "x.bin"
            path.write_bytes(b"data")
            with self.assertRaises(RuntimeError):
                frd._verify(path, "0" * 64)
            self.assertFalse(path.exists())
            path.write_bytes(b"data")
            frd._verify(path, hashlib.sha256(b"data").hexdigest())

    def test_safe_extract_flattens_and_blocks_traversal(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "a.zip"
            with zipfile.ZipFile(archive, "w") as bundle:
                bundle.writestr("platform-tools/adb.exe", "x")
            dest = Path(tmp) / "out"
            frd._safe_extract(archive, dest)
            self.assertTrue((dest / "adb.exe").is_file())
            evil = Path(tmp) / "evil.zip"
            with zipfile.ZipFile(evil, "w") as bundle:
                bundle.writestr("../evil.txt", "x")
            with self.assertRaises(RuntimeError):
                frd._safe_extract(evil, Path(tmp) / "out2")

    def test_download_all_skips_present_and_reports_failure(self):
        present = frd.DownloadItem("a", "Hotovo", "X", 1, present=True)
        broken = frd.DownloadItem("b", "Rozbité", "X", 1,
                                  url="https://example.invalid/x.zip",
                                  kind="archive", target_dir="x")
        with mock.patch.object(frd, "_download",
                               side_effect=OSError("offline")):
            report = frd.download_all([present, broken])
        self.assertEqual(report.done, [])
        self.assertEqual(len(report.failed), 1)
        self.assertIn("Rozbité", report.summary())


if __name__ == "__main__":
    unittest.main()
