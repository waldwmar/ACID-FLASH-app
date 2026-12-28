import gzip
import json
import tempfile
import unittest
from pathlib import Path

from src.core.retro_catalog import (
    ALLOWED_LOCK_EFFECTS,
    ALLOWED_POLICIES,
    RetroCatalog,
    code_is_allowed,
    risk_level,
)


def _write_catalog(directory: Path) -> None:
    models = {"version": 1, "models": [
        {"brand": "Nokia", "model": "6230i", "type": "candybar", "year": 2005,
         "platform": "Series 40", "display": "208x208", "java": "MIDP 2.0",
         "connector": "Pop-Port", "battery": "BL-5C", "bands": "GSM 900/1800/1900",
         "firmware_latest": "3.88", "firmware_format": "MCU/PPM/CNT",
         "firmware_tool": "Phoenix", "risks": [], "links": []},
        {"brand": "Sony Ericsson", "model": "K750i", "type": "candybar",
         "year": 2005, "platform": "SEMC DB2010", "display": "176x220",
         "java": "MIDP 2.0", "connector": "fastport", "battery": "BST-37",
         "bands": "GSM 900/1800/1900", "firmware_latest": "R1DB001",
         "firmware_format": "MAIN/FS/CDA", "firmware_tool": "XS++",
         "risks": [], "links": []},
    ]}
    with gzip.open(directory / "retro_models.json.gz", "wt",
                   encoding="utf-8") as stream:
        json.dump(models, stream)
    codes = {"version": 1, "codes": [
        {"brand": "Nokia", "platforms": ["Series 40"], "code": "*#06#",
         "title": "IMEI", "function": "Zobrazí IMEI", "category": "info",
         "risk": "low", "data_loss": False, "lock_effect": "shows_status",
         "policy": "allow", "confidence": "high", "sources": []},
        {"brand": "Nokia", "platforms": ["Series 40"], "code": "*#7370#",
         "title": "Reset", "function": "Formát", "category": "reset",
         "risk": "high", "data_loss": True, "lock_effect": "factory_reset",
         "policy": "allow_with_warning", "confidence": "high", "sources": []},
        # Must be dropped: generates an unlock code.
        {"brand": "Nokia", "platforms": ["DCT4"], "code": "#pw+...",
         "title": "Unlock kalkulačka", "function": "generates_unlock_code",
         "category": "unlock", "risk": "low", "data_loss": False,
         "lock_effect": "generates_unlock_code", "policy": "allow",
         "confidence": "high", "sources": []},
        # Must be dropped: forbidden policy.
        {"brand": "Samsung", "platforms": [], "code": "*#9999#",
         "title": "X", "function": "Y", "category": "info", "risk": "low",
         "data_loss": False, "lock_effect": "none", "policy": "deny",
         "confidence": "low", "sources": []},
        # Must be dropped: missing lock_effect/policy cannot be verified.
        {"brand": "LG", "platforms": [], "code": "2945#*#",
         "title": "Menu", "function": "Servis", "category": "info",
         "risk": "medium", "data_loss": False,
         "confidence": "low", "sources": []},
    ]}
    (directory / "retro_codes.json").write_text(
        json.dumps(codes), encoding="utf-8")
    catalogs = {"version": 1,
                "tools": [{"name": "Gammu"}],
                "firmware_sources": [{"name": "archive"}],
                "content_sources": [], "cables_drivers": [{"name": "PL2303"}],
                "custom_mods": [],
                "guides": [{"title": "Nokia flash", "platform": "Series 40"},
                           {"title": "SE flash", "platforms": ["SEMC"]}],
                "other_os": [{"name": "Rockbox"}]}
    (directory / "retro_catalogs.json").write_text(
        json.dumps(catalogs), encoding="utf-8")
    (directory / "retro.meta.json").write_text(
        json.dumps({"counts": {"models": 2}, "sha256": {}}), encoding="utf-8")


class RetroCatalogSyntheticTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        _write_catalog(Path(self._tmp.name))
        self.catalog = RetroCatalog(self._tmp.name)

    def test_models_and_search(self):
        self.assertEqual(len(self.catalog.models()), 2)
        self.assertEqual([m["model"] for m in
                          self.catalog.search_models("6230")], ["6230i"])
        self.assertEqual(len(self.catalog.search_models(
            "", brand="sony")), 1)
        self.assertEqual(len(self.catalog.search_models(
            "", platform="series 40")), 1)
        self.assertEqual(self.catalog.brands(), ["Nokia", "Sony Ericsson"])
        self.assertIn("Series 40", self.catalog.platforms())

    def test_policy_gate_drops_unlock_generators(self):
        codes = self.catalog.codes()
        self.assertEqual([c["code"] for c in codes], ["*#06#", "*#7370#"])
        self.assertEqual(self.catalog.dropped_codes, 3)
        for entry in codes:
            self.assertIn(entry["lock_effect"], ALLOWED_LOCK_EFFECTS)
            self.assertIn(entry["policy"], ALLOWED_POLICIES)
            self.assertNotIn("generates_unlock_code",
                             json.dumps(entry).casefold())
        self.assertFalse(code_is_allowed(
            {"lock_effect": "generates_unlock_code", "policy": "allow"}))
        self.assertFalse(code_is_allowed({"lock_effect": "none"}))
        self.assertTrue(code_is_allowed(
            {"lock_effect": "official_code_entry", "policy": "warning_only"}))

    def test_codes_filters_and_risk(self):
        self.assertEqual(len(self.catalog.codes(brand="nokia")), 2)
        self.assertEqual(len(self.catalog.codes(max_risk="low")), 1)
        self.assertEqual(len(self.catalog.codes(max_risk=1)), 1)
        self.assertEqual(len(self.catalog.codes(query="imei")), 1)
        self.assertEqual(len(self.catalog.codes(platform="series")), 2)
        self.assertEqual(risk_level("high"), 3)
        self.assertEqual(risk_level(0), 0)

    def test_sections_guides_stats(self):
        self.assertEqual(self.catalog.tools()[0]["name"], "Gammu")
        self.assertEqual(len(self.catalog.firmware_sources()), 1)
        self.assertEqual(len(self.catalog.cables_drivers()), 1)
        self.assertEqual(self.catalog.content_sources(), [])
        self.assertEqual(self.catalog.custom_mods(), [])
        self.assertEqual(len(self.catalog.other_os()), 1)
        self.assertEqual(len(self.catalog.guides()), 2)
        self.assertEqual(len(self.catalog.guides("semc")), 1)
        stats = self.catalog.stats()
        self.assertEqual(stats["models"], 2)
        self.assertEqual(stats["codes"], 2)
        self.assertEqual(stats["codes_dropped_by_policy"], 3)
        self.assertEqual(stats["meta_counts"], {"models": 2})

    def test_returned_data_is_a_copy(self):
        self.catalog.models()[0]["model"] = "ZMĚNĚNO"
        self.assertEqual(self.catalog.models()[0]["model"], "6230i")


class RetroCatalogMissingDataTests(unittest.TestCase):
    def test_missing_files_yield_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            catalog = RetroCatalog(tmp)
            self.assertEqual(catalog.models(), [])
            self.assertEqual(catalog.codes(), [])
            self.assertEqual(catalog.tools(), [])
            self.assertEqual(catalog.guides(), [])
            self.assertFalse(catalog.available())
            self.assertEqual(catalog.stats()["models"], 0)

    def test_corrupt_files_yield_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "retro_codes.json").write_text("{rozbite",
                                                     encoding="utf-8")
            Path(tmp, "retro_models.json.gz").write_bytes(b"neni gzip")
            catalog = RetroCatalog(tmp)
            self.assertEqual(catalog.models(), [])
            self.assertEqual(catalog.codes(), [])


class RetroCatalogBundledDataTests(unittest.TestCase):
    """When the bundled data files exist, they must pass the policy gate."""

    def test_bundled_codes_contain_no_unlock_calculators(self):
        catalog = RetroCatalog()
        if not catalog.models() and not catalog.codes():
            self.skipTest("retro data files not bundled yet")
        for entry in catalog.codes():
            self.assertIn(entry["lock_effect"], ALLOWED_LOCK_EFFECTS)
            self.assertIn(entry["policy"], ALLOWED_POLICIES)
            blob = json.dumps(entry, ensure_ascii=False).casefold()
            self.assertNotIn("generates_unlock_code", blob)
            self.assertNotIn("unlock calculator", blob)
            self.assertNotIn("unlock kalkul", blob)
        self.assertGreater(catalog.stats()["models"], 0)


if __name__ == "__main__":
    unittest.main()
