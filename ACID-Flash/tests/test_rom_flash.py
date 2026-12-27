import json
import tempfile
import threading
import unittest
from pathlib import Path

from src.core.rom_flash import (
    BackupPlan, BackupResult, BackupItemResult, CommandResult, DeviceState,
    FlashRecipe, FlashStep, PackageInfo, RomFlashError, RomFlashOrchestrator,
    backup_gate, build_recipe, evaluate_safety_gates, execute_backup,
    extract_boot_images, plan_pre_flash_backup, recipe_ab_ota_sideload,
    recipe_factory_zip, recipe_fastboot_zip, recipe_gsi,
    recipe_hybrid_xiaomi_eu, recipe_initial_images_sideload,
    recipe_non_ab_recovery_zip, recipe_odin, recipe_sp_flash,
    recipe_xiaomi_fastboot_tgz, validate_recipe,
)

SERIAL = "DEVICE-123"


class MockRunner:
    """Zaznamenává argv a odpovídá podle vzorů; žádný shell, žádné zařízení."""

    def __init__(self, *, boot_completed=("1",), fail_on=None):
        self.calls = []
        self.boot_completed = list(boot_completed)
        self.fail_on = fail_on or (lambda argv: False)

    def __call__(self, argv, timeout):
        self.calls.append(list(argv))
        if self.fail_on(argv):
            return CommandResult(1, "", "mock failure")
        if argv[1:2] == ["devices"]:  # fastboot devices
            return CommandResult(0, f"{SERIAL}\tfastboot\n")
        if "get-state" in argv:
            # recovery sideload stav; pro adb režim testy používají verify_boot
            return CommandResult(0, "recovery\n")
        if "sys.boot_completed" in argv:
            value = self.boot_completed.pop(0) if len(self.boot_completed) > 1 \
                else self.boot_completed[0]
            return CommandResult(0, value + "\n")
        if "getprop" in argv:
            return CommandResult(0, "[ro.product.device]: [husky]\n")
        if "pull" in argv:
            Path(argv[-1]).write_bytes(b"partition-image" * 64)
            return CommandResult(0, "1 file pulled")
        return CommandResult(0, "OKAY")


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


def orchestrator(runner, **kwargs):
    clock = FakeClock()
    kwargs.setdefault("manual_handler", lambda step: True)
    return RomFlashOrchestrator(
        adb_path="adb", fastboot_path="fastboot", runner=runner,
        sleep=clock.sleep, monotonic=clock.monotonic, poll_interval=1.0,
        **kwargs)


def done_backup():
    return BackupResult(SERIAL, "/tmp/backup", (
        BackupItemResult("boot", "ok", required=True),))


