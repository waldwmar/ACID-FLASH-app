import hashlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from src.core.debloater import (
    AndroidDebloater,
    AndroidPackageRecord,
    DebloaterError,
    PackageCatalogEntry,
)


def completed(argv, stdout="", stderr="", code=0):
    return subprocess.CompletedProcess(argv, code, stdout, stderr)


class DebloaterTests(unittest.TestCase):
    def make_adb(self, temp: str) -> Path:
        adb = Path(temp) / "adb.exe"
        adb.write_text("test placeholder", encoding="utf-8")
        return adb

    def test_parse_users(self):
        users = AndroidDebloater.parse_users(
            "Users:\n  UserInfo{0:Owner:13} running\n  UserInfo{10:Work profile:30}"
        )
        self.assertEqual([(u.user_id, u.name) for u in users], [(0, "Owner"), (10, "Work profile")])

    def test_parse_current_user_id(self):
        self.assertEqual(AndroidDebloater.parse_current_user_id("10\n"), 10)
        self.assertEqual(AndroidDebloater.parse_current_user_id("  0  \r\n"), 0)
        self.assertIsNone(AndroidDebloater.parse_current_user_id("user 10"))
        self.assertIsNone(AndroidDebloater.parse_current_user_id("10000\n"))

    def test_list_users_detects_foreground_profile_even_when_flags_are_oem_specific(self):
        with tempfile.TemporaryDirectory() as temp:
            runner = Mock(side_effect=[
                completed([], "device\n"),
                completed([], "Users:\n  UserInfo{0:Owner:13} running\n  UserInfo{10:Work profile:30}"),
                completed([], "10\n"),
            ])
            manager = AndroidDebloater(str(self.make_adb(temp)), Path(temp) / "missing.json", runner)
            users = manager.list_users("SERIAL")
            self.assertEqual([u.user_id for u in users], [10, 0])
            self.assertTrue(users[0].current)
            self.assertFalse(users[1].current)

    def test_list_users_falls_back_to_am_for_older_android(self):
        with tempfile.TemporaryDirectory() as temp:
            runner = Mock(side_effect=[
                completed([], "device\n"),
                completed([], "Users:\n  UserInfo{0:Owner:13} running\n  UserInfo{10:Work profile:30}"),
                completed([], "", "Unknown command", 1),
                completed([], "10\n"),
            ])
            manager = AndroidDebloater(str(self.make_adb(temp)), Path(temp) / "missing.json", runner)
            users = manager.list_users("SERIAL")
            self.assertEqual(users[0].user_id, 10)
            self.assertTrue(users[0].current)

    def test_parse_package_lines(self):
        parsed = AndroidDebloater._parse_package_lines(
            "package:com.android.settings\npackage:com.example.app\nnot-a-package\npackage:android"
        )
        self.assertEqual(parsed, {"com.android.settings", "com.example.app", "android"})

    def test_catalog_parser_extracts_uad_fields(self):
        source = {
            "com.example.bloat": {
                "list": "Oem", "description": "Vendor app", "dependencies": ["com.example.core"],
                "neededBy": ["com.example.client"], "labels": ["vendor"], "removal": "Recommended"
            }
        }
        parsed = AndroidDebloater._parse_catalog_bytes(json.dumps(source).encode())
        item = parsed["com.example.bloat"]
        self.assertEqual(item.source, "Oem")
        self.assertEqual(item.description, "Vendor app")
        self.assertEqual(item.dependencies, ("com.example.core",))
        self.assertEqual(item.needed_by, ("com.example.client",))
        self.assertEqual(item.localized_removal, "Doporučeno")

    def test_catalog_parser_rejects_malformed_input(self):
        with self.assertRaises(DebloaterError):
            AndroidDebloater._parse_catalog_bytes(b"not json")
        with self.assertRaises(DebloaterError):
            AndroidDebloater._parse_catalog_bytes(b"{}")

    def test_catalog_refresh_is_explicit_and_cached(self):
        with tempfile.TemporaryDirectory() as temp:
            raw = json.dumps({"com.example.app": {"removal": "Recommended"}}).encode()
            fetcher = Mock(return_value=raw)
            manager = AndroidDebloater(catalog_path=Path(temp) / "uad.json", runner=Mock(), catalog_fetcher=fetcher, bundled_catalog_path=Path(temp) / "no-bundled.json")
            self.assertEqual(manager.load_catalog(), {})
            fetcher.assert_not_called()
            self.assertIn("com.example.app", manager.load_catalog(force_refresh=True))
            self.assertTrue(manager.catalog_path.is_file())
            fetcher.assert_called_once()

    def test_list_packages_identifies_system_and_disabled_state(self):
        with tempfile.TemporaryDirectory() as temp:
            runner = Mock(side_effect=[
                completed([], "device\n"),
                completed([], "package:com.android.settings\npackage:com.example.userapp\npackage:com.vendor.disabled\n"),
                completed([], "package:com.android.settings\npackage:com.vendor.disabled\n"),
                completed([], "package:com.vendor.disabled\n"),
                completed([], "package:com.android.settings\npackage:com.vendor.disabled\npackage:com.vendor.removed\n"),
            ])
            catalog = {"com.android.settings": {"removal": "Unsafe"}, "com.vendor.disabled": {"removal": "Recommended"}}
            (Path(temp) / "uad.json").write_text(json.dumps(catalog), encoding="utf-8")
            manager = AndroidDebloater(str(self.make_adb(temp)), Path(temp) / "uad.json", runner)
            records = manager.list_packages("SERIAL", 0, include_third_party=False)
            self.assertEqual([r.package for r in records],
                             ["com.android.settings", "com.vendor.disabled", "com.vendor.removed"])
            self.assertEqual(records[1].state, "Zakázáno")
            self.assertEqual(records[2].state, "Odebráno")
            self.assertTrue(all(r.is_system for r in records))

    def test_list_packages_can_include_third_party_apps(self):
        with tempfile.TemporaryDirectory() as temp:
            runner = Mock(side_effect=[
                completed([], "device\n"), completed([], "package:com.example.app\n"),
                completed([], ""), completed([], ""), completed([], ""),
            ])
            manager = AndroidDebloater(str(self.make_adb(temp)), Path(temp) / "missing.json", runner)
            records = manager.list_packages("SERIAL", 0, include_third_party=True)
            self.assertEqual(len(records), 1)
            self.assertFalse(records[0].is_system)

    def test_uninstall_uses_user_scoped_preserve_data_command(self):
        with tempfile.TemporaryDirectory() as temp:
            runner = Mock(side_effect=[completed([], "device\n"), completed([], "Success\n")])
            manager = AndroidDebloater(str(self.make_adb(temp)), Path(temp) / "missing.json", runner)
            entry = PackageCatalogEntry("com.example.bloat", removal="Recommended")
            record = AndroidPackageRecord("com.example.bloat", 0, True, "Povoleno", entry)
            result = manager.change_package_state("SERIAL", 0, record.package, "uninstall", [record])
            command = runner.call_args.args[0]
            self.assertEqual(command[-5:], ["uninstall", "-k", "--user", "0", "com.example.bloat"])
            self.assertTrue(result.success)

    def test_core_android_packages_are_hard_protected(self):
        with tempfile.TemporaryDirectory() as temp:
            runner = Mock(side_effect=[completed([], "device\n")])
            manager = AndroidDebloater(str(self.make_adb(temp)), Path(temp) / "missing.json", runner)
            entry = PackageCatalogEntry("com.google.android.gms", removal="Recommended")
            record = AndroidPackageRecord("com.google.android.gms", 0, True, "Povoleno", entry)
            with self.assertRaisesRegex(DebloaterError, "chráněná základní součást"):
                manager.change_package_state("SERIAL", 0, record.package, "uninstall", [record], allow_risky=True)
            self.assertEqual(runner.call_count, 1)

    def test_expert_package_requires_explicit_override(self):
        with tempfile.TemporaryDirectory() as temp:
            runner = Mock(side_effect=[completed([], "device\n")])
            manager = AndroidDebloater(str(self.make_adb(temp)), Path(temp) / "missing.json", runner)
            record = AndroidPackageRecord("com.example.app", 0, True, "Povoleno", PackageCatalogEntry("com.example.app", removal="Expert"))
            with self.assertRaisesRegex(DebloaterError, "expertní/neznámé"):
                manager.change_package_state("SERIAL", 0, record.package, "disable", [record])
            self.assertEqual(runner.call_count, 1)

    def test_needed_by_dependency_blocks_regular_removal(self):
        with tempfile.TemporaryDirectory() as temp:
            runner = Mock(side_effect=[completed([], "device\n")])
            manager = AndroidDebloater(str(self.make_adb(temp)), Path(temp) / "missing.json", runner)
            record = AndroidPackageRecord(
                "com.example.core", 0, True, "Povoleno",
                PackageCatalogEntry("com.example.core", needed_by=("com.example.client",), removal="Recommended"),
            )
            client = AndroidPackageRecord("com.example.client", 0, True, "Povoleno", PackageCatalogEntry("com.example.client"))
            with self.assertRaisesRegex(DebloaterError, "používají další nainstalované"):
                manager.change_package_state("SERIAL", 0, record.package, "uninstall", [record, client])

    def test_disable_and_enable_commands_are_user_scoped(self):
        with tempfile.TemporaryDirectory() as temp:
            runner = Mock(side_effect=[completed([], "device\n"), completed([], "new state: disabled-user\n"), completed([], "device\n"), completed([], "Package com.example.app new state: enabled\n")])
            manager = AndroidDebloater(str(self.make_adb(temp)), Path(temp) / "missing.json", runner)
            record = AndroidPackageRecord("com.example.app", 0, True, "Povoleno", PackageCatalogEntry("com.example.app", removal="Recommended"))
            disabled = manager.change_package_state("SERIAL", 0, record.package, "disable", [record])
            enabled = manager.change_package_state("SERIAL", 0, record.package, "enable", [record])
            self.assertTrue(disabled.success)
            self.assertTrue(enabled.success)
            self.assertIn("disable-user", runner.call_args_list[1].args[0])

    def test_restore_uses_install_existing(self):
        with tempfile.TemporaryDirectory() as temp:
            runner = Mock(side_effect=[completed([], "device\n"), completed([], "Package com.example.app installed for user: 0\n")])
            manager = AndroidDebloater(str(self.make_adb(temp)), Path(temp) / "missing.json", runner)
            result = manager.change_package_state("SERIAL", 0, "com.example.app", "restore", [])
            self.assertTrue(result.success)
            self.assertIn("install-existing", runner.call_args.args[0])

    def test_batch_preflights_every_package_before_first_change(self):
        with tempfile.TemporaryDirectory() as temp:
            runner = Mock(side_effect=[completed([], "device\n")])
            manager = AndroidDebloater(str(self.make_adb(temp)), Path(temp) / "missing.json", runner)
            safe = AndroidPackageRecord("com.example.safe", 0, True, "Povoleno", PackageCatalogEntry("com.example.safe", removal="Recommended"))
            expert = AndroidPackageRecord("com.example.expert", 0, True, "Povoleno", PackageCatalogEntry("com.example.expert", removal="Expert"))
            with self.assertRaises(DebloaterError):
                manager.batch_change("SERIAL", 0, [safe.package, expert.package], "uninstall", [safe, expert])
            self.assertEqual(runner.call_count, 1)

    def test_snapshot_round_trip_and_refuse_overwrite(self):
        with tempfile.TemporaryDirectory() as temp:
            record = AndroidPackageRecord("com.example.app", 0, True, "Zakázáno", PackageCatalogEntry("com.example.app"))
            snapshot = AndroidDebloater.create_snapshot("SERIAL", 0, [record])
            path = Path(temp) / "snapshot.json"
            AndroidDebloater.save_snapshot(path, snapshot)
            loaded = AndroidDebloater.load_snapshot(path)
            self.assertEqual(loaded.states, {"com.example.app": "disabled"})
            with self.assertRaisesRegex(DebloaterError, "již existuje"):
                AndroidDebloater.save_snapshot(path, snapshot)

    def test_snapshot_rejects_other_device(self):
        with tempfile.TemporaryDirectory() as temp:
            manager = AndroidDebloater(str(self.make_adb(temp)), Path(temp) / "missing.json", Mock())
            snapshot = AndroidDebloater.create_snapshot("OTHER", 0, [])
            with self.assertRaisesRegex(DebloaterError, "patří zařízení"):
                manager.apply_snapshot("SERIAL", 0, snapshot, [])

    def test_snapshot_restores_removed_system_package_and_disabled_state(self):
        with tempfile.TemporaryDirectory() as temp:
            runner = Mock(side_effect=[
                completed([], "device\n"),
                completed([], "device\n"),
                completed([], "Package com.example.app installed for user: 0\n"),
                completed([], "device\n"),
                completed([], "new state: disabled-user\n"),
            ])
            manager = AndroidDebloater(str(self.make_adb(temp)), Path(temp) / "missing.json", runner)
            original = AndroidPackageRecord(
                "com.example.app", 0, True, "Zakázáno", PackageCatalogEntry("com.example.app", removal="Recommended")
            )
            snapshot = AndroidDebloater.create_snapshot("SERIAL", 0, [original])
            results = manager.apply_snapshot("SERIAL", 0, snapshot, [])
            self.assertEqual([item.action for item in results], ["restore", "disable"])
            self.assertTrue(all(item.success for item in results))
            self.assertIn("install-existing", runner.call_args_list[2].args[0])
            self.assertIn("disable-user", runner.call_args_list[4].args[0])

    def test_export_selection_writes_package_names(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "selection.csv"
            AndroidDebloater.export_selection(path, ["com.example.a", "com.example.b", "com.example.a"])
            self.assertEqual(path.read_text(encoding="utf-8").splitlines(), ["package", "com.example.a", "com.example.b"])


def make_manager(temp, runner=None, **kwargs):
    adb = Path(temp) / "adb.exe"
    adb.write_text("test placeholder", encoding="utf-8")
    kwargs.setdefault("bundled_catalog_path", Path(temp) / "no-bundled.json")
    kwargs.setdefault("history_dir", Path(temp) / "history")
    kwargs.setdefault("backup_dir", Path(temp) / "backups")
    kwargs.setdefault("preset_dir", Path(temp) / "presets")
    return AndroidDebloater(str(adb), Path(temp) / "missing.json", runner or Mock(), **kwargs)


def record(package, state="Povoleno", removal="Recommended", needed_by=()):
    return AndroidPackageRecord(
        package, 0, True, state,
        PackageCatalogEntry(package, needed_by=tuple(needed_by), removal=removal),
    )


class DebloaterPackage1Tests(unittest.TestCase):
    def test_import_selection_csv_txt_headers_invalid_and_duplicates(self):
        parsed = AndroidDebloater.parse_selection_text(
            "package\ncom.example.a,Recommended\ncom.example.b;Advanced\n"
            "# comment\npackage:com.example.c\nnot a package\ncom.example.a\n"
        )
        self.assertEqual(parsed.packages, ("com.example.a", "com.example.b", "com.example.c"))
        self.assertEqual(parsed.duplicates, 1)
        self.assertEqual(len(parsed.invalid), 1)
        matched, missing = AndroidDebloater.match_selection(
            parsed.packages, [record("com.example.a"), record("com.example.c", "Odebráno")]
        )
        self.assertEqual(matched, ("com.example.a", "com.example.c"))
        self.assertEqual(missing, ("com.example.b",))

    def test_import_selection_file_roundtrip_and_size_limit(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "sel.csv"
            AndroidDebloater.export_selection(path, ["com.example.a", "com.example.b"])
            self.assertEqual(AndroidDebloater.import_selection(path).packages,
                             ("com.example.a", "com.example.b"))
            big = Path(temp) / "big.txt"
            big.write_bytes(b"com.example.a\n" * 100_000)
            with self.assertRaisesRegex(DebloaterError, "příliš velký"):
                AndroidDebloater.import_selection(big)

    def test_batch_journal_and_undo_uninstall(self):
        with tempfile.TemporaryDirectory() as temp:
            runner = Mock(side_effect=[
                completed([], "device\n"), completed([], "device\n"), completed([], "Success\n"),
                completed([], "device\n"), completed([], "device\n"),
                completed([], "Package com.example.bloat installed for user: 0\n"),
            ])
            manager = make_manager(temp, runner)
            results = manager.batch_change("SERIAL", 0, ["com.example.bloat"], "uninstall",
                                           [record("com.example.bloat")])
            self.assertTrue(results[0].success)
            entries = manager.list_history("SERIAL", 0)
            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0].action, "uninstall")
            self.assertEqual(entries[0].previous_states, {"com.example.bloat": "enabled"})
            self.assertEqual(entries[0].status, "completed")
            self.assertEqual(manager.list_history("OTHER", 0), [])
            undone = manager.undo_last_batch("SERIAL", 0, [record("com.example.bloat", "Odebráno")])
            self.assertTrue(undone[0].success)
            self.assertEqual(undone[0].action, "restore")
            self.assertEqual(manager.list_history("SERIAL", 0)[0].action, "undo")

    def test_undo_disable_and_enable(self):
        with tempfile.TemporaryDirectory() as temp:
            runner = Mock(side_effect=[
                completed([], "device\n"), completed([], "device\n"),
                completed([], "new state: disabled-user\n"),
                completed([], "device\n"), completed([], "device\n"),
                completed([], "Package com.example.app new state: enabled\n"),
            ])
            manager = make_manager(temp, runner)
            manager.batch_change("SERIAL", 0, ["com.example.app"], "disable", [record("com.example.app")])
            undone = manager.undo_last_batch("SERIAL", 0, [record("com.example.app", "Zakázáno")])
            self.assertEqual(undone[0].action, "enable")
            self.assertTrue(undone[0].success)

    def test_history_skips_corrupt_files(self):
        with tempfile.TemporaryDirectory() as temp:
            manager = make_manager(temp)
            manager.history_dir.mkdir(parents=True)
            (manager.history_dir / "broken.json").write_text("{nope", encoding="utf-8")
            (manager.history_dir / "evil.json").write_text(
                json.dumps({"format": "acid-flash-debloat-history-v1", "serial": "S;rm",
                            "user_id": 0, "action": "uninstall", "packages": ["com.example.a"],
                            "previous_states": {}}), encoding="utf-8")
            self.assertEqual(manager.list_history(), [])

    def test_transitive_needed_by_blocks_but_batch_together_is_allowed(self):
        with tempfile.TemporaryDirectory() as temp:
            catalog = {
                "com.example.core": {"removal": "Recommended", "neededBy": ["com.example.mid"]},
                "com.example.mid": {"removal": "Recommended", "neededBy": ["com.example.top"]},
                "com.example.top": {"removal": "Recommended"},
            }
            (Path(temp) / "missing.json").write_text(json.dumps(catalog), encoding="utf-8")
            runner = Mock(side_effect=[
                completed([], "device\n"),  # blocked single attempt
                completed([], "device\n"),  # batch device check
                completed([], "device\n"), completed([], "Success\n"),
                completed([], "device\n"), completed([], "Success\n"),
                completed([], "device\n"), completed([], "Success\n"),
            ])
            manager = make_manager(temp, runner)
            core = record("com.example.core", needed_by=("com.example.mid",))
            top = record("com.example.top")
            with self.assertRaisesRegex(DebloaterError, "nepřímých"):
                manager.change_package_state("SERIAL", 0, core.package, "uninstall", [core, top])
            mid = record("com.example.mid", needed_by=("com.example.top",))
            results = manager.batch_change(
                "SERIAL", 0, ["com.example.core", "com.example.mid", "com.example.top"],
                "uninstall", [core, mid, top])
            self.assertTrue(all(item.success for item in results))

    def test_disable_first_candidates_and_pm_error_translation(self):
        records = [record("com.example.a", removal="Recommended"),
                   record("com.example.b", removal="Advanced"),
                   record("com.example.c", removal="Unknown"),
                   record("com.example.d", state="Odebráno", removal="Expert")]
        self.assertEqual(AndroidDebloater.disable_first_candidates(records),
                         ("com.example.b", "com.example.c"))
        hint = AndroidDebloater.translate_pm_error("Failure [DELETE_FAILED_DEVICE_POLICY_MANAGER]")
        self.assertIn("Device Policy", hint)
        self.assertIsNone(AndroidDebloater.translate_pm_error("Success"))

    def test_snapshot_records_removed_state(self):
        snapshot = AndroidDebloater.create_snapshot(
            "SERIAL", 0, [record("com.example.gone", "Odebráno"), record("com.example.on")])
        self.assertEqual(snapshot.states["com.example.gone"], "removed")
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "snap.json"
            AndroidDebloater.save_snapshot(path, snapshot)
            self.assertEqual(AndroidDebloater.load_snapshot(path).states, snapshot.states)

    def test_bundled_catalog_is_complete_offline_fallback(self):
        with tempfile.TemporaryDirectory() as temp:
            manager = AndroidDebloater(
                catalog_path=Path(temp) / "missing-cache.json", runner=Mock(),
                history_dir=Path(temp) / "history", backup_dir=Path(temp) / "backups")
            info = manager.catalog_info()
            self.assertEqual(info.source, "bundled")
            self.assertGreater(info.entries, 5000)
            self.assertRegex(info.date or "", r"\d{4}-\d{2}-\d{2}")
            catalog = manager.load_catalog()
            sample = catalog["com.google.android.gms"]
            self.assertTrue(sample.description)
            meta = json.loads((manager.bundled_catalog_path.with_name("uad_lists.meta.json"))
                              .read_text(encoding="utf-8"))
            # Normalize line endings: a Windows checkout may store CRLF.
            digest = hashlib.sha256(manager.bundled_catalog_path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
            self.assertEqual(meta["sha256"], digest)
            self.assertEqual(meta["entries"], info.entries)

    def test_catalog_refresh_reports_diff(self):
        with tempfile.TemporaryDirectory() as temp:
            bundled = Path(temp) / "bundled.json"
            bundled.write_text(json.dumps({
                "com.example.keep": {"removal": "Recommended", "description": "old"},
                "com.example.drop": {"removal": "Advanced"},
            }), encoding="utf-8")
            fresh = json.dumps({
                "com.example.keep": {"removal": "Recommended", "description": "new"},
                "com.example.new": {"removal": "Expert"},
            }).encode()
            manager = make_manager(temp, Mock(), catalog_fetcher=Mock(return_value=fresh),
                                   bundled_catalog_path=bundled)
            self.assertEqual(manager.catalog_info().source, "bundled")
            _catalog, diff = manager.refresh_catalog()
            self.assertEqual(diff.added, ("com.example.new",))
            self.assertEqual(diff.removed, ("com.example.drop",))
            self.assertEqual(diff.changed, ("com.example.keep",))
            self.assertEqual(manager.catalog_info().source, "downloaded")


def root_runner(*, root=True, magisk=True, remount_ok=True, pull_ok=True):
    """Dispatching ADB mock for root-mode tests."""
    def run(argv, **_kwargs):
        args = list(argv)
        joined = " ".join(args)
        if args[-1] == "get-state":
            return completed(args, "device\n")
        if "pull" in args:
            if not pull_ok:
                return completed(args, "", "adb: error: failed to stat remote object", 1)
            Path(args[-1]).write_bytes(b"PK\x03\x04 fake apk")
            return completed(args, "1 file pulled")
        if "install" in args or "install-multiple" in args:
            return completed(args, "Success\n")
        if "su" in args:
            command = args[-1]
            if command == "id":
                return completed(args, "uid=0(root) gid=0(root)\n") if root else completed(args, "", "su: not found", 1)
            if command == "magisk -v":
                return completed(args, "27.0:MAGISK\n") if magisk else completed(args, "", "not found", 1)
            if "mount -o rw,remount" in command:
                return completed(args, "") if remount_ok else completed(args, "", "mount: '/system' not in /proc/mounts", 1)
            return completed(args, "")
        if args[-3:] == ["pm", "path", "com.example.bloat"]:
            if getattr(run, "deleted", False):
                return completed(args, "")
            return completed(args, "package:/system/app/Bloat/Bloat.apk\n"
                                   "package:/system/app/Bloat/split_config.apk\n")
        if args[-2:] == ["cat", "/proc/mounts"]:
            return completed(args, "/dev/block/dm-0 /system ext4 ro,seclabel 0 0\n")
        return completed(args, "")
    return run


class DebloaterRootTests(unittest.TestCase):
    def test_detect_root_missing_explains_alternatives(self):
        with tempfile.TemporaryDirectory() as temp:
            manager = make_manager(temp, Mock(side_effect=root_runner(root=False)))
            status = manager.detect_root("SERIAL")
            self.assertFalse(status.available)
            self.assertIn("uninstall --user", status.describe())

    def test_root_delete_backs_up_deletes_and_journals(self):
        with tempfile.TemporaryDirectory() as temp:
            runner = root_runner()
            original = runner
            def tracking(argv, **kwargs):
                result = original(argv, **kwargs)
                if "su" in argv and argv[-1].startswith("rm -rf"):
                    runner.deleted = True
                return result
            manager = make_manager(temp, Mock(side_effect=tracking))
            result, backup = manager.root_delete_package(
                "SERIAL", 0, "com.example.bloat", [record("com.example.bloat")])
            self.assertTrue(result.success, result.message)
            self.assertEqual(len(backup.apk_files), 2)
            self.assertTrue(all((backup.directory / name).is_file() for name in backup.apk_files))
            entries = manager.list_history("SERIAL", 0)
            self.assertEqual(entries[0].action, "root-delete")
            self.assertIn(str(backup.directory), entries[0].note)
            self.assertEqual(manager.list_backups("SERIAL")[0].package, "com.example.bloat")

    def test_root_delete_aborts_when_backup_fails(self):
        with tempfile.TemporaryDirectory() as temp:
            manager = make_manager(temp, Mock(side_effect=root_runner(pull_ok=False)))
            with self.assertRaisesRegex(DebloaterError, "Bez úplné zálohy"):
                manager.root_delete_package("SERIAL", 0, "com.example.bloat",
                                            [record("com.example.bloat")])
            self.assertEqual(manager.list_history("SERIAL", 0), [])

    def test_root_delete_read_only_partition_offers_magisk(self):
        with tempfile.TemporaryDirectory() as temp:
            manager = make_manager(temp, Mock(side_effect=root_runner(remount_ok=False)))
            result, backup = manager.root_delete_package(
                "SERIAL", 0, "com.example.bloat", [record("com.example.bloat")])
            self.assertFalse(result.success)
            self.assertIn("Magisk", result.message)
            self.assertIn("dynamickými oddíly", result.message)
            self.assertTrue((backup.directory / "backup.json").is_file())

    def test_hard_protected_cannot_be_root_deleted(self):
        with tempfile.TemporaryDirectory() as temp:
            manager = make_manager(temp, Mock(side_effect=root_runner()))
            with self.assertRaisesRegex(DebloaterError, "ani přes root"):
                manager.root_delete_package(
                    "SERIAL", 0, "com.google.android.gms",
                    [record("com.google.android.gms")], allow_risky=True)

    def test_magisk_hide_and_restore_backup_without_root(self):
        with tempfile.TemporaryDirectory() as temp:
            manager = make_manager(temp, Mock(side_effect=root_runner()))
            result, backup = manager.magisk_hide_package(
                "SERIAL", 0, "com.example.bloat", [record("com.example.bloat")])
            self.assertTrue(result.success, result.message)
            self.assertIn("restartu", result.message)
            overlay = AndroidDebloater._magisk_overlay_dir("/product/app/Bloat/Bloat.apk")
            self.assertEqual(overlay, "system/product/app/Bloat")
            manager2 = make_manager(temp, Mock(side_effect=root_runner(root=False)))
            restored = manager2.restore_backup("SERIAL", 0, backup)
            self.assertTrue(restored.success, restored.message)




def dispatch_runner(handlers):
    """ADB mock dispatching on substrings of the joined argv."""
    def run(argv, **_kwargs):
        joined = " ".join(argv)
        for token, response in handlers:
            if token in joined:
                if callable(response):
                    return response(argv)
                return completed(argv, response)
        return completed(argv, "")
    return run


class DebloaterPackage2Tests(unittest.TestCase):
    def test_parse_pm_list_paths_and_dumpsys_and_sizes(self):
        paths = AndroidDebloater.parse_pm_list_paths(
            "package:/system/app/Bloat/Bloat.apk=com.example.bloat\n"
            "package:/product/priv-app/X/base.apk=com.example.x\njunk\n")
        self.assertEqual(paths["com.example.bloat"], "/system/app/Bloat/Bloat.apk")
        dumpsys = AndroidDebloater.parse_dumpsys_packages(
            "Packages:\n  Package [com.example.bloat] (abc):\n"
            "    codePath=/system/app/Bloat\n    versionCode=42 minSdk=29\n"
            "    versionName=1.2.3\n    nonLocalizedLabel=Bloat App\n"
            "  Package [com.example.x] (def):\n    versionCode=7\n    versionName=null\n")
        self.assertEqual(dumpsys["com.example.bloat"]["version_name"], "1.2.3")
        self.assertEqual(dumpsys["com.example.bloat"]["version_code"], "42")
        self.assertEqual(dumpsys["com.example.bloat"]["label"], "Bloat App")
        self.assertNotIn("version_name", dumpsys["com.example.x"])
        sizes = AndroidDebloater.parse_apk_sizes(
            "-rw-r--r-- 1 root root 1048576 2024-01-01 00:00 /system/app/Bloat/Bloat.apk\n"
            "524288 /system/app/Bloat/split_config.apk\n")
        self.assertEqual(sizes["/system/app/Bloat/Bloat.apk"], 1048576)
        self.assertEqual(AndroidDebloater.format_size(1536 * 1024), "1,5 MB")
        self.assertEqual(AndroidDebloater.format_size(None), "—")

    def test_fetch_metadata_merges_splits_caches_and_degrades(self):
        with tempfile.TemporaryDirectory() as temp:
            runner = Mock(side_effect=dispatch_runner([
                ("get-state", "device\n"),
                ("pm list packages -f", "package:/system/app/Bloat/Bloat.apk=com.example.bloat\n"),
                ("dumpsys package", "  Package [com.example.bloat] (abc):\n"
                                    "    versionCode=42\n    versionName=1.2.3\n"
                                    "    nonLocalizedLabel=Bloat App\n"),
                ("ls -l", "-rw-r--r-- 1 root root 1000 2024-01-01 00:00 /system/app/Bloat/Bloat.apk\n"
                          "-rw-r--r-- 1 root root 500 2024-01-01 00:00 /system/app/Bloat/split.apk\n"),
            ]))
            manager = make_manager(temp, runner)
            metadata = manager.fetch_package_metadata("SERIAL", 0)
            info = metadata["com.example.bloat"]
            self.assertEqual((info.label, info.version_name, info.size_bytes),
                             ("Bloat App", "1.2.3", 1500))
            self.assertEqual(len(info.apk_paths), 2)
            calls = runner.call_count
            manager.fetch_package_metadata("SERIAL", 0)  # cache per device
            self.assertEqual(runner.call_count, calls)
            records = manager.apply_metadata([record("com.example.bloat")], metadata)
            self.assertEqual(records[0].display_name, "Bloat App")
            self.assertEqual(manager.selection_size(records), (1500, 0))
        with tempfile.TemporaryDirectory() as temp:
            # Every metadata query failing still yields an empty dict, no raise.
            runner = Mock(side_effect=dispatch_runner([("get-state", "device\n")]))
            manager = make_manager(temp, runner)
            self.assertEqual(manager.fetch_package_metadata("SERIAL", 0), {})

    def test_dynamic_roles_protect_batch_and_root(self):
        with tempfile.TemporaryDirectory() as temp:
            runner = Mock(side_effect=dispatch_runner([
                ("get-state", "device\n"),
                ("get-role-holders", lambda argv: completed(
                    argv, "com.example.launcher\n" if "HOME" in argv[-1] else "")),
                ("default_input_method", "com.example.keyboard/.LatinIME\n"),
                ("resolve-activity", ""),
            ]))
            manager = make_manager(temp, runner)
            roles = manager.fetch_device_roles("SERIAL", 0)
            self.assertIn("launcher", roles.reasons["com.example.launcher"])
            self.assertIn("klávesnice", roles.reasons["com.example.keyboard"])
            records = manager.apply_metadata(
                [record("com.example.launcher")], {}, roles.reasons)
            self.assertTrue(records[0].is_protected)
            self.assertFalse(records[0].can_recommend_removal)
            with self.assertRaisesRegex(DebloaterError, "výchozí launcher"):
                manager.batch_change("SERIAL", 0, ["com.example.launcher"], "uninstall",
                                     records, allow_risky=True, protected=roles.reasons)
            with self.assertRaisesRegex(DebloaterError, "výchozí launcher"):
                manager.root_delete_package("SERIAL", 0, "com.example.launcher",
                                            records, allow_risky=True, protected=roles.reasons)
            self.assertEqual(manager.list_history("SERIAL", 0), [])
        self.assertEqual(AndroidDebloater.parse_role_holders("com.example.a\ncom.example.b\n"),
                         ("com.example.a", "com.example.b"))
        self.assertEqual(
            AndroidDebloater.parse_component_package("priority=0 com.example.home/.MainActivity"),
            "com.example.home")

    def test_ota_warning_detection(self):
        self.assertTrue(AndroidDebloater.is_ota_package("com.vendor.ota"))
        self.assertTrue(AndroidDebloater.is_ota_package("com.samsung.android.softwareupdate"))
        self.assertTrue(AndroidDebloater.is_ota_package(
            "com.vendor.service",
            PackageCatalogEntry("com.vendor.service", description="Handles OTA firmware update.")))
        self.assertFalse(AndroidDebloater.is_ota_package("com.vendor.notes"))
        ota_record = record("com.vendor.ota")
        from dataclasses import replace as _replace
        self.assertFalse(_replace(ota_record, ota_warning=True).can_recommend_removal)

    def _backup_runner(self, pull_ok=True, uninstall_ok=True):
        def run(argv, **_kwargs):
            args = list(argv)
            joined = " ".join(args)
            if args[-1] == "get-state":
                return completed(args, "device\n")
            if "pull" in args:
                if not pull_ok:
                    return completed(args, "", "adb: error: failed", 1)
                Path(args[-1]).write_bytes(b"PK fake apk")
                return completed(args, "1 file pulled")
            if "pm path" in joined:
                return completed(args, "package:/system/app/Bloat/base.apk\n"
                                       "package:/system/app/Bloat/split_config.apk\n")
            if "dumpsys package" in joined:
                return completed(args, "  Package [com.example.bloat] (abc):\n"
                                       "    versionCode=42\n    versionName=1.2.3\n")
            if "install-multiple" in args or "install" in args:
                return completed(args, "Success\n")
            if "install-existing" in joined:
                return completed(args, "Failure [INSTALL_FAILED_INVALID_APK]", "", 1)
            if "pm uninstall" in joined:
                return completed(args, "Success\n" if uninstall_ok else "Failure")
            if "pm enable" in joined:
                return completed(args, "Failure", "", 1)
            return completed(args, "")
        return run

    def test_backup_before_uninstall_manifest_and_journal(self):
        with tempfile.TemporaryDirectory() as temp:
            manager = make_manager(temp, Mock(side_effect=self._backup_runner()))
            from dataclasses import replace as _replace
            rec = _replace(record("com.example.bloat"), version_name="1.2.3", version_code="42")
            results = manager.batch_change(
                "SERIAL", 0, ["com.example.bloat"], "uninstall", [rec], backup_before=True)
            self.assertTrue(results[0].success)
            backups = manager.list_backups("SERIAL")
            self.assertEqual(len(backups), 1)
            self.assertEqual(backups[0].kind, "pre-remove")
            self.assertEqual(backups[0].version_name, "1.2.3")
            self.assertEqual(len(backups[0].apk_files), 2)
            self.assertGreater(backups[0].total_bytes, 0)
            manifest = json.loads((backups[0].directory / "backup.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["sha256"].keys(), set(backups[0].apk_files))
            entry = manager.list_history("SERIAL", 0)[0]
            self.assertIn("backups:", entry.note)
            self.assertIn(str(backups[0].directory), entry.note)

    def test_backup_failure_aborts_batch_without_device_change(self):
        with tempfile.TemporaryDirectory() as temp:
            calls = []
            base = self._backup_runner(pull_ok=False)
            def tracking(argv, **kwargs):
                calls.append(" ".join(argv))
                return base(argv, **kwargs)
            manager = make_manager(temp, Mock(side_effect=tracking))
            with self.assertRaisesRegex(DebloaterError, "Dávka se neprovede"):
                manager.batch_change("SERIAL", 0, ["com.example.bloat"], "disable",
                                     [record("com.example.bloat")], backup_before=True)
            self.assertFalse(any("disable-user" in call for call in calls))
            self.assertEqual(manager.list_history("SERIAL", 0), [])

    def test_restore_falls_back_to_backup_install_multiple(self):
        with tempfile.TemporaryDirectory() as temp:
            manager = make_manager(temp, Mock(side_effect=self._backup_runner()))
            backup = manager.backup_package(
                "SERIAL", 0, "com.example.bloat", kind="pre-remove", allow_non_system=True)
            self.assertEqual(backup.version_name, "1.2.3")  # from dumpsys
            removed = record("com.example.bloat", state="Odebráno")
            results = manager.batch_change("SERIAL", 0, ["com.example.bloat"], "restore", [removed])
            self.assertTrue(results[0].success, results[0].message)
            self.assertIn("zálohy", results[0].message)

    def test_presets_roundtrip_diff_builtin_export_import(self):
        with tempfile.TemporaryDirectory() as temp:
            manager = make_manager(temp, Mock())
            manager.preset_dir = Path(temp) / "presets"
            preset = manager.create_preset(
                "Můj preset", ["com.example.a", "com.example.missing", "com.example.launcher"],
                manufacturer="Vendor", model="Model X", android_version="14", note="poznámka")
            manager.save_preset(preset)
            with self.assertRaisesRegex(DebloaterError, "už existuje"):
                manager.save_preset(preset)
            self.assertEqual([p.name for p in manager.list_presets()], ["Můj preset"])
            loaded = manager.load_preset("Můj preset")
            self.assertEqual((loaded.manufacturer, loaded.model, loaded.android_version),
                             ("Vendor", "Model X", "14"))
            records = [
                record("com.example.a"),
                record("com.example.launcher"),
                record("com.example.ota"),
                record("com.example.advanced", removal="Advanced"),
                record("com.example.expert", removal="Expert"),
            ]
            protected = {"com.example.launcher": "výchozí launcher (domovská obrazovka)"}
            diff = manager.diff_preset(loaded, records, selected={"com.example.extra"},
                                       protected=protected)
            self.assertEqual(diff.missing, ("com.example.missing",))
            self.assertEqual(diff.protected, ("com.example.launcher",))
            self.assertEqual(diff.selectable, ("com.example.a",))
            self.assertEqual(diff.extra_selected, ("com.example.extra",))
            self.assertIn("chybí", diff.describe())
            builtin = manager.builtin_presets(records, protected)
            self.assertEqual(builtin[0].packages, ("com.example.a",))
            self.assertEqual(set(builtin[1].packages), {"com.example.a", "com.example.advanced"})
            export_path = Path(temp) / "preset.json"
            manager.export_preset(export_path, loaded)
            imported = manager.import_preset(export_path)
            self.assertEqual(imported.packages, loaded.packages)
            manager.delete_preset("Můj preset")
            self.assertEqual(manager.list_presets(), [])
            bad = Path(temp) / "bad.json"
            bad.write_text(json.dumps({"format": "nope"}), encoding="utf-8")
            with self.assertRaises(DebloaterError):
                manager.import_preset(bad)

    def test_device_info_parse(self):
        props = AndroidDebloater.parse_getprop(
            "[ro.product.manufacturer]: [Vendor]\n[ro.product.model]: [Model X]\n"
            "[ro.build.version.release]: [14]\n")
        self.assertEqual(props["ro.product.model"], "Model X")
        with tempfile.TemporaryDirectory() as temp:
            runner = Mock(side_effect=dispatch_runner([
                ("getprop", "[ro.product.manufacturer]: [Vendor]\n"
                            "[ro.build.version.release]: [14]\n")]))
            manager = make_manager(temp, runner)
            info = manager.fetch_device_info("SERIAL")
            self.assertEqual(info["manufacturer"], "Vendor")
            self.assertEqual(info["android_version"], "14")


if __name__ == "__main__":
    unittest.main()
