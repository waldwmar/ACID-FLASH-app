import json
import tempfile
import unittest
from pathlib import Path

from src.core import phone_backup as pb


class ParseTests(unittest.TestCase):
    def test_parse_packages_and_paths(self):
        apps = pb.parse_packages(
            "package:/data/app/~~x/com.example.app-1/base.apk=com.example.app\n"
            "package:/system/app/Bad/Bad.apk=bad\n")
        self.assertEqual(apps[0]["package"], "com.example.app")
        self.assertEqual(len(apps), 1)
        self.assertEqual(
            pb.parse_apk_paths("package:/a/base.apk\npackage:/a/split.apk\n"),
            ["/a/base.apk", "/a/split.apk"])

    def test_parse_accounts_hides_tokens(self):
        accounts = pb.parse_accounts(
            "Account {name=jan@example.com, type=com.google}\n"
            "Account {name=jan@example.com, type=com.google}\n")
        self.assertEqual(accounts,
                         [{"name": "jan@example.com", "type": "com.google"}])

    def test_contacts_vcard_and_csv(self):
        rows = pb.parse_content_rows(
            "Row: 0 display_name=Jan Novak, number=+420123456789\n")
        self.assertIn("FN:Jan Novak", pb.contacts_to_vcard(rows))
        self.assertIn("+420123456789", pb.rows_to_csv(rows))

    def test_wifi_parse_and_qr(self):
        xml = """<WifiConfigStoreData><NetworkList><Network>
        <WifiConfiguration>
        <string name="SSID">&quot;DomaciSit&quot;</string>
        <string name="PreSharedKey">&quot;tajne-heslo&quot;</string>
        </WifiConfiguration></Network>
        <Network><WifiConfiguration>
        <string name="SSID">&quot;Otevrena&quot;</string>
        </WifiConfiguration></Network></NetworkList></WifiConfigStoreData>"""
        # skutečný soubor má uvozovky přímo, ne entity
        networks = pb.parse_wifi_config(xml.replace("&quot;", '"'))
        self.assertEqual(networks[0]["ssid"], "DomaciSit")
        self.assertEqual(networks[0]["password"], "tajne-heslo")
        self.assertEqual(networks[1]["security"], "otevřená")
        self.assertIn("WIFI:T:WPA;S:DomaciSit;P:tajne-heslo;;",
                      pb.wifi_qr_payload(networks[0]))

    def test_changed_files_incremental(self):
        remote = [{"path": "/sdcard/DCIM/a.jpg", "size": 10, "mtime": 5},
                  {"path": "/sdcard/DCIM/b.jpg", "size": 20, "mtime": 6}]
        known = {"/sdcard/DCIM/a.jpg": {"size": 10, "mtime": 5}}
        self.assertEqual([f["path"] for f in pb.changed_files(remote, known)],
                         ["/sdcard/DCIM/b.jpg"])

    def test_compatibility_warnings(self):
        manifest = {"device": {"abi": "arm64-v8a", "sdk": "34"}}
        warnings = pb.compatibility_report(
            manifest, {"abi": "x86_64", "sdk": "30", "root": False})
        self.assertEqual(len(warnings), 3)


