import tempfile
import unittest
from pathlib import Path

from src.core import downloads_catalog as dc
from src.ui.app import NAV_GROUPS, NAV_ICONS, NAV_ITEMS


class DownloadsCatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.items = dc.collect_links()

    def test_all_categories_populated(self):
        counts = dc.category_counts(self.items)
        self.assertEqual(set(counts), set(dc.CATEGORIES))
        for name, count in counts.items():
            self.assertGreater(count, 0, name)
        self.assertGreater(len(self.items), 150)

    def test_every_item_has_reason_and_https_url(self):
        for item in self.items:
            self.assertTrue(item.name)
            self.assertTrue(item.reason, item.name)
            if item.url:
                self.assertTrue(item.url.startswith("https://"),
                                f"{item.name}: {item.url}")

    def test_no_duplicates(self):
        keys = [(i.name.casefold(), i.url.casefold()) for i in self.items]
        self.assertEqual(len(keys), len(set(keys)))

    def test_manual_only_examples_present(self):
        names = " ".join(i.name for i in self.items)
        for expected in ("Samsung Android USB Driver", "GApps: NikGapps",
                         "TWRP", "LineageOS", "Genymotion", "GSMArena"):
            self.assertIn(expected, names)

    def test_search_and_category_filter(self):
        samsung = dc.search_links("samsung", items=self.items)
        self.assertTrue(samsung)
        self.assertTrue(all("samsung" in i.searchable for i in samsung))
        retro = dc.search_links("", "Retro", self.items)
        self.assertTrue(retro)
        self.assertTrue(all(i.category == "Retro" for i in retro))
        self.assertEqual(dc.search_links("neexistujici-xyz",
                                         items=self.items), [])

    def test_every_item_has_target_and_guide(self):
        for item in self.items:
            target = dc.target_dir(item)
            self.assertTrue(str(target), item.name)
            guide = dc.install_guide(item)
            self.assertIn(str(target), guide, item.name)
            self.assertIn("Cílová složka", guide, item.name)

    def test_target_dirs_by_category(self):
        by_cat = {}
        for item in self.items:
            by_cat.setdefault(item.category, item)
        self.assertIn("drivers", str(dc.target_dir(by_cat["Ovladače"])))
        self.assertTrue(str(dc.target_dir(by_cat["Databáze"])).endswith("data"))
        self.assertIn("tools", str(dc.target_dir(by_cat["Nástroje"])))
        self.assertIn("rom", str(dc.target_dir(by_cat["ROM a recovery"])))

    def test_import_file_copies_to_target(self):
        item = self.items[0]
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "soubor.bin"
            source.write_bytes(b"acid")
            dest = dc.import_file(item, source, root=Path(tmp) / "root")
            self.assertTrue(dest.is_file())
            self.assertEqual(dest.read_bytes(), b"acid")
            self.assertIn("root", str(dest))

    def test_direct_download_detection(self):
        direct = dc.DownloadLink("X", "Nástroje", "", "r",
                                 "https://example.com/tool.zip")
        page = dc.DownloadLink("Y", "Nástroje", "", "r",
                               "https://example.com/download")
        self.assertTrue(dc.is_direct_download(direct))
        self.assertFalse(dc.is_direct_download(page))
        with self.assertRaises(ValueError):
            dc.download_into_app(page)

    def test_navigation_entry(self):
        self.assertIn("Ke stažení", NAV_ITEMS)
        self.assertIn("Ke stažení", NAV_ICONS)
        group = next(name for name, items in NAV_GROUPS
                     if "Ke stažení" in items)
        self.assertEqual(group, "NÁSTROJE")


if __name__ == "__main__":
    unittest.main()
