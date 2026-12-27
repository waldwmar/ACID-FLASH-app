import hashlib
import io
import json
import shlex
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock

from src.core.boot_animation_device import (
    BIND_DATA_DIR,
    BIND_DATA_FILE,
    MODULE_ID,
    BootAnimDeviceState,
    BootAnimFile,
    BootAnimationDeviceError,
    BootAnimationDeviceManager,
    build_bind_mount_script,
    find_mount_for_path,
    needs_bind_mount,
    parse_ls_lz,
    parse_meminfo_ram_kb,
    parse_mounts,
    parse_wm_density,
    parse_wm_size,
    profile_for_ideal_params,
)
from src.core.root_platform_manager import RootPlatformManagerError


def completed(code=0, out="", err=""):
    return subprocess.CompletedProcess([], code, out, err)


def zip_bytes(desc="1080 2400 30\np 1 0 part0\n"):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("desc.txt", desc)
        archive.writestr("part0/00000.png", b"\x89PNG fake")
    return buffer.getvalue()


class FakeRunner:
    """Dispatching ADB double: no real device, answers by argv content."""

    def __init__(self, **config):
        self.calls = []
        self.props = config.get("props", {
            "ro.product.model": "Pixel 8",
            "ro.product.manufacturer": "Google",
            "ro.product.brand": "google",
            "ro.product.device": "shiba",
            "ro.build.version.release": "14",
            "ro.build.version.sdk": "34",
            "ro.soc.model": "Tensor G3",
            "ro.board.platform": "zuma",
        })
        self.wm_size = config.get("wm_size", "Physical size: 1080x2400\nOverride size: 720x1600\n")
        self.wm_density = config.get("wm_density", "Physical density: 420\nOverride density: 360\n")
        self.meminfo = config.get("meminfo", "MemTotal:        7634944 kB\nMemFree: 100 kB\n")
        self.files = dict(config.get("files", {}))  # remote path -> bytes
        self.root = config.get("root", True)
        self.providers = config.get("providers", {"magisk": "/data/adb/magisk/magisk"})
        self.modules = config.get("modules", [])
        self.module_markers = config.get("module_markers", {})
        self.boot_completed = config.get("boot_completed", "1")
        self.logcat = config.get("logcat", "")
        self.pull_fail = set(config.get("pull_fail", ()))
        self.sha256 = dict(config.get("sha256", {}))
        self.mount_output = config.get(
            "mount_output",
            "/dev/block/by-name/system on /system type ext4 (ro,seclabel)\n")
        self.stat_output = config.get(
            "stat_output", "644 0 0 u:object_r:system_file:s0\n")
        self.su_fail_once = list(config.get("su_fail_once", ()))
        self.corrupt_cp_dst_once = set(config.get("corrupt_cp_dst_once", ()))
        self.remount_fails = config.get("remount_fails", False)

    def __call__(self, argv, **kwargs):
        self.calls.append(list(argv))
        rest = argv[3:]  # adb -s SERIAL ...
        if rest == ["get-state"]:
            return completed(out="device\n")
        if rest and rest[0] == "pull":
            remote, local = rest[1], Path(rest[2])
            if remote in self.pull_fail or remote not in self.files:
                return completed(code=1, err="adb: error: failed to stat remote object\n")
            local.parent.mkdir(parents=True, exist_ok=True)
            local.write_bytes(self.files[remote])
            return completed(out=f"{remote}: 1 file pulled\n")
        if rest and rest[0] == "push":
            local = Path(rest[1])
            if local.is_file():
                self.files[rest[2]] = local.read_bytes()
            return completed(out="1 file pushed\n")
        if rest and rest[0] == "shell":
            return self._shell(rest[1:])
        return completed(code=1, err=f"unexpected argv {argv}")

    def _ls(self, path):
        if path not in self.files:
            return completed(code=1, err=f"ls: {path}: No such file or directory\n")
        size = len(self.files[path])
        return completed(out=(
            f"-rw-r--r-- 1 root root u:object_r:system_file:s0 {size} "
            f"2024-01-01 00:00 {path}\n"
        ))

    def _sha(self, path):
        digest = self.sha256.get(path)
        if digest is None and path in self.files:
            digest = hashlib.sha256(self.files[path]).hexdigest()
        if digest is None:
            return completed(code=1, err="sha256sum: No such file\n")
        return completed(out=f"{digest}  {path}\n")

    def _shell(self, args):
        if args == ["getprop"]:
            return completed(out="".join(f"[{k}]: [{v}]\n" for k, v in self.props.items()))
        if args == ["getprop", "sys.boot_completed"]:
            return completed(out=self.boot_completed + "\n")
        if len(args) == 2 and args[0] == "getprop":
            return completed(out=self.props.get(args[1], "") + "\n")
        if args == ["mount"]:
            return completed(out=self.mount_output)
        if args == ["wm", "size"]:
            return completed(out=self.wm_size)
        if args == ["wm", "density"]:
            return completed(out=self.wm_density)
        if args == ["cat", "/proc/meminfo"]:
            return completed(out=self.meminfo)
        if len(args) == 3 and args[:2] == ["ls", "-lZ"]:
            return self._ls(args[2])
        if len(args) == 2 and args[0] == "sha256sum":
            return self._sha(args[1])
        if args and args[0] == "logcat":
            return completed(out=self.logcat)
        if len(args) == 3 and args[:2] == ["su", "-c"]:
            return self._su(args[2])
        return completed(code=1, err=f"unexpected shell {args}")

    def _su(self, command):
        if command == "id":
            if self.root:
                return completed(out="uid=0(root) gid=0(root) groups=0(root)\n")
            return completed(code=1, err="Permission denied\n")
        if not self.root:
            return completed(code=1, err="Permission denied\n")
        if command.startswith("command -v "):
            cli = shlex.split(command)[-1]
            path = self.providers.get(cli)
            return completed(out=path + "\n") if path else completed(code=1, err="not found\n")
        if command == "ls -1 /data/adb/modules":
            return completed(out="".join(m + "\n" for m in self.modules))
        if command.startswith("cat /data/adb/modules/") and command.endswith("/module.prop"):
            module_id = command.split("/")[4]
            return completed(out=f"id={module_id}\nname=Test\nversion=1.0\nversionCode=1\n")
        if command.startswith("for f in disable remove update"):
            module_id = command.split("/data/adb/modules/")[1].split("/")[0].strip("'")
            markers = self.module_markers.get(module_id, [])
            return completed(out="".join(m + "\n" for m in markers))
        if command.startswith("test -d "):
            path = shlex.split(command)[-1]
            exists = path == f"/data/adb/modules/{MODULE_ID}" and MODULE_ID in self.modules
            return completed() if exists else completed(code=1)
        if command.startswith("sha256sum "):
            return self._sha(shlex.split(command)[-1])
        if "--install-module" in command or "module install" in command:
            return completed(out="Success: installed\n")
        for pattern in list(self.su_fail_once):
            if pattern in command:
                self.su_fail_once.remove(pattern)
                return completed(code=1, err=f"injected failure: {pattern}\n")
        # Generic compound commands (mkdir/cp/mv/chmod/chown/chcon/
        # restorecon/rm/touch/mount/stat) joined by && or ;
        for segment in command.replace("&&", ";").split(";"):
            segment = segment.strip()
            if not segment:
                continue
            tokens = shlex.split(segment)
            verb = tokens[0]
            if verb in {"mkdir", "chmod", "chown", "chcon", "restorecon"}:
                continue
            if verb == "touch":
                self.files.setdefault(tokens[-1], b"")
                continue
            if verb in {"cp", "mv"}:
                src, dst = tokens[1], tokens[2]
                if src not in self.files:
                    return completed(code=1, err=f"{verb}: No such file\n")
                data = self.files[src]
                if dst in self.corrupt_cp_dst_once:
                    self.corrupt_cp_dst_once.discard(dst)
                    data = b"corrupted-write"
                self.files[dst] = data
                if verb == "mv":
                    self.files.pop(src, None)
                continue
            if verb == "rm":
                for path in tokens[1:]:
                    if path.startswith("-"):
                        continue
                    for known in [k for k in self.files
                                  if k == path or k.startswith(path + "/")]:
                        self.files.pop(known, None)
                continue
            if verb == "mount" and len(tokens) == 1:
                return completed(out=self.mount_output)
            if verb == "mount" and "remount,rw" in segment:
                if self.remount_fails:
                    return completed(code=1, err="mount: read-only\n")
                self.mount_output = self.mount_output.replace(
                    "(ro,", "(rw,").replace(" ro,", " rw,")
                continue
            if verb == "mount" and "remount,ro" in segment:
                self.mount_output = self.mount_output.replace(
                    "(rw,", "(ro,").replace(" rw,", " ro,")
                continue
            if verb == "stat":
                return completed(out=self.stat_output)
            return completed(code=1, err=f"unexpected su {command}")
        return completed()


