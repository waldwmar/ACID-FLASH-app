"""Navigation integrity: every nav item must be reachable and have an icon.

Regression guard for the Service Center page, which existed in the UI but
was missing from NAV_GROUPS and the select_section dispatch, so users could
not open it.
"""
import ast
import unittest
from pathlib import Path

from src.core.usb_diagnostics import UsbDiagnostics
from src.ui.app import NAV_GROUPS, NAV_ICONS, NAV_ITEMS

APP_PY = Path(__file__).resolve().parents[1] / "src" / "ui" / "app.py"


def dispatched_sections() -> set[str]:
    """Section names handled by AcidFlashApp.select_section, via AST."""
    tree = ast.parse(APP_PY.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "select_section":
            for sub in ast.walk(node):
                if isinstance(sub, ast.Compare) and isinstance(sub.left, ast.Name) \
                        and sub.left.id == "name":
                    for comparator in sub.comparators:
                        if isinstance(comparator, ast.Constant) \
                                and isinstance(comparator.value, str):
                            names.add(comparator.value)
    return names


class NavigationIntegrityTests(unittest.TestCase):
    def test_nav_items_are_unique(self):
        self.assertEqual(len(NAV_ITEMS), len(set(NAV_ITEMS)))

    def test_every_nav_item_has_an_icon(self):
        for item in NAV_ITEMS:
            self.assertIn(item, NAV_ICONS, f"missing icon for {item!r}")

    def test_every_nav_item_is_dispatched(self):
        dispatched = dispatched_sections()
        for item in NAV_ITEMS:
            self.assertIn(item, dispatched, f"{item!r} has no page in select_section")

    def test_no_dispatched_section_is_missing_from_navigation(self):
        # The logcat guard at the top of select_section also compares against
        # a section name; it is a real nav item, so equality must hold.
        self.assertEqual(dispatched_sections(), set(NAV_ITEMS))

    def test_service_center_is_reachable(self):
        self.assertIn("Servisní centrum", NAV_ITEMS)
        groups = [name for name, _ in NAV_GROUPS]
        self.assertTrue(groups)


class ServiceCoreUsbIntegrationTests(unittest.TestCase):
    """src.service_core exact VID/PID classification drives USB diagnostics."""

    def test_exact_edl_id_classified_by_service_core(self):
        self.assertEqual(
            UsbDiagnostics.classify_service_mode("USB Device", r"USB\VID_05C6&PID_9008\123"),
            "Qualcomm EDL / 9008",
        )

    def test_exact_mediatek_brom_id_classified_by_service_core(self):
        self.assertEqual(
            UsbDiagnostics.classify_service_mode("USB Device", r"USB\VID_0E8D&PID_0003\123"),
            "MediaTek Preloader / BROM",
        )

    def test_unknown_id_falls_back_to_name_heuristics(self):
        # Known VID:PID now resolves through the bundled USB database;
        # truly unknown IDs still fall back to name heuristics.
        self.assertEqual(
            UsbDiagnostics.classify_service_mode(
                "Android Composite ADB Interface", r"USB\VID_18D1&PID_4EE7\123"
            ),
            "Google ADB",
        )
        self.assertEqual(
            UsbDiagnostics.classify_service_mode(
                "Android Composite ADB Interface", r"USB\VID_FFFF&PID_FFFF\123"
            ),
            "Android ADB",
        )


if __name__ == "__main__":
    unittest.main()
