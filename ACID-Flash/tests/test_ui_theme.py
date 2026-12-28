"""Testy centrálního tématu (redesign v0.65.0)."""
import unittest
from pathlib import Path

from src.ui.theme import (
    BACKGROUND_MODES, SECTION_COLORS, assets_dir, darken, section_color,
)


class ThemeTests(unittest.TestCase):
    def test_every_section_has_own_color(self):
        colors = list(SECTION_COLORS.values())
        self.assertEqual(len(colors), len(set(colors)))
        for group in ("DOMŮ", "VZDÁLENÉ OPERACE", "ANDROID",
                      "FIRMWARE & BOOT", "APPLE", "NÁSTROJE", "RETRO",
                      "WORKFLOW"):
            self.assertIn(group, SECTION_COLORS)

    def test_section_colors_are_fixed(self):
        # Střídání odstínů odstraněno: barva sekce je vždy stejná.
        for group, color in SECTION_COLORS.items():
            self.assertEqual(section_color(group), color)
        self.assertEqual(section_color("NEZNÁMÁ"), "#39ff6a")

    def test_darken(self):
        self.assertEqual(darken("#ffffff", 0.0), "#000000")
        self.assertEqual(darken("#ffffff", 1.0), "#ffffff")

    def test_background_modes(self):
        self.assertEqual(BACKGROUND_MODES, ("animated", "static", "off"))

    def test_bundled_font_and_license(self):
        fonts = assets_dir() / "fonts"
        self.assertTrue((fonts / "JetBrainsMono-Regular.ttf").is_file())
        self.assertTrue((fonts / "JetBrainsMono-Bold.ttf").is_file())
        ofl = (fonts / "OFL.txt").read_text(encoding="utf-8")
        self.assertIn("SIL Open Font License", ofl)

    def test_glitch_icon_assets(self):
        self.assertTrue((assets_dir() / "acid-flash.ico").is_file())
        self.assertTrue((assets_dir() / "acid-flash.png").is_file())


if __name__ == "__main__":
    unittest.main()