def make_state(**overrides):
    values = dict(
        serial="SER123", model="Pixel 8", manufacturer="Google", brand="google",
        codename="shiba", android_version="14", sdk_int=34, soc="Tensor G3",
        width=1080, height=2400, density_dpi=420, ram_gb=7.28,
        root_available=True, root_providers=("magisk",),
        existing_path="/product/media/bootanimation.zip", existing_format="zip",
    )
    values.update(overrides)
    return BootAnimDeviceState(**values)


def make_module_zip(directory, module_id=MODULE_ID):
    path = Path(directory) / "module.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "module.prop",
            f"id={module_id}\nname=ACID FLASH Boot Animation\nversion=1.0\nversionCode=1\n",
        )
        archive.writestr("system/product/media/bootanimation.zip", zip_bytes())
    return path


class ParserTests(unittest.TestCase):
    def test_wm_size_physical_and_override(self):
        parsed = parse_wm_size("Physical size: 1080x2400\nOverride size: 720x1600\n")
        self.assertEqual(parsed["physical"], (1080, 2400))
        self.assertEqual(parsed["override"], (720, 1600))
        self.assertEqual(parsed["effective"], (720, 1600))

    def test_wm_size_and_density_physical_only(self):
        self.assertEqual(parse_wm_size("Physical size: 1440x3120\n")["effective"], (1440, 3120))
        self.assertEqual(parse_wm_density("Physical density: 560\n")["effective"], 560)
        densities = parse_wm_density("Physical density: 420\nOverride density: 360\n")
        self.assertEqual((densities["physical"], densities["override"], densities["effective"]),
                         (420, 360, 360))

    def test_meminfo_and_ls_parse(self):
        self.assertEqual(parse_meminfo_ram_kb("MemTotal: 7634944 kB\n"), 7634944)
        entry = parse_ls_lz(
            "-rw-r--r-- 1 root root u:object_r:system_file:s0 123456 "
            "2024-01-01 00:00 /system/media/bootanimation.zip\n",
            "/system/media/bootanimation.zip",
        )
        self.assertEqual(entry.size_bytes, 123456)
        self.assertEqual(entry.permissions, "-rw-r--r--")
        self.assertEqual(entry.selinux_context, "u:object_r:system_file:s0")
        self.assertIsNone(parse_ls_lz("", "/system/media/bootanimation.zip"))


