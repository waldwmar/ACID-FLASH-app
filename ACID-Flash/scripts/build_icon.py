"""Generátor ikony ACID FLASH vlastní kresbou (Pillow) + version info."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PIL import Image, ImageDraw  # noqa: E402

from src import __version__  # noqa: E402

SIZES = (16, 24, 32, 48, 64, 128, 256)


def draw_icon(size: int = 256) -> Image.Image:
    """Glitch logo ACID FLASH (schválený návrh č. 4): blesk s RGB posunem."""
    scale = size / 256
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    def box(x0, y0, x1, y1):
        return [x0 * scale, y0 * scale, x1 * scale, y1 * scale]

    draw.rounded_rectangle(box(8, 8, 248, 248), radius=40 * scale,
                           fill=(5, 10, 8, 255), outline=(57, 255, 106, 255),
                           width=max(1, round(6 * scale)))
    bolt = [(150, 30), (82, 142), (122, 142), (100, 226), (178, 108),
            (136, 108)]
    # RGB glitch posun: růžová a tyrkysová kopie pod hlavní zelenou.
    for dx, color in ((-9, (255, 46, 136, 255)), (9, (0, 229, 255, 255))):
        draw.polygon([((x + dx) * scale, y * scale) for x, y in bolt],
                     fill=color)
    draw.polygon([(x * scale, y * scale) for x, y in bolt],
                 fill=(57, 255, 106, 255))
    # Glitch pruhy přes logo
    for y, x0, x1, color in ((70, 30, 120, (255, 46, 136, 200)),
                             (150, 140, 226, (0, 229, 255, 200)),
                             (196, 36, 104, (57, 255, 106, 200))):
        draw.rectangle(box(x0, y, x1, y + 9), fill=color)
    return img


def version_info_text(version: str = __version__) -> str:
    parts = [int(p) for p in version.split(".")[:3]]
    while len(parts) < 3:
        parts.append(0)
    quad = tuple(parts + [0])
    return f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={quad}, prodvers={quad}, mask=0x3f, flags=0x0,
    OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'ACID'),
      StringStruct('FileDescription', 'ACID FLASH - servisni nastroj pro telefony'),
      StringStruct('FileVersion', '{version}'),
      StringStruct('InternalName', 'ACID-Flash'),
      StringStruct('LegalCopyright', 'Copyright (C) 2026 Tomas (waldwmar) and contributors, GPL-3.0-only'),
      StringStruct('OriginalFilename', 'ACID-Flash.exe'),
      StringStruct('ProductName', 'ACID FLASH'),
      StringStruct('ProductVersion', '{version}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])])
"""


def main() -> int:
    assets = ROOT / "assets"
    assets.mkdir(exist_ok=True)
    icon = draw_icon(256)
    icon.save(assets / "acid-flash.png")
    icon.save(assets / "acid-flash.ico",
              sizes=[(s, s) for s in SIZES])
    (assets / "version_info.txt").write_text(
        version_info_text(), encoding="utf-8")
    print(f"Ikona a version info zapsány do {assets}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