class RecipeTests(unittest.TestCase):
    def test_ab_ota_sideload_official_locked_allowed(self):
        recipe = recipe_ab_ota_sideload("/rom/ota.zip", wipe=True)
        self.assertFalse(recipe.requires_unlocked)
        self.assertTrue(recipe.official_path)
        actions = [s.action for s in recipe.steps]
        self.assertIn("sideload", actions)
        self.assertTrue(any(s.format_data and s.destructive for s in recipe.steps))
        self.assertEqual(actions[-1], "verify_boot")
        self.assertEqual(validate_recipe(recipe), ())

    def test_non_ab_recovery_zip_requires_unlock_when_custom(self):
        self.assertTrue(recipe_non_ab_recovery_zip("/rom/rom.zip").requires_unlocked)
        self.assertFalse(recipe_non_ab_recovery_zip(
            "/rom/rom.zip", official_signed=True).requires_unlocked)

    def test_factory_order_slots_and_relock_rules(self):
        images = {"super": "/i/super.img", "boot": "/i/boot.img",
                  "bootloader": "/i/bootloader.img", "vbmeta": "/i/vbmeta.img",
                  "radio": "/i/radio.img", "init_boot": "/i/init_boot.img"}
        recipe = recipe_factory_zip(images, project="grapheneos", both_slots=True)
        flashes = [s for s in recipe.steps if s.action == "flash"]
        # bootloader/radio před boot řetězem, super až ve fastbootd
        self.assertEqual(flashes[0].partition, "bootloader")
        super_step = next(s for s in flashes if s.partition == "super")
        self.assertEqual(super_step.mode, "fastbootd")
        self.assertIsNone(super_step.slot)
        boot_slots = sorted(s.slot for s in flashes if s.partition == "boot")
        self.assertEqual(boot_slots, ["a", "b"])
        self.assertTrue(any(s.action == "set_active" for s in recipe.steps))
        self.assertTrue(any(s.action == "wipe" for s in recipe.steps))

        with self.assertRaises(RomFlashError):
            recipe_factory_zip(images, project="pixel", relock=True,
                               relock_explicit=True)
        with self.assertRaises(RomFlashError):
            recipe_factory_zip(images, project="calyxos", relock=True)
        relock = recipe_factory_zip(images, project="calyxos", relock=True,
                                    relock_explicit=True)
        self.assertTrue(any(s.action == "relock" for s in relock.steps))
        self.assertEqual(validate_recipe(relock), ())

    def test_xiaomi_never_lock(self):
        recipe = recipe_xiaomi_fastboot_tgz(
            {"boot": "/i/boot.img", "super": "/i/super.img", "cust": "/i/cust.img"})
        self.assertFalse(any(s.action == "relock" for s in recipe.steps))
        self.assertEqual(recipe.meta["relock"], "never")
        with self.assertRaises(RomFlashError):
            recipe_xiaomi_fastboot_tgz({"boot": "/i/boot.img"},
                                       variant="flash_all_lock")
        keep = recipe_xiaomi_fastboot_tgz(
            {"boot": "/i/boot.img"}, variant="flash_all_except_data_storage")
        self.assertFalse(any(s.action == "wipe" for s in keep.steps))

    def test_fastboot_zip_super_in_fastbootd_and_format_data(self):
        recipe = recipe_fastboot_zip(
            {"boot": "/i/boot.img", "super": "/i/super.img",
             "vbmeta": "/i/vbmeta.img"}, project="iodeos")
        modes = {s.partition: s.mode for s in recipe.steps if s.action == "flash"}
        self.assertEqual(modes["super"], "fastbootd")
        self.assertEqual(modes["boot"], "fastboot")
        self.assertTrue(any(s.action == "format_data" and s.mode == "fastbootd"
                            for s in recipe.steps))
        # přepnutí režimu je explicitní krok receptu
        self.assertTrue(any(s.action == "reboot" and s.reboot_to == "fastbootd"
                            for s in recipe.steps))

    def test_hybrid_and_initial_images(self):
        initial = {"boot": "/i/boot.img", "vendor_boot": "/i/vendor_boot.img",
                   "dtbo": "/i/dtbo.img"}
        for recipe in (
                recipe_initial_images_sideload(initial, "/rom/lineage.zip"),
                recipe_hybrid_xiaomi_eu(initial, "/rom/xiaomi_eu.zip")):
            actions = [s.action for s in recipe.steps]
            self.assertLess(actions.index("flash"), actions.index("sideload"))
            self.assertTrue(recipe.requires_unlocked)
        self.assertEqual(recipe_hybrid_xiaomi_eu(initial, "/r.zip").meta["relock"],
                         "never")

    def test_gsi_and_dsu_plan(self):
        recipe = recipe_gsi("/i/system.img", vbmeta_image="/i/vbmeta.img")
        system = next(s for s in recipe.steps if s.partition == "system")
        self.assertEqual(system.mode, "fastbootd")
        vbmeta = next(s for s in recipe.steps if s.partition == "vbmeta")
        self.assertIn("--disable-verity", vbmeta.args)
        dsu = recipe_gsi("/i/system.img", dsu=True)
        self.assertFalse(dsu.destructive)
        self.assertFalse(dsu.requires_unlocked)
        self.assertEqual(dsu.meta["plan_only"], "true")

    def test_odin_plan_only_delegate(self):
        recipe = recipe_odin({"BL": "/f/BL.tar.md5", "AP": "/f/AP.tar.md5",
                              "HOME_CSC": "/f/HOME_CSC.tar.md5"})
        delegates = [s for s in recipe.steps if s.action == "delegate"]
        self.assertEqual([s.partition for s in delegates], ["BL", "AP", "HOME_CSC"])
        self.assertTrue(all(s.mode == "download" for s in delegates))
        self.assertFalse(any(s.wipe for s in delegates))
        csc = recipe_odin({"AP": "/f/AP.tar", "CSC": "/f/CSC.tar"})
        self.assertTrue(next(s for s in csc.steps if s.partition == "CSC").wipe)
        with self.assertRaises(RomFlashError):
            recipe_odin({"CSC": "/f/CSC.tar", "HOME_CSC": "/f/HOME.tar"})
        with self.assertRaises(RomFlashError):
            recipe_odin({"PIT": "/f/device.pit", "AP": "/f/AP.tar"})

    def test_sp_flash_download_only(self):
        recipe = recipe_sp_flash("/f/MT6789_scatter.txt",
                                 {"boot": "/i/boot.img", "super": "/i/super.img"})
        delegate = next(s for s in recipe.steps if s.action == "delegate")
        self.assertEqual(delegate.meta["sp_mode"], "download_only")
        for bad in ("format_all", "Format All", "firmware_upgrade"):
            with self.assertRaises(RomFlashError):
                recipe_sp_flash("/f/scatter.txt", {"boot": "/i/boot.img"}, mode=bad)

    def test_build_recipe_dispatcher_and_script_rejection(self):
        recipe = build_recipe("gsi_dsu", system_image="/i/system.img")
        self.assertEqual(recipe.package_type, "gsi_dsu")
        with self.assertRaises(RomFlashError):
            build_recipe("neznamy_typ")
        evil = FlashRecipe("evil", "factory_zip", (
            FlashStep("flash", partition="boot", image="/rom/flash-all.bat",
                      destructive=True),))
        self.assertTrue(any("skripty" in b for b in validate_recipe(evil)))
        frp = FlashRecipe("frp", "factory_zip", (
            FlashStep("erase", partition="frp", destructive=True),))
        self.assertTrue(any("FRP" in b for b in validate_recipe(frp)))