class PackageTests(unittest.TestCase):
    def test_encrypt_roundtrip_and_wrong_password(self):
        blob = pb.encrypt_bytes(b"tajna data", "heslo123")
        self.assertEqual(pb.decrypt_bytes(blob, "heslo123"), b"tajna data")
        with self.assertRaises(pb.PhoneBackupError):
            pb.decrypt_bytes(blob, "spatne")

    def test_wifi_export_plain_and_encrypted(self):
        networks = [{"ssid": "Sit", "password": "heslo",
                     "security": "WPA/WPA2/WPA3", "hidden": False}]
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            plain = pb.PhoneBackup.export_wifi(networks, folder)
            self.assertEqual(plain.name, "wifi-site.json")
            self.assertIn("heslo", plain.read_text(encoding="utf-8"))
            self.assertEqual(pb.PhoneBackup.import_wifi(plain), networks)
            encrypted = pb.PhoneBackup.export_wifi(
                networks, folder, password="heslo123")
            self.assertNotIn(b"heslo", encrypted.read_bytes())
            self.assertEqual(
                pb.PhoneBackup.import_wifi(encrypted, "heslo123"), networks)

    def test_secret_export_plain_by_default_and_encrypted(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "hesla.csv"
            source.write_text("heslo123", encoding="utf-8")
            plain = pb.PhoneBackup.store_secret_export(
                source, Path(tmp) / "balicek")
            self.assertEqual(plain.name, "hesla.csv")
            self.assertEqual(plain.read_text(encoding="utf-8"), "heslo123")
            encrypted = pb.PhoneBackup.store_secret_export(
                source, Path(tmp) / "balicek", password="heslo123")
            self.assertEqual(encrypted.suffix, pb.ENCRYPTED_SUFFIX)
            self.assertNotIn(b"heslo123", encrypted.read_bytes())
            self.assertEqual(
                pb.decrypt_bytes(encrypted.read_bytes(), "heslo123"),
                b"heslo123")

    def test_pack_plain_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "zaloha"
            folder.mkdir()
            (folder / "manifest.json").write_text("{}", encoding="utf-8")
            packed = pb.PhoneBackup.pack_package(folder)
            self.assertEqual(packed.suffix, ".zip")

    def test_pack_unpack_verify(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "zaloha"
            app_dir = folder / "aplikace" / "com.example.app"
            app_dir.mkdir(parents=True)
            apk = app_dir / "base.apk"
            apk.write_bytes(b"APK")
            manifest = {"device": {"model": "Test"}, "apps": [{
                "package": "com.example.app",
                "files": [{"name": "base.apk", "kind": "apk",
                           "sha256": pb.sha256_file(apk), "size": 3}]}]}
            pb.PhoneBackup.write_manifest(folder, manifest)
            self.assertEqual(pb.PhoneBackup.verify_package(folder), [])
            packed = pb.PhoneBackup.pack_package(folder, password="heslo123")
            self.assertEqual(packed.suffix, pb.ENCRYPTED_SUFFIX)
            unpacked = pb.PhoneBackup.unpack_package(
                packed, Path(tmp) / "rozbaleno", "heslo123")
            self.assertEqual(pb.PhoneBackup.verify_package(unpacked), [])
            apk.write_bytes(b"XXX")
            self.assertTrue(pb.PhoneBackup.verify_package(folder))


class FakeDeviceTests(unittest.TestCase):
    def _backup(self, responses):
        def runner(args):
            joined = " ".join(args)
            for needle, output in responses.items():
                if needle in joined:
                    return output, "", 0
            return "", "", 0
        return pb.PhoneBackup(runner=runner)

    def test_wifi_without_root_explains_qr(self):
        backup = self._backup({})
        with self.assertRaises(pb.PhoneBackupError) as ctx:
            backup.list_wifi_networks("ABC123", root=False)
        self.assertIn("QR", str(ctx.exception))

    def test_catalog_has_czech_guides(self):
        catalog = pb.load_catalog()
        for key in ("bezrootu", "kontakty_zpravy", "aplikace_data", "wifi", "hesla",
                    "obnova"):
            self.assertIn(key, catalog["guides"])
            self.assertTrue(catalog["guides"][key]["text"])
        for link in catalog["links"]:
            self.assertTrue(link["url"].startswith("https://"))

    def test_no_root_matrix_is_honest(self):
        matrix = pb.no_root_matrix(False, False, False, False)
        by_part = {row["cast"]: row for row in matrix}
        self.assertEqual(by_part["Kontakty, SMS, hovory"]["bez_rootu"], "ano")
        self.assertEqual(by_part["Soukromá data aplikací"]["bez_rootu"], "ne")
        self.assertIn("Seedvault",
                      by_part["Soukromá data aplikací"]["alternativa"])
        self.assertEqual(by_part["Shizuku"]["bez_rootu"], "lze přidat")
        matrix = pb.no_root_matrix(False, True, True, True)
        by_part = {row["cast"]: row for row in matrix}
        self.assertEqual(by_part["Shizuku"]["bez_rootu"], "ano")
        self.assertEqual(
            by_part["Companion ACID FLASH v telefonu"]["bez_rootu"], "ano")

    def test_no_root_report_and_status(self):
        backup = self._backup({
            "su -c id": "uid=2000(shell)",
            "pm path moe.shizuku": "package:/data/app/shizuku.apk",
            "pm path app.grapheneos.backup": "",
            "pm path com.stevesoltys.seedvault": "",
            "pm path cz.acidflash.companion": "package:/data/app/comp.apk",
            "getprop": "Test",
            "bmgr enabled": "Backup Manager currently enabled",
            "bmgr list transports":
                "  * com.google.android.gms/.backup.BackupTransportService",
        })
        report = backup.no_root_report("ABC123")
        self.assertFalse(report["root"])
        self.assertTrue(report["shizuku"])
        self.assertTrue(report["companion"])
        status = backup.backup_status("ABC123")
        self.assertTrue(status["enabled"])
        self.assertEqual(len(status["transports"]), 1)

    def test_start_shizuku_requires_install(self):
        backup = self._backup({"pm path": ""})
        with self.assertRaises(pb.PhoneBackupError):
            backup.start_shizuku("ABC123")
        backup = self._backup({
            "pm path moe.shizuku": "package:/data/app/shizuku.apk",
            "start.sh": "info: shizuku_starter exit with 0"})
        self.assertIn("Shizuku spuštěno", backup.start_shizuku("ABC123"))

    def test_adb_backup_empty_data_explains_limit(self):
        backup = self._backup({})
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(pb.PhoneBackupError) as ctx:
                backup.backup_app_data_adb(
                    "ABC123", "com.example.app", Path(tmp))
            self.assertIn("allowBackup", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