class DetectTests(unittest.TestCase):
    def test_detect_priority_display_ram_soc_and_module(self):
        content = zip_bytes()
        runner = FakeRunner(
            files={
                "/apex/com.android.bootanimation/etc/bootanimation.zip": content,
                "/product/media/bootanimation.zip": content,
                "/product/media/bootanimation-dark.zip": content,
                "/system/media/bootanimation.zip": content,
            },
            modules=[MODULE_ID],
        )
        state = BootAnimationDeviceManager("adb", runner).detect("SER123")
        self.assertEqual(state.existing_path,
                         "/apex/com.android.bootanimation/etc/bootanimation.zip")
        self.assertEqual(
            [f.path for f in state.found_candidates],
            ["/apex/com.android.bootanimation/etc/bootanimation.zip",
             "/product/media/bootanimation.zip",
             "/product/media/bootanimation-dark.zip",
             "/system/media/bootanimation.zip"],
        )
        self.assertEqual((state.width, state.height), (720, 1600))  # override wins
        self.assertEqual((state.physical_width, state.physical_height), (1080, 2400))
        self.assertEqual(state.density_dpi, 360)
        self.assertEqual(state.ram_total_kb, 7634944)
        self.assertAlmostEqual(state.ram_gb, 7.28, places=2)
        self.assertEqual(state.soc, "Tensor G3")
        self.assertEqual((state.model, state.codename, state.android_version),
                         ("Pixel 8", "shiba", "14"))
        self.assertTrue(state.root_available)
        self.assertEqual(state.root_providers, ("magisk",))
        self.assertTrue(state.our_module_installed)
        self.assertEqual(state.our_module_state, "enabled")
        self.assertEqual(state.existing_selinux_context, "u:object_r:system_file:s0")
        self.assertTrue(any("/apex" in w for w in state.warnings))
        self.assertTrue(any("dark" in w for w in state.warnings))
        # Every command is serial-scoped.
        self.assertTrue(all(c[1:3] == ["-s", "SER123"] for c in runner.calls))

    def test_detect_product_before_oem_and_system(self):
        content = zip_bytes()
        runner = FakeRunner(files={
            "/oem/media/bootanimation.zip": content,
            "/system/media/bootanimation.zip": content,
            "/product/media/bootanimation.zip": content,
        })
        state = BootAnimationDeviceManager("adb", runner).detect("SER123")
        self.assertEqual(state.existing_path, "/product/media/bootanimation.zip")
        self.assertFalse(state.our_module_installed)
        self.assertEqual(state.our_module_state, "not_installed")

    def test_detect_samsung_qmg(self):
        props = {
            "ro.product.model": "SM-S918B", "ro.product.manufacturer": "samsung",
            "ro.product.brand": "samsung", "ro.product.device": "dm3q",
            "ro.build.version.release": "14", "ro.build.version.sdk": "34",
            "ro.board.platform": "kalama",
        }
        runner = FakeRunner(props=props, files={
            "/system/media/bootsamsung.qmg": b"QMGDATA",
            "/system/media/bootsamsungloop.qmg": b"QMGLOOP",
            "/system/media/bootanimation.zip": zip_bytes(),
        })
        state = BootAnimationDeviceManager("adb", runner).detect("SER123")
        self.assertEqual(state.existing_format, "samsung_qmg")
        self.assertEqual(state.existing_path, "/system/media/bootsamsung.qmg")
        self.assertEqual(state.samsung_qmg_path, "/system/media/bootsamsung.qmg")
        self.assertTrue(state.is_samsung_qmg)
        self.assertFalse(state.can_install_module)
        self.assertEqual(state.soc, "kalama")  # ro.board.platform fallback

    def test_detect_xiaomi_without_root(self):
        props = {
            "ro.product.model": "Redmi Note 11 Pro",
            "ro.product.manufacturer": "Xiaomi", "ro.product.brand": "Redmi",
            "ro.product.device": "viva", "ro.build.version.release": "13",
            "ro.build.version.sdk": "33", "ro.board.platform": "mt6781",
        }
        runner = FakeRunner(props=props, root=False, providers={},
                            files={"/system/media/bootanimation.zip": zip_bytes()})
        state = BootAnimationDeviceManager("adb", runner).detect("SER123")
        self.assertTrue(state.is_xiaomi)
        self.assertFalse(state.root_available)
        self.assertEqual(state.root_providers, ())
        self.assertEqual(state.our_module_state, "unknown")
        self.assertTrue(any(".mtz" in w for w in state.warnings))

    def test_detect_rejects_invalid_serial_before_adb(self):
        runner = FakeRunner()
        with self.assertRaises(BootAnimationDeviceError):
            BootAnimationDeviceManager("adb", runner).detect("SER123; reboot")
        self.assertEqual(runner.calls, [])

    def test_profile_for_ideal_params_and_core_kwargs(self):
        profile = profile_for_ideal_params(make_state())
        self.assertEqual((profile.width, profile.height), (1080, 2400))
        self.assertEqual(profile.to_core_kwargs(), {
            "width": 1080, "height": 2400, "ram_gb": 7.28,
            "soc": "Tensor G3", "manufacturer": "Google", "model": "Pixel 8",
        })


class BackupTests(unittest.TestCase):
    def test_backup_pulls_original_and_writes_metadata(self):
        content = zip_bytes()
        runner = FakeRunner(files={"/product/media/bootanimation.zip": content})
        with tempfile.TemporaryDirectory() as temp:
            manager = BootAnimationDeviceManager("adb", runner, backup_dir=temp)
            state = make_state(existing_size_bytes=len(content),
                               existing_permissions="-rw-r--r--",
                               existing_selinux_context="u:object_r:system_file:s0")
            backup = manager.backup_original("SER123", state)
            self.assertTrue(backup.existed)
            self.assertEqual(Path(backup.local_file).read_bytes(), content)
            self.assertEqual(backup.sha256, hashlib.sha256(content).hexdigest())
            self.assertIn("1080 2400 30", backup.desc_txt)
            metadata = json.loads(Path(backup.metadata_path).read_text(encoding="utf-8"))
            self.assertEqual(metadata["original_path"], "/product/media/bootanimation.zip")
            self.assertEqual(metadata["sha256"], backup.sha256)
            self.assertEqual(metadata["permissions"], "-rw-r--r--")
            self.assertEqual(metadata["selinux_context"], "u:object_r:system_file:s0")
            self.assertEqual(metadata["serial"], "SER123")
            self.assertTrue(metadata["backed_up_at"])

    def test_backup_without_existing_animation_records_absence(self):
        runner = FakeRunner()
        with tempfile.TemporaryDirectory() as temp:
            manager = BootAnimationDeviceManager("adb", runner, backup_dir=temp)
            backup = manager.backup_original(
                "SER123", make_state(existing_path="", existing_format="none"))
            self.assertFalse(backup.existed)
            self.assertIsNone(backup.local_file)
            metadata = json.loads(Path(backup.metadata_path).read_text(encoding="utf-8"))
            self.assertFalse(metadata["existed"])
            self.assertEqual(runner.calls, [])  # nothing to pull

    def test_backup_falls_back_to_root_copy_and_cleans_staging(self):
        content = zip_bytes()
        path = "/system/media/bootanimation.zip"
        runner = FakeRunner(files={path: content}, pull_fail={path})
        with tempfile.TemporaryDirectory() as temp:
            manager = BootAnimationDeviceManager("adb", runner, backup_dir=temp)
            backup = manager.backup_original(
                "SER123", make_state(existing_path=path, existing_size_bytes=len(content)))
            self.assertEqual(Path(backup.local_file).read_bytes(), content)
        commands = [c[-1] for c in runner.calls if len(c) > 5 and c[3:5] == ["shell", "su"]]
        self.assertTrue(any(cmd.startswith("cp /system/media/bootanimation.zip ") for cmd in commands))
        self.assertTrue(any(cmd.startswith("rm -f /data/local/tmp/") for cmd in commands))
        self.assertNotIn("/data/local/tmp/acid_flash_bootanim_backup.zip", runner.files)