class GateTests(unittest.TestCase):
    def device(self, **overrides):
        values = dict(serial=SERIAL, codename="husky", region="global",
                      unlocked=True, battery_percent=90, current_slot="a",
                      is_ab=True, arch="arm64-v8a", treble=True,
                      build_incremental="12345678",
                      security_patch="2026-01-05", xiaomi_anti=2,
                      samsung_binary=5)
        values.update(overrides)
        return DeviceState(**values)

    def package(self, **overrides):
        values = dict(package_type="factory_zip", codenames=("husky",),
                      region="global", project="pixel")
        values.update(overrides)
        return PackageInfo(**values)

    def test_all_ok(self):
        recipe = recipe_factory_zip({"boot": "/i/boot.img"})
        result = evaluate_safety_gates(self.device(), self.package(), recipe)
        self.assertTrue(result.ok, result.blockers)

    def test_codename_mismatch_and_unknown(self):
        result = evaluate_safety_gates(
            self.device(codename="shiba"), self.package())
        self.assertTrue(any("Codename nesouhlasí" in b for b in result.blockers))
        result = evaluate_safety_gates(self.device(codename=""), self.package())
        self.assertFalse(result.ok)
        # neznámý codename balíčku u neoficiálního destruktivního receptu blokuje
        recipe = recipe_factory_zip({"boot": "/i/boot.img"})
        result = evaluate_safety_gates(
            self.device(), self.package(codenames=()), recipe)
        self.assertFalse(result.ok)

    def test_region_cross_block_for_xiaomi_and_odin(self):
        for ptype in ("xiaomi_fastboot_tgz", "odin"):
            result = evaluate_safety_gates(
                self.device(region="eea"),
                self.package(package_type=ptype, region="cn"))
            self.assertTrue(any("Region/CSC" in b for b in result.blockers), ptype)

    def test_anti_rollback_xiaomi_samsung_spl(self):
        result = evaluate_safety_gates(
            self.device(), self.package(anti_index=1))
        self.assertTrue(any("Anti-rollback" in b for b in result.blockers))
        result = evaluate_safety_gates(
            self.device(), self.package(package_type="odin", samsung_binary=4))
        self.assertTrue(any("Samsung" in b for b in result.blockers))
        # SPL downgrade: zamčeno → blokace, odemčeno → varování
        locked = evaluate_safety_gates(
            self.device(unlocked=False),
            self.package(security_patch="2025-01-05", official_signed=True,
                         package_type="ab_ota_sideload"))
        self.assertTrue(any("SPL downgrade" in b for b in locked.blockers))
        unlocked = evaluate_safety_gates(
            self.device(), self.package(security_patch="2025-01-05"))
        self.assertTrue(any("SPL downgrade" in w for w in unlocked.warnings))

    def test_unlock_battery_slot_arch_treble(self):
        recipe = recipe_factory_zip({"boot": "/i/boot.img"})
        result = evaluate_safety_gates(self.device(unlocked=False),
                                       self.package(), recipe)
        self.assertTrue(any("zamčený" in b for b in result.blockers))
        result = evaluate_safety_gates(self.device(unlocked=None),
                                       self.package(), recipe)
        self.assertFalse(result.ok)
        # oficiální OTA na zamčeném projde
        ota = recipe_ab_ota_sideload("/rom/ota.zip")
        result = evaluate_safety_gates(
            self.device(unlocked=False),
            self.package(package_type="ab_ota_sideload", official_signed=True), ota)
        self.assertTrue(result.ok, result.blockers)

        result = evaluate_safety_gates(self.device(battery_percent=10),
                                       self.package(), recipe)
        self.assertTrue(any("Baterie" in b for b in result.blockers))
        result = evaluate_safety_gates(self.device(battery_percent=40),
                                       self.package(), recipe)
        self.assertTrue(any("Baterie" in w for w in result.warnings))

        result = evaluate_safety_gates(
            self.device(is_ab=False),
            self.package(package_type="ab_ota_sideload", official_signed=True), ota)
        self.assertFalse(result.ok)

        gsi = recipe_gsi("/i/system.img")
        result = evaluate_safety_gates(
            self.device(arch="armeabi-v7a", treble=False),
            self.package(package_type="gsi", arch="arm64-v8a",
                         requires_treble=True), gsi)
        self.assertTrue(any("Architektura" in b for b in result.blockers))
        self.assertTrue(any("Treble" in b for b in result.blockers))

    def test_incremental_source_build(self):
        pkg = self.package(package_type="ab_ota_sideload", official_signed=True,
                           incremental=True, source_build="99999999")
        result = evaluate_safety_gates(self.device(), pkg)
        self.assertTrue(any("Incremental" in b for b in result.blockers))
        pkg_ok = self.package(package_type="ab_ota_sideload",
                              official_signed=True, incremental=True,
                              source_build="12345678")
        self.assertTrue(evaluate_safety_gates(self.device(), pkg_ok).ok)

    def test_relock_gate_and_auth_file(self):
        result = evaluate_safety_gates(
            self.device(), self.package(project="xiaomi.eu",
                                        relock_requested=True))
        self.assertTrue(any("Relock" in b for b in result.blockers))
        result = evaluate_safety_gates(
            self.device(), self.package(project="grapheneos",
                                        relock_requested=True))
        self.assertTrue(any("výslovné" in b for b in result.blockers))
        result = evaluate_safety_gates(
            self.device(), self.package(project="grapheneos",
                                        relock_requested=True),
            relock_explicit=True)
        self.assertTrue(result.ok, result.blockers)
        result = evaluate_safety_gates(
            self.device(), self.package(package_type="sp_flash",
                                        requires_auth_file=True))
        self.assertTrue(any("autorizační" in b for b in result.blockers))


