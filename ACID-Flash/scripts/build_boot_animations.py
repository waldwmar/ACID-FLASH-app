"""Generate the bundled default boot animations.

Writes ready-made animations into ``src/core/data/boot_animations/``:
for every template a validated ``<id>.zip`` (bootanimation.zip format,
720x720 canvas, 30 fps, STORED entries, shared 128-colour palette),
an animated ``<id>_preview.gif`` and a ``manifest.json`` catalogue
(id, Czech name/description, file, preview, colours, dimensions, fps,
frame counts, size, SHA-256).

The data is committed to the repository so the gallery works fully
offline in the phone/PC app with no generation at runtime; rerun this
script whenever templates change:

    python scripts/build_boot_animations.py [--out DIR]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.core import boot_animation as ba  # noqa: E402

CANVAS = 720
FPS = 30
INTRO_FRAMES = 15   # 0.5 s fade-in
LOOP_FRAMES = 45    # 1.5 s seamless loop
PALETTE_COLORS = 128

# Colour variant per template so the gallery is not monochrome.
TEMPLATE_COLORS = {
    "acid_flash_logo": "green",
    "pulse_circle": "teal",
    "spinner_arc": "green",
    "gradient_wave": "teal",
    "particles": "white",
    "wave": "blue",
    "progress_bar": "green",
    "minimal_dot": "white",
    "ripple_circles": "teal",
    "neon_grid": "green",
    "equalizer": "blue",
    "orbit_dots": "teal",
    "matrix_rain": "green",
    "pentagram": "red",
    "occult_sigil": "red",
    "scorpion_harpoon": "yellow",
    "apple_style": "white",
    "xbox": "green",
    "xbox_360": "green",
    "xbox_one": "green",
    "playstation_1": "white",
    "playstation_2": "blue",
    "playstation_3": "white",
    "playstation_4": "white",
    "playstation_5": "white",
}


def build(out_dir: Path) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    params = ba.IdealParams(
        canvas_width=CANVAS, canvas_height=CANVAS, fps=FPS,
        max_frames=150, intro_frames=INTRO_FRAMES, loop_frames=LOOP_FRAMES,
        palette_colors=PALETTE_COLORS, target_size_bytes=2 * 1024 * 1024,
        background=ba.DEFAULT_BACKGROUND, purpose="template")
    animations = []
    total_bytes = 0
    for template in ba.list_templates():
        color = TEMPLATE_COLORS.get(template.id, template.default_color)
        intro, loop = ba.render_template_frames(template.id, params, color)
        zip_name = f"{template.id}.zip"
        result = ba.build_bootanimation_zip(intro, loop, params,
                                            out_dir / zip_name)
        report = ba.validate_bootanimation_zip(result.path)
        if not report.valid:
            raise RuntimeError(
                f"{template.id}: vygenerovaná animace neprošla validací: "
                + "; ".join(report.errors))
        preview_name = f"{template.id}_preview.gif"
        previews = ba.render_preview_frames(loop, (240, 240), max_frames=15)
        previews[0].save(out_dir / preview_name, save_all=True,
                         append_images=previews[1:],
                         duration=round(1000 / FPS * (LOOP_FRAMES / 15)),
                         loop=0, optimize=True)
        digest = hashlib.sha256(Path(result.path).read_bytes()).hexdigest()
        animations.append({
            "id": template.id,
            "name": template.name,
            "description": template.description,
            "file": zip_name,
            "preview": preview_name,
            "colors": [color, ba.COLOR_VARIANTS[color][1]],
            "width": CANVAS,
            "height": CANVAS,
            "fps": FPS,
            "intro_frames": len(intro),
            "loop_frames": len(loop),
            "size_bytes": result.size_bytes,
            "sha256": digest,
        })
        total_bytes += result.size_bytes + (out_dir / preview_name).stat().st_size
        print(f"{template.id:20s} {result.size_bytes / 1024:7.0f} KB  "
              f"preview {(out_dir / preview_name).stat().st_size / 1024:5.0f} KB")
    manifest = {
        "version": 1,
        "generated_by": "scripts/build_boot_animations.py",
        "canvas": [CANVAS, CANVAS],
        "fps": FPS,
        "animations": animations,
    }
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    print(f"Celkem {len(animations)} animací, "
          f"{total_bytes / 1048576:.2f} MB včetně náhledů -> {out_dir}")
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ba.BOOT_ANIMATIONS_DIR,
                        help="Cílový adresář (výchozí src/core/data/boot_animations)")
    args = parser.parse_args()
    build(args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