class InstallTests(unittest.TestCase):
    def _manager(self, runner, temp, root_manager=None):
        return BootAnimationDeviceManager(
            "adb", runner, backup_dir=Path(temp) / "backups",
            root_manager=root_manager or Mock())

    def test_install_without_confirmation_fails_before_device_access(self):
        runner = FakeRunner()
        root_manager = Mock()
        with tempfile.TemporaryDirectory() as temp:
            manager = self._manager(runner, temp, root_manager)
            with self.assertRaisesRegex(BootAnimationDeviceError, "potvrzení"):
                manager.install("SER123", make_module_zip(temp), make_state())
        self.assertEqual(runner.calls, [])
        root_manager.install_module.assert_not_called()

    def test_install_refuses_samsung_qmg(self):
        runner = FakeRunner()
        root_manager = Mock()
        state = make_state(
            manufacturer="samsung", brand="samsung",
            existing_path="/system/media/bootsamsung.qmg",
            existing_format="samsung_qmg",
            samsung_qmg_path="/system/media/bootsamsung.qmg",
        )
        with tempfile.TemporaryDirectory() as temp:
            manager = self._manager(runner, temp, root_manager)
            with self.assertRaisesRegex(BootAnimationDeviceError, "bootloop"):
                manager.install("SER123", make_module_zip(temp), state, confirmed=True)
        root_manager.install_module.assert_not_called()

    def test_install_without_root_provider_gives_xiaomi_mtz_guidance(self):
        root_manager = Mock()
        state = make_state(manufacturer="Xiaomi", brand="Redmi", is_xiaomi=True,
                           root_available=False, root_providers=())
        with tempfile.TemporaryDirectory() as temp:
            manager = self._manager(FakeRunner(), temp, root_manager)
            with self.assertRaisesRegex(BootAnimationDeviceError, r"\.mtz"):
                manager.install("SER123", make_module_zip(temp), state, confirmed=True)
        root_manager.install_module.assert_not_called()

    def test_install_multiple_providers_requires_explicit_choice(self):
        content = zip_bytes()
        runner = FakeRunner(files={"/product/media/bootanimation.zip": content})
        root_manager = Mock()
        root_manager.install_module.return_value = "ok"
        state = make_state(root_providers=("magisk", "kernelsu"),
                           existing_size_bytes=len(content))
        with tempfile.TemporaryDirectory() as temp:
            manager = self._manager(runner, temp, root_manager)
            module_zip = make_module_zip(temp)
            with self.assertRaisesRegex(BootAnimationDeviceError, "více root správců"):
                manager.install("SER123", module_zip, state, confirmed=True)
            result = manager.install("SER123", module_zip, state, confirmed=True,
                                     provider_id="kernelsu")
        self.assertEqual(result.provider_id, "kernelsu")
        root_manager.install_module.assert_called_once_with(
            "SER123", "kernelsu", module_zip, confirmed=True)

    def test_install_happy_path_backs_up_then_calls_install_module(self):
        content = zip_bytes()
        runner = FakeRunner(files={"/product/media/bootanimation.zip": content})
        root_manager = Mock()
        root_manager.install_module.return_value = "Modul byl předán správci magisk."
        state = make_state(existing_size_bytes=len(content))
        with tempfile.TemporaryDirectory() as temp:
            manager = self._manager(runner, temp, root_manager)
            module_zip = make_module_zip(temp)
            result = manager.install("SER123", module_zip, state, confirmed=True)
            self.assertTrue(Path(result.backup.local_file).is_file())
            self.assertTrue(Path(result.backup.metadata_path).is_file())
        root_manager.install_module.assert_called_once_with(
            "SER123", "magisk", module_zip, confirmed=True)
        self.assertTrue(result.reboot_required)
        self.assertIn("Restartuj", result.message)
        # Original on the device is never overwritten or deleted.
        self.assertEqual(runner.files["/product/media/bootanimation.zip"], content)
        su_commands = [c[-1] for c in runner.calls if len(c) > 5 and c[3:5] == ["shell", "su"]]
        self.assertFalse(any("/product/media" in cmd for cmd in su_commands))

    def test_install_is_fail_closed_when_backup_fails(self):
        content = zip_bytes()
        path = "/product/media/bootanimation.zip"
        runner = FakeRunner(
            files={path: content},
            pull_fail={path, "/data/local/tmp/acid_flash_bootanim_backup.zip"},
        )
        root_manager = Mock()
        with tempfile.TemporaryDirectory() as temp:
            manager = self._manager(runner, temp, root_manager)
            with self.assertRaisesRegex(BootAnimationDeviceError, "Zálohu"):
                manager.install("SER123", make_module_zip(temp),
                                make_state(existing_size_bytes=len(content)),
                                confirmed=True)
        root_manager.install_module.assert_not_called()

    def test_install_rejects_foreign_module_id(self):
        root_manager = Mock()
        with tempfile.TemporaryDirectory() as temp:
            manager = self._manager(FakeRunner(), temp, root_manager)
            with self.assertRaisesRegex(BootAnimationDeviceError, MODULE_ID):
                manager.install("SER123", make_module_zip(temp, "someone_else"),
                                make_state(), confirmed=True)
        root_manager.install_module.assert_not_called()

    def test_install_end_to_end_through_real_root_platform_manager(self):
        content = zip_bytes()
        runner = FakeRunner(files={"/product/media/bootanimation.zip": content})
        with tempfile.TemporaryDirectory() as temp:
            manager = BootAnimationDeviceManager(
                "adb", runner, backup_dir=Path(temp) / "backups")
            result = manager.install(
                "SER123", make_module_zip(temp),
                make_state(existing_size_bytes=len(content)), confirmed=True)
        self.assertEqual(result.provider_id, "magisk")
        commands = [c[-1] for c in runner.calls if len(c) > 5 and c[3:5] == ["shell", "su"]]
        self.assertTrue(any("--install-module" in cmd for cmd in commands))
        self.assertTrue(any(c[3] == "push" for c in runner.calls))