class BackupTests(unittest.TestCase):
    def test_plan_without_root_is_unavailable_and_gate_blocks(self):
        with tempfile.TemporaryDirectory() as temp:
            plan = plan_pre_flash_backup(SERIAL, temp, root_available=False)
            names = {item.name for item in plan.unavailable}
            self.assertTrue({"boot", "init_boot", "vendor_boot", "vbmeta"} <= names)
            self.assertTrue(plan.requires_confirmation)
            recipe = recipe_factory_zip({"boot": "/i/boot.img"})
            self.assertFalse(backup_gate(recipe, plan).ok)
            self.assertFalse(backup_gate(recipe, None).ok)
            self.assertTrue(backup_gate(recipe, plan,
                                        no_backup_confirmed=True).ok)
            self.assertTrue(backup_gate(recipe, done_backup()).ok)
            # nedestruktivní DSU zálohu nevyžaduje
            self.assertTrue(backup_gate(recipe_gsi("/i/system.img", dsu=True),
                                        None).ok)

    def test_execute_backup_root_dd_pull_and_manifest(self):
        with tempfile.TemporaryDirectory() as temp:
            runner = MockRunner()
            plan = plan_pre_flash_backup(
                SERIAL, temp, partitions=("boot", "vbmeta"), root_available=True,
                include_user_data=False, include_app_list=False)
            result = execute_backup(plan, adb_path="adb", runner=runner)
            self.assertTrue(result.completed, result.items)
            boot = next(i for i in result.items if i.name == "boot")
            self.assertEqual(len(boot.sha256), 64)
            self.assertTrue(Path(boot.path).is_file())
            manifest = json.loads(Path(result.manifest_path).read_text())
            self.assertEqual(manifest["serial"], SERIAL)
            # serial-scoped: každý příkaz obsahuje -s SERIAL
            self.assertTrue(all(argv[1:3] == ["-s", SERIAL]
                                for argv in runner.calls))

    def test_execute_backup_unavailable_not_faked(self):
        with tempfile.TemporaryDirectory() as temp:
            plan = plan_pre_flash_backup(
                SERIAL, temp, partitions=("boot",), root_available=False,
                include_user_data=False, include_app_list=False)
            result = execute_backup(plan, adb_path="adb", runner=MockRunner())
            self.assertFalse(result.completed)
            self.assertEqual(result.unavailable[0].status, "unavailable")


