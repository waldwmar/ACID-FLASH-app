"""Testy centrálního tématu (redesign v0.65.0)."""
import unittest
from pathlib import Path

from src.ui.theme import (
    BACKGROUND_MODES, DEVICE_BLUE, ON_COLOR, PANEL, RAIN_COLORS,
    SECTION_COLORS, TEXT, assets_dir,
    darken, on_color, section_color,
)


class ThemeTests(unittest.TestCase):
    def test_section_colors_match_design(self):
        # Pevné schéma podle Tomášova návrhu.
        self.assertEqual(SECTION_COLORS["DOMŮ"], "#9b24f2")
        self.assertEqual(SECTION_COLORS["VZDÁLENÉ OPERACE"], "#f5e216")
        self.assertEqual(SECTION_COLORS["ANDROID"], "#1f7aff")
        self.assertEqual(SECTION_COLORS["FIRMWARE & BOOT"], "#f224eb")
        self.assertEqual(SECTION_COLORS["APPLE"], "#f33525")
        self.assertEqual(SECTION_COLORS["NÁSTROJE"], "#2bf225")
        self.assertEqual(SECTION_COLORS["RETRO"], "#24f262")
        self.assertEqual(SECTION_COLORS["WORKFLOW"], "#7b2ff2")
        for group in ("DOMŮ", "VZDÁLENÉ OPERACE", "ANDROID",
                      "FIRMWARE & BOOT", "APPLE", "NÁSTROJE", "RETRO",
                      "WORKFLOW"):
            self.assertIn(group, SECTION_COLORS)
        # Text na plné barvě sekce je tmavý, pilulka zařízení modrá.
        self.assertEqual(on_color(SECTION_COLORS["ANDROID"]), ON_COLOR)
        self.assertEqual(DEVICE_BLUE, "#1f6bff")

    def test_section_colors_are_fixed(self):
        # Střídání odstínů odstraněno: barva sekce je vždy stejná.
        for group, color in SECTION_COLORS.items():
            self.assertEqual(section_color(group), color)
        self.assertEqual(section_color("NEZNÁMÁ"), "#24f262")

    def test_darken(self):
        self.assertEqual(darken("#ffffff", 0.0), "#000000")
        self.assertEqual(darken("#ffffff", 1.0), "#ffffff")

    def test_matrix_rain_is_original_green_and_glass_readable(self):
        for color in RAIN_COLORS:
            r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
            self.assertGreater(g, r, color)
            self.assertGreater(g, b, color)
        # Téměř černé sklo + bílý text = déšť vidět, text čitelný.
        self.assertLess(int(PANEL[3:5], 16), 32)
        self.assertEqual(TEXT, "#f2fff5")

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
