"""Testy balíčků 1–3 (workflow, diagnostika, automatizace, MCP/CLI)."""
from __future__ import annotations

import hashlib
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from src.core import automation_community as auto
from src.core import diagnostics_backup as diag
from src.core import mcp_server
from src.core import workflow_center as wf


class WorkflowCenterTests(unittest.TestCase):
    def test_update_check(self):
        payload = json.dumps({"tag_name": "v9.9.9",
                              "html_url": "https://example.invalid",
                              "body": "notes"}).encode()

        class Response(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        info = wf.check_for_update("0.63.0", opener=lambda req: Response(payload))
        self.assertTrue(info.update_available)
        self.assertEqual(info.latest, "9.9.9")

    def test_safety_semaphore(self):
        self.assertEqual(wf.safety_assessment("zobraz informace").level, "green")
        self.assertEqual(
            wf.safety_assessment("flash boot", backup_done=True).level, "red")
        self.assertEqual(
            wf.safety_assessment("install apk", backup_done=False).level, "red")
        self.assertEqual(
            wf.safety_assessment("install apk", backup_done=True).level, "yellow")

    def test_undo_and_history_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            center = wf.UndoCenter(Path(tmp) / "undo.json")
            entry = center.register("flash boot", "SECRET123", "/tmp/boot.img",
                                    "fastboot flash boot", "Pixel")
            self.assertNotIn("SECRET123", Path(tmp, "undo.json").read_text())
            self.assertEqual(len(center.pending()), 1)
            self.assertTrue(center.mark_undone(entry.entry_id))
            self.assertEqual(center.pending(), [])
            history = wf.DeviceHistory(Path(tmp) / "history.json")
            history.record("SECRET123", "Pixel", "pripojeno")
            self.assertEqual(len(history.for_device("SECRET123", "Pixel")), 1)
            self.assertNotIn("SECRET123",
                             Path(tmp, "history.json").read_text())

    def test_protocol_and_diagnostic_and_qr(self):
        with tempfile.TemporaryDirectory() as tmp:
            html = wf.service_protocol_html("Protokol", {"Model": "X"}, ["krok"])
            self.assertIn("Protokol", html)
            pdf = wf.service_protocol_pdf("Protokol", {"Model": "X"}, ["krok"])
            self.assertTrue(pdf.startswith(b"%PDF"))
            bundle = wf.diagnostic_bundle(Path(tmp) / "diag.zip")
            self.assertTrue(zipfile.is_zipfile(bundle))
            qr = wf.qr_png(wf.ticket_label_payload("1", "Pixel", "prijato"),
                           Path(tmp) / "qr.png")
            self.assertTrue(qr.read_bytes().startswith(b"\x89PNG"))

    def test_guides_search_modes_errors(self):
        self.assertTrue(wf.next_steps("unauthorized"))
        self.assertTrue(wf.connection_guide("fastboot"))
        self.assertIn("USB ladění", wf.explain_error("error: device unauthorized"))
        hits = wf.global_search("retro", ["Přehled", "Retro telefony"])
        self.assertEqual(hits[0].title, "Retro telefony")
        visible = wf.visible_sections(["Přehled", "Flash Engine"], "beginner")
        self.assertEqual(visible, ["Přehled"])

    def test_catalog_hashes_and_release_checklist(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.txt").write_text("x")
            digest = hashlib.sha256(b"x").hexdigest()
            (root / "manifest.json").write_text(json.dumps(
                {"files": [{"file": "a.txt", "sha256": digest}]}))
            self.assertTrue(wf.verify_catalog_hashes(root)[0]["ok"])
        repo = Path(__file__).resolve().parents[2]
        checks = wf.release_checklist(repo)
        self.assertTrue(any(c["name"] == "ikona aplikace" and c["ok"]
                            for c in checks))


class DiagnosticsBackupTests(unittest.TestCase):
    def test_hw_and_battery(self):
        summary = diag.hw_test_summary(
            [diag.HwTestResult("display", "pass")])
        self.assertEqual(summary["pass"], 1)
        self.assertIn("<svg", diag.battery_graph_svg([(0, 100), (10, 80)]))

    def test_storage_permissions_adware_security(self):
        rows = diag.parse_storage_df(
            "Filesystem Size Used Avail Use% Mounted\n"
            "/dev/block 100G 40G 60G 40% /data\n")
        self.assertEqual(rows[0]["use_percent"], 40)
        audit = diag.permission_audit(
            {"com.example": ["android.permission.READ_SMS",
                             "android.permission.CAMERA",
                             "android.permission.RECORD_AUDIO"]})
        self.assertEqual(audit[0]["risk"], "high")
        findings = diag.adware_indicators(["com.spyware.app"], ["svc"], [])
        self.assertEqual(len(findings), 2)
        posture = diag.security_posture(
            {"ro.boot.flash.locked": "1",
             "ro.boot.verifiedbootstate": "green",
             "ro.crypto.state": "encrypted", "ro.debuggable": "0"})
        self.assertEqual(posture["score"], 5)

    def test_ios_ipsw_panic(self):
        self.assertIn("backup", diag.ios_backup_command(
            "idevicebackup2", Path("/tmp/b")))
        self.assertIn("restore", diag.ios_restore_command(
            "idevicebackup2", Path("/tmp/b")))
        self.assertTrue(diag.ipsw_assistant("iPhone15,2")["sources"])
        self.assertTrue(diag.panic_analyzer("watchdog timeout")["hints"])

    def test_migration_manifest_twrp_imei(self):
        plan = diag.migration_plan(["media", "apk", "neplatna"])
        self.assertEqual(plan["categories"], ["media", "apk"])
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "a.txt").write_text("data")
            manifest = diag.backup_manifest(Path(tmp))
            self.assertTrue(diag.verify_backup_manifest(manifest)[0]["ok"])
        self.assertIn("fastboot boot", diag.twrp_plan("panther")["temp_boot_command"])
        result = diag.imei_screening("123456789012345")
        self.assertEqual(result["status"], "evidence_only")
        self.assertNotIn("789012", result["imei_masked"])

    def test_obex_pdu_scrcpy_tracker(self):
        packet = diag.obex_put_packet("game.jar", b"abc")
        self.assertEqual(packet[0], 0x02)
        pdu = diag.encode_pdu_sms("+420123456789", "AHOJ")
        self.assertTrue(pdu.startswith("000100"))
        # Dekódování vlastního DELIVER vzorku
        deliver = "00040B91240321436587F9000000000000000005E8329BFD06"
        decoded = diag.decode_pdu_sms(deliver)
        self.assertEqual(decoded["text"], "hello")
        self.assertIn("--record=acid-flash-record.mp4",
                      diag.scrcpy_command("record"))
        apps = diag.parse_obtainium_config(
            '{"apps":[{"id":"a","name":"A","url":"https://x"}]}')
        self.assertEqual(apps[0]["id"], "a")
        self.assertIn("f-droid.org", diag.fdroid_package_url("org.example"))


class AutomationCommunityTests(unittest.TestCase):
    def test_recipes(self):
        recorder = auto.ActionRecorder()
        recorder.record("identify")
        recorder.record("flash")  # nepovolená, ignoruje se
        recipe = recorder.to_recipe("test")
        self.assertEqual(len(recipe.steps), 1)
        with tempfile.TemporaryDirectory() as tmp:
            path = auto.save_recipe(recipe, Path(tmp) / "r.json")
            self.assertEqual(auto.load_recipe(path).name, "test")

    def test_simulation_expert_simulator(self):
        result = auto.simulate_flash_plan(
            ["boot"], bootloader_locked=True, backup_done=False)
        self.assertFalse(result["ok"])
        self.assertTrue(result["recovery_plan"])
        self.assertTrue(auto.fault_expert("telefon nenabíjí"))
        self.assertEqual(auto.DeviceSimulator("unauthorized").device()["state"],
                         "unauthorized")

    def test_data_pack_and_plugin(self):
        with tempfile.TemporaryDirectory() as tmp:
            pack = Path(tmp) / "pack.zip"
            data = b"{}"
            manifest = {"name": "test", "version": "1",
                        "files": {"data.json": hashlib.sha256(data).hexdigest()}}
            with zipfile.ZipFile(pack, "w") as archive:
                archive.writestr("manifest.json", json.dumps(manifest))
                archive.writestr("data.json", data)
            self.assertTrue(auto.verify_data_pack(pack)["ok"])
            bad = Path(tmp) / "bad.zip"
            with zipfile.ZipFile(bad, "w") as archive:
                archive.writestr("manifest.json", "{}")
                archive.writestr("evil.py", "x")
            self.assertFalse(auto.verify_data_pack(bad)["ok"])
            # Podepsaný plugin Ed25519
            from cryptography.hazmat.primitives.asymmetric.ed25519 import (
                Ed25519PrivateKey)
            from cryptography.hazmat.primitives.serialization import (
                Encoding, PublicFormat)
            key = Ed25519PrivateKey.generate()
            plugin = Path(tmp) / "plugin.bin"
            plugin.write_bytes(b"plugin")
            plugin.with_suffix(".bin.sig").write_bytes(key.sign(b"plugin"))
            public = key.public_key().public_bytes(
                Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
            self.assertTrue(auto.verify_plugin(plugin, public)["ok"])

    def test_i18n_accessibility_usb_team(self):
        self.assertEqual(auto.translate("Přehled", "en"), "Overview")
        with tempfile.TemporaryDirectory() as tmp:
            written = auto.write_gettext_catalogs(Path(tmp))
            self.assertEqual(len(written), 5)
            script = auto.write_portable_usb(Path(tmp) / "usb")
            self.assertTrue(script.is_file())
            audit = auto.TeamAuditLog(Path(tmp) / "audit.json")
            self.assertTrue(audit.log("tomas", "admin", "flash")["allowed"])
            self.assertFalse(audit.log("junior", "technician", "flash")["allowed"])
        self.assertEqual(auto.AccessibilitySettings(1.5).scaled_font(10), 15)


class McpCliTests(unittest.TestCase):
    def test_mcp_protocol(self):
        response = mcp_server.handle_request(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        self.assertEqual(response["result"]["serverInfo"]["name"], "acid-flash")
        tools = mcp_server.handle_request(
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        self.assertGreaterEqual(len(tools["result"]["tools"]), 5)
        call = mcp_server.handle_request(
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
             "params": {"name": "acid_flash_version", "arguments": {}}})
        self.assertFalse(call["result"]["isError"])

    def test_cli(self):
        self.assertEqual(mcp_server.cli(["acid_flash_version"]), 0)


if __name__ == "__main__":
    unittest.main()
