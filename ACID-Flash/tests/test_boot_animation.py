import hashlib
import io
import json
import shutil
import subprocess
import tempfile
import unittest
import wave
import zipfile
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from src.core import boot_animation as ba


def small_params(**overrides):
    values = dict(canvas_width=120, canvas_height=160, fps=10, max_frames=150,
                  intro_frames=10, loop_frames=10, palette_colors=128,
                  target_size_bytes=4 * 1024 * 1024,
                  device_width=240, device_height=320, purpose="media")
    values.update(overrides)
    return ba.IdealParams(**values)


def solid(color, size=(120, 160)):
    return Image.new("RGB", size, color)


class IdealParamsTests(unittest.TestCase):
    def test_low_end_device(self):
        profile = ba.DeviceProfile(720, 1280, ram_gb=3, soc="Unisoc SC9863")
        self.assertEqual(profile.performance_class, "low")
        params = ba.ideal_params(profile)
        self.assertEqual(params.fps, 24)
        self.assertEqual(params.palette_colors, 128)
        self.assertLessEqual(params.canvas_width, 480)
        self.assertEqual(params.canvas_width, params.canvas_height)
        self.assertLessEqual(params.total_frames, params.max_frames)

    def test_high_end_device_fps_capped_at_30(self):
        profile = ba.DeviceProfile(1440, 3120, display_fps=120, ram_gb=16,
                                   soc="Snapdragon 8 Gen 3")
        self.assertEqual(profile.performance_class, "high")
        params = ba.ideal_params(profile)
        self.assertEqual(params.fps, 30)  # never 60/120, see docstring
        self.assertEqual(params.palette_colors, 256)
        self.assertLessEqual(params.max_frames, 150)

    def test_media_purpose_uses_full_resolution_capped(self):
        profile = ba.DeviceProfile(1080, 2400, ram_gb=8, soc="Snapdragon 7")
        params = ba.ideal_params(profile, purpose="media")
        self.assertEqual(params.canvas_size, (1080, 2400))
        self.assertTrue(params.full_resolution)
        low = ba.ideal_params(
            ba.DeviceProfile(1080, 2400, ram_gb=2, soc="Helio A22"),
            purpose="media")
        self.assertEqual(low.canvas_width, 720)
        self.assertFalse(low.full_resolution)

    def test_quality_override_and_display_fps(self):
        profile = ba.DeviceProfile(1080, 2400, display_fps=20, ram_gb=16)
        self.assertEqual(ba.ideal_params(profile).fps, 20)
        low = ba.ideal_params(ba.DeviceProfile(1080, 2400), quality="low")
        self.assertEqual((low.fps, low.palette_colors), (24, 128))
        with self.assertRaises(ValueError):
            ba.ideal_params(profile, quality="ultra")


class DescAndWmSizeTests(unittest.TestCase):
    def test_desc_roundtrip(self):
        desc = ba.BootDesc(720, 720, 30, [
            ba.DescPart("c", 1, 0, "part0", "#000000"),
            ba.DescPart("p", 0, 0, "part1"),
        ])
        text = ba.format_desc(desc)
        self.assertNotIn("\r", text)
        self.assertIn("c 1 0 part0 #000000", text)
        parsed = ba.parse_desc(text)
        self.assertEqual((parsed.width, parsed.height, parsed.fps),
                         (720, 720, 30))
        self.assertEqual([p.type for p in parsed.parts], ["c", "p"])
        self.assertEqual(parsed.parts[0].background, "#000000")

    def test_desc_invalid(self):
        with self.assertRaises(ValueError):
            ba.parse_desc("")
        with self.assertRaises(ValueError):
            ba.parse_desc("hello world\n")

    def test_parse_wm_size(self):
        size = ba.parse_wm_size("Physical size: 1080x2400\n")
        self.assertEqual(tuple(size), (1080, 2400))
        size = ba.parse_wm_size(
            "Physical size: 1080x2400\nOverride size: 720x1600\n")
        self.assertEqual(size.physical, (1080, 2400))
        self.assertEqual(size.override, (720, 1600))
        self.assertEqual((size.width, size.height), (720, 1600))
        profile = ba.DeviceProfile.from_wm_size("Physical size: 720x1280")
        self.assertEqual((profile.width, profile.height), (720, 1280))
        with self.assertRaises(ValueError):
            ba.parse_wm_size("no size here")