class RemoveVerifyTests(unittest.TestCase):
    def test_remove_uninstall_and_disable_call_root_manager(self):
        root_manager = Mock()
        root_manager.request_module_uninstall.return_value = "ok"
        root_manager.set_module_enabled.return_value = "ok"
        manager = BootAnimationDeviceManager("adb", FakeRunner(), root_manager=root_manager)
        result = manager.remove("SER123", "magisk")
        self.assertEqual(result.action, "uninstall")
        self.assertTrue(result.reboot_required)
        self.assertIn("původní animace se tím obnoví", result.message)
        root_manager.request_module_uninstall.assert_called_once_with(
            "SER123", "magisk", MODULE_ID)
        manager.disable("SER123", "kernelsu")
        root_manager.set_module_enabled.assert_called_once_with(
            "SER123", "kernelsu", MODULE_ID, False)
        with self.assertRaises(BootAnimationDeviceError):
            manager.remove("SER123", "supersu")
        with self.assertRaises(BootAnimationDeviceError):
            manager.remove("SER123", "magisk", action="wipe")

    def test_verify_after_reboot_ok_with_hash_and_logcat_limit(self):
        content = zip_bytes()
        path = "/product/media/bootanimation.zip"
        logcat = "\n".join(
            [f"01-01 00:00:{i:02d} 100 100 I BootAnimation: frame {i}" for i in range(60)]
            + ["01-01 00:01:00 1 1 I OtherTag: noise"]
        )
        runner = FakeRunner(files={path: content}, logcat=logcat)
        manager = BootAnimationDeviceManager("adb", runner)
        result = manager.verify_after_reboot(
            "SER123", state=make_state(),
            expected_sha256=hashlib.sha256(content).hexdigest())
        self.assertTrue(result.ok)
        self.assertTrue(result.boot_completed)
        self.assertEqual(result.target_path, path)
        self.assertTrue(result.hash_matches)
        self.assertEqual(len(result.logcat_lines), 50)
        self.assertIn("frame 59", result.logcat_lines[-1])

    def test_verify_after_reboot_reports_incomplete_boot_and_hash_mismatch(self):
        content = zip_bytes()
        path = "/product/media/bootanimation.zip"
        runner = FakeRunner(files={path: content}, boot_completed="0")
        manager = BootAnimationDeviceManager("adb", runner)
        result = manager.verify_after_reboot(
            "SER123", state=make_state(), expected_sha256="0" * 64)
        self.assertFalse(result.ok)
        self.assertFalse(result.boot_completed)
        self.assertFalse(result.hash_matches)
        self.assertIn("nedokončilo boot", result.message)


def make_bootanim_zip(directory, content=None):
    path = Path(directory) / "bootanimation.zip"
    path.write_bytes(content if content is not None else zip_bytes())
    return path


def capturing_root_manager(captured):
    root_manager = Mock()

    def install_module(serial, provider, module_zip, confirmed=False):
        with zipfile.ZipFile(module_zip) as archive:
            captured.update({name: archive.read(name)
                             for name in archive.namelist()})
        captured["_serial"] = serial
        captured["_provider"] = provider
        captured["_confirmed"] = confirmed
        return "Modul byl předán správci."

    root_manager.install_module.side_effect = install_module
    return root_manager


def su_commands(runner):
    return [c[-1] for c in runner.calls
            if len(c) > 5 and c[3:5] == ["shell", "su"]]


class Package3ParserTests(unittest.TestCase):
    def test_needs_bind_mount_oem_vs_overlayable(self):
        for path in ("/my_product/media/bootanimation.zip",
                     "/prism/media/bootanimation.zip",
                     "/optics/media/bootanimation.zip",
                     "/oem/media/bootanimation.zip",
                     "/apex/com.android.bootanimation/etc/bootanimation.zip"):
            self.assertTrue(needs_bind_mount(path), path)
        for path in ("/system/media/bootanimation.zip",
                     "/product/media/bootanimation.zip",
                     "/vendor/media/bootanimation.zip",
                     "/system_ext/media/bootanimation.zip"):
            self.assertFalse(needs_bind_mount(path), path)

    def test_parse_mounts_both_formats_and_longest_prefix(self):
        entries = parse_mounts(
            "/dev/block/mapper/system on /system type ext4 (ro,seclabel)\n"
            "/dev/block/by-name/product /system/product ext4 rw,seclabel 0 0\n"
            "tmpfs on /dev type tmpfs (rw,nosuid)\n"
        )
        self.assertEqual(len(entries), 3)
        self.assertTrue(entries[0].read_only)
        self.assertTrue(entries[0].is_dynamic)
        entry = find_mount_for_path(entries, "/system/product/media/bootanimation.zip")
        self.assertEqual(entry.mountpoint, "/system/product")
        self.assertTrue(entry.read_write)
        self.assertIsNone(find_mount_for_path(entries, "/prism/media/bootanimation.zip"))

    def test_bind_script_contents_and_unsafe_target(self):
        script = build_bind_mount_script(
            "/prism/media/bootanimation.zip", "u:object_r:system_file:s0")
        self.assertIn("mount --bind", script)
        self.assertIn('DST="/prism/media/bootanimation.zip"', script)
        self.assertIn(f'SRC="{BIND_DATA_FILE}"', script)
        self.assertIn("chmod 0644", script)
        self.assertIn("chcon", script)
        self.assertIn("u:object_r:system_file:s0", script)
        self.assertTrue(script.rstrip().endswith("exit 0"))
        with self.assertRaises(BootAnimationDeviceError):
            build_bind_mount_script('/prism/x.zip"; reboot #')

    def test_detect_warns_about_oem_bind_mount_path(self):
        content = zip_bytes()
        runner = FakeRunner(files={
            "/my_product/media/bootanimation.zip": content,
            "/system/media/bootanimation.zip": content,
        })
        state = BootAnimationDeviceManager("adb", runner).detect("SER123")
        self.assertEqual(state.existing_path, "/my_product/media/bootanimation.zip")
        self.assertTrue(any("bind mount" in w for w in state.warnings))


