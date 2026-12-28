import unittest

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

    def test_navigation_entry(self):
        self.assertIn("Ke stažení", NAV_ITEMS)
        self.assertIn("Ke stažení", NAV_ICONS)
        group = next(name for name, items in NAV_GROUPS
                     if "Ke stažení" in items)
        self.assertEqual(group, "NÁSTROJE")


if __name__ == "__main__":
    unittest.main()