class FakePartition:
    def __init__(self, name, extractable=True, reason=""):
        self.name = name
        self.extractable = extractable
        self.reason = reason


class FakeReport:
    warnings = []

    def __init__(self, partitions):
        self.partitions = partitions


class FakeDumper:
    def inspect(self, source):
        return FakeReport([FakePartition("boot"), FakePartition("vbmeta"),
                           FakePartition("vendor_boot", False, "BSDIFF")])

    def extract_partition(self, source, name, output_dir, overwrite=False):
        target = Path(output_dir) / f"{name}.img"
        target.write_bytes(b"img-" + name.encode())
        return target


class ExtractionTests(unittest.TestCase):
    def test_extract_boot_images_reports_missing(self):
        with tempfile.TemporaryDirectory() as temp:
            result = extract_boot_images(
                "/rom/payload.bin", temp,
                partitions=("boot", "init_boot", "vendor_boot", "vbmeta"),
                dumper=FakeDumper())
            self.assertEqual(set(result.by_partition), {"boot", "vbmeta"})
            self.assertEqual(set(result.missing), {"init_boot", "vendor_boot"})
            self.assertTrue(all(len(i.sha256) == 64 for i in result.images))


class OrchestratorTests(unittest.TestCase):
    def test_dry_run_no_commands_executed(self):
        runner = MockRunner()
        recipe = recipe_factory_zip({"boot": "/i/boot.img", "super": "/i/super.img"})
        report = orchestrator(runner).execute(recipe, serial=SERIAL, dry_run=True)
        self.assertEqual(report.status, "dry_run")
        self.assertEqual(runner.calls, [])
        planned = [c for s in report.steps for c in s.commands]
        self.assertTrue(any(c[3:5] == ("flash", "boot_a") for c in planned))
        self.assertTrue(any(c[3:5] == ("flash", "super") for c in planned))

    def test_blocked_without_confirmation_gates_or_backup(self):
        runner = MockRunner()
        recipe = recipe_factory_zip({"boot": "/i/boot.img"})
        orch = orchestrator(runner)
        report = orch.execute(recipe, serial=SERIAL, backup=done_backup())
        self.assertEqual(report.status, "blocked")  # bez confirmed
        report = orch.execute(recipe, serial=SERIAL, confirmed=True)
        self.assertEqual(report.status, "blocked")  # bez zálohy
        self.assertTrue(any("záloh" in b for b in report.blockers))
        gates = evaluate_safety_gates(
            DeviceState(serial=SERIAL, codename="shiba", unlocked=True,
                        battery_percent=90),
            PackageInfo(package_type="factory_zip", codenames=("husky",)), recipe)
        report = orch.execute(recipe, serial=SERIAL, confirmed=True,
                              backup=done_backup(), gates=gates)
        self.assertEqual(report.status, "blocked")
        self.assertEqual(runner.calls, [])  # nic se nespustilo

    def test_full_factory_flow_with_journal(self):
        with tempfile.TemporaryDirectory() as temp:
            runner = MockRunner(boot_completed=("0", "1"))
            recipe = recipe_factory_zip(
                {"boot": "/i/boot.img", "super": "/i/super.img",
                 "vbmeta": "/i/vbmeta.img"})
            journal_path = Path(temp) / "journal.json"
            report = orchestrator(runner).execute(
                recipe, serial=SERIAL, confirmed=True, backup=done_backup(),
                journal_path=journal_path)
            self.assertEqual(report.status, "completed", report.steps)
            argv_text = [" ".join(c) for c in runner.calls]
            self.assertTrue(any("reboot bootloader" in c for c in argv_text))
            self.assertTrue(any("flash boot_a" in c for c in argv_text))
            self.assertTrue(any("reboot-fastboot" in c for c in argv_text))
            self.assertTrue(any("flash super" in c for c in argv_text))
            self.assertTrue(any("--set-active=a" in c for c in argv_text))
            self.assertTrue(any(c.endswith("-w") for c in argv_text))
            self.assertTrue(any("sys.boot_completed" in c for c in argv_text))
            # serial-scoped všude kromě `fastboot devices`
            for argv in runner.calls:
                if argv[1:2] != ["devices"]:
                    self.assertEqual(argv[1:3], ["-s", SERIAL], argv)
            journal = json.loads(journal_path.read_text())
            self.assertEqual(journal["status"], "completed")
            self.assertEqual(journal["serial"], SERIAL)
            self.assertTrue(journal["entries"])

    def test_sideload_flow(self):
        runner = MockRunner()
        recipe = recipe_ab_ota_sideload("/rom/ota.zip")
        report = orchestrator(runner).execute(
            recipe, serial=SERIAL, confirmed=True, no_backup_confirmed=True)
        self.assertEqual(report.status, "completed", report.steps)
        self.assertTrue(any("sideload" in c for c in
                            [" ".join(x) for x in runner.calls]))

    def test_failure_stops_and_skips_rest(self):
        runner = MockRunner(fail_on=lambda argv: "flash" in argv
                            and "boot_a" in argv)
        recipe = recipe_factory_zip({"boot": "/i/boot.img",
                                     "vbmeta": "/i/vbmeta.img"})
        report = orchestrator(runner).execute(
            recipe, serial=SERIAL, confirmed=True, backup=done_backup())
        self.assertEqual(report.status, "failed")
        statuses = [s.status for s in report.steps]
        self.assertIn("failed", statuses)
        self.assertIn("skipped", statuses)
        self.assertFalse(any("vbmeta" in " ".join(c) for c in runner.calls))

    def test_cancel_between_steps(self):
        runner = MockRunner()
        cancel = threading.Event()
        recipe = recipe_factory_zip({"boot": "/i/boot.img",
                                     "vbmeta": "/i/vbmeta.img"})

        def manual(step):
            cancel.set()
            return True

        orch = orchestrator(runner, manual_handler=manual)
        # zrušení hned na začátku: žádný příkaz se nespustí
        cancel.set()
        report = orch.execute(recipe, serial=SERIAL, confirmed=True,
                              backup=done_backup(), cancel_event=cancel)
        self.assertEqual(report.status, "cancelled")
        self.assertEqual(runner.calls, [])

    def test_verify_boot_timeout(self):
        runner = MockRunner(boot_completed=("0",))
        recipe = FlashRecipe("verify", "test", (
            FlashStep("verify_boot", mode="adb", verify_boot=True, timeout=3),))
        report = orchestrator(runner).execute(
            recipe, serial=SERIAL, confirmed=True)
        self.assertEqual(report.status, "failed")
        self.assertIn("boot_completed", report.steps[0].detail)

    def test_delegate_odin_requires_handler(self):
        runner = MockRunner()
        recipe = recipe_odin({"AP": "/f/AP.tar.md5"})
        orch = orchestrator(runner)  # bez delegate handleru
        report = orch.execute(recipe, serial=SERIAL, confirmed=True,
                              backup=done_backup())
        self.assertEqual(report.status, "failed")
        self.assertIn("plán", report.steps[-2].detail + report.steps[0].detail
                      if len(report.steps) > 1 else report.steps[0].detail)
        seen = []
        orch = orchestrator(runner,
                            delegate_handler=lambda step: seen.append(step) or True)
        report = orch.execute(recipe, serial=SERIAL, confirmed=True,
                              backup=done_backup())
        self.assertEqual(report.status, "completed", report.steps)
        self.assertEqual([s.partition for s in seen], ["AP"])

    def test_mode_auto_switch(self):
        runner = MockRunner()
        recipe = FlashRecipe("gsi-like", "gsi", (
            FlashStep("flash", partition="system", image="/i/system.img",
                      slot="a", mode="fastbootd", destructive=True),))
        report = orchestrator(runner).execute(
            recipe, serial=SERIAL, confirmed=True, backup=done_backup(),
            initial_mode="fastboot")
        self.assertEqual(report.status, "completed", report.steps)
        argv_text = [" ".join(c) for c in runner.calls]
        self.assertTrue(any("reboot-fastboot" in c for c in argv_text))
        self.assertTrue(any("flash system_a" in c for c in argv_text))


if __name__ == "__main__":
    unittest.main()