class BindMountTests(unittest.TestCase):
    TARGET = "/my_product/media/bootanimation.zip"

    def _setup(self, temp, **runner_config):
        original = zip_bytes("1080 2400 30\np 0 0 part0\n")
        runner_config.setdefault("files", {self.TARGET: original})
        runner = FakeRunner(**runner_config)
        captured = {}
        root_manager = capturing_root_manager(captured)
        manager = BootAnimationDeviceManager(
            "adb", runner, backup_dir=Path(temp) / "backups",
            root_manager=root_manager)
        state = make_state(existing_path=self.TARGET,
                           existing_size_bytes=len(original),
                           existing_permissions="-rw-r--r--",
                           existing_selinux_context="u:object_r:system_file:s0")
        return manager, runner, root_manager, captured, state, original

    def test_bind_without_confirmation_refused_before_device(self):
        with tempfile.TemporaryDirectory() as temp:
            manager, runner, root_manager, _c, state, _o = self._setup(temp)
            with self.assertRaisesRegex(BootAnimationDeviceError, "potvrzení"):
                manager.install_bind_mount(
                    "SER123", make_bootanim_zip(temp), state)
        self.assertEqual(runner.calls, [])
        root_manager.install_module.assert_not_called()

    def test_bind_refuses_samsung_qmg(self):
        with tempfile.TemporaryDirectory() as temp:
            manager, _r, root_manager, _c, _s, _o = self._setup(temp)
            state = make_state(
                manufacturer="samsung", brand="samsung",
                existing_path="/system/media/bootsamsung.qmg",
                existing_format="samsung_qmg",
                samsung_qmg_path="/system/media/bootsamsung.qmg")
            with self.assertRaisesRegex(BootAnimationDeviceError, "bootloop"):
                manager.install_bind_mount(
                    "SER123", make_bootanim_zip(temp), state, confirmed=True)
        root_manager.install_module.assert_not_called()

    def test_bind_happy_path(self):
        new_content = zip_bytes("720 1600 24\np 0 0 part0\n")
        with tempfile.TemporaryDirectory() as temp:
            manager, runner, _rm, captured, state, original = self._setup(temp)
            result = manager.install_bind_mount(
                "SER123", make_bootanim_zip(temp, new_content), state,
                confirmed=True)
            self.assertTrue(Path(result.backup.local_file).is_file())
        self.assertEqual(result.mode, "bind_mount")
        self.assertEqual(result.target_path, self.TARGET)
        self.assertEqual(captured["_provider"], "magisk")
        self.assertTrue(captured["_confirmed"])
        self.assertIn(b"id=acid_flash_bootanim", captured["module.prop"])
        script = captured["post-fs-data.sh"].decode()
        self.assertIn("mount --bind", script)
        self.assertIn(self.TARGET, script)
        self.assertIn(BIND_DATA_FILE, script)
        self.assertIn("chmod 0644", script)
        self.assertIn("chcon", script)
        self.assertIn("uninstall.sh", captured)
        commands = su_commands(runner)
        self.assertTrue(any(f"mkdir -p {BIND_DATA_DIR}" in c for c in commands))
        self.assertTrue(any(BIND_DATA_FILE + ".new" in c for c in commands))
        self.assertTrue(any(c.startswith("mv ") and BIND_DATA_FILE in c
                            for c in commands))
        self.assertEqual(runner.files[BIND_DATA_FILE], new_content)
        self.assertEqual(runner.files[self.TARGET], original)  # untouched
        self.assertTrue(any("OEM" in w for w in result.warnings))
        self.assertTrue(any("post-fs-data" in w for w in result.warnings))
        self.assertIn("bind mount", result.message)

    def test_bind_end_to_end_through_real_root_platform_manager(self):
        with tempfile.TemporaryDirectory() as temp:
            manager, runner, _rm, _c, state, _o = self._setup(temp)
            manager = BootAnimationDeviceManager(
                "adb", runner, backup_dir=Path(temp) / "backups2")
            result = manager.install_bind_mount(
                "SER123", make_bootanim_zip(temp), state, confirmed=True)
        self.assertEqual(result.provider_id, "magisk")
        commands = su_commands(runner)
        self.assertTrue(any("--install-module" in c for c in commands))
        self.assertIn(BIND_DATA_FILE, runner.files)

    def test_bind_backup_failure_is_fail_closed(self):
        with tempfile.TemporaryDirectory() as temp:
            manager, runner, root_manager, _c, state, _o = self._setup(
                temp, pull_fail={self.TARGET,
                                 "/data/local/tmp/acid_flash_bootanim_backup.zip"})
            with self.assertRaisesRegex(BootAnimationDeviceError, "Zálohu"):
                manager.install_bind_mount(
                    "SER123", make_bootanim_zip(temp), state, confirmed=True)
        root_manager.install_module.assert_not_called()
        self.assertFalse(any(c[3] == "push" for c in runner.calls))

    def test_bind_rejects_zip_without_desc(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("part0/00000.png", b"x")
        with tempfile.TemporaryDirectory() as temp:
            manager, _r, root_manager, _c, state, _o = self._setup(temp)
            with self.assertRaisesRegex(BootAnimationDeviceError, "desc.txt"):
                manager.install_bind_mount(
                    "SER123", make_bootanim_zip(temp, buffer.getvalue()),
                    state, confirmed=True)
        root_manager.install_module.assert_not_called()

    def test_remove_uninstall_cleans_bind_data_disable_keeps_it(self):
        runner = FakeRunner(files={BIND_DATA_FILE: b"anim",
                                   BIND_DATA_DIR + "/bind-mount.log": b"log"})
        root_manager = Mock()
        root_manager.request_module_uninstall.return_value = "ok"
        root_manager.set_module_enabled.return_value = "ok"
        manager = BootAnimationDeviceManager("adb", runner, root_manager=root_manager)
        disabled = manager.disable("SER123", "magisk")
        self.assertFalse(disabled.cleaned_bind_data)
        self.assertIn(BIND_DATA_FILE, runner.files)
        result = manager.remove("SER123", "magisk")
        self.assertTrue(result.cleaned_bind_data)
        self.assertNotIn(BIND_DATA_FILE, runner.files)
        self.assertTrue(any(f"rm -rf {BIND_DATA_DIR}" in c
                            for c in su_commands(runner)))

    def test_remove_cleans_orphan_bind_data_when_module_gone(self):
        runner = FakeRunner(files={BIND_DATA_FILE: b"anim"})
        root_manager = Mock()
        root_manager.request_module_uninstall.side_effect = \
            RootPlatformManagerError(f"Modul {MODULE_ID} na zařízení neexistuje.")
        manager = BootAnimationDeviceManager("adb", runner, root_manager=root_manager)
        result = manager.remove("SER123", "magisk")
        self.assertTrue(result.cleaned_bind_data)
        self.assertNotIn(BIND_DATA_FILE, runner.files)


class DirectExpertTests(unittest.TestCase):
    TARGET = "/system/media/bootanimation.zip"
    RW_MOUNT = "/dev/block/by-name/system on /system type ext4 (rw,seclabel)\n"
    RO_MOUNT = "/dev/block/by-name/system on /system type ext4 (ro,seclabel)\n"

    def _setup(self, temp, **runner_config):
        original = zip_bytes("1080 2400 30\np 0 0 part0\n")
        runner_config.setdefault("files", {self.TARGET: original})
        runner = FakeRunner(**runner_config)
        manager = BootAnimationDeviceManager(
            "adb", runner, backup_dir=Path(temp) / "backups",
            root_manager=Mock())
        state = make_state(existing_path=self.TARGET,
                           existing_size_bytes=len(original),
                           existing_permissions="-rw-r--r--",
                           existing_selinux_context="u:object_r:system_file:s0")
        return manager, runner, state, original

    def test_direct_requires_confirmation_and_typed_zapsat(self):
        with tempfile.TemporaryDirectory() as temp:
            manager, runner, state, _o = self._setup(temp, mount_output=self.RW_MOUNT)
            local = make_bootanim_zip(temp)
            with self.assertRaisesRegex(BootAnimationDeviceError, "potvrzení"):
                manager.install_direct_expert(
                    "SER123", local, state, typed_confirmation="ZAPSAT")
            with self.assertRaisesRegex(BootAnimationDeviceError, "ZAPSAT"):
                manager.install_direct_expert(
                    "SER123", local, state, confirmed=True,
                    typed_confirmation="ano")
        self.assertEqual(runner.calls, [])

    def test_direct_happy_path_rw_with_metadata_and_hash(self):
        new_content = zip_bytes("720 1600 24\np 0 0 part0\n")
        with tempfile.TemporaryDirectory() as temp:
            manager, runner, state, _o = self._setup(
                temp, mount_output=self.RW_MOUNT,
                stat_output="640 0 2000 u:object_r:system_file:s0\n")
            result = manager.install_direct_expert(
                "SER123", make_bootanim_zip(temp, new_content), state,
                confirmed=True, typed_confirmation="ZAPSAT")
        self.assertEqual(result.mode, "direct_expert")
        self.assertEqual(result.module_id, "")
        self.assertEqual(runner.files[self.TARGET], new_content)
        commands = su_commands(runner)
        self.assertTrue(any(f"cp /data/local/tmp/acid_flash_bootanim_new.zip "
                            f"{self.TARGET}" in c for c in commands))
        self.assertTrue(any(f"chmod 0640 {self.TARGET}" in c for c in commands))
        self.assertTrue(any(f"chown 0:2000 {self.TARGET}" in c for c in commands))
        self.assertTrue(any(f"restorecon {self.TARGET}" in c for c in commands))
        self.assertFalse(any("remount" in c for c in commands))
        joined = " ".join(result.warnings)
        for word in ("OTA", "Verified boot", "bricku"):
            self.assertIn(word, joined)

    def test_direct_ro_verity_refused_without_remount_attempt(self):
        props = {"ro.product.manufacturer": "Google", "ro.product.brand": "google",
                 "ro.boot.veritymode": "enforcing"}
        with tempfile.TemporaryDirectory() as temp:
            manager, runner, state, original = self._setup(
                temp, mount_output=self.RO_MOUNT, props=props)
            with self.assertRaisesRegex(BootAnimationDeviceError,
                                        "verified boot.*Magisk|Magisk"):
                manager.install_direct_expert(
                    "SER123", make_bootanim_zip(temp), state,
                    confirmed=True, typed_confirmation="ZAPSAT")
        self.assertEqual(runner.files[self.TARGET], original)
        self.assertFalse(any("remount" in c for c in su_commands(runner)))

    def test_direct_ro_dynamic_partition_refused(self):
        mount = ("/dev/block/mapper/system on /system type ext4 "
                 "(ro,seclabel)\n")
        with tempfile.TemporaryDirectory() as temp:
            manager, runner, state, original = self._setup(
                temp, mount_output=mount)
            with self.assertRaisesRegex(BootAnimationDeviceError, "dynamický"):
                manager.install_direct_expert(
                    "SER123", make_bootanim_zip(temp), state,
                    confirmed=True, typed_confirmation="ZAPSAT")
        self.assertEqual(runner.files[self.TARGET], original)
        self.assertFalse(any("remount" in c for c in su_commands(runner)))

    def test_direct_ro_remount_rw_then_write_then_ro(self):
        new_content = zip_bytes("720 1600 24\np 0 0 part0\n")
        props = {"ro.product.manufacturer": "Google", "ro.product.brand": "google",
                 "ro.boot.veritymode": "disabled",
                 "ro.boot.dynamic_partitions": "false"}
        with tempfile.TemporaryDirectory() as temp:
            manager, runner, state, _o = self._setup(
                temp, mount_output=self.RO_MOUNT, props=props)
            manager.install_direct_expert(
                "SER123", make_bootanim_zip(temp, new_content), state,
                confirmed=True, typed_confirmation="ZAPSAT")
        self.assertEqual(runner.files[self.TARGET], new_content)
        commands = su_commands(runner)
        self.assertTrue(any("mount -o remount,rw /system" in c for c in commands))
        self.assertTrue(any("mount -o remount,ro /system" in c for c in commands))

    def test_direct_unknown_mount_refused_recommends_magisk(self):
        with tempfile.TemporaryDirectory() as temp:
            manager, runner, state, original = self._setup(
                temp, mount_output="tmpfs on /dev type tmpfs (rw,nosuid)\n")
            with self.assertRaisesRegex(BootAnimationDeviceError,
                                        "nejde ověřit.*Magisk|Magisk"):
                manager.install_direct_expert(
                    "SER123", make_bootanim_zip(temp), state,
                    confirmed=True, typed_confirmation="ZAPSAT")
        self.assertEqual(runner.files[self.TARGET], original)

    def test_direct_hash_mismatch_rolls_back(self):
        with tempfile.TemporaryDirectory() as temp:
            manager, runner, state, original = self._setup(
                temp, mount_output=self.RW_MOUNT,
                corrupt_cp_dst_once={self.TARGET})
            with self.assertRaisesRegex(BootAnimationDeviceError,
                                        "rollback ze zálohy proběhl"):
                manager.install_direct_expert(
                    "SER123", make_bootanim_zip(temp), state,
                    confirmed=True, typed_confirmation="ZAPSAT")
        self.assertEqual(runner.files[self.TARGET], original)
        self.assertTrue(any(
            "cp /data/local/tmp/acid_flash_bootanim_original.zip "
            + self.TARGET in c for c in su_commands(runner)))

    def test_direct_write_failure_rolls_back(self):
        with tempfile.TemporaryDirectory() as temp:
            manager, runner, state, original = self._setup(
                temp, mount_output=self.RW_MOUNT,
                su_fail_once=[
                    "cp /data/local/tmp/acid_flash_bootanim_new.zip "
                    + self.TARGET])
            with self.assertRaisesRegex(BootAnimationDeviceError, "rollback"):
                manager.install_direct_expert(
                    "SER123", make_bootanim_zip(temp), state,
                    confirmed=True, typed_confirmation="ZAPSAT")
        self.assertEqual(runner.files[self.TARGET], original)


class SamsungQmgTests(unittest.TestCase):
    MAIN = "/system/media/bootsamsung.qmg"
    LOOP = "/system/media/bootsamsungloop.qmg"

    def _setup(self, temp, **runner_config):
        runner_config.setdefault("files", {self.MAIN: b"ORIGINAL-QMG",
                                           self.LOOP: b"ORIGINAL-LOOP"})
        runner = FakeRunner(**runner_config)
        captured = {}
        root_manager = capturing_root_manager(captured)
        manager = BootAnimationDeviceManager(
            "adb", runner, backup_dir=Path(temp) / "backups",
            root_manager=root_manager)
        state = make_state(
            manufacturer="samsung", brand="samsung", model="SM-S918B",
            existing_path=self.MAIN, existing_format="samsung_qmg",
            existing_size_bytes=len(b"ORIGINAL-QMG"),
            existing_permissions="-rw-r--r--",
            existing_selinux_context="u:object_r:system_file:s0",
            samsung_qmg_path=self.MAIN,
            found_candidates=(
                BootAnimFile(self.MAIN, "samsung_qmg", len(b"ORIGINAL-QMG")),
                BootAnimFile(self.LOOP, "samsung_qmg", len(b"ORIGINAL-LOOP")),
            ))
        qmg_dir = Path(temp) / "qmg"
        qmg_dir.mkdir()
        (qmg_dir / "bootsamsung.qmg").write_bytes(b"NEW-QMG")
        (qmg_dir / "bootsamsungloop.qmg").write_bytes(b"NEW-LOOP")
        return manager, runner, root_manager, captured, state, qmg_dir

    def test_qmg_requires_confirmation_and_typed_qmg(self):
        with tempfile.TemporaryDirectory() as temp:
            manager, runner, root_manager, _c, state, qmg_dir = self._setup(temp)
            with self.assertRaisesRegex(BootAnimationDeviceError, "potvrzení"):
                manager.install_samsung_qmg(
                    "SER123", qmg_dir, state, typed_confirmation="QMG")
            with self.assertRaisesRegex(BootAnimationDeviceError, "QMG"):
                manager.install_samsung_qmg(
                    "SER123", qmg_dir, state, confirmed=True,
                    typed_confirmation="ano")
        self.assertEqual(runner.calls, [])
        root_manager.install_module.assert_not_called()

    def test_qmg_happy_path_module_overlay_and_pair_backup(self):
        with tempfile.TemporaryDirectory() as temp:
            manager, runner, _rm, captured, state, qmg_dir = self._setup(temp)
            result = manager.install_samsung_qmg(
                "SER123", qmg_dir, state, confirmed=True,
                typed_confirmation="QMG")
            self.assertEqual(len(result.backups), 2)
            self.assertTrue(all(b.existed for b in result.backups))
            self.assertEqual(Path(result.backups[0].local_file).read_bytes(),
                             b"ORIGINAL-QMG")
            self.assertEqual(Path(result.backups[1].local_file).read_bytes(),
                             b"ORIGINAL-LOOP")
        self.assertEqual(result.mode, "samsung_qmg")
        self.assertEqual(captured["system/media/bootsamsung.qmg"], b"NEW-QMG")
        self.assertEqual(captured["system/media/bootsamsungloop.qmg"],
                         b"NEW-LOOP")
        self.assertIn(b"id=acid_flash_bootanim", captured["module.prop"])
        # Never a direct write onto /system.
        self.assertFalse(any("/system/media" in c for c in su_commands(runner)))
        self.assertEqual(runner.files[self.MAIN], b"ORIGINAL-QMG")
        joined = " ".join(result.warnings)
        self.assertIn("bootloop", joined)
        self.assertIn("není ověřená", joined)

    def test_qmg_missing_loop_file_refused(self):
        with tempfile.TemporaryDirectory() as temp:
            manager, runner, root_manager, _c, state, qmg_dir = self._setup(temp)
            (qmg_dir / "bootsamsungloop.qmg").unlink()
            with self.assertRaisesRegex(BootAnimationDeviceError,
                                        "bootsamsungloop.qmg"):
                manager.install_samsung_qmg(
                    "SER123", qmg_dir, state, confirmed=True,
                    typed_confirmation="QMG")
        root_manager.install_module.assert_not_called()

    def test_qmg_backup_failure_is_fail_closed(self):
        with tempfile.TemporaryDirectory() as temp:
            manager, _r, root_manager, _c, state, qmg_dir = self._setup(
                temp, pull_fail={self.MAIN,
                                 "/data/local/tmp/acid_flash_bootanim_backup.qmg"})
            with self.assertRaisesRegex(BootAnimationDeviceError, "Zálohu"):
                manager.install_samsung_qmg(
                    "SER123", qmg_dir, state, confirmed=True,
                    typed_confirmation="QMG")
        root_manager.install_module.assert_not_called()

    def test_qmg_refused_on_non_samsung_device(self):
        with tempfile.TemporaryDirectory() as temp:
            manager, _r, root_manager, _c, _s, qmg_dir = self._setup(temp)
            with self.assertRaisesRegex(BootAnimationDeviceError, "Samsung"):
                manager.install_samsung_qmg(
                    "SER123", qmg_dir, make_state(), confirmed=True,
                    typed_confirmation="QMG")
        root_manager.install_module.assert_not_called()


if __name__ == "__main__":
    unittest.main()