class TemplateTests(unittest.TestCase):
    def test_catalogue_has_at_least_ten_templates(self):
        templates = ba.list_templates()
        self.assertGreaterEqual(len(templates), 25)
        ids = {t.id for t in templates}
        for expected in ("acid_flash_logo", "pulse_circle", "spinner_arc",
                         "gradient_wave", "particles", "wave",
                         "progress_bar", "minimal_dot", "ripple_circles",
                         "neon_grid", "xbox", "xbox_360", "xbox_one",
                         "playstation_1", "playstation_2", "playstation_3",
                         "playstation_4", "playstation_5"):
            self.assertIn(expected, ids)
        for template in templates:
            self.assertTrue(template.name)
            self.assertTrue(template.description)
            self.assertIn("green", template.colors)

    def test_render_frames_sizes_and_seamless_loop(self):
        params = small_params(canvas_width=96, canvas_height=96,
                              intro_frames=6, loop_frames=8, purpose="template")
        for template in ba.list_templates():
            intro, loop = ba.render_template_frames(template.id, params)
            self.assertEqual(len(intro), 6, template.id)
            self.assertEqual(len(loop), 8, template.id)
            for frame in intro + loop:
                self.assertEqual(frame.size, (96, 96), template.id)
            # Periodic phase: frame(0) == frame(1) exactly.
            first = ba.render_template_frame(template.id, (96, 96), 0.0)
            wrapped = ba.render_template_frame(template.id, (96, 96), 1.0)
            self.assertEqual(first.tobytes(), wrapped.tobytes(),
                             template.id)

    def test_colour_variants(self):
        for variant in ("green", "teal", "white", "blue", "#ff8800"):
            frame = ba.render_template_frame("pulse_circle", (64, 64), 0.25,
                                             color=variant)
            self.assertEqual(frame.size, (64, 64))
        with self.assertRaises(ValueError):
            ba.render_template_frame("nope", (64, 64), 0.0)


class PackagingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.dir = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def _build(self, **kwargs):
        params = small_params()
        intro = [solid((10 + i * 20, 0, 0)) for i in range(3)]
        loop = [solid((0, 10 + i * 20, 0)) for i in range(4)]
        return ba.build_bootanimation_zip(
            intro, loop, params, self.dir / "bootanimation.zip", **kwargs)

    def test_build_stored_zip_and_validate(self):
        result = self._build()
        self.assertEqual((result.intro_count, result.loop_count), (3, 4))
        with zipfile.ZipFile(result.path) as archive:
            for info in archive.infolist():
                self.assertEqual(info.compress_type, zipfile.ZIP_STORED,
                                 info.filename)
            desc = archive.read("desc.txt").decode()
            self.assertNotIn("\r\n", desc)
            self.assertTrue(desc.startswith("120 160 10\n"))
            self.assertIn("c 1 0 part0 #000000", desc)
            self.assertIn("p 0 0 part1", desc)
            self.assertIn("part0/00000.png", archive.namelist())
            self.assertIn("part1/00003.png", archive.namelist())
        report = ba.validate_bootanimation_zip(result.path)
        self.assertTrue(report.valid, report.errors)
        self.assertTrue(report.stored)
        self.assertEqual(report.part_counts, {"part0": 3, "part1": 4})
        self.assertEqual((report.width, report.height, report.fps),
                         (120, 160, 10))

    def test_validate_rejects_compressed_zip(self):
        path = self.dir / "bad.zip"
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("desc.txt", "120 160 10\np 0 0 part1\n")
            buffer = io.BytesIO()
            solid((0, 0, 0)).save(buffer, format="PNG")
            archive.writestr("part1/00000.png", buffer.getvalue())
        report = ba.validate_bootanimation_zip(path)
        self.assertFalse(report.valid)
        self.assertFalse(report.stored)

    def test_audio_wav_embedded_and_validated(self):
        wav_path = self.dir / "sound.wav"
        with wave.open(str(wav_path), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(8000)
            wav.writeframes(b"\x00\x00" * 800)
        result = self._build(audio_path=wav_path)
        with zipfile.ZipFile(result.path) as archive:
            self.assertIn("audio.wav", archive.namelist())
            info = archive.getinfo("audio.wav")
            self.assertEqual(info.compress_type, zipfile.ZIP_STORED)
        report = ba.validate_bootanimation_zip(result.path)
        self.assertTrue(report.valid, report.errors)
        self.assertTrue(any("audio.wav" in w for w in report.warnings))
        fake = self.dir / "fake.wav"
        fake.write_bytes(b"not a wav")
        with self.assertRaises(ValueError):
            self._build(audio_path=fake)

    def test_magisk_module_structure_and_mapping(self):
        built = self._build()
        module = ba.build_magisk_module(built.path, self.dir / "module.zip")
        self.assertEqual(module.module_path,
                         "system/media/bootanimation.zip")
        with zipfile.ZipFile(module.path) as archive:
            names = archive.namelist()
            self.assertIn("module.prop", names)
            self.assertIn("customize.sh", names)
            self.assertIn("system/media/bootanimation.zip", names)
            prop = archive.read("module.prop").decode()
            self.assertIn("id=acid_flash_bootanim", prop)
            customize = archive.read("customize.sh").decode()
            self.assertIn("set_perm", customize)
            self.assertIn("0644", customize)
            inner = archive.read("system/media/bootanimation.zip")
        inner_path = self.dir / "inner.zip"
        inner_path.write_bytes(inner)
        self.assertTrue(ba.validate_bootanimation_zip(inner_path).valid)
        self.assertEqual(
            ba.magisk_module_path("/product/media/bootanimation.zip"),
            "system/product/media/bootanimation.zip")
        self.assertEqual(
            ba.magisk_module_path("/oem/media/bootanimation.zip"),
            "system/oem/media/bootanimation.zip")
        with self.assertRaises(ValueError):
            ba.magisk_module_path("/my_product/media/bootanimation.zip")

    def test_xiaomi_mtz_structure(self):
        built = self._build()
        mtz = ba.build_xiaomi_mtz(built.path, self.dir / "theme.mtz",
                                  title="Test <animace>")
        self.assertTrue(mtz.experimental)
        with zipfile.ZipFile(mtz.path) as archive:
            self.assertIn("description.xml", archive.namelist())
            self.assertIn("bootanimation.zip", archive.namelist())
            xml = archive.read("description.xml").decode()
            self.assertIn("Test &lt;animace&gt;", xml)
            self.assertIn("<author>ACID FLASH</author>", xml)


class MediaConversionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.dir = Path(self.temp.name)
        self.params = small_params()

    def tearDown(self):
        self.temp.cleanup()

    def _animated_sample(self, name, fmt):
        frames = [solid((i * 40, 100, 50), (80, 80)) for i in range(5)]
        path = self.dir / name
        frames[0].save(path, format=fmt, save_all=True,
                       append_images=frames[1:], duration=100, loop=0)
        return path

    def test_still_image_analyze_and_convert(self):
        path = self.dir / "photo.jpg"
        solid((200, 30, 30), (200, 100)).save(path)
        info = ba.analyze_media(path)
        self.assertEqual(info.kind, "image")
        self.assertEqual((info.width, info.height), (200, 100))
        converted = ba.convert_media(path, self.params)
        self.assertEqual(len(converted.intro_frames), 10)
        self.assertEqual(len(converted.loop_frames), 10)
        self.assertEqual(len(converted), 20)
        for frame in converted:
            self.assertEqual(frame.size, (120, 160))

    def test_gif_analyze_and_convert_looping(self):
        path = self._animated_sample("anim.gif", "GIF")
        info = ba.analyze_media(path)
        self.assertEqual(info.kind, "gif")
        self.assertEqual(info.frame_count, 5)
        self.assertTrue(info.loops)
        self.assertAlmostEqual(info.duration_s, 0.5, places=2)
        converted = ba.convert_media(path, self.params)
        self.assertTrue(converted.intro_frames)
        self.assertTrue(converted.loop_frames)
        self.assertLessEqual(len(converted), self.params.max_frames)
        for frame in converted:
            self.assertEqual(frame.size, (120, 160))

    def test_animated_webp_and_apng(self):
        for name, fmt, kind in (("anim.webp", "WEBP", "webp"),
                                ("anim.png", "PNG", "apng")):
            with self.subTest(kind=kind):
                path = self._animated_sample(name, fmt)
                info = ba.analyze_media(path)
                self.assertEqual(info.kind, kind)
                self.assertGreater(info.frame_count, 1)
                converted = ba.convert_media(path, self.params)
                self.assertTrue(converted.loop_frames)
                self.assertEqual(converted.loop_frames[0].size, (120, 160))

    def test_unknown_and_missing_file(self):
        path = self.dir / "data.bin"
        path.write_bytes(b"\x00\x01\x02\x03" * 10)
        self.assertEqual(ba.analyze_media(path).kind, "unknown")
        with self.assertRaises(ValueError):
            ba.convert_media(path, self.params)
        with self.assertRaises(FileNotFoundError):
            ba.analyze_media(self.dir / "missing.png")

    @unittest.skipUnless(ba.find_ffmpeg(), "ffmpeg není v PATH")
    def test_video_analyze_and_convert(self):
        path = self.dir / "clip.mp4"
        subprocess.run(
            [ba.find_ffmpeg(), "-hide_banner", "-loglevel", "error",
             "-f", "lavfi", "-i", "testsrc=size=160x120:rate=10:duration=1",
             "-pix_fmt", "yuv420p", str(path)],
            check=True, timeout=120)
        info = ba.analyze_media(path)
        self.assertEqual(info.kind, "video")
        self.assertEqual((info.width, info.height), (160, 120))
        self.assertGreater(info.duration_s, 0.5)
        converted = ba.convert_media(path, self.params)
        self.assertTrue(converted.intro_frames)
        self.assertEqual(len(converted.loop_frames), 10)
        for frame in converted:
            self.assertEqual(frame.size, (120, 160))


class FfmpegTests(unittest.TestCase):
    def test_ensure_without_confirmation_downloads_nothing(self):
        with patch.object(ba, "find_ffmpeg", return_value=None), \
                patch.object(ba.urllib.request, "urlopen") as urlopen:
            status = ba.ensure_ffmpeg(confirmed=False)
        urlopen.assert_not_called()
        self.assertFalse(status.available)
        self.assertTrue(status.needs_confirmation)
        self.assertIsNotNone(status.download_info)
        self.assertIn("ffmpeg", status.download_info.url)
        self.assertEqual(status.download_info.size_mb, 85)
        self.assertEqual(status.download_info.license, "LGPL-3.0")

    def test_ensure_returns_existing_ffmpeg(self):
        with patch.object(ba, "find_ffmpeg", return_value="/usr/bin/ffmpeg"), \
                patch.object(ba, "find_ffprobe", return_value="/usr/bin/ffprobe"):
            status = ba.ensure_ffmpeg()
        self.assertTrue(status.available)
        self.assertFalse(status.needs_confirmation)

    def test_safe_extract_rejects_traversal_and_keeps_only_bin(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive_path = Path(tmp) / "ffmpeg.zip"
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr("ffmpeg/bin/ffmpeg.exe", b"exe")
                archive.writestr("ffmpeg/bin/avcodec-61.dll", b"dll")
                archive.writestr("ffmpeg/doc/readme.txt", b"doc")
                archive.writestr("../evil.exe", b"evil")
            dest = Path(tmp) / "cache"
            with self.assertRaises(ValueError):
                ba._safe_extract_ffmpeg(archive_path, dest)


class QmgTests(unittest.TestCase):
    def test_qmg_requires_confirmation_and_warns(self):
        params = small_params()
        frames = [solid((0, 0, 0))]
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(PermissionError) as ctx:
                ba.build_samsung_qmg(frames, frames, params, tmp)
            self.assertIn("bootloop", str(ctx.exception))
            self.assertIn("není ověřený", str(ctx.exception).lower())
            with self.assertRaises(ba.SamsungQmgUnsupportedError):
                ba.build_samsung_qmg(frames, frames, params, tmp,
                                     confirmed=True)
            self.assertFalse((Path(tmp) / "bootsamsung.qmg").exists())

    def test_theme_designer_frame_export(self):
        params = small_params()
        with tempfile.TemporaryDirectory() as tmp:
            result = ba.export_samsung_theme_designer_frames(
                [solid((10, 0, 0))], [solid((0, 10, 0))], params, tmp)
            self.assertFalse(result["verified"])
            self.assertIn("bootloop", result["warning"])
            self.assertTrue((Path(result["bootsamsung"])
                             / "00000.png").is_file())
            self.assertTrue((Path(result["bootsamsungloop"])
                             / "00000.png").is_file())
            with Image.open(Path(result["bootsamsung"]) / "00000.png") as img:
                self.assertEqual(img.size, (240, 320))  # full device size
            self.assertTrue(Path(result["readme"]).is_file())


class DefaultAnimationsTests(unittest.TestCase):
    def test_manifest_matches_bundled_files(self):
        animations = ba.list_default_animations()
        self.assertGreaterEqual(len(animations), 10)
        manifest = json.loads(
            ba.BOOT_ANIMATIONS_MANIFEST.read_text(encoding="utf-8"))
        self.assertEqual(len(manifest["animations"]), len(animations))
        for animation in animations:
            with self.subTest(id=animation.id):
                self.assertTrue(animation.path.is_file())
                self.assertTrue(animation.preview_path.is_file())
                data = animation.path.read_bytes()
                self.assertEqual(len(data), animation.size_bytes)
                self.assertEqual(hashlib.sha256(data).hexdigest(),
                                 animation.sha256)
                report = ba.validate_bootanimation_zip(animation.path)
                self.assertTrue(report.valid, report.errors)
                self.assertTrue(report.stored)
                self.assertEqual((report.width, report.height),
                                 (animation.width, animation.height))
                self.assertEqual(report.fps, animation.fps)
                loaded = ba.load_default_animation(animation.id)
                self.assertEqual(loaded.path, animation.path)

    def test_adapt_to_other_resolution_and_exact_match(self):
        default = ba.list_default_animations()[0]
        with tempfile.TemporaryDirectory() as tmp:
            profile = ba.DeviceProfile(720, 1280, ram_gb=3, soc="Unisoc")
            adapted = ba.adapt_default_animation(
                default.id, profile, Path(tmp) / "adapted.zip")
            report = ba.validate_bootanimation_zip(adapted.path)
            self.assertTrue(report.valid, report.errors)
            self.assertNotEqual((report.width, report.height),
                                (default.width, default.height))
            self.assertEqual(report.fps, 24)
            exact_params = ba.IdealParams(
                default.width, default.height, default.fps, 150,
                default.intro_frames, default.loop_frames, 128, 0)
            copied = ba.adapt_default_animation(
                default, exact_params, Path(tmp) / "copied.zip")
            self.assertEqual(Path(copied.path).read_bytes(),
                             default.path.read_bytes())


class LibraryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.dir = Path(self.temp.name)
        self.library = ba.AnimationLibrary(self.dir / "library")
        params = small_params()
        self.built = ba.build_bootanimation_zip(
            [solid((10, 0, 0))], [solid((0, 10, 0))], params,
            self.dir / "bootanimation.zip")

    def tearDown(self):
        self.temp.cleanup()

    def test_save_list_get_delete(self):
        entry = self.library.save("Moje animace", self.built.path,
                                  description="Test")
        self.assertEqual(entry.id, "moje-animace")
        self.assertTrue(Path(entry.path).is_file())
        self.assertTrue(Path(entry.preview_path).is_file())
        self.assertEqual([e.id for e in self.library.list()], [entry.id])
        self.assertEqual(self.library.get(entry.id).name, "Moje animace")
        self.library.delete(entry.id)
        self.assertEqual(self.library.list(), [])
        with self.assertRaises(ValueError):
            self.library.get(entry.id)

    def test_import_zip_validates(self):
        entry = self.library.import_zip(self.built.path, name="Import")
        self.assertEqual(entry.name, "Import")
        bad = self.dir / "bad.zip"
        bad.write_bytes(b"not a zip")
        with self.assertRaises(ValueError):
            self.library.import_zip(bad)

    def test_import_media_and_default(self):
        image = self.dir / "photo.png"
        solid((30, 200, 30), (200, 200)).save(image)
        profile = ba.DeviceProfile(720, 1280, ram_gb=4)
        entry = self.library.import_media(image, profile, name="Z fotky")
        self.assertTrue(ba.validate_bootanimation_zip(entry.path).valid)
        default_entry = self.library.import_default(
            ba.list_default_animations()[0].id, profile)
        self.assertTrue(ba.validate_bootanimation_zip(
            default_entry.path).valid)

    def test_list_all_merges_defaults_readonly(self):
        self.library.save("Uživatelská", self.built.path)
        entries = self.library.list_all()
        defaults = [e for e in entries if e.source == "default"]
        users = [e for e in entries if e.source == "user"]
        self.assertGreaterEqual(len(defaults), 10)
        self.assertTrue(all(e.readonly for e in defaults))
        self.assertEqual(len(users), 1)
        with self.assertRaises(PermissionError):
            self.library.delete(defaults[0].id)

    def test_export_formats(self):
        entry = self.library.save("Export", self.built.path)
        exported = self.library.export(entry.id, self.dir / "out.zip", "zip")
        self.assertTrue(ba.validate_bootanimation_zip(exported.path).valid)
        mtz = self.library.export(entry.id, self.dir / "out.mtz", "mtz")
        with zipfile.ZipFile(mtz.path) as archive:
            self.assertIn("bootanimation.zip", archive.namelist())
        module = self.library.export(entry.id, self.dir / "mod.zip", "magisk",
                                     target_path="/product/media/bootanimation.zip")
        self.assertEqual(module.module_path,
                         "system/product/media/bootanimation.zip")
        with self.assertRaises(ValueError):
            self.library.export(entry.id, self.dir / "x.bin", "bin")


class PreviewAndEstimateTests(unittest.TestCase):
    def test_preview_from_template_and_frames(self):
        previews = ba.render_preview_frames("spinner_arc", (90, 90))
        self.assertTrue(previews)
        self.assertLessEqual(len(previews), 30)
        for frame in previews:
            self.assertLessEqual(frame.width, 90)
            self.assertLessEqual(frame.height, 90)
        frames = [solid((i * 10, 0, 0), (200, 100)) for i in range(40)]
        previews = ba.render_preview_frames(frames, (50, 50), max_frames=10)
        self.assertEqual(len(previews), 10)
        self.assertEqual(previews[0].size, (50, 25))

    def test_estimate_size(self):
        params = small_params()
        heuristic = ba.estimate_size(params)
        self.assertGreater(heuristic, 0)
        frames = [solid((100, 100, 100)) for _ in range(5)]
        measured = ba.estimate_size(params, frames)
        self.assertGreater(measured, 0)


if __name__ == "__main__":
    unittest.main()
