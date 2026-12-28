import unittest

from src.core import guide_center as gc
from src.ui.app import NAV_ITEMS


class GuideCenterTests(unittest.TestCase):
    def test_every_tab_has_czech_guide(self):
        catalog = gc.load_catalog()
        self.assertEqual(gc.validate_catalog(catalog, NAV_ITEMS), [])
        self.assertEqual(len(NAV_ITEMS), 67)

    def test_guide_text_contains_sections(self):
        catalog = gc.load_catalog()
        text = gc.guide_text(gc.guide_for(catalog, "Ovladače USB"),
                             "Ovladače USB")
        for part in ("Postup krok za krokem", "Pojmy a vysvětlivky",
                     "Řešení problémů", "Oficiální odkazy", "https://"):
            self.assertIn(part, text)

    def test_missing_guide_raises(self):
        with self.assertRaises(gc.GuideCenterError):
            gc.guide_for(gc.load_catalog(), "Neexistující záložka")


if __name__ == "__main__":
    unittest.main()
