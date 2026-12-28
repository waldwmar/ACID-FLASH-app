"""Tests for the bundled retro graphics (own drawings, offline)."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from src.core import retro_graphics as rg


def _all_manifest_files(manifest):
    for entry in manifest.get("graphics") or []:
        yield entry
    for seq in manifest.get("sequences") or []:
        yield seq["gif"]
        yield from seq["steps"]


class BundledGraphicsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.manifest = rg.load_manifest()
        cls.directory = rg.graphics_dir()

    def test_manifest_present_with_expected_counts(self):
        self.assertTrue(self.manifest, "retro graphics manifest missing")
        counts = self.manifest["counts"]
        self.assertGreaterEqual(counts["phones"], 10)
        self.assertGreaterEqual(counts["sequences"], 8)
        self.assertGreaterEqual(counts["diagrams"], 5)
        self.assertGreaterEqual(counts["icons"], 6)
        stats = rg.graphics_stats()
        self.assertTrue(stats["available"])
        self.assertEqual(stats["phones"], counts["phones"])

    def test_hashes_and_sizes_match_files(self):
        for entry in _all_manifest_files(self.manifest):
            path = self.directory / entry["file"]
            self.assertTrue(path.is_file(), entry["file"])
            data = path.read_bytes()
            self.assertEqual(len(data), entry["size"], entry["file"])
            self.assertEqual(hashlib.sha256(data).hexdigest(),
                             entry["sha256"], entry["file"])

    def test_images_are_valid_png_or_gif_with_dimensions(self):
        for entry in _all_manifest_files(self.manifest):
            path = self.directory / entry["file"]
            with Image.open(path) as img:
                self.assertEqual(img.format, entry["format"], entry["file"])
                self.assertEqual(img.size,
                                 (entry["width"], entry["height"]),
                                 entry["file"])
                img.verify()
        for entry in self.manifest["graphics"]:
            if entry["kind"] == "phone":
                self.assertEqual((entry["width"], entry["height"]),
                                 (480, 640), entry["file"])
        for seq in self.manifest["sequences"]:
            self.assertEqual((seq["gif"]["width"], seq["gif"]["height"]),
                             (360, 480), seq["id"])
            with Image.open(self.directory / seq["gif"]["file"]) as gif:
                self.assertGreaterEqual(gif.n_frames, len(seq["steps"]) + 2)
                self.assertEqual(gif.info.get("loop"), 0)

    def test_expected_phones_sequences_and_diagrams(self):
        phone_ids = {e["id"] for e in rg.list_graphics("phone")}
        self.assertTrue({
            "nokia_candybar", "nokia_communicator", "nokia_slider",
            "nokia_touch_symbian", "sony_ericsson_candybar",
            "sony_ericsson_walkman_slider", "flip_generic",
            "motorola_razr_flip", "samsung_slider", "siemens_candybar",
            "mtk_feature", "spreadtrum_feature", "generic_retro",
        } <= phone_ids)
        sequence_ids = {s["id"] for s in rg.list_sequences()}
        self.assertTrue({
            "se_service_menu", "se_locks_status", "nokia_hard_format",
            "nokia_format_code", "motorola_bootloader", "mtk_boot_key",
            "spreadtrum_boot", "samsung_full_reset",
            "siemens_factory_reset", "lg_service_menu",
        } <= sequence_ids)
        diagram_ids = {e["id"] for e in rg.list_graphics("diagram")}
        self.assertTrue({
            "pop_port_pinout", "fastport_pinout", "dku2_vs_ca42",
            "dca510_siemens", "mini_usb_p2k", "connection_diagram",
            "risk_scale", "platform_timeline",
        } <= diagram_ids)
        self.assertEqual(len(rg.list_graphics("icon")), 6)

    def test_phone_image_selection(self):
        cases = [
            (("Nokia", "Series 40", "candybar", "6230i"), "nokia_candybar"),
            (("Nokia", "S60", "flip", "N93"), "flip_generic"),
            (("Nokia", "", "qwerty", "E90"), "nokia_communicator"),
            (("Nokia", "Symbian S60v5", "touch", "5800"),
             "nokia_touch_symbian"),
            (("Sony Ericsson", "DB2010", "candybar", "K750i"),
             "sony_ericsson_candybar"),
            (("Sony Ericsson", "DB2020", "slider", "W580i"),
             "sony_ericsson_walkman_slider"),
            (("Motorola", "P2K", "flip", "RAZR V3"), "motorola_razr_flip"),
            (("Samsung", "", "slider", "D900"), "samsung_slider"),
            (("Siemens", "x65", "candybar", "CX65"), "siemens_candybar"),
            (("", "MediaTek MT6225", "candybar", ""), "mtk_feature"),
            (("", "Spreadtrum SC6531", "", ""), "spreadtrum_feature"),
            (("LG", "", "flip", ""), "flip_generic"),
            (("", "", "", ""), "generic_retro"),
        ]
        for args, expected in cases:
            entry = rg.phone_image(*args)
            self.assertIsNotNone(entry, args)
            self.assertEqual(entry["id"], expected, args)
            self.assertTrue(Path(entry["path"]).is_file(), args)

    def test_sequence_api_and_warnings(self):
        seq = rg.sequence("se_service_menu")
        self.assertEqual(seq["code"], ">*<<*<*")
        self.assertEqual([s["token"] for s in seq["steps"]],
                         list(">*<<*<*"))
        self.assertTrue(Path(seq["gif_path"]).is_file())
        for step in seq["steps"]:
            self.assertTrue(Path(step["path"]).is_file())
            self.assertTrue(step["label"])
        samsung = rg.sequence("samsung_full_reset")
        self.assertEqual(samsung["risk"], 4)
        self.assertTrue(samsung["warning"])
        self.assertIsNone(rg.sequence("neexistuje"))
        self.assertIsNone(rg.sequence(""))

    def test_diagram_and_icon_lookup(self):
        self.assertEqual(rg.diagram("pop_port_pinout")["id"],
                         "pop_port_pinout")
        self.assertEqual(rg.diagram("fastport")["id"], "fastport_pinout")
        self.assertIsNone(rg.diagram("neexistuje-xyz"))
        self.assertEqual(rg.icon("MTK")["id"], "mtk")
        self.assertEqual(rg.icon("Sony Ericsson A2")["id"],
                         "sony_ericsson_a1_a2")
        self.assertEqual(rg.icon("Nokia BB5")["id"], "nokia_dct_bb5")
        self.assertIsNone(rg.icon(""))

    def test_policy_no_unlock_code_generation(self):
        forbidden = ("kalkulač", "generates_unlock", "unlock calculator",
                     "vypočítá odblokovací", "vypocita odblokovaci",
                     "sim lock bypass", "obejít zámek", "prolomení zámku")
        for seq in rg.list_sequences():
            self.assertIn(seq["policy"], rg.ALLOWED_SEQUENCE_POLICIES)
            text = " ".join([seq.get("title", ""), seq.get("intro", ""),
                             seq.get("result", "")]
                            + [s.get("label", "") for s in seq["steps"]]
                            ).casefold()
            for phrase in forbidden:
                self.assertNotIn(phrase, text, seq["id"])
        # The lock screen sequence only shows status.
        self.assertEqual(rg.sequence("se_locks_status")["policy"],
                         "shows_status")


class RobustnessTest(unittest.TestCase):
    def test_missing_bundle_is_empty_not_exception(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(rg.load_manifest(tmp), {})
            self.assertEqual(rg.list_graphics("", tmp), [])
            self.assertEqual(rg.list_sequences(tmp), [])
            self.assertIsNone(rg.phone_image("Nokia", data_dir=tmp))
            self.assertIsNone(rg.sequence("se_service_menu", tmp))
            self.assertIsNone(rg.diagram("pop_port_pinout", tmp))
            self.assertFalse(rg.graphics_stats(tmp)["available"])

    def test_corrupt_manifest_and_disallowed_policy(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "retro_graphics"
            directory.mkdir()
            (directory / "manifest.json").write_text("{broken",
                                                     encoding="utf-8")
            self.assertEqual(rg.load_manifest(tmp), {})
            manifest = {
                "version": 1, "counts": {}, "total_bytes": 0,
                "graphics": [{"id": "ghost", "kind": "phone",
                              "title": "Ghost", "file": "missing.png"}],
                "sequences": [{
                    "id": "bad", "title": "Bad", "policy": "unlock_code",
                    "gif": {"file": "missing.gif"}, "steps": [],
                }],
            }
            (directory / "manifest.json").write_text(
                json.dumps(manifest), encoding="utf-8")
            # Missing files are dropped, disallowed policy never surfaces.
            self.assertEqual(rg.list_graphics("", tmp), [])
            self.assertEqual(rg.list_sequences(tmp), [])
            self.assertIsNone(rg.sequence("bad", tmp))


if __name__ == "__main__":
    unittest.main()
