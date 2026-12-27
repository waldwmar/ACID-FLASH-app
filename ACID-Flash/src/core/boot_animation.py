"""Core logic for the boot-animation branch of ACID FLASH.

This module is UI-free. It knows how to

* derive ideal boot-animation parameters from a device profile
  (:class:`DeviceProfile` -> :func:`ideal_params`),
* render a gallery of ready-made animated templates (periodic phase
  functions, fade-in intro + seamless loop),
* analyse and convert a user's own media file of (almost) any format
  (still image, GIF, animated WebP, APNG via Pillow; video via ffmpeg),
* obtain ffmpeg on demand (online, only after explicit confirmation),
* pack a standards-compliant ``bootanimation.zip`` (``desc.txt`` + PNG
  frames in a ZIP with STORED entries and a shared palette), validate an
  existing one, and export it as a Magisk module or a Xiaomi ``.mtz``
  theme package.

Android boot-animation format recap: ``bootanimation.zip`` contains
``desc.txt`` (first line ``width height fps``, then one line per part:
``c 1 0 part0 #RRGGBB`` plays once, ``p 0 0 part1`` loops until boot
finishes) and frame folders ``part0/00000.png`` ... The ZIP entries must
be STORED (uncompressed) because the boot animation player mmaps them
directly. If the canvas is smaller than the display, Android centres it
and fills the rest with the background colour from ``desc.txt`` -- that
is why logo/template animations use a small centred canvas: far fewer
pixels to decode during boot, much smaller file, same visual result.

FPS choice: 30 fps is the sweet spot for boot animations. The player
decodes PNG frames on the CPU while the system is busy booting, so
60 fps mostly buys dropped frames and a file twice as large; 30 fps
already looks smooth for logos/spinners. Low-end devices get 24 fps
(cinema rate, still smooth, 20 % less decode work). Even high-end
devices stay at 30 fps for the same reason -- consistency beats a
higher number that the boot-time decoder cannot sustain.

ffmpeg choice: video conversion needs ffmpeg, which is far too large to
bundle (a static Windows build is ~181 MB). The shared LGPL build from
FFmpeg-Builds is ~85 MB, so it is downloaded online only after the user
explicitly confirms -- the same pattern ACID FLASH already uses for
drivers. It is never bundled with the application. See
:func:`ensure_ffmpeg`.
"""
from __future__ import annotations

import hashlib
import io
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import urllib.request
import wave
from datetime import datetime, timezone
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Optional, Sequence
from xml.sax.saxutils import escape as xml_escape

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

# --------------------------------------------------------------------------
# Constants
# --------------------------------------------------------------------------

ACCENT = "#9be564"    # ACID FLASH lime (matches the UI theme)
ACCENT2 = "#41c7b9"   # ACID FLASH teal
DEFAULT_BACKGROUND = "#000000"

#: Colour variants offered for every template: id -> (Czech name, hex).
COLOR_VARIANTS: dict[str, tuple[str, str]] = {
    "green": ("Zelená ACID", ACCENT),
    "teal": ("Tyrkysová", ACCENT2),
    "white": ("Bílá", "#f2f5f7"),
    "blue": ("Modrá", "#4da3ff"),
    "red": ("Rudá", "#e63946"),
    "yellow": ("Žlutá", "#ffc61a"),
}

ProgressCb = Optional[Callable[[float, str], None]]
"""Progress callback signature: ``cb(fraction_0_to_1, message)``."""


def _progress(cb: ProgressCb, fraction: float, message: str) -> None:
    if cb is not None:
        try:
            cb(max(0.0, min(1.0, fraction)), message)
        except Exception:
            pass  # a broken UI callback must never break conversion


# --------------------------------------------------------------------------
# Colour helpers
# --------------------------------------------------------------------------

def hex_to_rgb(value: str) -> tuple[int, int, int]:
    text = value.strip().lstrip("#")
    if len(text) == 3:
        text = "".join(ch * 2 for ch in text)
    if len(text) != 6:
        raise ValueError(f"Neplatná barva: {value!r}")
    return (int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16))


def rgb_to_hex(rgb: Sequence[int]) -> str:
    return "#{:02x}{:02x}{:02x}".format(*(max(0, min(255, int(c))) for c in rgb[:3]))


def _mix(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, t))
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))  # type: ignore[return-value]


def _resolve_color(color: str | None, default: str = ACCENT) -> tuple[int, int, int]:
    if not color:
        return hex_to_rgb(default)
    if color in COLOR_VARIANTS:
        return hex_to_rgb(COLOR_VARIANTS[color][1])
    return hex_to_rgb(color)


# --------------------------------------------------------------------------
# Device profile and ideal parameters
# --------------------------------------------------------------------------

_HIGH_SOC = (
    "snapdragon 8", "snapdragon8", "sm8", "dimensity 9", "dimensity9",
    "exynos 2", "exynos2", "tensor g3", "tensor g4", "tensor g5",
    "apple a1", "apple a2", "kirin 9", "kirin9",
)
_LOW_SOC = (
    "unisoc", "spreadtrum", "helio a", "helio p2", "helio p3", "helio g3",
    "helio g25", "helio g35", "snapdragon 4", "snapdragon 2", "sm4",
    "exynos 850", "exynos 961", "mt676", "mt673", "sc9863", "ums512",
)
_MID_SOC = (
    "snapdragon 6", "snapdragon 7", "sm6", "sm7", "dimensity 6",
    "dimensity 7", "dimensity 8", "helio g8", "helio g9", "helio g99",
    "exynos 1", "tensor g", "kirin 8",
)


def classify_performance(ram_gb: float | None = None, soc: str = "") -> str:
    """Return ``'low'`` / ``'mid'`` / ``'high'`` from RAM and SoC heuristics.

    The SoC name (when known) dominates; RAM breaks ties. Unknown devices
    land in ``'mid'`` -- the safe default that works everywhere.
    """
    name = (soc or "").strip().lower()
    score = 0
    if name:
        if any(key in name for key in _HIGH_SOC):
            score += 2
        elif any(key in name for key in _LOW_SOC):
            score -= 2
        elif any(key in name for key in _MID_SOC):
            score += 0
    if ram_gb:
        if ram_gb <= 4:
            score -= 2
        elif ram_gb <= 6:
            score -= 1
        elif ram_gb >= 12:
            score += 2
        elif ram_gb >= 8:
            score += 1
    if score <= -2:
        return "low"
    if score >= 2:
        return "high"
    return "mid"


@dataclass
class DeviceProfile:
    """What the UI knows about the target device (all but size optional)."""

    width: int
    height: int
    display_fps: int | None = None
    ram_gb: float | None = None
    soc: str = ""
    manufacturer: str = ""
    model: str = ""

    def __post_init__(self) -> None:
        if self.width <= 0 or self.height <= 0:
            raise ValueError("Rozlišení zařízení musí být kladné.")

    @property
    def performance_class(self) -> str:
        return classify_performance(self.ram_gb, self.soc)

    @property
    def aspect(self) -> float:
        return self.width / self.height

    @classmethod
    def from_wm_size(cls, text: str, **kwargs) -> "DeviceProfile":
        """Build a profile from ``adb shell wm size`` output."""
        size = parse_wm_size(text)
        return cls(width=size.width, height=size.height, **kwargs)


@dataclass
class IdealParams:
    """Everything needed to render and pack one boot animation."""

    canvas_width: int
    canvas_height: int
    fps: int
    max_frames: int
    intro_frames: int
    loop_frames: int
    palette_colors: int
    target_size_bytes: int
    background: str = DEFAULT_BACKGROUND
    full_resolution: bool = False
    quality: str = "auto"
    performance_class: str = "mid"
    device_width: int = 0
    device_height: int = 0
    purpose: str = "template"  # 'template' | 'media'

    @property
    def canvas_size(self) -> tuple[int, int]:
        return (self.canvas_width, self.canvas_height)

    @property
    def total_frames(self) -> int:
        return self.intro_frames + self.loop_frames

    @property
    def intro_seconds(self) -> float:
        return self.intro_frames / self.fps

    @property
    def loop_seconds(self) -> float:
        return self.loop_frames / self.fps


def _even(value: float) -> int:
    return max(2, int(round(value / 2.0)) * 2)


def ideal_params(
    profile: DeviceProfile,
    quality: str = "auto",
    purpose: str = "template",
) -> IdealParams:
    """Pick ideal parameters for *profile*; the user sets nothing.

    ``quality``: ``'auto'`` (from the performance class), ``'low'``,
    ``'balanced'`` or ``'high'``. ``purpose``: ``'template'`` renders on a
    small centred square canvas (logo/spinner -- Android centres it and
    fills the rest with the background colour), ``'media'`` uses (nearly)
    the full display resolution for the user's own photo/video, capped
    by performance class so boot-time PNG decoding stays cheap.

    FPS is capped at 30 even on high-end devices -- see the module
    docstring. Total frames stay around 150 at most.
    """
    quality = (quality or "auto").lower()
    if quality not in ("auto", "low", "balanced", "high"):
        raise ValueError(f"Neznámá kvalita: {quality!r}")
    if purpose not in ("template", "media"):
        raise ValueError(f"Neznámý účel: {purpose!r}")
    perf = profile.performance_class
    tier = {"low": "low", "balanced": "mid", "high": "high"}.get(quality, perf)

    fps = 24 if tier == "low" else 30
    if profile.display_fps and profile.display_fps < fps:
        fps = max(12, int(profile.display_fps))
    palette = 128 if tier == "low" else 256
    max_frames = 120 if tier == "low" else 150
    intro_frames = fps * 2
    loop_frames = fps * 2

    short_side = min(profile.width, profile.height)
    if purpose == "template":
        cap = {"low": 480, "mid": 640, "high": 720}[tier]
        side = _even(min(short_side * 0.62, cap))
        canvas_w = canvas_h = side
        full = False
        target_mb = {"low": 2, "mid": 3, "high": 4}[tier]
    else:
        cap_w = {"low": 720, "mid": 1080, "high": 1440}[tier]
        scale = min(1.0, cap_w / profile.width)
        canvas_w = _even(profile.width * scale)
        canvas_h = _even(profile.height * scale)
        full = scale >= 1.0
        target_mb = {"low": 6, "mid": 10, "high": 15}[tier]

    return IdealParams(
        canvas_width=canvas_w,
        canvas_height=canvas_h,
        fps=fps,
        max_frames=max_frames,
        intro_frames=intro_frames,
        loop_frames=loop_frames,
        palette_colors=palette,
        target_size_bytes=target_mb * 1024 * 1024,
        background=DEFAULT_BACKGROUND,
        full_resolution=full,
        quality=quality,
        performance_class=perf,
        device_width=profile.width,
        device_height=profile.height,
        purpose=purpose,
    )


# --------------------------------------------------------------------------
# Template gallery
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class TemplateInfo:
    id: str
    name: str          # Czech display name
    description: str   # Czech description
    colors: tuple[str, ...] = tuple(COLOR_VARIANTS)  # colour variant ids
    default_color: str = "green"


TEMPLATES: tuple[TemplateInfo, ...] = (
    TemplateInfo("acid_flash_logo", "Logo ACID FLASH",
                 "Nápis ACID FLASH s animovaným podtržením a jemnou září."),
    TemplateInfo("pulse_circle", "Pulzující kruh",
                 "Kruh, který klidně dýchá a pulzuje."),
    TemplateInfo("spinner_arc", "Rotující oblouk",
                 "Klasický načítací spinner z rotujícího oblouku."),
    TemplateInfo("gradient_wave", "Gradientní vlna",
                 "Barevná vlna přelévající se přes obrazovku."),
    TemplateInfo("particles", "Částice",
                 "Stoupající světelné částice jako jiskry."),
    TemplateInfo("wave", "Vlna",
                 "Sinusová vlna kreslená světelnou čarou."),
    TemplateInfo("progress_bar", "Progress bar",
                 "Pruh, který se plní a pak plynule zmizí."),
    TemplateInfo("minimal_dot", "Minimalistický bod",
                 "Jediný bod, který se rozsvěcí a zhasíná."),
    TemplateInfo("ripple_circles", "Kruhy na vodě",
                 "Rozšiřující se kruhy jako vlnky na hladině."),
    TemplateInfo("neon_grid", "Neonová mřížka",
                 "Retro neonová mřížka posouvající se do dálky."),
    TemplateInfo("equalizer", "Ekvalizér",
                 "Sloupce ekvalizéru tančící v rytmu."),
    TemplateInfo("orbit_dots", "Obíhající body",
                 "Body obíhající kolem středu jako elektrony."),
    TemplateInfo("matrix_rain", "Matrix rain",
                 "Padající zelené znaky v několika vrstvách hloubky, "
                 "jasné hlavy a slábnoucí stopy."),
    TemplateInfo("pentagram", "Pentagram",
                 "Obrácený pentagram v kruhu, který obkresluje "
                 "světelná stopa.", default_color="red"),
    TemplateInfo("occult_sigil", "Temný sigil",
                 "Kozlí hlava v kruhu se svícemi a rudou září.",
                 default_color="red"),
    TemplateInfo("scorpion_harpoon", "Scorpion: Get over here!",
                 "Ninja silueta vrhá řetěz s harpunou přes obrazovku. "
                 "Vlastní kresba, žádné herní assety.",
                 default_color="yellow"),
    TemplateInfo("apple_style", "Jablko (styl Apple)",
                 "Minimalistické bílé jablko na černém pozadí. "
                 "Neoficiální animace ve stylu, ne oficiální Apple asset.",
                 default_color="white"),
    TemplateInfo("xbox", "Xbox (inspirováno konzolí)",
                 "Zelené X se září a nápisem XBOX. Neoficiální animace "
                 "inspirovaná konzolí, vlastní kresba, ne oficiální asset "
                 "Microsoftu."),
    TemplateInfo("xbox_360", "Xbox 360 (inspirováno konzolí)",
                 "Tekutý zelený kruh na světlém pozadí s nápisem Xbox 360. "
                 "Neoficiální animace inspirovaná konzolí, vlastní kresba, "
                 "ne oficiální asset Microsoftu."),
    TemplateInfo("xbox_one", "Xbox One (inspirováno konzolí)",
                 "Minimalistické zelené X a nápis Xbox One na černém. "
                 "Neoficiální animace inspirovaná konzolí, vlastní kresba, "
                 "ne oficiální asset Microsoftu."),
    TemplateInfo("playstation_1", "PlayStation 1 (inspirováno konzolí)",
                 "Barevné logo z vlastních tvarů a nápis PlayStation na "
                 "černém. Neoficiální animace inspirovaná konzolí, ne "
                 "oficiální asset Sony.", default_color="white"),
    TemplateInfo("playstation_2", "PlayStation 2 (inspirováno konzolí)",
                 "Modré věže a světlo nad nimi s nápisem PlayStation 2. "
                 "Neoficiální animace inspirovaná konzolí, vlastní kresba, "
                 "ne oficiální asset Sony.", default_color="blue"),
    TemplateInfo("playstation_3", "PlayStation 3 (inspirováno konzolí)",
                 "Stříbrná vlna přes černou obrazovku a nápis "
                 "PlayStation 3. Neoficiální animace inspirovaná konzolí, "
                 "vlastní kresba, ne oficiální asset Sony.",
                 default_color="white"),
    TemplateInfo("playstation_4", "PlayStation 4 (inspirováno konzolí)",
                 "Bílé logo a tvary △○×□ na tmavě modrém pozadí. "
                 "Neoficiální animace inspirovaná konzolí, vlastní kresba, "
                 "ne oficiální asset Sony.", default_color="white"),
    TemplateInfo("playstation_5", "PlayStation 5 (inspirováno konzolí)",
                 "Minimalistické bílé logo, tvary △○×□ a nápis PS5 na "
                 "černém. Neoficiální animace inspirovaná konzolí, vlastní "
                 "kresba, ne oficiální asset Sony.", default_color="white"),
)


def list_templates() -> list[TemplateInfo]:
    return list(TEMPLATES)


def get_template(template_id: str) -> TemplateInfo:
    for template in TEMPLATES:
        if template.id == template_id:
            return template
    raise ValueError(f"Neznámá šablona: {template_id!r}")


def _load_font(size: int):
    """Best available Pillow font; no bundled font file.

    Pillow >= 10.1 can scale its built-in font via ``load_default(size=)``
    (a real TrueType face); older versions fall back to the tiny bitmap
    font, which is ugly but functional.
    """
    try:
        return ImageFont.load_default(size=max(8, int(size)))
    except TypeError:
        return ImageFont.load_default()


def _fit_font(draw: ImageDraw.ImageDraw, text: str, max_width: float,
              start_size: int):
    size = start_size
    while size > 10:
        font = _load_font(size)
        box = draw.textbbox((0, 0), text, font=font)
        if box[2] - box[0] <= max_width:
            return font, box
        size = int(size * 0.9)
    font = _load_font(size)
    return font, draw.textbbox((0, 0), text, font=font)


# Each draw function receives a supersampled canvas and a phase in [0, 1).
# Everything must be a periodic function of the phase so that the loop is
# seamless: frame(phase=0) == frame(phase=1).

def _draw_logo(img, d, w, h, phase, color, bg):
    u = min(w, h)
    cx, cy = w / 2, h / 2
    text = "ACID FLASH"
    font, box = _fit_font(d, text, w * 0.84, int(u * 0.16))
    tw, th = box[2] - box[0], box[3] - box[1]
    x, y = cx - tw / 2 - box[0], cy - th / 2 - box[1]
    glow = 0.5 + 0.5 * math.sin(2 * math.pi * phase)
    # Soft glow: blurred copy of the text underneath.
    glow_img = Image.new("RGB", (w, h), bg)
    gd = ImageDraw.Draw(glow_img)
    gd.text((x, y), text, font=font, fill=_mix(bg, color, 0.35 + 0.45 * glow))
    glow_img = glow_img.filter(ImageFilter.GaussianBlur(radius=max(2, u * 0.02)))
    img.paste(Image.blend(img, glow_img, 0.85), (0, 0))
    d = ImageDraw.Draw(img)
    d.text((x, y), text, font=font, fill=_mix(color, (255, 255, 255), 0.25))
    # Underline sweeps in during the first half, holds, fades at the end
    # so phase 1 matches phase 0.
    grow = min(1.0, phase / 0.45) if phase < 0.8 else 1.0
    grow = grow * grow * (3 - 2 * grow)  # smoothstep
    fade = 1.0 if phase < 0.85 else max(0.0, 1.0 - (phase - 0.85) / 0.15)
    line_w = tw * grow
    ly = cy + th / 2 + u * 0.055
    d.line([(cx - line_w / 2, ly), (cx + line_w / 2, ly)],
           fill=_mix(bg, color, fade), width=max(2, int(u * 0.012)))
    dot_r = u * 0.012 * (0.7 + 0.3 * glow)
    d.ellipse([cx - dot_r, ly + u * 0.05 - dot_r, cx + dot_r, ly + u * 0.05 + dot_r],
              fill=_mix(bg, color, 0.4 + 0.6 * glow))


def _draw_pulse_circle(img, d, w, h, phase, color, bg):
    u = min(w, h)
    cx, cy = w / 2, h / 2
    pulse = 0.5 + 0.5 * math.sin(2 * math.pi * phase)
    r = u * (0.16 + 0.07 * pulse)
    for i in range(6, 0, -1):  # halo rings
        rr = r * (1 + i * 0.09)
        d.ellipse([cx - rr, cy - rr, cx + rr, cy + rr],
                  outline=_mix(bg, color, 0.10 + 0.10 * pulse),
                  width=max(1, int(u * 0.006)))
    d.ellipse([cx - r, cy - r, cx + r, cy + r],
              outline=color, width=max(2, int(u * 0.014)))
    core = r * 0.32 * (0.8 + 0.4 * pulse)
    d.ellipse([cx - core, cy - core, cx + core, cy + core],
              fill=_mix(color, (255, 255, 255), 0.35 * pulse))


def _draw_spinner_arc(img, d, w, h, phase, color, bg):
    u = min(w, h)
    cx, cy = w / 2, h / 2
    r = u * 0.24
    width = max(2, int(u * 0.035))
    d.ellipse([cx - r, cy - r, cx + r, cy + r],
              outline=_mix(bg, color, 0.18), width=width)
    start = -90 + 360 * phase
    sweep = 110 + 70 * math.sin(2 * math.pi * phase)
    steps = 40
    for i in range(steps):
        a0 = start + sweep * i / steps
        a1 = start + sweep * (i + 1) / steps + 1
        d.arc([cx - r, cy - r, cx + r, cy + r], a0, a1,
              fill=_mix(bg, color, 0.15 + 0.85 * (i + 1) / steps), width=width)
    dot = u * 0.02
    d.ellipse([cx - dot, cy - dot, cx + dot, cy + dot], fill=color)


def _draw_gradient_wave(img, d, w, h, phase, color, bg):
    u = min(w, h)
    rows = 90
    for i in range(rows):
        t = i / (rows - 1)
        y = h * (0.18 + 0.64 * t)
        offset = math.sin(2 * math.pi * (phase + t * 0.9)) * w * 0.16
        length = w * (0.30 + 0.45 * (0.5 + 0.5 * math.sin(2 * math.pi * (t - phase))))
        x0 = w / 2 + offset - length / 2
        shade = _mix(bg, color, 0.15 + 0.85 * (1 - abs(t - 0.5) * 2))
        d.line([(x0, y), (x0 + length, y)], fill=shade,
               width=max(1, int(u * 0.008)))


_PARTICLE_SEEDS = [
    (random.Random(1000 + i).random(), random.Random(2000 + i).random(),
     0.5 + random.Random(3000 + i).random(), random.Random(4000 + i).random())
    for i in range(70)
]


def _draw_particles(img, d, w, h, phase, color, bg):
    u = min(w, h)
    for sx, sy, speed, size_seed in _PARTICLE_SEEDS:
        y = ((sy - phase * speed) % 1.0) * h
        x = (sx + 0.03 * math.sin(2 * math.pi * (phase * 2 + sy))) * w
        twinkle = 0.35 + 0.65 * (0.5 + 0.5 * math.sin(
            2 * math.pi * (phase * 3 + size_seed)))
        r = u * (0.004 + 0.010 * size_seed)
        d.ellipse([x - r * 2.2, y - r * 2.2, x + r * 2.2, y + r * 2.2],
                  fill=_mix(bg, color, 0.18 * twinkle))
        d.ellipse([x - r, y - r, x + r, y + r],
                  fill=_mix(bg, _mix(color, (255, 255, 255), 0.4), twinkle))


def _draw_wave(img, d, w, h, phase, color, bg):
    u = min(w, h)
    for layer, (amp, alpha) in enumerate(((0.16, 1.0), (0.11, 0.45), (0.07, 0.22))):
        points = []
        for i in range(121):
            t = i / 120
            x = w * (0.06 + 0.88 * t)
            envelope = math.sin(math.pi * t) ** 0.7
            y = h / 2 + math.sin(2 * math.pi * (2 * t - phase) + layer * 0.9) \
                * h * amp * envelope
            points.append((x, y))
        d.line(points, fill=_mix(bg, color, alpha),
               width=max(2, int(u * (0.012 - layer * 0.003))), joint="curve")


def _draw_progress_bar(img, d, w, h, phase, color, bg):
    u = min(w, h)
    bar_w, bar_h = w * 0.72, max(4, u * 0.045)
    x0, y0 = (w - bar_w) / 2, h / 2 - bar_h / 2
    radius = bar_h / 2
    d.rounded_rectangle([x0, y0, x0 + bar_w, y0 + bar_h], radius,
                        outline=_mix(bg, color, 0.55), width=max(2, int(u * 0.006)))
    fill_t = min(1.0, phase / 0.85)
    fill_t = fill_t * fill_t * (3 - 2 * fill_t)
    fade = 1.0 if phase < 0.88 else max(0.0, 1.0 - (phase - 0.88) / 0.12)
    if fill_t > 0.01 and fade > 0:
        inset = u * 0.012
        fx1 = x0 + inset + (bar_w - 2 * inset) * fill_t
        d.rounded_rectangle([x0 + inset, y0 + inset, fx1, y0 + bar_h - inset],
                            max(1, radius - inset), fill=_mix(bg, color, fade))
    font, box = _fit_font(d, "ACID FLASH", w * 0.5, int(u * 0.07))
    tw = box[2] - box[0]
    d.text((w / 2 - tw / 2 - box[0], y0 - u * 0.16 - box[1]),
           "ACID FLASH", font=font, fill=_mix(bg, color, 0.75))


def _draw_minimal_dot(img, d, w, h, phase, color, bg):
    u = min(w, h)
    cx, cy = w / 2, h / 2
    glow = 0.5 + 0.5 * math.sin(2 * math.pi * phase)
    for i in range(8, 0, -1):
        r = u * 0.02 * i * (0.7 + 0.5 * glow)
        d.ellipse([cx - r, cy - r, cx + r, cy + r],
                  fill=_mix(bg, color, 0.05 + 0.05 * glow))
    r = u * (0.022 + 0.010 * glow)
    d.ellipse([cx - r, cy - r, cx + r, cy + r],
              fill=_mix(color, (255, 255, 255), 0.5 * glow))


def _draw_ripple(img, d, w, h, phase, color, bg):
    u = min(w, h)
    cx, cy = w / 2, h / 2
    for i in range(4):
        t = (phase + i / 4) % 1.0
        r = u * (0.05 + 0.34 * t)
        alpha = (1 - t) ** 1.4
        d.ellipse([cx - r, cy - r, cx + r, cy + r],
                  outline=_mix(bg, color, alpha),
                  width=max(1, int(u * 0.010 * (1 - t * 0.6))))
    core = u * 0.025
    d.ellipse([cx - core, cy - core, cx + core, cy + core], fill=color)


def _draw_neon_grid(img, d, w, h, phase, color, bg):
    u = min(w, h)
    horizon = h * 0.42
    # Sun disc with scanline cuts.
    sun_r = u * 0.17
    cx, cy = w / 2, horizon - sun_r * 0.25
    d.ellipse([cx - sun_r, cy - sun_r, cx + sun_r, cy + sun_r],
              fill=_mix(bg, color, 0.85))
    for i in range(5):
        y = cy + sun_r * (0.05 + i * 0.19)
        d.rectangle([cx - sun_r, y, cx + sun_r, y + u * 0.012 + i * u * 0.006],
                    fill=bg)
    # Perspective floor grid scrolling towards the viewer.
    for i in range(-8, 9):
        x_bottom = w / 2 + i * w * 0.16
        d.line([(w / 2 + i * w * 0.012, horizon), (x_bottom, h)],
               fill=_mix(bg, color, 0.55), width=max(1, int(u * 0.004)))
    for i in range(9):
        t = ((i / 9) + phase) % 1.0
        y = horizon + (h - horizon) * (t ** 2.2)
        d.line([(0, y), (w, y)], fill=_mix(bg, color, 0.15 + 0.7 * t),
               width=max(1, int(u * 0.004)))
    d.line([(0, horizon), (w, horizon)], fill=color,
           width=max(2, int(u * 0.006)))


def _draw_equalizer(img, d, w, h, phase, color, bg):
    u = min(w, h)
    bars = 9
    bar_w = w * 0.055
    gap = w * 0.028
    total = bars * bar_w + (bars - 1) * gap
    x = (w - total) / 2
    base = h * 0.72
    for i in range(bars):
        level = 0.5 + 0.5 * math.sin(2 * math.pi * (phase * (1 + i % 3) + i * 0.37))
        level = 0.15 + 0.85 * level
        bh = h * 0.44 * level
        d.rounded_rectangle([x, base - bh, x + bar_w, base], bar_w * 0.35,
                            fill=_mix(bg, color, 0.45 + 0.55 * level))
        x += bar_w + gap
    d.line([(w * 0.12, base + u * 0.03), (w * 0.88, base + u * 0.03)],
           fill=_mix(bg, color, 0.6), width=max(2, int(u * 0.006)))


def _draw_orbit(img, d, w, h, phase, color, bg):
    u = min(w, h)
    cx, cy = w / 2, h / 2
    core = u * 0.045 * (1 + 0.15 * math.sin(2 * math.pi * phase))
    d.ellipse([cx - core, cy - core, cx + core, cy + core],
              fill=_mix(color, (255, 255, 255), 0.3))
    for ring, (radius, dots, speed, size) in enumerate((
            (0.16, 3, 1, 0.020), (0.26, 5, -1, 0.015), (0.36, 7, 1, 0.011))):
        r = u * radius
        d.ellipse([cx - r, cy - r, cx + r, cy + r],
                  outline=_mix(bg, color, 0.22), width=max(1, int(u * 0.004)))
        for i in range(dots):
            angle = 2 * math.pi * (speed * phase + i / dots + ring * 0.21)
            x, y = cx + r * math.cos(angle), cy + r * math.sin(angle)
            dr = u * size
            d.ellipse([x - dr, y - dr, x + dr, y + dr],
                      fill=_mix(bg, color, 0.55 + 0.45 * (i / dots)))


def _star_points(cx, cy, r, inverted=True):
    """Pentagram vertices in drawing (star-polygon) order."""
    start = 90 if inverted else -90
    return [(cx + r * math.cos(math.radians(start + i * 144)),
             cy + r * math.sin(math.radians(start + i * 144)))
            for i in range(5)]


def _draw_pentagram(img, d, w, h, phase, color, bg):
    u = min(w, h)
    cx, cy = w / 2, h / 2
    r = u * 0.34
    pulse = 0.5 + 0.5 * math.sin(2 * math.pi * phase)
    # Halo + double circle.
    for i in range(5, 0, -1):
        rr = r * (1.10 + i * 0.045)
        d.ellipse([cx - rr, cy - rr, cx + rr, cy + rr],
                  outline=_mix(bg, color, 0.05 + 0.05 * pulse),
                  width=max(1, int(u * 0.008)))
    for rr, alpha, wd in ((r * 1.12, 0.95, 0.012), (r * 1.04, 0.45, 0.006)):
        d.ellipse([cx - rr, cy - rr, cx + rr, cy + rr],
                  outline=_mix(bg, color, alpha),
                  width=max(2, int(u * wd)))
    # Rotating tick marks between the circles.
    for i in range(36):
        angle = 2 * math.pi * (i / 36 + phase)
        long_tick = i % 9 == 0
        r0 = r * (1.04 if long_tick else 1.065)
        d.line([(cx + r0 * math.cos(angle), cy + r0 * math.sin(angle)),
                (cx + r * 1.12 * math.cos(angle),
                 cy + r * 1.12 * math.sin(angle))],
               fill=_mix(bg, color, 0.8 if long_tick else 0.4),
               width=max(1, int(u * 0.005)))
    points = _star_points(cx, cy, r)
    closed = points + [points[0]]
    # Faint complete star underneath.
    d.line(closed, fill=_mix(bg, color, 0.30),
           width=max(2, int(u * 0.010)), joint="curve")
    # Bright comet endlessly re-drawing the star, with a fading trail.
    segments = [(closed[i], closed[i + 1]) for i in range(5)]
    seg_len = [math.dist(a, b) for a, b in segments]
    total = sum(seg_len)

    def point_at(distance):
        distance %= total
        for (a, b), length in zip(segments, seg_len):
            if distance <= length:
                t = distance / length if length else 0
                return (a[0] + (b[0] - a[0]) * t,
                        a[1] + (b[1] - a[1]) * t)
            distance -= length
        return closed[0]

    head = phase * total
    trail_steps = 90
    trail = total * 0.55
    for i in range(trail_steps):
        t0 = i / trail_steps
        p0 = point_at(head - trail * (1 - t0))
        p1 = point_at(head - trail * (1 - (i + 1) / trail_steps))
        alpha = t0 ** 1.7
        d.line([p0, p1], fill=_mix(bg, color, 0.10 + 0.90 * alpha),
               width=max(2, int(u * (0.006 + 0.010 * alpha))))
    hx, hy = point_at(head)
    for rr, alpha in ((0.045, 0.18), (0.028, 0.35), (0.014, 1.0)):
        rad = u * rr
        d.ellipse([hx - rad, hy - rad, hx + rad, hy + rad],
                  fill=_mix(bg, _mix(color, (255, 255, 255), 0.55), alpha))
    # Glowing centre.
    core = u * (0.020 + 0.008 * pulse)
    d.ellipse([cx - core, cy - core, cx + core, cy + core],
              fill=_mix(bg, color, 0.55 + 0.45 * pulse))


def _draw_occult_sigil(img, d, w, h, phase, color, bg):
    u = min(w, h)
    cx, cy = w / 2, h * 0.46
    pulse = 0.5 + 0.5 * math.sin(2 * math.pi * phase)
    bone = _mix(color, (232, 220, 200), 0.72)
    dark = _mix(bg, color, 0.16)
    # Deep red radial glow.
    for i in range(10, 0, -1):
        rr = u * 0.055 * i
        d.ellipse([cx - rr, cy - rr, cx + rr, cy + rr],
                  fill=_mix(bg, color, 0.028 + 0.020 * pulse))
    d = ImageDraw.Draw(img)
    # Faint inverted pentagram + circle behind the head.
    r = u * 0.37
    d.ellipse([cx - r, cy - r, cx + r, cy + r],
              outline=_mix(bg, color, 0.55), width=max(2, int(u * 0.008)))
    pts = _star_points(cx, cy, r * 0.94)
    d.line(pts + [pts[0]], fill=_mix(bg, color, 0.34),
           width=max(2, int(u * 0.007)), joint="curve")
    # Curved horns: tapered quadratic curves sweeping out and up.
    for side in (-1, 1):
        p0 = (cx + side * u * 0.10, cy - u * 0.19)
        p1 = (cx + side * u * 0.34, cy - u * 0.30)
        p2 = (cx + side * u * 0.30, cy - u * 0.02)
        steps = 26
        prev = None
        for i in range(steps + 1):
            tt = i / steps
            x = (1 - tt) ** 2 * p0[0] + 2 * (1 - tt) * tt * p1[0] + tt ** 2 * p2[0]
            y = (1 - tt) ** 2 * p0[1] + 2 * (1 - tt) * tt * p1[1] + tt ** 2 * p2[1]
            if prev is not None:
                width = max(2, int(u * 0.042 * (1 - tt * 0.78)))
                d.line([prev, (x, y)], fill=bone, width=width)
                d.line([prev, (x, y)], fill=_mix(bone, bg, 0.38),
                       width=max(1, width // 3))
            prev = (x, y)
    # Ears.
    for side in (-1, 1):
        ear = [(cx + side * u * 0.13, cy - u * 0.10),
               (cx + side * u * 0.30, cy - u * 0.16),
               (cx + side * u * 0.17, cy + u * 0.02)]
        d.polygon(ear, fill=dark, outline=_mix(bg, bone, 0.7))
    # Elongated goat face.
    face = [(cx - u * 0.145, cy - u * 0.20), (cx + u * 0.145, cy - u * 0.20),
            (cx + u * 0.115, cy + u * 0.02), (cx + u * 0.065, cy + u * 0.20),
            (cx, cy + u * 0.27), (cx - u * 0.065, cy + u * 0.20),
            (cx - u * 0.115, cy + u * 0.02)]
    d.polygon(face, fill=_mix(bg, (70, 62, 58), 0.9), outline=bone)
    # Forehead mark: small inverted triangle.
    tri = [(cx - u * 0.035, cy - u * 0.155), (cx + u * 0.035, cy - u * 0.155),
           (cx, cy - u * 0.085)]
    d.polygon(tri, outline=_mix(bg, color, 0.65 + 0.35 * pulse),
              width=max(2, int(u * 0.006)))
    # Glowing eyes under angled brows.
    for side in (-1, 1):
        ex, ey = cx + side * u * 0.072, cy - u * 0.045
        d.line([(ex - side * u * 0.045, ey - u * 0.035),
                (ex + side * u * 0.040, ey - u * 0.012)],
               fill=bone, width=max(2, int(u * 0.010)))
        for rr, alpha in ((0.034, 0.20), (0.020, 0.45)):
            rad = u * rr
            d.ellipse([ex - rad, ey - rad * 0.7, ex + rad, ey + rad * 0.7],
                      fill=_mix(bg, color, alpha + 0.3 * pulse))
        d.ellipse([ex - u * 0.016, ey - u * 0.009,
                   ex + u * 0.016, ey + u * 0.009],
                  fill=_mix(color, (255, 220, 180), 0.45 + 0.4 * pulse))
    # Muzzle: nose bridge, nostrils, mouth, beard strands.
    d.line([(cx, cy - u * 0.01), (cx, cy + u * 0.13)],
           fill=_mix(bg, bone, 0.55), width=max(2, int(u * 0.006)))
    for side in (-1, 1):
        nx = cx + side * u * 0.028
        d.ellipse([nx - u * 0.011, cy + u * 0.125,
                   nx + u * 0.011, cy + u * 0.150], fill=bg)
    d.line([(cx - u * 0.040, cy + u * 0.185), (cx + u * 0.040, cy + u * 0.185)],
           fill=_mix(bg, bone, 0.6), width=max(2, int(u * 0.006)))
    for i in range(-2, 3):
        sway = math.sin(2 * math.pi * (phase + i * 0.13)) * u * 0.006
        d.line([(cx + i * u * 0.020, cy + u * 0.21),
                (cx + i * u * 0.013 + sway, cy + u * 0.33)],
               fill=_mix(bg, bone, 0.75), width=max(2, int(u * 0.007)))
    # Five candles along the bottom arc, flames flickering.
    for i in range(5):
        t = i / 4
        x = w * (0.20 + 0.60 * t)
        base_y = h * (0.90 - 0.05 * math.sin(math.pi * t))
        candle_h = u * (0.075 + 0.03 * math.sin(math.pi * t))
        cw = u * 0.026
        d.rectangle([x - cw / 2, base_y - candle_h, x + cw / 2, base_y],
                    fill=_mix(bg, (226, 214, 192), 0.85))
        flicker = 0.75 + 0.25 * math.sin(
            2 * math.pi * (3 * phase + i * 0.37))
        fh = u * 0.045 * flicker
        fy = base_y - candle_h
        for rr, alpha in ((0.045, 0.14), (0.028, 0.28)):
            rad = u * rr
            d.ellipse([x - rad, fy - fh - rad * 0.4,
                       x + rad, fy + rad * 0.4],
                      fill=_mix(bg, (255, 140, 40), alpha))
        d.polygon([(x - u * 0.011, fy), (x + u * 0.011, fy),
                   (x, fy - fh)], fill=(255, 176, 66))
        d.ellipse([x - u * 0.005, fy - fh * 0.45,
                   x + u * 0.005, fy - u * 0.004], fill=(255, 236, 180))


def _draw_scorpion(img, d, w, h, phase, color, bg):
    u = min(w, h)
    # Warm glow + rising embers.
    gx, gy = w * 0.34, h * 0.52
    for i in range(8, 0, -1):
        rr = u * 0.06 * i
        d.ellipse([gx - rr, gy - rr, gx + rr, gy + rr],
                  fill=_mix(bg, (255, 110, 30), 0.022))
    d = ImageDraw.Draw(img)
    for sx, sy, speed, seed in _PARTICLE_SEEDS[:36]:
        y = ((sy - phase * speed * 0.7) % 1.0) * h
        x = sx * w
        r = u * (0.003 + 0.006 * seed)
        d.ellipse([x - r, y - r, x + r, y + r],
                  fill=_mix(bg, (255, 150, 50), 0.35 + 0.5 * seed))
    ground = h * 0.84
    d.line([(w * 0.05, ground), (w * 0.95, ground)],
           fill=_mix(bg, color, 0.35), width=max(2, int(u * 0.006)))
    # Throw cycle: wind-up, throw, hold, retract (periodic).
    if phase < 0.18:
        ext = 0.0
    elif phase < 0.38:
        t = (phase - 0.18) / 0.20
        ext = t * t * (3 - 2 * t)
    elif phase < 0.58:
        ext = 1.0
    elif phase < 0.86:
        t = (phase - 0.58) / 0.28
        ext = 1.0 - t * t * (3 - 2 * t)
    else:
        ext = 0.0
    # Ninja silhouette (own simple drawing, no game assets).
    nx, ny = w * 0.30, h * 0.40          # head centre
    black = (12, 12, 16)
    outline = _mix(bg, color, 0.85)
    hip = (nx, h * 0.62)
    # Legs in a stance.
    for foot_x, knee_x in ((w * 0.17, w * 0.23), (w * 0.43, w * 0.38)):
        d.line([hip, (knee_x, h * 0.73), (foot_x, ground)],
               fill=black, width=max(4, int(u * 0.045)), joint="curve")
        d.line([hip, (knee_x, h * 0.73), (foot_x, ground)],
               fill=outline, width=max(2, int(u * 0.010)), joint="curve")
    # Torso with yellow vest.
    torso = [(nx - u * 0.085, ny + u * 0.07), (nx + u * 0.085, ny + u * 0.07),
             (nx + u * 0.060, hip[1]), (nx - u * 0.060, hip[1])]
    d.polygon(torso, fill=black, outline=outline)
    vest = [(nx - u * 0.070, ny + u * 0.085), (nx, ny + u * 0.20),
            (nx + u * 0.070, ny + u * 0.085), (nx + u * 0.045, hip[1] - u * 0.03),
            (nx - u * 0.045, hip[1] - u * 0.03)]
    d.polygon(vest, fill=_mix(bg, color, 0.92))
    d.rectangle([nx - u * 0.062, hip[1] - u * 0.035,
                 nx + u * 0.062, hip[1] + u * 0.005], fill=black)
    # Back arm.
    d.line([(nx - u * 0.07, ny + u * 0.10), (nx - u * 0.16, ny + u * 0.22),
            (nx - u * 0.13, ny + u * 0.34)],
           fill=black, width=max(4, int(u * 0.038)), joint="curve")
    # Throwing arm reaching right; hand is the chain origin.
    hand = (nx + u * (0.10 + 0.10 * ext), ny + u * (0.16 - 0.05 * ext))
    d.line([(nx + u * 0.07, ny + u * 0.10),
            (nx + u * 0.13, ny + u * 0.15), hand],
           fill=black, width=max(4, int(u * 0.038)), joint="curve")
    d.ellipse([hand[0] - u * 0.022, hand[1] - u * 0.022,
               hand[0] + u * 0.022, hand[1] + u * 0.022], fill=color)
    # Hooded head with mask and glowing eyes.
    hr = u * 0.085
    d.ellipse([nx - hr, ny - hr, nx + hr, ny + hr],
              fill=black, outline=outline, width=max(2, int(u * 0.010)))
    # Yellow mask over nose/mouth, black eye band above it.
    d.pieslice([nx - hr, ny - hr, nx + hr, ny + hr], 25, 155,
               fill=_mix(bg, color, 0.92))
    d.rectangle([nx - hr * 0.98, ny - hr * 0.34, nx + hr * 0.98, ny + hr * 0.18],
                fill=black)
    d.line([(nx - hr * 0.98, ny + hr * 0.18), (nx + hr * 0.98, ny + hr * 0.18)],
           fill=_mix(bg, color, 0.92), width=max(2, int(u * 0.010)))
    for side in (-1, 1):
        ex = nx + side * hr * 0.38
        d.ellipse([ex - u * 0.016, ny - hr * 0.16,
                   ex + u * 0.016, ny - hr * 0.02],
                  fill=(255, 244, 200))
    # Chain with harpoon flying right and retracting.
    tip_x = hand[0] + ext * w * 0.46
    tip_y = hand[1] - ext * u * 0.05 + math.sin(math.pi * ext) * u * 0.02
    if ext > 0.02:
        links = max(3, int(26 * ext))
        for i in range(links + 1):
            t = i / links
            x = hand[0] + (tip_x - hand[0]) * t
            y = hand[1] + (tip_y - hand[1]) * t \
                + math.sin(math.pi * t) * u * 0.035 * (1 - ext * 0.6)
            lr = u * 0.013
            if i % 2:
                d.ellipse([x - lr, y - lr * 0.55, x + lr, y + lr * 0.55],
                          outline=_mix(bg, (200, 205, 215), 0.9),
                          width=max(2, int(u * 0.007)))
            else:
                d.ellipse([x - lr * 0.55, y - lr, x + lr * 0.55, y + lr],
                          outline=_mix(bg, (160, 166, 178), 0.9),
                          width=max(2, int(u * 0.007)))
        # Spearhead with barbs + impact burst at full extension.
        blade = u * 0.075
        d.polygon([(tip_x, tip_y), (tip_x - blade, tip_y - u * 0.030),
                   (tip_x - blade * 0.72, tip_y),
                   (tip_x - blade, tip_y + u * 0.030)],
                  fill=(225, 230, 238), outline=_mix(bg, color, 0.7))
        if ext > 0.97:
            burst = 0.5 + 0.5 * math.sin(2 * math.pi * phase * 4)
            for i in range(8):
                angle = 2 * math.pi * i / 8
                rr = u * (0.045 + 0.025 * burst)
                d.line([(tip_x, tip_y),
                        (tip_x + rr * math.cos(angle),
                         tip_y + rr * math.sin(angle))],
                       fill=_mix(bg, (255, 170, 60), 0.85),
                       width=max(2, int(u * 0.008)))
    # GET OVER HERE! fades in while the harpoon is out.
    text_alpha = max(0.0, min(1.0, (ext - 0.55) / 0.35))
    if text_alpha > 0:
        text = "GET OVER HERE!"
        font, box = _fit_font(d, text, w * 0.86, int(u * 0.105))
        tw = box[2] - box[0]
        tx, ty = w / 2 - tw / 2 - box[0], h * 0.10 - box[1]
        d.text((tx + u * 0.006, ty + u * 0.006), text, font=font,
               fill=_mix(bg, (255, 90, 30), 0.55 * text_alpha))
        d.text((tx, ty), text, font=font,
               fill=_mix(bg, _mix(color, (255, 255, 255), 0.25), text_alpha))


def _catmull_rom(points, samples=14):
    """Smooth closed curve through *points* (for the apple outline)."""
    out = []
    count = len(points)
    for i in range(count):
        p0, p1 = points[i - 1], points[i]
        p2, p3 = points[(i + 1) % count], points[(i + 2) % count]
        for j in range(samples):
            t = j / samples
            t2, t3 = t * t, t * t * t
            out.append(tuple(
                0.5 * ((2 * p1[k]) + (-p0[k] + p2[k]) * t
                       + (2 * p0[k] - 5 * p1[k] + 4 * p2[k] - p3[k]) * t2
                       + (-p0[k] + 3 * p1[k] - 3 * p2[k] + p3[k]) * t3)
                for k in (0, 1)))
    return out


def _draw_apple_style(img, d, w, h, phase, color, bg):
    """Minimal white apple on black; own curves, unofficial style piece."""
    u = min(w, h)
    cx, cy = w / 2, h / 2
    pulse = 0.5 + 0.5 * math.sin(2 * math.pi * phase)
    scale = u * 0.54 * (0.985 + 0.03 * pulse)
    # Own apple outline (unit space, y down), mirrored right half.
    half = [(0.00, -0.30), (0.20, -0.40), (0.40, -0.33), (0.485, -0.10),
            (0.45, 0.16), (0.35, 0.38), (0.18, 0.48), (0.03, 0.43),
            (0.00, 0.45)]
    outline_pts = half + [(-x, y) for x, y in reversed(half[1:-1])]
    body = [(cx + x * scale, cy + y * scale)
            for x, y in _catmull_rom(outline_pts)]
    # Soft halo behind, like a backlit logo.
    glow_img = Image.new("RGB", (w, h), bg)
    gd = ImageDraw.Draw(glow_img)
    gd.polygon(body, fill=_mix(bg, color, 0.16 + 0.14 * pulse))
    glow_img = glow_img.filter(
        ImageFilter.GaussianBlur(radius=max(2, u * 0.035)))
    img.paste(Image.blend(img, glow_img, 0.9), (0, 0))
    d = ImageDraw.Draw(img)
    shade = _mix(color, (255, 255, 255), 0.25 + 0.35 * pulse)
    d.polygon(body, fill=shade)
    # Bite + top notch cut back to background.
    bite_r = scale * 0.12
    d.ellipse([cx + scale * 0.56 - bite_r, cy - scale * 0.02 - bite_r,
               cx + scale * 0.56 + bite_r, cy - scale * 0.02 + bite_r],
              fill=bg)
    notch_r = scale * 0.14
    d.ellipse([cx - notch_r, cy - scale * 0.47 - notch_r,
               cx + notch_r, cy - scale * 0.47 + notch_r], fill=bg)
    # Stem + tilted leaf.
    d.line([(cx, cy - scale * 0.34), (cx + scale * 0.045, cy - scale * 0.50)],
           fill=shade, width=max(2, int(u * 0.016)))
    leaf_cx, leaf_cy = cx + scale * 0.17, cy - scale * 0.52
    leaf = []
    for i in range(28):
        t = 2 * math.pi * i / 28
        lx = math.cos(t) * scale * 0.16
        ly = math.sin(t) * scale * 0.065 * (1 - 0.35 * math.cos(t))
        angle = math.radians(-32)
        leaf.append((leaf_cx + lx * math.cos(angle) - ly * math.sin(angle),
                     leaf_cy + lx * math.sin(angle) + ly * math.cos(angle)))
    d.polygon(leaf, fill=shade)


# Pseudo-katakana glyphs drawn as strokes: the bundled Pillow font has no
# katakana (it renders tofu boxes), so Matrix rain draws its own glyphs.
# Each glyph is a tuple of polylines in a 0..1 box.
_MATRIX_GLYPHS = (
    (((0.1, 0.15), (0.9, 0.15)), ((0.5, 0.15), (0.5, 0.9)),
     ((0.5, 0.45), (0.15, 0.85))),
    (((0.15, 0.1), (0.85, 0.1), (0.85, 0.45)), ((0.5, 0.45), (0.2, 0.9))),
    (((0.1, 0.25), (0.9, 0.25)), ((0.1, 0.55), (0.9, 0.55)),
     ((0.5, 0.1), (0.5, 0.9))),
    (((0.85, 0.1), (0.2, 0.5), (0.85, 0.9)),),
    (((0.2, 0.1), (0.2, 0.9)), ((0.2, 0.35), (0.8, 0.2)),
     ((0.2, 0.65), (0.8, 0.85))),
    (((0.1, 0.2), (0.6, 0.2), (0.35, 0.55), (0.9, 0.55)),
     ((0.35, 0.55), (0.2, 0.9))),
    (((0.5, 0.08), (0.5, 0.92)), ((0.15, 0.4), (0.85, 0.4))),
    (((0.15, 0.15), (0.85, 0.15)), ((0.3, 0.15), (0.15, 0.9)),
     ((0.7, 0.15), (0.85, 0.9))),
    (((0.2, 0.1), (0.8, 0.35), (0.2, 0.6), (0.8, 0.9)),),
    (((0.1, 0.3), (0.9, 0.3)), ((0.65, 0.3), (0.35, 0.9)),
     ((0.35, 0.6), (0.75, 0.6))),
    (((0.25, 0.08), (0.25, 0.92)), ((0.25, 0.3), (0.8, 0.15)),
     ((0.25, 0.6), (0.8, 0.75))),
    (((0.15, 0.2), (0.85, 0.2), (0.5, 0.55)), ((0.5, 0.55), (0.5, 0.92))),
    (((0.1, 0.5), (0.9, 0.5)), ((0.3, 0.15), (0.3, 0.85)),
     ((0.7, 0.15), (0.7, 0.85))),
    (((0.85, 0.12), (0.3, 0.12), (0.3, 0.88), (0.85, 0.88)),),
    (((0.2, 0.1), (0.2, 0.55), (0.8, 0.55)), ((0.8, 0.25), (0.8, 0.92))),
    (((0.5, 0.1), (0.15, 0.45), (0.85, 0.45), (0.5, 0.9)),),
    (((0.12, 0.18), (0.88, 0.18)), ((0.5, 0.18), (0.28, 0.92)),
     ((0.62, 0.5), (0.88, 0.82))),
    (((0.3, 0.08), (0.3, 0.92)), ((0.3, 0.45), (0.85, 0.2)),
     ((0.55, 0.62), (0.85, 0.9))),
    (((0.15, 0.35), (0.85, 0.35)), ((0.5, 0.1), (0.5, 0.9)),
     ((0.2, 0.75), (0.8, 0.75))),
    (((0.8, 0.1), (0.25, 0.4)), ((0.25, 0.4), (0.8, 0.65)),
     ((0.45, 0.65), (0.3, 0.92))),
)
_MATRIX_ALNUM = "0123456789Z:=*+<>"

# Column specs: (speed cycles per loop, offset, trail rows, depth 0..2).
_MATRIX_COLUMNS = tuple(
    (1 + (i * 7) % 3, ((i * 37) % 100) / 100.0, 18 + (i * 11) % 14, i % 3)
    for i in range(64))


def _draw_matrix_rain(img, d, w, h, phase, color, bg):
    """Flagship template: layered falling glyph rain, seamless loop.

    Three depth layers (far columns smaller/dimmer, near columns larger
    and brighter), integer fall cycles per loop so phase 0 == phase 1,
    near-white heads with exponentially fading trails, glyphs flickering
    deterministically.  Brightness is quantised so the shared palette
    stays small and the PNG frames compress well.
    """
    u = min(w, h)
    cols = max(14, int(round(w / (u / 28))))
    cell_w = w / cols
    cell_h = cell_w * 1.18
    rows = int(math.ceil(h / cell_h)) + 1
    step = int(phase * 30) % 30
    # Very faint green ambience so black is not dead flat.
    for i in range(6, 0, -1):
        rr = u * 0.11 * i
        d.ellipse([w / 2 - rr, h / 2 - rr, w / 2 + rr, h / 2 + rr],
                  fill=_mix(bg, color, 0.012))
    d = ImageDraw.Draw(img)
    depth_bright = (0.55, 0.82, 1.0)
    depth_inset = (0.18, 0.12, 0.07)
    for col in range(cols):
        speed, offset, trail, depth = _MATRIX_COLUMNS[col % len(_MATRIX_COLUMNS)]
        head = ((offset + phase * speed) % 1.0) * (rows + trail) - trail
        inset = cell_w * depth_inset[depth]
        font = _load_font(max(8, int(cell_h * (0.72 + 0.14 * depth))))
        for k in range(trail + 1):
            row = int(math.floor(head)) - k
            if row < 0 or row >= rows:
                continue
            frac = 1.0 - k / max(1, trail)
            bright = (0.18 + 0.82 * frac ** 0.85) * depth_bright[depth]
            # Quantise to 12 levels for palette-friendly frames.
            bright = round(bright * 12) / 12
            if bright <= 0.02:
                continue
            x0 = col * cell_w
            y0 = row * cell_h
            seed = (col * 131 + row * 17 + step * 7 + depth * 101)
            if k == 0:
                fill = _mix(color, (240, 255, 240), 0.82)
                # Subtle head glow behind the glyph.
                d.ellipse([x0 + cell_w * 0.08, y0 + cell_h * 0.10,
                           x0 + cell_w * 0.92, y0 + cell_h * 0.95],
                          fill=_mix(bg, color, 0.20))
            elif k == 1:
                fill = _mix(bg, _mix(color, (220, 255, 220), 0.45),
                            max(bright, 0.75))
            else:
                fill = _mix(bg, color, bright)
            if seed % 5 == 0:
                ch = _MATRIX_ALNUM[seed % len(_MATRIX_ALNUM)]
                box = d.textbbox((0, 0), ch, font=font)
                d.text((x0 + (cell_w - (box[2] - box[0])) / 2 - box[0],
                        y0 + (cell_h - (box[3] - box[1])) / 2 - box[1]),
                       ch, font=font, fill=fill)
            else:
                glyph = _MATRIX_GLYPHS[seed % len(_MATRIX_GLYPHS)]
                gw, gh = cell_w - 2 * inset, cell_h - 2 * inset * 1.1
                width = max(1, int(cell_w * (0.09 + 0.04 * depth)))
                for polyline in glyph:
                    points = [(x0 + inset + px * gw,
                               y0 + inset * 1.1 + py * gh)
                              for px, py in polyline]
                    if len(points) == 2:
                        d.line(points, fill=fill, width=width)
                    else:
                        d.line(points, fill=fill, width=width, joint="curve")


# --------------------------------------------------------------------------
# Console-inspired templates.  Every shape below is drawn from scratch
# with Pillow primitives -- no original console assets, logos or frames
# are bundled.  These are unofficial recreations inspired by the boot
# sequences, not Microsoft/Sony assets.
# --------------------------------------------------------------------------

def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, value))


def _smooth(value: float) -> float:
    value = _clamp01(value)
    return value * value * (3 - 2 * value)


def _sequence(phase: float) -> tuple[float, float]:
    """(reveal, alpha) for a boot sequence inside one periodic cycle.

    The logo builds up over the first half, holds with ambient motion,
    then fades back to the starting state so the loop is seamless.
    """
    reveal = _smooth(phase / 0.45)
    fade = 1.0 if phase < 0.90 else max(0.0, 1.0 - (phase - 0.90) / 0.10)
    return reveal, reveal * fade


def _text_center(d, cx, cy, text, size, fill, max_width=None):
    font, box = _fit_font(d, text, max_width or size * len(text), int(size))
    tw, th = box[2] - box[0], box[3] - box[1]
    d.text((cx - tw / 2 - box[0], cy - th / 2 - box[1]), text,
           font=font, fill=fill)
    return tw, th


def _spaced_text(d, cx, cy, text, size, fill, tracking=0.18):
    """Letterspaced text drawn glyph by glyph (own typesetting)."""
    font = _load_font(int(size))
    widths = []
    for ch in text:
        box = d.textbbox((0, 0), ch, font=font)
        widths.append((box, box[2] - box[0]))
    gap = size * tracking
    total = sum(w for _, w in widths) + gap * max(0, len(text) - 1)
    x = cx - total / 2
    for ch, (box, tw) in zip(text, widths):
        th = box[3] - box[1]
        d.text((x - box[0], cy - th / 2 - box[1]), ch, font=font, fill=fill)
        x += tw + gap
    return total


def _xbox_mark(img, d, cx, cy, size, color, cut, alpha=1.0, bg=(0, 0, 0)):
    """Stylised sphere with a curved X cut through it (own shapes)."""
    r = size / 2
    color = _mix(color, (10, 128, 24), 0.38)  # deeper console green
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    # Sphere shading: offset concentric discs, brightest upper-left.
    for i in range(24, 0, -1):
        t = i / 24
        rr = r * (0.55 + 0.45 * t)
        shade = _mix(_mix(bg, color, 0.30), _mix(color, (255, 255, 255), 0.42),
                     1 - t)
        shade = _mix(bg, shade, alpha)
        ld.ellipse([cx - rr - r * 0.10 * (1 - t), cy - rr - r * 0.12 * (1 - t),
                    cx + rr - r * 0.10 * (1 - t), cy + rr - r * 0.12 * (1 - t)],
                   fill=shade + (255,))
    # Curved X: two bands crossing at the centre, clipped by the mask.
    cut_fill = _mix(bg, cut, alpha) + (255,)
    width = max(2, int(size * 0.17))
    for sx, sy in ((-1, -1), (1, -1)):
        points = []
        for i in range(21):
            t = i / 20
            x = sx * (1 - 2 * t) * r * 1.05
            y = sy * (1 - 2 * t) * r * 1.05
            bow = math.sin(t * math.pi) * r * 0.16
            points.append((cx + x + sx * bow * 0.35, cy + y - sy * bow * 0.35))
        ld.line(points, fill=cut_fill, width=width, joint="curve")
    mask = Image.new("L", img.size, 0)
    ImageDraw.Draw(mask).ellipse([cx - r, cy - r, cx + r, cy + r], fill=255)
    img.paste(layer, (0, 0), mask)
    d = ImageDraw.Draw(img)
    d.ellipse([cx - r, cy - r, cx + r, cy + r],
              outline=_mix(bg, _mix(color, (255, 255, 255), 0.30), alpha),
              width=max(1, int(size * 0.014)))
    return d


def _ps_mark(d, cx, cy, size, fill):
    """Abstract P-over-S mark from own polygons (not the Sony logo)."""
    s = size
    # S base first: two layered ribbons under where the stem will land.
    for dy, flip, shift in ((0.22, 1, -0.04), (0.37, -1, 0.04)):
        pts = []
        for i in range(25):
            t = i / 24
            x = cx + s * shift - s * 0.50 + t * s * 1.0
            y = cy + s * dy + flip * math.sin(t * math.pi) * s * 0.08 \
                + (t - 0.5) * s * 0.04
            pts.append((x, y))
        d.line(pts, fill=fill, width=max(2, int(s * 0.085)), joint="curve")
    # Vertical P stem with a rounded top bowl, drawn over the ribbons.
    d.polygon([(cx - s * 0.28, cy + s * 0.40), (cx - s * 0.28, cy - s * 0.44),
               (cx - s * 0.07, cy - s * 0.44), (cx - s * 0.07, cy + s * 0.40)],
              fill=fill)
    bowl = []
    for i in range(25):
        t = math.pi * i / 24
        bowl.append((cx - s * 0.07 + math.sin(t) * s * 0.30,
                     cy - s * 0.44 + (1 - math.cos(t)) * s * 0.18))
    d.polygon(bowl + [(cx - s * 0.07, cy - s * 0.08)], fill=fill)


def _ps_shapes(d, cx, cy, size, fill, width=None):
    """The four controller shapes △ ○ × □ as outlines."""
    width = width or max(2, int(size * 0.07))
    r = size / 2
    d.polygon([(cx, cy - r), (cx - r, cy + r * 0.8), (cx + r, cy + r * 0.8)],
              outline=fill, width=width)
    d.ellipse([cx + size * 1.6 - r, cy - r, cx + size * 1.6 + r, cy + r],
              outline=fill, width=width)
    x0 = cx + size * 3.2
    d.line([(x0 - r * 0.8, cy - r * 0.8), (x0 + r * 0.8, cy + r * 0.8)],
           fill=fill, width=width)
    d.line([(x0 - r * 0.8, cy + r * 0.8), (x0 + r * 0.8, cy - r * 0.8)],
           fill=fill, width=width)
    x1 = cx + size * 4.8
    d.rectangle([x1 - r * 0.85, cy - r * 0.85, x1 + r * 0.85, cy + r * 0.85],
                outline=fill, width=width)


def _draw_xbox(img, d, w, h, phase, color, bg):
    u = min(w, h)
    cx, cy = w / 2, h * 0.44
    reveal, alpha = _sequence(phase)
    pulse = 0.5 + 0.5 * math.sin(2 * math.pi * phase)
    # Green nebula glow.
    glow = Image.new("RGB", (w, h), bg)
    gd = ImageDraw.Draw(glow)
    for i in range(7, 0, -1):
        rr = u * 0.09 * i * (0.9 + 0.1 * pulse)
        gd.ellipse([cx - rr, cy - rr, cx + rr, cy + rr],
                   fill=_mix(bg, color, 0.05 + 0.05 * alpha))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=max(2, u * 0.03)))
    img.paste(Image.blend(img, glow, 0.92), (0, 0))
    d = ImageDraw.Draw(img)
    # Energy streaks converging into the sphere during the reveal.
    for i in range(28):
        angle = i * 2.39996  # golden angle spread
        dist = u * (0.62 - 0.34 * reveal) * (0.75 + 0.25 * ((i * 37) % 10) / 10)
        x, y = cx + math.cos(angle) * dist, cy + math.sin(angle) * dist
        tail = u * 0.05 * (1 - reveal * 0.6)
        d.line([(x, y), (x - math.cos(angle) * tail,
                          y - math.sin(angle) * tail)],
               fill=_mix(bg, color, 0.65 * alpha), width=max(1, int(u * 0.004)))
    size = u * 0.46 * (0.82 + 0.18 * reveal)
    d = _xbox_mark(img, d, cx, cy, size, color, bg, alpha=alpha, bg=bg)
    _spaced_text(d, cx, h * 0.76, "XBOX", u * 0.105,
                 _mix(bg, (240, 255, 240), alpha), tracking=0.30)


def _draw_xbox_360(img, d, w, h, phase, color, bg):
    u = min(w, h)
    cx, cy = w / 2, h * 0.42
    reveal, alpha = _sequence(phase)
    # Light studio background, like the 360 startup.
    light = (238, 240, 238)
    for i in range(24):
        t = i / 24
        shade = _mix(light, (205, 214, 205), t)
        d.rectangle([0, h * t, w, h * (t + 1 / 24) + 1], fill=shade)
    # Liquid swirl arcs wrapping the sphere.
    size = u * 0.44 * (0.85 + 0.15 * reveal)
    for k in range(3):
        start = phase * 360 + k * 120
        rr = size * (0.62 + 0.05 * k)
        d.arc([cx - rr, cy - rr * 0.92, cx + rr, cy + rr * 0.92],
              start=start, end=start + 150,
              fill=_mix(light, _mix(color, (10, 128, 24), 0.45), (0.85 - 0.18 * k) * alpha),
              width=max(2, int(u * (0.030 - 0.006 * k))))
    d = _xbox_mark(img, d, cx, cy, size, color, light, alpha=alpha, bg=light)
    _text_center(d, cx, h * 0.74, "Xbox 360", u * 0.115,
                 _mix(light, (52, 58, 52), alpha), max_width=w * 0.8)


def _draw_xbox_one(img, d, w, h, phase, color, bg):
    u = min(w, h)
    cx, cy = w / 2, h * 0.42
    reveal, alpha = _sequence(phase)
    pulse = 0.5 + 0.5 * math.sin(2 * math.pi * phase)
    for i in range(6, 0, -1):
        rr = u * 0.075 * i
        d.ellipse([cx - rr, cy - rr, cx + rr, cy + rr],
                  fill=_mix(bg, color, 0.018 + 0.02 * pulse * alpha))
    d = ImageDraw.Draw(img)
    size = u * 0.40 * (0.88 + 0.12 * reveal)
    d = _xbox_mark(img, d, cx, cy, size, color, bg, alpha=alpha, bg=bg)
    _spaced_text(d, cx, h * 0.72, "XBOX ONE", u * 0.082,
                 _mix(bg, (242, 245, 242), alpha), tracking=0.22)
    line_w = w * 0.34 * reveal
    d.line([(cx - line_w / 2, h * 0.79), (cx + line_w / 2, h * 0.79)],
           fill=_mix(bg, color, 0.8 * alpha), width=max(1, int(u * 0.005)))


def _draw_playstation_1(img, d, w, h, phase, color, bg):
    u = min(w, h)
    cx, cy = w / 2, h * 0.42
    reveal, alpha = _sequence(phase)
    s = u * 0.52 * (0.86 + 0.14 * reveal)
    red = _mix(bg, (224, 32, 40), alpha)
    # Red vertical P: stem plus top bowl, own polygon shapes.
    d.polygon([(cx - s * 0.13, cy + s * 0.30), (cx - s * 0.13, cy - s * 0.46),
               (cx + s * 0.03, cy - s * 0.46), (cx + s * 0.03, cy + s * 0.30)],
              fill=red)
    bowl = []
    for i in range(25):
        t = math.pi * i / 24
        bowl.append((cx + s * 0.03 + math.sin(t) * s * 0.30,
                     cy - s * 0.46 + (1 - math.cos(t)) * s * 0.19))
    d.polygon(bowl + [(cx + s * 0.03, cy - s * 0.08)], fill=red)
    # Layered S base in blue / yellow / green, like the classic mark.
    layers = ((0.20, (36, 84, 196)), (0.30, (250, 196, 32)),
              (0.40, (32, 168, 92)))
    for dy, rgb in layers:
        pts_top, pts_bot = [], []
        for i in range(25):
            t = i / 24
            x = cx - s * 0.46 + t * s * 0.92
            y = cy + s * dy - math.sin(t * math.pi) * s * 0.10 \
                + (t - 0.5) * s * 0.06
            pts_top.append((x, y))
            pts_bot.append((x, y + s * 0.085))
        d.polygon(pts_top + pts_bot[::-1], fill=_mix(bg, rgb, alpha))
    _text_center(d, cx, h * 0.74, "PlayStation", u * 0.10,
                 _mix(bg, (245, 245, 245), alpha), max_width=w * 0.86)


def _draw_playstation_2(img, d, w, h, phase, color, bg):
    u = min(w, h)
    cx = w / 2
    reveal, alpha = _sequence(phase)
    # Deep blue night gradient.
    for i in range(24):
        t = i / 24
        d.rectangle([0, h * t, w, h * (t + 1 / 24) + 1],
                    fill=_mix((4, 8, 28), bg, t * 0.7))
    horizon = h * 0.78
    # Beam of light from the centre tower.
    beam_w = u * 0.05 * (0.8 + 0.2 * math.sin(2 * math.pi * phase))
    d.polygon([(cx - beam_w, horizon), (cx + beam_w, horizon),
               (cx + beam_w * 0.25, h * 0.06), (cx - beam_w * 0.25, h * 0.06)],
              fill=_mix((4, 8, 28), (170, 205, 255), 0.55 * alpha))
    # The towers: translucent blue columns of varying height.
    towers = 26
    for i in range(towers):
        t = i / (towers - 1)
        x = w * (0.06 + 0.88 * t)
        seed = ((i * 53) % 100) / 100
        height = h * (0.16 + 0.46 * seed) * reveal
        width = w * 0.020 * (0.7 + 0.6 * seed)
        shade = _mix(bg, color, (0.30 + 0.55 * seed) * alpha)
        d.rectangle([x - width / 2, horizon - height, x + width / 2, horizon],
                    fill=shade)
        d.rectangle([x - width / 2, horizon, x + width / 2,
                     horizon + height * 0.35],
                    fill=_mix(bg, color, 0.16 * alpha))
        top_r = width * (0.5 + 0.5 * math.sin(2 * math.pi * phase + i))
        d.ellipse([x - top_r, horizon - height - top_r,
                   x + top_r, horizon - height + top_r],
                  fill=_mix(bg, (190, 220, 255), 0.8 * alpha))
    _text_center(d, cx, h * 0.88, "PlayStation 2", u * 0.085,
                 _mix(bg, (235, 242, 255), alpha), max_width=w * 0.86)


def _draw_playstation_3(img, d, w, h, phase, color, bg):
    u = min(w, h)
    cx, cy = w / 2, h * 0.46
    reveal, alpha = _sequence(phase)
    # Silver XMB-style ribbons flowing across the screen.
    for k in range(5):
        amp = u * (0.05 + 0.035 * k)
        base_y = cy + (k - 2) * u * 0.045
        points = []
        for i in range(61):
            t = i / 60
            x = -w * 0.05 + t * w * 1.1
            y = base_y + math.sin(t * math.pi * 2.2
                                  + phase * 2 * math.pi + k * 0.55) * amp \
                + (t - 0.5) * u * 0.10
            points.append((x, y))
        shade = _mix(bg, _mix(color, (210, 220, 235), 0.55),
                     (0.85 - 0.13 * k) * alpha)
        d.line(points, fill=shade, width=max(1, int(u * (0.010 - 0.0012 * k))),
               joint="curve")
    # Sparkles drifting along the wave.
    for i in range(36):
        t = ((i * 37) % 100) / 100
        x = t * w
        y = cy + math.sin(t * math.pi * 2.2 + phase * 2 * math.pi) * u * 0.09 \
            + ((i * 61) % 40 - 20) / 20 * u * 0.05
        twinkle = 0.5 + 0.5 * math.sin(2 * math.pi * phase + i * 1.7)
        r = u * 0.004 * (0.6 + twinkle)
        d.ellipse([x - r, y - r, x + r, y + r],
                  fill=_mix(bg, (255, 255, 255), 0.75 * twinkle * alpha))
    _spaced_text(d, cx, h * 0.72, "PLAYSTATION 3", u * 0.072,
                 _mix(bg, (240, 244, 248), alpha), tracking=0.16)


def _draw_playstation_4(img, d, w, h, phase, color, bg):
    u = min(w, h)
    cx, cy = w / 2, h * 0.42
    reveal, alpha = _sequence(phase)
    # Dark blue gradient backdrop.
    for i in range(24):
        t = i / 24
        d.rectangle([0, h * t, w, h * (t + 1 / 24) + 1],
                    fill=_mix((6, 22, 64), (2, 6, 22), t))
    # Floating controller shapes, drifting slowly upward (periodic).
    shape_colors = ((64, 200, 140), (240, 110, 130), (110, 150, 250),
                    (240, 150, 200))
    for i in range(16):
        t = ((i * 41) % 100) / 100
        x = w * (0.08 + 0.84 * t)
        drift = ((phase * 0.25 + (i * 29) % 100 / 100) % 1.0)
        y = h * (0.92 - 0.84 * drift)
        size = u * (0.030 + 0.020 * ((i * 13) % 10) / 10)
        fill = _mix(bg, shape_colors[i % 4], 0.55 * alpha)
        kind = i % 4
        if kind == 0:
            d.polygon([(x, y - size), (x - size, y + size * 0.8),
                       (x + size, y + size * 0.8)], outline=fill,
                      width=max(1, int(u * 0.005)))
        elif kind == 1:
            d.ellipse([x - size, y - size, x + size, y + size],
                      outline=fill, width=max(1, int(u * 0.005)))
        elif kind == 2:
            d.line([(x - size * 0.8, y - size * 0.8),
                    (x + size * 0.8, y + size * 0.8)], fill=fill,
                   width=max(1, int(u * 0.005)))
            d.line([(x - size * 0.8, y + size * 0.8),
                    (x + size * 0.8, y - size * 0.8)], fill=fill,
                   width=max(1, int(u * 0.005)))
        else:
            d.rectangle([x - size * 0.85, y - size * 0.85,
                         x + size * 0.85, y + size * 0.85], outline=fill,
                        width=max(1, int(u * 0.005)))
    _ps_mark(d, cx, cy, u * 0.42 * (0.88 + 0.12 * reveal),
             _mix(bg, (245, 248, 252), alpha))
    _spaced_text(d, cx, h * 0.72, "PS4", u * 0.10,
                 _mix(bg, (245, 248, 252), alpha), tracking=0.30)


def _draw_playstation_5(img, d, w, h, phase, color, bg):
    u = min(w, h)
    cx, cy = w / 2, h * 0.42
    reveal, alpha = _sequence(phase)
    pulse = 0.5 + 0.5 * math.sin(2 * math.pi * phase)
    # Soft white halo behind the mark.
    for i in range(6, 0, -1):
        rr = u * 0.07 * i
        d.ellipse([cx - rr, cy - rr, cx + rr, cy + rr],
                  fill=_mix(bg, (255, 255, 255), 0.012 + 0.016 * pulse * alpha))
    d = ImageDraw.Draw(img)
    # Fine particles.
    for i in range(40):
        t = ((i * 47) % 100) / 100
        x = w * (0.06 + 0.88 * t)
        y = h * (((i * 31) % 100) / 100
                 + 0.03 * math.sin(2 * math.pi * phase + i)) % h
        twinkle = 0.5 + 0.5 * math.sin(2 * math.pi * phase + i * 2.3)
        r = u * 0.0035 * (0.6 + twinkle)
        d.ellipse([x - r, y - r, x + r, y + r],
                  fill=_mix(bg, (255, 255, 255), 0.65 * twinkle * alpha))
    _ps_mark(d, cx, cy, u * 0.44 * (0.88 + 0.12 * reveal),
             _mix(bg, (248, 250, 252), alpha))
    _spaced_text(d, cx, h * 0.71, "PS5", u * 0.105,
                 _mix(bg, (248, 250, 252), alpha), tracking=0.34)
    # The four shapes in a row under the wordmark.
    shape_size = u * 0.045
    _ps_shapes(d, cx - shape_size * 2.4, h * 0.815, shape_size,
               _mix(bg, (220, 228, 240), 0.85 * alpha))


_TEMPLATE_DRAWERS = {
    "acid_flash_logo": _draw_logo,
    "pulse_circle": _draw_pulse_circle,
    "spinner_arc": _draw_spinner_arc,
    "gradient_wave": _draw_gradient_wave,
    "particles": _draw_particles,
    "wave": _draw_wave,
    "progress_bar": _draw_progress_bar,
    "minimal_dot": _draw_minimal_dot,
    "ripple_circles": _draw_ripple,
    "neon_grid": _draw_neon_grid,
    "equalizer": _draw_equalizer,
    "orbit_dots": _draw_orbit,
    "matrix_rain": _draw_matrix_rain,
    "pentagram": _draw_pentagram,
    "occult_sigil": _draw_occult_sigil,
    "scorpion_harpoon": _draw_scorpion,
    "apple_style": _draw_apple_style,
    "xbox": _draw_xbox,
    "xbox_360": _draw_xbox_360,
    "xbox_one": _draw_xbox_one,
    "playstation_1": _draw_playstation_1,
    "playstation_2": _draw_playstation_2,
    "playstation_3": _draw_playstation_3,
    "playstation_4": _draw_playstation_4,
    "playstation_5": _draw_playstation_5,
}

SUPERSAMPLE = 2


def render_template_frame(template_id: str, size: tuple[int, int], phase: float,
                          color: str | None = None,
                          background: str = DEFAULT_BACKGROUND) -> Image.Image:
    """Render one template frame at *phase* in [0, 1) (periodic)."""
    get_template(template_id)
    width, height = size
    bg = hex_to_rgb(background)
    rgb = _resolve_color(color, COLOR_VARIANTS[get_template(template_id).default_color][1])
    big = Image.new("RGB", (width * SUPERSAMPLE, height * SUPERSAMPLE), bg)
    draw = ImageDraw.Draw(big)
    _TEMPLATE_DRAWERS[template_id](
        big, draw, width * SUPERSAMPLE, height * SUPERSAMPLE,
        phase % 1.0, rgb, bg)
    return big.resize((width, height), Image.Resampling.LANCZOS)


def render_template_frames(
    template_id: str,
    params: IdealParams,
    color: str | None = None,
    progress_cb: ProgressCb = None,
) -> tuple[list[Image.Image], list[Image.Image]]:
    """Return ``(intro_frames, loop_frames)`` for a template.

    The intro runs one full phase cycle with a fade-in over its first
    40 %, ending exactly at the loop's starting frame, so intro -> loop
    and loop -> loop transitions are both seamless.
    """
    get_template(template_id)
    size = params.canvas_size
    bg_img = Image.new("RGB", size, hex_to_rgb(params.background))
    intro: list[Image.Image] = []
    for i in range(params.intro_frames):
        phase = i / params.intro_frames
        frame = render_template_frame(template_id, size, phase, color,
                                      params.background)
        fade = min(1.0, (i + 1) / max(1, params.intro_frames * 0.4))
        if fade < 1.0:
            frame = Image.blend(bg_img, frame, fade)
        intro.append(frame)
        _progress(progress_cb, 0.5 * (i + 1) / params.intro_frames,
                  "Generuji úvod animace…")
    loop: list[Image.Image] = []
    for i in range(params.loop_frames):
        loop.append(render_template_frame(
            template_id, size, i / params.loop_frames, color,
            params.background))
        _progress(progress_cb, 0.5 + 0.5 * (i + 1) / params.loop_frames,
                  "Generuji smyčku animace…")
    return intro, loop


# --------------------------------------------------------------------------
# ffmpeg discovery / on-demand download
# --------------------------------------------------------------------------

FFMPEG_DOWNLOAD_URL = (
    "https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/download/"
    "latest/ffmpeg-n9.1-latest-win64-lgpl-shared.zip"
)
FFMPEG_CHECKSUMS_URL = (
    "https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/download/"
    "latest/checksums.sha256"
)
FFMPEG_DOWNLOAD_SIZE_MB = 85
FFMPEG_LICENSE = "LGPL-3.0"


@dataclass
class FfmpegDownloadInfo:
    url: str = FFMPEG_DOWNLOAD_URL
    checksums_url: str = FFMPEG_CHECKSUMS_URL
    size_mb: int = FFMPEG_DOWNLOAD_SIZE_MB
    license: str = FFMPEG_LICENSE
    filename: str = FFMPEG_DOWNLOAD_URL.rsplit("/", 1)[-1]


@dataclass
class FfmpegStatus:
    path: str | None                # ffmpeg executable, if available
    ffprobe_path: str | None = None
    needs_confirmation: bool = False
    download_info: FfmpegDownloadInfo | None = None
    downloaded: bool = False
    message: str = ""

    @property
    def available(self) -> bool:
        return self.path is not None


def ffmpeg_cache_dir() -> Path:
    """Per-user cache: ``%LOCALAPPDATA%/ACIDFlash/ffmpeg`` on Windows,
    ``~/.cache/acidflash/ffmpeg`` elsewhere."""
    if sys.platform.startswith("win"):
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "ACIDFlash" / "ffmpeg"
    xdg = os.environ.get("XDG_CACHE_HOME")
    base = Path(xdg) if xdg else Path.home() / ".cache"
    return base / "acidflash" / "ffmpeg"


def _find_tool(name: str) -> str | None:
    """Search bundled ``tools/ffmpeg``, PATH, then the download cache."""
    exe = name + (".exe" if sys.platform.startswith("win") else "")
    try:
        from src.core import bundled_tools
        bundled = bundled_tools.tool_path(name)
        if bundled:
            return bundled
        root = bundled_tools.tools_root()
        if root is not None:
            for relative in (f"ffmpeg/{exe}", f"ffmpeg/bin/{exe}", exe):
                candidate = root / relative
                if candidate.is_file():
                    return str(candidate.resolve())
    except Exception:
        pass
    on_path = shutil.which(name)
    if on_path:
        return on_path
    cached = ffmpeg_cache_dir() / exe
    if cached.is_file():
        return str(cached)
    return None


def find_ffmpeg() -> str | None:
    """Locate ffmpeg (bundled tools, PATH, download cache) or ``None``."""
    return _find_tool("ffmpeg")


def find_ffprobe() -> str | None:
    """Locate ffprobe the same way as :func:`find_ffmpeg`."""
    return _find_tool("ffprobe")


def _download_file(url: str, dest: Path, progress_cb: ProgressCb,
                   message: str) -> None:
    request = urllib.request.Request(url, headers={"User-Agent": "ACID-FLASH"})
    with urllib.request.urlopen(request, timeout=60) as response:
        total = int(response.headers.get("Content-Length") or 0)
        done = 0
        with open(dest, "wb") as handle:
            while True:
                chunk = response.read(1024 * 256)
                if not chunk:
                    break
                handle.write(chunk)
                done += len(chunk)
                if total:
                    _progress(progress_cb, done / total, message)


def _expected_sha256(checksums_text: str, filename: str) -> str | None:
    for line in checksums_text.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[-1].lstrip("*").endswith(filename):
            return parts[0].strip().lower()
    return None


def _safe_extract_ffmpeg(zip_path: Path, dest_dir: Path) -> list[str]:
    """Extract only ``bin/ffmpeg.exe``, ``bin/ffprobe.exe`` and DLLs.

    Every member is checked for path traversal (absolute paths, ``..``)
    even though non-matching members are skipped anyway; files land flat
    in *dest_dir* so the DLLs sit next to the executables.
    """
    dest_dir.mkdir(parents=True, exist_ok=True)
    extracted: list[str] = []
    with zipfile.ZipFile(zip_path) as archive:
        for info in archive.infolist():
            name = info.filename.replace("\\", "/")
            if name.endswith("/"):
                continue
            parts = [p for p in name.split("/") if p not in ("", ".")]
            if name.startswith("/") or ".." in parts or ":" in parts[0]:
                raise ValueError(f"Nebezpečná cesta v archivu: {info.filename!r}")
            if len(parts) < 2 or parts[-2] != "bin":
                continue
            base = parts[-1]
            if base.lower() not in ("ffmpeg.exe", "ffprobe.exe") \
                    and not base.lower().endswith(".dll"):
                continue
            target = (dest_dir / base).resolve()
            if dest_dir.resolve() not in target.parents:
                raise ValueError(f"Nebezpečná cesta v archivu: {info.filename!r}")
            with archive.open(info) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
            extracted.append(base)
    return extracted


def ensure_ffmpeg(confirmed: bool = False,
                  progress_cb: ProgressCb = None) -> FfmpegStatus:
    """Make sure ffmpeg is available, downloading it only if confirmed.

    Without confirmation nothing is downloaded: the returned status has
    ``needs_confirmation=True`` and a :class:`FfmpegDownloadInfo` (URL,
    ~85 MB, LGPL-3.0) for the UI to show in a confirmation dialog. With
    ``confirmed=True`` on Windows the shared LGPL build is downloaded,
    verified against ``checksums.sha256`` from the same release, and
    ``bin/ffmpeg.exe`` + ``ffprobe.exe`` + DLLs are extracted to the
    cache. On other platforms ffmpeg must come from PATH (the download
    is a Windows build).
    """
    existing = find_ffmpeg()
    if existing:
        return FfmpegStatus(path=existing, ffprobe_path=find_ffprobe(),
                            message="ffmpeg je k dispozici.")
    info = FfmpegDownloadInfo()
    if not confirmed:
        return FfmpegStatus(
            path=None, needs_confirmation=True, download_info=info,
            message=(f"Pro převod videa je potřeba stáhnout ffmpeg "
                     f"(~{info.size_mb} MB, licence {info.license})."))
    if not sys.platform.startswith("win"):
        return FfmpegStatus(
            path=None, download_info=info,
            message=("Automatické stažení ffmpeg je jen pro Windows; "
                     "nainstalujte ffmpeg do PATH."))
    cache = ffmpeg_cache_dir()
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="acid-ffmpeg-") as tmp:
        archive_path = Path(tmp) / info.filename
        _download_file(info.url, archive_path, progress_cb,
                       "Stahuji ffmpeg…")
        _progress(progress_cb, 0.95, "Ověřuji kontrolní součet…")
        request = urllib.request.Request(
            info.checksums_url, headers={"User-Agent": "ACID-FLASH"})
        with urllib.request.urlopen(request, timeout=60) as response:
            checksums = response.read().decode("utf-8", "replace")
        expected = _expected_sha256(checksums, info.filename)
        if not expected:
            raise RuntimeError("V checksums.sha256 chybí záznam pro ffmpeg; "
                               "stažení bylo zrušeno.")
        digest = hashlib.sha256()
        with open(archive_path, "rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        if digest.hexdigest().lower() != expected:
            raise RuntimeError("Kontrolní součet ffmpeg nesouhlasí; "
                               "stažený soubor byl zahozen.")
        _safe_extract_ffmpeg(archive_path, cache)
    _progress(progress_cb, 1.0, "ffmpeg je připravený.")
    return FfmpegStatus(path=find_ffmpeg(), ffprobe_path=find_ffprobe(),
                        downloaded=True, message="ffmpeg byl stažen.")


# --------------------------------------------------------------------------
# Media analysis
# --------------------------------------------------------------------------

VIDEO_EXTENSIONS = {
    ".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".3gp", ".wmv",
    ".flv", ".mpg", ".mpeg", ".ts", ".m2ts",
}


@dataclass
class MediaInfo:
    path: str
    kind: str  # 'image' | 'gif' | 'webp' | 'apng' | 'video' | 'unknown'
    format: str = ""
    width: int = 0
    height: int = 0
    fps: float = 0.0
    duration_s: float = 0.0
    frame_count: int = 1
    loop_count: int | None = None  # 0 = loops forever, None = unknown/n-a
    has_alpha: bool = False
    note: str = ""

    @property
    def loops(self) -> bool:
        return self.loop_count == 0 or (self.loop_count or 0) > 1

    @property
    def animated(self) -> bool:
        return self.frame_count > 1


def _analyze_with_pillow(path: Path) -> MediaInfo | None:
    try:
        with Image.open(path) as img:
            fmt = (img.format or "").upper()
            frames = getattr(img, "n_frames", 1)
            durations: list[float] = []
            if frames > 1:
                for i in range(frames):
                    img.seek(i)
                    durations.append(float(img.info.get("duration", 0) or 0))
                img.seek(0)
            duration_s = sum(durations) / 1000.0
            fps = frames / duration_s if duration_s > 0 else 0.0
            if fmt == "GIF":
                kind = "gif"
            elif fmt == "WEBP" and frames > 1:
                kind = "webp"
            elif fmt == "PNG" and frames > 1:
                kind = "apng"
            else:
                kind = "image"
            loop = img.info.get("loop")
            return MediaInfo(
                path=str(path), kind=kind, format=fmt,
                width=img.width, height=img.height, fps=round(fps, 3),
                duration_s=round(duration_s, 3), frame_count=frames,
                loop_count=int(loop) if loop is not None else None,
                has_alpha=img.mode in ("RGBA", "LA", "PA")
                or "transparency" in img.info,
            )
    except Exception:
        return None


def _parse_rate(value: str | None) -> float:
    if not value:
        return 0.0
    try:
        if "/" in value:
            num, den = value.split("/", 1)
            return float(num) / float(den) if float(den) else 0.0
        return float(value)
    except (ValueError, ZeroDivisionError):
        return 0.0


def _analyze_with_ffprobe(path: Path) -> MediaInfo | None:
    ffprobe = find_ffprobe()
    if not ffprobe:
        return None
    try:
        result = subprocess.run(
            [ffprobe, "-v", "error", "-select_streams", "v:0",
             "-show_streams", "-show_format", "-of", "json", str(path)],
            capture_output=True, text=True, timeout=60, check=False)
        if result.returncode != 0:
            return None
        data = json.loads(result.stdout or "{}")
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
        return None
    streams = data.get("streams") or []
    if not streams:
        return None
    stream = streams[0]
    fps = _parse_rate(stream.get("avg_frame_rate")) \
        or _parse_rate(stream.get("r_frame_rate"))
    duration = float(stream.get("duration")
                     or (data.get("format") or {}).get("duration") or 0)
    frames = int(stream.get("nb_frames") or 0)
    if not frames and fps and duration:
        frames = int(round(fps * duration))
    return MediaInfo(
        path=str(path), kind="video",
        format=str((data.get("format") or {}).get("format_name", "")),
        width=int(stream.get("width") or 0),
        height=int(stream.get("height") or 0),
        fps=round(fps, 3), duration_s=round(duration, 3),
        frame_count=max(1, frames), loop_count=None,
    )


def analyze_media(path: str | Path) -> MediaInfo:
    """Inspect a media file: type, dimensions, fps, duration, looping.

    Images/GIF/animated WebP/APNG go through Pillow; video through
    ffprobe (JSON) when available. Unrecognised files return
    ``kind='unknown'`` instead of raising.
    """
    media_path = Path(path)
    if not media_path.is_file():
        raise FileNotFoundError(f"Soubor neexistuje: {media_path}")
    is_video_ext = media_path.suffix.lower() in VIDEO_EXTENSIONS
    if not is_video_ext:
        info = _analyze_with_pillow(media_path)
        if info is not None:
            return info
    info = _analyze_with_ffprobe(media_path)
    if info is not None:
        return info
    if is_video_ext:
        return MediaInfo(path=str(media_path), kind="video",
                         note="ffprobe není k dispozici; údaje o videu "
                              "nejsou známé.")
    return MediaInfo(path=str(media_path), kind="unknown",
                     note="Formát se nepodařilo rozpoznat.")


# --------------------------------------------------------------------------
# Media conversion
# --------------------------------------------------------------------------

@dataclass
class ConvertedMedia:
    """Result of :func:`convert_media`.

    Behaves like a list of all frames (intro + loop) while also exposing
    the intro/loop split that :func:`build_bootanimation_zip` needs.
    """

    intro_frames: list[Image.Image]
    loop_frames: list[Image.Image]
    info: MediaInfo | None = None

    @property
    def frames(self) -> list[Image.Image]:
        return self.intro_frames + self.loop_frames

    def __iter__(self):
        return iter(self.frames)

    def __len__(self) -> int:
        return len(self.intro_frames) + len(self.loop_frames)

    def __getitem__(self, index):
        return self.frames[index]


def _fit_mode(src_w: int, src_h: int, dst_w: int, dst_h: int) -> str:
    """'cover' when aspect ratios are close, else 'contain'."""
    if not src_w or not src_h:
        return "cover"
    ratio = (src_w / src_h) / (dst_w / dst_h)
    return "cover" if 0.78 <= ratio <= 1.28 else "contain"


def _fit_frame(frame: Image.Image, size: tuple[int, int], background: str,
               zoom: float = 1.0) -> Image.Image:
    """Fit *frame* onto the canvas (cover/contain by aspect ratio)."""
    dst_w, dst_h = size
    bg = hex_to_rgb(background)
    img = frame.convert("RGBA")
    if _fit_mode(img.width, img.height, dst_w, dst_h) == "cover":
        scale = max(dst_w / img.width, dst_h / img.height) * zoom
        new = (max(dst_w, round(img.width * scale)),
               max(dst_h, round(img.height * scale)))
        resized = img.resize(new, Image.Resampling.LANCZOS)
        x = (new[0] - dst_w) // 2
        y = (new[1] - dst_h) // 2
        cropped = resized.crop((x, y, x + dst_w, y + dst_h))
        canvas = Image.new("RGBA", size, bg + (255,))
        canvas.alpha_composite(cropped)
        return canvas.convert("RGB")
    scale = min(dst_w / img.width, dst_h / img.height) * zoom
    new = (max(1, round(img.width * scale)), max(1, round(img.height * scale)))
    resized = img.resize(new, Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", size, bg + (255,))
    canvas.alpha_composite(resized, ((dst_w - new[0]) // 2,
                                     (dst_h - new[1]) // 2))
    return canvas.convert("RGB")


def _pulse_loop(frame: Image.Image, count: int) -> list[Image.Image]:
    """Static frame with a gentle brightness pulse as a seamless loop."""
    frames = []
    for i in range(count):
        factor = 1.0 + 0.035 * math.sin(2 * math.pi * i / count)
        frames.append(ImageEnhance.Brightness(frame).enhance(factor)
                      if abs(factor - 1.0) > 0.001 else frame.copy())
    return frames


def _fade_in(frames: list[Image.Image], background: str,
             fade_seconds: float, fps: int) -> list[Image.Image]:
    if not frames:
        return frames
    bg = Image.new("RGB", frames[0].size, hex_to_rgb(background))
    fade_frames = max(1, min(len(frames), round(fade_seconds * fps)))
    out = []
    for i, frame in enumerate(frames):
        if i < fade_frames:
            out.append(Image.blend(bg, frame, (i + 1) / fade_frames))
        else:
            out.append(frame)
    return out


def _cap_frames(intro: list[Image.Image], loop: list[Image.Image],
                max_frames: int) -> tuple[list[Image.Image], list[Image.Image]]:
    """Trim/subsample so intro + loop fits the frame budget."""
    while len(intro) + len(loop) > max_frames and len(loop) > 8:
        loop = loop[::2] if len(loop) > 16 else loop[:-1]
    while len(intro) + len(loop) > max_frames and len(intro) > 8:
        intro = intro[:-1]
    return intro, loop


def _convert_still(path: Path, params: IdealParams,
                   progress_cb: ProgressCb) -> ConvertedMedia:
    """Still image: Ken Burns + fade intro, static pulse loop."""
    with Image.open(path) as img:
        img.load()
        source = img.convert("RGBA")
    size = params.canvas_size
    intro = []
    for i in range(params.intro_frames):
        t = i / max(1, params.intro_frames - 1)
        zoom = 1.0 + 0.06 * (t * t * (3 - 2 * t))  # gentle Ken Burns
        intro.append(_fit_frame(source, size, params.background, zoom))
        _progress(progress_cb, 0.8 * (i + 1) / params.intro_frames,
                  "Převádím obrázek…")
    intro = _fade_in(intro, params.background, 0.5, params.fps)
    # Loop keeps the final Ken Burns zoom so intro -> loop is seamless;
    # the pulse starts at neutral brightness for the same reason.
    loop_base = _fit_frame(source, size, params.background, 1.06)
    loop = _pulse_loop(loop_base, params.loop_frames)
    _progress(progress_cb, 1.0, "Hotovo.")
    return ConvertedMedia(intro, loop)


def _load_animated_frames(path: Path, background: str
                          ) -> tuple[list[Image.Image], list[float]]:
    """Return (RGBA frames composited on background, durations in ms)."""
    frames: list[Image.Image] = []
    durations: list[float] = []
    bg = hex_to_rgb(background)
    with Image.open(path) as img:
        count = getattr(img, "n_frames", 1)
        for i in range(count):
            img.seek(i)
            frame = img.convert("RGBA")
            canvas = Image.new("RGBA", frame.size, bg + (255,))
            canvas.alpha_composite(frame)
            frames.append(canvas.convert("RGB"))
            durations.append(float(img.info.get("duration", 0) or 0))
    if not any(durations):
        durations = [100.0] * len(frames)  # assume 10 fps
    return frames, durations


def _resample(frames: list[Image.Image], durations_ms: list[float],
              fps: int, seconds: float, size: tuple[int, int],
              background: str) -> list[Image.Image]:
    """Resample a timed frame sequence to *fps* for *seconds* seconds."""
    starts: list[float] = []
    total = 0.0
    for duration in durations_ms:
        starts.append(total)
        total += max(duration, 10.0) / 1000.0
    count = max(1, round(seconds * fps))
    out = []
    index = 0
    for i in range(count):
        t = (i / fps) % total if total > 0 else 0.0
        while index + 1 < len(frames) and starts[index + 1] <= t:
            index += 1
        if starts[index] > t:  # wrapped around
            index = 0
            while index + 1 < len(frames) and starts[index + 1] <= t:
                index += 1
        out.append(_fit_frame(frames[index], size, background))
    return out


def _convert_animated(path: Path, params: IdealParams, info: MediaInfo,
                      progress_cb: ProgressCb) -> ConvertedMedia:
    frames, durations = _load_animated_frames(path, params.background)
    cycle_s = sum(max(d, 10.0) for d in durations) / 1000.0
    size = params.canvas_size
    _progress(progress_cb, 0.4, "Převzorkovávám animaci…")
    if info.loops:
        # One source cycle is the loop; the intro is the same cycle with
        # a fade-in. Very long cycles are capped at ~4 s.
        segment = min(cycle_s, 4.0)
        loop = _resample(frames, durations, params.fps, segment, size,
                         params.background)
        intro = _fade_in([f.copy() for f in loop], params.background,
                         0.5, params.fps)
    else:
        intro = _resample(frames, durations, params.fps,
                          min(cycle_s, 4.0), size, params.background)
        intro = _fade_in(intro, params.background, 0.4, params.fps)
        loop = _pulse_loop(intro[-1], params.loop_frames)
    intro, loop = _cap_frames(intro, loop, params.max_frames)
    _progress(progress_cb, 1.0, "Hotovo.")
    return ConvertedMedia(intro, loop)


def _convert_video(path: Path, params: IdealParams, info: MediaInfo,
                   progress_cb: ProgressCb, start_s: float,
                   intro_seconds: float) -> ConvertedMedia:
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError(
            "Pro převod videa je potřeba ffmpeg. Zavolejte ensure_ffmpeg() "
            "a po potvrzení uživatele ensure_ffmpeg(confirmed=True).")
    width, height = params.canvas_size
    bg_hex = params.background.lstrip("#")
    if _fit_mode(info.width, info.height, width, height) == "cover":
        vf = (f"fps={params.fps},"
              f"scale={width}:{height}:force_original_aspect_ratio=increase,"
              f"crop={width}:{height}")
    else:
        vf = (f"fps={params.fps},"
              f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
              f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=0x{bg_hex}")
    duration = min(intro_seconds, 4.0)
    with tempfile.TemporaryDirectory(prefix="acid-bootanim-") as tmp:
        pattern = str(Path(tmp) / "%05d.png")
        argv = [ffmpeg, "-hide_banner", "-loglevel", "error",
                "-ss", f"{max(0.0, start_s):.3f}", "-i", str(path),
                "-t", f"{duration:.3f}", "-vf", vf,
                "-frames:v", str(params.max_frames), pattern]
        _progress(progress_cb, 0.2, "Extrahuji snímky z videa (ffmpeg)…")
        try:
            result = subprocess.run(argv, capture_output=True, text=True,
                                    timeout=300, check=False)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("Převod videa trval příliš dlouho "
                               "(timeout 300 s).") from exc
        if result.returncode != 0:
            tail = (result.stderr or "").strip().splitlines()[-3:]
            raise RuntimeError("ffmpeg selhal: " + " ".join(tail))
        frame_paths = sorted(Path(tmp).glob("*.png"))
        if not frame_paths:
            raise RuntimeError("Z videa se nepodařilo získat žádné snímky.")
        intro = []
        for frame_path in frame_paths:
            with Image.open(frame_path) as frame:
                intro.append(frame.convert("RGB").resize(
                    params.canvas_size, Image.Resampling.LANCZOS)
                    if frame.size != params.canvas_size
                    else frame.convert("RGB"))
    intro = _fade_in(intro, params.background, 0.4, params.fps)
    loop = _pulse_loop(intro[-1], params.loop_frames)
    intro, loop = _cap_frames(intro, loop, params.max_frames)
    _progress(progress_cb, 1.0, "Hotovo.")
    return ConvertedMedia(intro, loop)


def convert_media(path: str | Path, params: IdealParams,
                  progress_cb: ProgressCb = None,
                  start_s: float = 0.0,
                  intro_seconds: float = 4.0) -> ConvertedMedia:
    """Convert a user's media file to boot-animation frames.

    Returns a :class:`ConvertedMedia` (list-like over all frames, with
    ``intro_frames`` / ``loop_frames`` split). Still images get a Ken
    Burns + fade intro and a gently pulsing static loop; looping
    GIF/WebP/APNG sources loop one source cycle; non-looping animations
    and videos play up to ~4 s as the intro and then pulse on the last
    frame. ``start_s`` selects the video segment offset.
    """
    media_path = Path(path)
    info = analyze_media(media_path)
    if info.kind == "unknown":
        raise ValueError(f"Nepodporovaný formát souboru: {media_path.name}")
    if info.kind == "image":
        result = _convert_still(media_path, params, progress_cb)
    elif info.kind in ("gif", "webp", "apng"):
        result = _convert_animated(media_path, params, info, progress_cb)
    else:  # video
        result = _convert_video(media_path, params, info, progress_cb,
                                start_s, intro_seconds)
    result.info = info
    return result


# --------------------------------------------------------------------------
# desc.txt and `wm size` parsing
# --------------------------------------------------------------------------

@dataclass
class DescPart:
    type: str            # 'c' (play once) or 'p' (loop until boot done)
    count: int           # repetitions; 0 = forever for 'p'
    pause: int           # pause in frames after the part
    path: str            # folder inside the zip, e.g. 'part0'
    background: str = ""  # optional '#RRGGBB'


@dataclass
class BootDesc:
    width: int
    height: int
    fps: int
    parts: list[DescPart] = field(default_factory=list)


def parse_desc(text: str) -> BootDesc:
    """Parse ``desc.txt`` content. Raises ``ValueError`` on bad input."""
    lines = [line.strip() for line in text.replace("\r\n", "\n").split("\n")]
    lines = [line for line in lines if line and not line.startswith("#")]
    if not lines:
        raise ValueError("desc.txt je prázdný.")
    head = lines[0].split()
    if len(head) < 3:
        raise ValueError(f"Neplatný první řádek desc.txt: {lines[0]!r}")
    try:
        width, height, fps = (int(head[0]), int(head[1]), int(head[2]))
    except ValueError as exc:
        raise ValueError(f"Neplatný první řádek desc.txt: {lines[0]!r}") from exc
    parts: list[DescPart] = []
    for line in lines[1:]:
        fields = line.split()
        if len(fields) < 4 or fields[0] not in ("c", "p"):
            continue  # tolerate vendor extensions / dynamic-colour lines
        try:
            count, pause = int(fields[1]), int(fields[2])
        except ValueError:
            continue
        background = fields[4] if len(fields) > 4 and fields[4].startswith("#") else ""
        parts.append(DescPart(fields[0], count, pause, fields[3], background))
    if not parts:
        raise ValueError("desc.txt neobsahuje žádnou část animace.")
    return BootDesc(width, height, fps, parts)


def format_desc(desc: BootDesc) -> str:
    """Serialise a :class:`BootDesc` with LF line endings."""
    lines = [f"{desc.width} {desc.height} {desc.fps}"]
    for part in desc.parts:
        line = f"{part.type} {part.count} {part.pause} {part.path}"
        if part.background:
            line += f" {part.background}"
        lines.append(line)
    return "\n".join(lines) + "\n"


@dataclass
class WmSize:
    physical: tuple[int, int] | None = None
    override: tuple[int, int] | None = None

    @property
    def width(self) -> int:
        size = self.override or self.physical
        return size[0] if size else 0

    @property
    def height(self) -> int:
        size = self.override or self.physical
        return size[1] if size else 0

    def __iter__(self):
        yield self.width
        yield self.height


def parse_wm_size(text: str) -> WmSize:
    """Parse ``adb shell wm size`` output (Physical / Override size).

    The effective size is the override when present. Unpacks as
    ``width, height = parse_wm_size(text)``.
    """
    physical = override = None
    for line in text.splitlines():
        match = re.search(r"(Physical|Override) size:\s*(\d+)x(\d+)", line)
        if match:
            size = (int(match.group(2)), int(match.group(3)))
            if match.group(1) == "Physical":
                physical = size
            else:
                override = size
    if physical is None and override is None:
        raise ValueError(f"Ve výstupu wm size chybí rozlišení: {text!r}")
    return WmSize(physical=physical, override=override)


# --------------------------------------------------------------------------
# bootanimation.zip packing and validation
# --------------------------------------------------------------------------

@dataclass
class BootAnimationResult:
    path: str
    size_bytes: int
    intro_count: int
    loop_count: int
    width: int
    height: int
    fps: int

    def __fspath__(self) -> str:
        return self.path


def _shared_palette(frames: Sequence[Image.Image], colors: int,
                    background: str) -> Image.Image:
    """Build one palette image from sampled frames (+ background swatch)."""
    samples = list(frames[:: max(1, len(frames) // 12)])[:12]
    thumb_w = 160
    thumbs = []
    for frame in samples:
        ratio = thumb_w / frame.width
        thumbs.append(frame.resize(
            (thumb_w, max(1, round(frame.height * ratio))),
            Image.Resampling.LANCZOS))
    montage_h = sum(t.height for t in thumbs) + 16
    montage = Image.new("RGB", (thumb_w, montage_h), hex_to_rgb(background))
    y = 0
    for thumb in thumbs:
        montage.paste(thumb, (0, y))
        y += thumb.height
    montage.paste(Image.new("RGB", (thumb_w, 16), hex_to_rgb(background)),
                  (0, y))
    return montage.quantize(colors=colors, method=Image.Quantize.MEDIANCUT)


def _quantized_png_bytes(frame: Image.Image, palette: Image.Image,
                         dither: bool) -> bytes:
    quantized = frame.quantize(
        palette=palette,
        dither=Image.Dither.FLOYDSTEINBERG if dither else Image.Dither.NONE)
    buffer = io.BytesIO()
    quantized.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def build_bootanimation_zip(
    frames_intro: Sequence[Image.Image],
    frames_loop: Sequence[Image.Image],
    params: IdealParams,
    out_path: str | Path,
    background: str | None = None,
    dither: bool = False,
    audio_path: str | Path | None = None,
    progress_cb: ProgressCb = None,
) -> BootAnimationResult:
    """Pack intro + loop frames into a valid ``bootanimation.zip``.

    ``desc.txt`` (LF endings) declares ``c 1 0 part0 #RRGGBB`` then
    ``p 0 0 part1``; frames are palette PNGs sharing one palette
    (``params.palette_colors`` colours), numbered ``00000.png``..., and
    every ZIP entry is STORED as the Android player requires. Frames of
    a different size are resized to the canvas. An empty intro falls
    back to the first loop frame.

    ``audio_path`` optionally embeds a WAV file as ``audio.wav`` (the
    AOSP player plays it during the animation). Support is inconsistent
    across OEM players -- many ignore it -- so it is strictly optional.
    The file is validated as real WAV before packing.
    """
    audio_bytes = None
    if audio_path is not None:
        audio_file = Path(audio_path)
        if not audio_file.is_file():
            raise FileNotFoundError(f"Zvukový soubor neexistuje: {audio_file}")
        try:
            with wave.open(str(audio_file), "rb") as wav:
                if wav.getnframes() == 0:
                    raise ValueError("WAV soubor je prázdný.")
        except (wave.Error, EOFError) as exc:
            raise ValueError(
                f"Soubor {audio_file.name} není platný WAV: {exc}") from exc
        audio_bytes = audio_file.read_bytes()
    if not frames_loop:
        raise ValueError("Smyčka animace nesmí být prázdná.")
    intro = list(frames_intro) or [frames_loop[0]]
    loop = list(frames_loop)
    bg = background or params.background
    size = params.canvas_size

    def prepared(frames: list[Image.Image]) -> list[Image.Image]:
        out = []
        for frame in frames:
            rgb = frame.convert("RGB")
            if rgb.size != size:
                rgb = rgb.resize(size, Image.Resampling.LANCZOS)
            out.append(rgb)
        return out

    intro, loop = prepared(intro), prepared(loop)
    palette = _shared_palette(intro + loop, params.palette_colors, bg)
    desc = BootDesc(params.canvas_width, params.canvas_height, params.fps, [
        DescPart("c", 1, 0, "part0", bg),
        DescPart("p", 0, 0, "part1"),
    ])
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    total = len(intro) + len(loop)
    done = 0
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_STORED) as archive:
        archive.writestr("desc.txt", format_desc(desc))
        for folder, frames in (("part0", intro), ("part1", loop)):
            archive.writestr(folder + "/", "")
            for index, frame in enumerate(frames):
                archive.writestr(
                    f"{folder}/{index:05d}.png",
                    _quantized_png_bytes(frame, palette, dither))
                done += 1
                _progress(progress_cb, done / total, "Balím bootanimation.zip…")
        if audio_bytes is not None:
            archive.writestr("audio.wav", audio_bytes)
    return BootAnimationResult(
        path=str(out), size_bytes=out.stat().st_size,
        intro_count=len(intro), loop_count=len(loop),
        width=params.canvas_width, height=params.canvas_height,
        fps=params.fps)


@dataclass
class ValidationReport:
    valid: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    width: int = 0
    height: int = 0
    fps: int = 0
    part_counts: dict[str, int] = field(default_factory=dict)
    size_bytes: int = 0
    stored: bool = False
    desc: BootDesc | None = None


def validate_bootanimation_zip(path: str | Path) -> ValidationReport:
    """Validate a ``bootanimation.zip`` and return a structured report."""
    zip_path = Path(path)
    report = ValidationReport(valid=False)
    if not zip_path.is_file():
        report.errors.append(f"Soubor neexistuje: {zip_path}")
        return report
    report.size_bytes = zip_path.stat().st_size
    try:
        archive = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile:
        report.errors.append("Soubor není platný ZIP archiv.")
        return report
    with archive:
        infos = archive.infolist()
        names = [info.filename for info in infos]
        compressed = [info.filename for info in infos
                      if info.compress_type != zipfile.ZIP_STORED]
        report.stored = not compressed
        if compressed:
            report.errors.append(
                "Položky ZIP musí být STORED (bez komprese), komprimované: "
                + ", ".join(compressed[:5]))
        if "desc.txt" not in names:
            report.errors.append("Chybí desc.txt.")
            return report
        raw_desc = archive.read("desc.txt")
        if b"\r\n" in raw_desc:
            report.warnings.append("desc.txt má CRLF konce řádků; "
                                   "některé přehrávače vyžadují LF.")
        try:
            desc = parse_desc(raw_desc.decode("utf-8", "replace"))
        except ValueError as exc:
            report.errors.append(str(exc))
            return report
        report.desc = desc
        report.width, report.height, report.fps = desc.width, desc.height, desc.fps
        if not (1 <= desc.fps <= 60):
            report.warnings.append(f"Neobvyklé FPS v desc.txt: {desc.fps}.")
        for part in desc.parts:
            frames = sorted(n for n in names
                            if n.startswith(part.path + "/")
                            and n.lower().endswith(".png"))
            report.part_counts[part.path] = len(frames)
            if not frames:
                report.errors.append(f"Část {part.path} nemá žádné PNG snímky.")
                continue
            expected = [f"{part.path}/{i:05d}.png" for i in range(len(frames))]
            if frames != expected:
                report.warnings.append(
                    f"Snímky v {part.path} nejsou číslované souvisle od 00000.")
            for name in frames[:: max(1, len(frames) // 8)][:8]:
                try:
                    with Image.open(io.BytesIO(archive.read(name))) as frame:
                        if frame.size != (desc.width, desc.height):
                            report.errors.append(
                                f"Snímek {name} má rozměr {frame.size}, "
                                f"desc.txt uvádí {(desc.width, desc.height)}.")
                            break
                except Exception:
                    report.errors.append(f"Snímek {name} není platné PNG.")
                    break
    if "audio.wav" in names:
        report.warnings.append(
            "Animace obsahuje audio.wav; podpora zvuku je mezi výrobci "
            "nejednotná a mnoho přehrávačů ho ignoruje.")
    if report.size_bytes > 25 * 1024 * 1024:
        report.warnings.append(
            f"Animace je velká ({report.size_bytes / 1048576:.1f} MB); "
            "může zpomalit start zařízení.")
    report.valid = not report.errors
    return report


# --------------------------------------------------------------------------
# Magisk module and Xiaomi .mtz export
# --------------------------------------------------------------------------

# Device path prefix -> path inside a Magisk module (systemless overlay).
_MAGISK_PREFIXES = (
    ("/system/product/", "system/product/"),
    ("/product/", "system/product/"),
    ("/system/system_ext/", "system/system_ext/"),
    ("/system_ext/", "system/system_ext/"),
    ("/oem/", "system/oem/"),
    ("/system/", "system/"),
)


def magisk_module_path(target_path: str) -> str:
    """Map a device path to its path inside a Magisk module.

    ``/system/media/...`` -> ``system/media/...``,
    ``/product/media/...`` -> ``system/product/media/...``,
    ``/oem/media/...`` -> ``system/oem/media/...``. Vendor partitions
    Magisk cannot overlay (``/my_product``, ``/odm`` ...) raise
    ``ValueError`` -- those devices need a direct root write instead.
    """
    normalized = "/" + target_path.strip().lstrip("/")
    for prefix, replacement in _MAGISK_PREFIXES:
        if normalized.startswith(prefix):
            return replacement + normalized[len(prefix):]
    raise ValueError(
        f"Cíl {target_path!r} nelze namapovat do Magisk modulu "
        "(podporováno: /system, /product, /system_ext, /oem).")


@dataclass
class ExportResult:
    path: str
    size_bytes: int
    target_path: str = ""
    module_path: str = ""
    experimental: bool = False

    def __fspath__(self) -> str:
        return self.path


_MAGISK_UPDATE_BINARY = """#!/sbin/sh
# Magisk module installer stub (standard Magisk template behaviour).
umask 022
ui_print() { echo "$1"; }
require_new_magisk() {
  ui_print "*******************************"
  ui_print " Please install Magisk v20.4+! "
  ui_print "*******************************"
  exit 1
}
OUTFD=$2
ZIPFILE=$3
mount /data 2>/dev/null
[ -f /data/adb/magisk/util_functions.sh ] || require_new_magisk
. /data/adb/magisk/util_functions.sh
[ $MAGISK_VER_CODE -lt 20400 ] && require_new_magisk
install_module
exit 0
"""


def build_magisk_module(bootanimation_zip: str | Path,
                        out_path: str | Path,
                        target_path: str = "/system/media/bootanimation.zip",
                        version: str = "v1.0",
                        version_code: int = 1) -> ExportResult:
    """Wrap a ``bootanimation.zip`` in an installable Magisk module.

    The module overlays the animation onto *target_path* systemlessly.
    The outer module ZIP may be deflated; the inner
    ``bootanimation.zip`` keeps its STORED entries untouched.
    """
    source = Path(bootanimation_zip)
    if not source.is_file():
        raise FileNotFoundError(f"Soubor neexistuje: {source}")
    module_path = magisk_module_path(target_path)
    module_prop = (
        "id=acid_flash_bootanim\n"
        "name=ACID FLASH Boot Animation\n"
        f"version={version}\n"
        f"versionCode={version_code}\n"
        "author=ACID FLASH\n"
        "description=Boot animace vytvořená v ACID FLASH "
        f"(cíl: {target_path}).\n"
    )
    customize = (
        "#!/system/bin/sh\n"
        'ui_print "- ACID FLASH boot animace"\n'
        f'ui_print "- Cíl: {target_path}"\n'
        f'set_perm "$MODPATH/{module_path}" 0 0 0644\n'
    )
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("module.prop", module_prop)
        archive.writestr("customize.sh", customize)
        archive.writestr("META-INF/com/google/android/update-binary",
                         _MAGISK_UPDATE_BINARY)
        archive.writestr("META-INF/com/google/android/updater-script",
                         "#MAGISK\n")
        archive.write(source, module_path)
    return ExportResult(path=str(out), size_bytes=out.stat().st_size,
                        target_path=target_path, module_path=module_path)


def build_xiaomi_mtz(bootanimation_zip: str | Path,
                     out_path: str | Path,
                     title: str = "ACID FLASH Boot Animation",
                     author: str = "ACID FLASH",
                     version: str = "1.0") -> ExportResult:
    """Export as a Xiaomi theme package (``.mtz``). EXPERIMENTAL.

    An ``.mtz`` is a ZIP with ``description.xml`` (title/author/version)
    and ``bootanimation.zip`` in the root. Whether a given MIUI/HyperOS
    build accepts third-party boot animations from a theme varies, hence
    the experimental flag in the result.
    """
    source = Path(bootanimation_zip)
    if not source.is_file():
        raise FileNotFoundError(f"Soubor neexistuje: {source}")
    description = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<theme>\n"
        f"    <title>{xml_escape(title)}</title>\n"
        f"    <author>{xml_escape(author)}</author>\n"
        f"    <version>{xml_escape(version)}</version>\n"
        "    <description>Boot animace vytvořená v ACID FLASH.</description>\n"
        "</theme>\n"
    )
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("description.xml", description)
        archive.write(source, "bootanimation.zip")
    return ExportResult(path=str(out), size_bytes=out.stat().st_size,
                        experimental=True)


# --------------------------------------------------------------------------
# Preview and size estimation
# --------------------------------------------------------------------------

def render_preview_frames(source, max_size: tuple[int, int] | int = (270, 480),
                          params: IdealParams | None = None,
                          color: str | None = None,
                          max_frames: int = 30) -> list[Image.Image]:
    """Small frames for a UI preview.

    *source* may be a template id (rendered with *params*, or a default
    1080x2400 profile), a :class:`ConvertedMedia`, an
    ``(intro, loop)`` tuple, or a plain list of frames. Frames are
    fitted into *max_size* preserving aspect ratio and subsampled to at
    most *max_frames*.
    """
    if isinstance(max_size, int):
        max_size = (max_size, max_size)
    if isinstance(source, str):
        use_params = params or ideal_params(DeviceProfile(1080, 2400))
        _, frames = render_template_frames(source, use_params, color)
    elif isinstance(source, ConvertedMedia):
        frames = source.loop_frames or source.frames
    elif isinstance(source, tuple) and len(source) == 2:
        frames = list(source[1]) or list(source[0])
    else:
        frames = list(source)
    if len(frames) > max_frames:
        step = len(frames) / max_frames
        frames = [frames[int(i * step)] for i in range(max_frames)]
    previews = []
    for frame in frames:
        preview = frame.convert("RGB").copy()
        preview.thumbnail(max_size, Image.Resampling.LANCZOS)
        previews.append(preview)
    return previews


def estimate_size(params: IdealParams,
                  frames: Sequence[Image.Image] | None = None,
                  frame_count: int | None = None) -> int:
    """Estimate the ``bootanimation.zip`` size in bytes.

    With *frames*, a sample is really palette-encoded and extrapolated;
    without them a per-pixel heuristic for the purpose/tier is used.
    """
    total = frame_count or (len(frames) if frames else params.total_frames)
    if frames:
        palette = _shared_palette(list(frames), params.palette_colors,
                                  params.background)
        sample = list(frames[:: max(1, len(frames) // 6)])[:6]
        sizes = []
        for frame in sample:
            rgb = frame.convert("RGB")
            if rgb.size != params.canvas_size:
                rgb = rgb.resize(params.canvas_size, Image.Resampling.LANCZOS)
            sizes.append(len(_quantized_png_bytes(rgb, palette, False)))
        average = sum(sizes) / len(sizes)
        return int(average * total + 4096)
    bytes_per_pixel = 0.06 if params.purpose == "template" else 0.30
    if params.palette_colors <= 128:
        bytes_per_pixel *= 0.8
    per_frame = params.canvas_width * params.canvas_height * bytes_per_pixel
    return int(per_frame * total + 4096)


# --------------------------------------------------------------------------
# Bundled default animations (src/core/data/boot_animations/)
# --------------------------------------------------------------------------

#: Bundled default animations live next to this module, exactly like the
#: device database / driver catalogue data, so PyInstaller only has to
#: ship ``src/core/data/`` for them to work in the dist build.
BOOT_ANIMATIONS_DIR = Path(__file__).resolve().parent / "data" / "boot_animations"
BOOT_ANIMATIONS_MANIFEST = BOOT_ANIMATIONS_DIR / "manifest.json"


@dataclass
class DefaultAnimation:
    """One ready-made animation from the bundled catalogue."""

    id: str
    name: str
    description: str
    file: str
    preview: str
    colors: list[str] = field(default_factory=list)
    width: int = 0
    height: int = 0
    fps: int = 30
    intro_frames: int = 0
    loop_frames: int = 0
    size_bytes: int = 0
    sha256: str = ""
    data_dir: Path = BOOT_ANIMATIONS_DIR

    @property
    def path(self) -> Path:
        """Path to the bundled ``bootanimation.zip`` for this animation."""
        return self.data_dir / self.file

    @property
    def preview_path(self) -> Path:
        return self.data_dir / self.preview


def list_default_animations(
        data_dir: str | Path | None = None) -> list[DefaultAnimation]:
    """Read the bundled catalogue manifest (offline, no generation)."""
    directory = Path(data_dir) if data_dir else BOOT_ANIMATIONS_DIR
    manifest_path = directory / "manifest.json"
    if not manifest_path.is_file():
        return []
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    entries = payload.get("animations", payload) if isinstance(payload, dict) \
        else payload
    animations = []
    for entry in entries:
        animations.append(DefaultAnimation(
            id=entry["id"], name=entry.get("name", entry["id"]),
            description=entry.get("description", ""),
            file=entry["file"], preview=entry.get("preview", ""),
            colors=list(entry.get("colors", [])),
            width=int(entry.get("width", 0)), height=int(entry.get("height", 0)),
            fps=int(entry.get("fps", 30)),
            intro_frames=int(entry.get("intro_frames", 0)),
            loop_frames=int(entry.get("loop_frames", 0)),
            size_bytes=int(entry.get("size_bytes", 0)),
            sha256=entry.get("sha256", ""), data_dir=directory))
    return animations


def load_default_animation(animation_id: str,
                           data_dir: str | Path | None = None
                           ) -> DefaultAnimation:
    """Return one bundled animation (``.path`` = ZIP, ``.preview_path``)."""
    for animation in list_default_animations(data_dir):
        if animation.id == animation_id:
            if not animation.path.is_file():
                raise FileNotFoundError(
                    f"Přibalená animace chybí: {animation.path}")
            return animation
    raise ValueError(f"Neznámá výchozí animace: {animation_id!r}")


def _read_bootanimation_frames(
        path: str | Path) -> tuple[BootDesc, list[Image.Image], list[Image.Image]]:
    """Read (desc, intro_frames, loop_frames) from a bootanimation.zip."""
    with zipfile.ZipFile(path) as archive:
        desc = parse_desc(archive.read("desc.txt").decode("utf-8", "replace"))
        part_frames: list[list[Image.Image]] = []
        for part in desc.parts:
            names = sorted(n for n in archive.namelist()
                           if n.startswith(part.path + "/")
                           and n.lower().endswith(".png"))
            frames = []
            for name in names:
                with Image.open(io.BytesIO(archive.read(name))) as frame:
                    frames.append(frame.convert("RGB"))
            part_frames.append(frames)
    intro = part_frames[0] if part_frames else []
    loop = part_frames[1] if len(part_frames) > 1 else intro
    return desc, intro, loop


def adapt_default_animation(
        animation: str | DefaultAnimation,
        profile_or_params: DeviceProfile | IdealParams,
        out_path: str | Path,
        progress_cb: ProgressCb = None) -> BootAnimationResult:
    """Adapt a bundled default animation to a concrete device.

    When the ideal canvas and fps already match the bundled file it is
    copied as-is; otherwise its frames are rescaled to the device's
    ideal canvas and repacked (fresh ``desc.txt``, STORED entries,
    shared palette).
    """
    default = animation if isinstance(animation, DefaultAnimation) \
        else load_default_animation(animation)
    params = profile_or_params if isinstance(profile_or_params, IdealParams) \
        else ideal_params(profile_or_params, purpose="template")
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    if (default.width, default.height, default.fps) == \
            (params.canvas_width, params.canvas_height, params.fps):
        shutil.copyfile(default.path, out)
        _progress(progress_cb, 1.0, "Animace odpovídá zařízení, použita přímo.")
        return BootAnimationResult(
            path=str(out), size_bytes=out.stat().st_size,
            intro_count=default.intro_frames, loop_count=default.loop_frames,
            width=default.width, height=default.height, fps=default.fps)
    desc, intro, loop = _read_bootanimation_frames(default.path)
    background = next((p.background for p in desc.parts if p.background),
                      params.background)
    _progress(progress_cb, 0.3, "Přeškálovávám animaci pro zařízení…")
    result = build_bootanimation_zip(
        intro, loop, params, out, background=background,
        progress_cb=progress_cb)
    _progress(progress_cb, 1.0, "Hotovo.")
    return result


def adapt_bootanimation_zip(source_zip: str | Path, params: IdealParams,
                            out_path: str | Path,
                            progress_cb: ProgressCb = None) -> BootAnimationResult:
    """Adapt any existing bootanimation.zip to a device's ideal params.

    Used for library entries: frames are rescaled to the ideal canvas
    and repacked (fresh desc.txt, STORED, shared palette); an exact
    canvas/fps match is copied as-is.
    """
    desc, intro, loop = _read_bootanimation_frames(Path(source_zip))
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    if (desc.width, desc.height, desc.fps) == \
            (params.canvas_width, params.canvas_height, params.fps):
        shutil.copyfile(source_zip, out)
        return BootAnimationResult(
            path=str(out), size_bytes=out.stat().st_size,
            intro_count=len(intro), loop_count=len(loop),
            width=desc.width, height=desc.height, fps=desc.fps)
    background = next((part.background for part in desc.parts if part.background),
                      params.background)
    return build_bootanimation_zip(intro, loop, params, out,
                                   background=background,
                                   progress_cb=progress_cb)


# --------------------------------------------------------------------------
# Samsung QMG export (honest status: NOT verified, no reliable encoder)
# --------------------------------------------------------------------------

QMG_WARNING = (
    "Samsung QMG export NENÍ ověřený na reálném zařízení. Formát QMG "
    "(Qmage) je proprietární a Samsung ho nikdy nezdokumentoval; veřejně "
    "je známá jen hrubá struktura hlavičky, ne spolehlivý popis komprese "
    "snímků. Chybějící nebo neplatný bootsamsungloop.qmg může způsobit "
    "bootloop. Před jakýmkoli zásahem zálohujte původní soubory "
    "bootsamsung.qmg a bootsamsungloop.qmg a mějte připravenou cestu "
    "k obnově (TWRP / Odin)."
)


class SamsungQmgUnsupportedError(RuntimeError):
    """Raised instead of pretending to encode Samsung's QMG format."""


@dataclass
class QmgExportResult:
    bootsamsung_path: str
    bootsamsungloop_path: str
    warning: str = QMG_WARNING
    verified: bool = False


def build_samsung_qmg(frames_intro: Sequence[Image.Image],
                      frames_loop: Sequence[Image.Image],
                      params: IdealParams,
                      out_dir: str | Path,
                      confirmed: bool = False) -> QmgExportResult:
    """Samsung ``bootsamsung.qmg`` + ``bootsamsungloop.qmg`` export.

    HONEST STATUS: this does **not** produce QMG files. Research
    (2026-12) found only a partial public description of the QMG/Qmage
    header; the frame compression is proprietary and undocumented, and
    even projects that claim QMG export state they have not verified it
    on a real phone. Writing guessed bytes into ``/system/media`` risks
    a bootloop, so ACID FLASH refuses to fake it:

    * without ``confirmed=True`` it raises ``PermissionError`` carrying
      :data:`QMG_WARNING` (the UI must show it and ask explicitly),
    * with confirmation it raises :class:`SamsungQmgUnsupportedError`
      with the same warning and points to
      :func:`export_samsung_theme_designer_frames`, which produces the
      PNG sequences Samsung Theme Designer needs to build real QMG
      files (the documented community route).
    """
    if not confirmed:
        raise PermissionError(QMG_WARNING)
    raise SamsungQmgUnsupportedError(
        QMG_WARNING + " ACID FLASH proto QMG soubory negeneruje. "
        "Použijte export_samsung_theme_designer_frames() a Samsung "
        "Theme Designer, nebo bootanimation.zip / Magisk modul, pokud "
        "je zařízení podporuje.")


def export_samsung_theme_designer_frames(
        frames_intro: Sequence[Image.Image],
        frames_loop: Sequence[Image.Image],
        params: IdealParams,
        out_dir: str | Path) -> dict:
    """Export PNG sequences for Samsung Theme Designer (real QMG route).

    Writes ``out_dir/bootsamsung/00000.png``... and
    ``out_dir/bootsamsungloop/00000.png``... at the device's full
    resolution (QMG frames must match the display; the canvas is
    centred on the background colour) plus a Czech README with the
    Theme Designer steps and the bootloop warning. Returns a dict with
    the folder paths, frame counts and the warning.
    """
    if not frames_loop:
        raise ValueError("Smyčka animace nesmí být prázdná.")
    intro = list(frames_intro) or [frames_loop[0]]
    width = params.device_width or params.canvas_width
    height = params.device_height or params.canvas_height
    bg = hex_to_rgb(params.background)
    root = Path(out_dir)
    result: dict = {"warning": QMG_WARNING, "verified": False,
                    "width": width, "height": height, "fps": params.fps}
    for name, frames in (("bootsamsung", intro),
                         ("bootsamsungloop", list(frames_loop))):
        folder = root / name
        folder.mkdir(parents=True, exist_ok=True)
        for index, frame in enumerate(frames):
            canvas = Image.new("RGB", (width, height), bg)
            fitted = frame.convert("RGB")
            if fitted.size != params.canvas_size:
                fitted = fitted.resize(params.canvas_size,
                                       Image.Resampling.LANCZOS)
            canvas.paste(fitted, ((width - fitted.width) // 2,
                                  (height - fitted.height) // 2))
            canvas.save(folder / f"{index:05d}.png", optimize=True)
        result[name] = str(folder)
        result[name + "_frames"] = len(frames)
    (root / "README-QMG.txt").write_text(
        "Samsung QMG boot animace – postup\n"
        "==================================\n\n"
        + QMG_WARNING + "\n\n"
        "1. Otevřete Samsung Theme Designer a vytvořte nový projekt.\n"
        "2. U animovaného pozadí (Idle Background) nastavte počet snímků "
        f"na {len(intro)} a vložte PNG ze složky bootsamsung/ "
        f"(rozlišení {width}x{height}, {params.fps} fps = "
        f"{round(1000 / params.fps)} ms na snímek).\n"
        "3. Exportujte téma (.smt), přejmenujte na .zip, rozbalte a "
        "IdleBgAnimObj.qmg přejmenujte na bootsamsung.qmg.\n"
        f"4. Totéž zopakujte se snímky ze složky bootsamsungloop/ "
        f"({len(frames_loop)} snímků) a výsledek pojmenujte "
        "bootsamsungloop.qmg.\n"
        "5. Oba soubory patří do /system/media s právy 0644. "
        "Původní soubory si předem zálohujte!\n",
        encoding="utf-8")
    result["readme"] = str(root / "README-QMG.txt")
    return result


# --------------------------------------------------------------------------
# User animation library (gallery)
# --------------------------------------------------------------------------

def default_library_dir() -> Path:
    """``%APPDATA%/ACIDFlash/bootanim-library`` on Windows,
    ``~/.local/share/acidflash/bootanim-library`` elsewhere."""
    if sys.platform.startswith("win"):
        base = os.environ.get("APPDATA") or str(
            Path.home() / "AppData" / "Roaming")
        return Path(base) / "ACIDFlash" / "bootanim-library"
    xdg = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg) if xdg else Path.home() / ".local" / "share"
    return base / "acidflash" / "bootanim-library"


@dataclass
class LibraryEntry:
    id: str
    name: str
    description: str = ""
    source: str = "user"        # 'user' | 'default'
    readonly: bool = False
    path: str = ""              # bootanimation.zip
    preview_path: str = ""
    created: str = ""
    size_bytes: int = 0
    width: int = 0
    height: int = 0
    fps: int = 0
    metadata: dict = field(default_factory=dict)


def _slugify(name: str) -> str:
    normalized = unicodedata.normalize("NFKD", name)
    ascii_name = "".join(c for c in normalized if not unicodedata.combining(c))
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")
    return slug or "animace"


class AnimationLibrary:
    """On-disk gallery of the user's boot animations.

    Layout: ``<library>/<id>/bootanimation.zip`` + ``preview.gif`` (or
    ``preview.png``) + ``metadata.json``. Bundled default animations are
    merged in read-only via :meth:`list_all` so the UI shows one
    unified gallery; they can be copied into the library (adapted to a
    device) but never modified or deleted.
    """

    def __init__(self, library_dir: str | Path | None = None):
        self.dir = Path(library_dir) if library_dir else default_library_dir()

    # -- internal helpers -------------------------------------------------
    def _entry_dir(self, entry_id: str) -> Path:
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", entry_id or ""):
            raise ValueError(f"Neplatné ID animace: {entry_id!r}")
        return self.dir / entry_id

    def _unique_id(self, name: str) -> str:
        base = _slugify(name)
        candidate, suffix = base, 2
        while (self.dir / candidate).exists():
            candidate = f"{base}-{suffix}"
            suffix += 1
        return candidate

    def _read_entry(self, folder: Path) -> LibraryEntry | None:
        meta_path = folder / "metadata.json"
        zip_path = folder / "bootanimation.zip"
        if not meta_path.is_file() or not zip_path.is_file():
            return None
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        preview = ""
        for candidate in ("preview.gif", "preview.png"):
            if (folder / candidate).is_file():
                preview = str(folder / candidate)
                break
        return LibraryEntry(
            id=folder.name, name=meta.get("name", folder.name),
            description=meta.get("description", ""), source="user",
            readonly=False, path=str(zip_path), preview_path=preview,
            created=meta.get("created", ""),
            size_bytes=zip_path.stat().st_size,
            width=int(meta.get("width", 0)), height=int(meta.get("height", 0)),
            fps=int(meta.get("fps", 0)), metadata=meta)

    @staticmethod
    def _make_preview(zip_path: Path, folder: Path) -> str:
        """Animated GIF preview from the loop frames of a bootanimation."""
        try:
            _, intro, loop = _read_bootanimation_frames(zip_path)
            frames = loop or intro
            if not frames:
                return ""
            previews = render_preview_frames(frames, (240, 240), max_frames=20)
            target = folder / "preview.gif"
            previews[0].save(target, save_all=True,
                             append_images=previews[1:], duration=100,
                             loop=0, optimize=True)
            return str(target)
        except Exception:
            return ""

    # -- CRUD -------------------------------------------------------------
    def save(self, name: str, bootanimation_zip: str | Path,
             preview: str | Path | None = None, description: str = "",
             metadata: dict | None = None) -> LibraryEntry:
        """Store a bootanimation.zip (+ preview + metadata) in the library."""
        source = Path(bootanimation_zip)
        if not source.is_file():
            raise FileNotFoundError(f"Soubor neexistuje: {source}")
        report = validate_bootanimation_zip(source)
        if not report.valid:
            raise ValueError("Neplatná boot animace: "
                             + "; ".join(report.errors))
        entry_id = self._unique_id(name)
        folder = self.dir / entry_id
        folder.mkdir(parents=True, exist_ok=False)
        try:
            shutil.copyfile(source, folder / "bootanimation.zip")
            if preview and Path(preview).is_file():
                suffix = Path(preview).suffix.lower()
                if suffix not in (".gif", ".png", ".jpg", ".jpeg", ".webp"):
                    suffix = ".png"
                shutil.copyfile(preview, folder / f"preview{suffix}")
            else:
                self._make_preview(folder / "bootanimation.zip", folder)
            meta = dict(metadata or {})
            meta.update({
                "id": entry_id, "name": name, "description": description,
                "created": datetime.now(timezone.utc).isoformat(),
                "width": report.width, "height": report.height,
                "fps": report.fps,
                "size_bytes": (folder / "bootanimation.zip").stat().st_size,
            })
            (folder / "metadata.json").write_text(
                json.dumps(meta, ensure_ascii=False, indent=2),
                encoding="utf-8")
        except Exception:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        entry = self._read_entry(folder)
        assert entry is not None
        return entry

    def list(self) -> list[LibraryEntry]:
        """User animations only, newest first."""
        if not self.dir.is_dir():
            return []
        entries = [e for folder in sorted(self.dir.iterdir())
                   if folder.is_dir()
                   for e in [self._read_entry(folder)] if e is not None]
        return sorted(entries, key=lambda e: e.created, reverse=True)

    def list_all(self, include_defaults: bool = True) -> list[LibraryEntry]:
        """Unified gallery: bundled defaults (read-only) + user entries."""
        entries: list[LibraryEntry] = []
        if include_defaults:
            for default in list_default_animations():
                entries.append(LibraryEntry(
                    id=f"default:{default.id}", name=default.name,
                    description=default.description, source="default",
                    readonly=True, path=str(default.path),
                    preview_path=str(default.preview_path),
                    size_bytes=default.size_bytes, width=default.width,
                    height=default.height, fps=default.fps,
                    metadata={"colors": default.colors,
                              "sha256": default.sha256}))
        return entries + self.list()

    def get(self, entry_id: str) -> LibraryEntry:
        if entry_id.startswith("default:"):
            default = load_default_animation(entry_id.split(":", 1)[1])
            return LibraryEntry(
                id=entry_id, name=default.name,
                description=default.description, source="default",
                readonly=True, path=str(default.path),
                preview_path=str(default.preview_path),
                size_bytes=default.size_bytes, width=default.width,
                height=default.height, fps=default.fps)
        entry = self._read_entry(self._entry_dir(entry_id))
        if entry is None:
            raise ValueError(f"Animace v knihovně neexistuje: {entry_id!r}")
        return entry

    def delete(self, entry_id: str) -> None:
        if entry_id.startswith("default:"):
            raise PermissionError(
                "Výchozí přibalené animace jsou jen pro čtení a nelze je smazat.")
        folder = self._entry_dir(entry_id)
        if not folder.is_dir():
            raise ValueError(f"Animace v knihovně neexistuje: {entry_id!r}")
        shutil.rmtree(folder)

    # -- import -----------------------------------------------------------
    def import_zip(self, path: str | Path, name: str | None = None,
                   description: str = "") -> LibraryEntry:
        """Import an existing bootanimation.zip (validated first)."""
        source = Path(path)
        report = validate_bootanimation_zip(source)
        if not report.valid:
            raise ValueError("Importovaný soubor není platná boot animace: "
                             + "; ".join(report.errors))
        return self.save(name or source.stem, source,
                         description=description,
                         metadata={"imported_from": str(source)})

    def import_media(self, path: str | Path, profile: DeviceProfile,
                     name: str | None = None, description: str = "",
                     progress_cb: ProgressCb = None) -> LibraryEntry:
        """Convert the user's own media file and store it in the library."""
        source = Path(path)
        params = ideal_params(profile, purpose="media")
        converted = convert_media(source, params, progress_cb)
        with tempfile.TemporaryDirectory(prefix="acid-bootanim-") as tmp:
            built = build_bootanimation_zip(
                converted.intro_frames, converted.loop_frames, params,
                Path(tmp) / "bootanimation.zip")
            return self.save(name or source.stem, built.path,
                             description=description,
                             metadata={"imported_from": str(source),
                                       "media_kind": converted.info.kind
                                       if converted.info else ""})

    def import_default(self, animation_id: str, profile: DeviceProfile,
                       name: str | None = None) -> LibraryEntry:
        """Copy a bundled default into the library, adapted to *profile*."""
        default = load_default_animation(animation_id)
        with tempfile.TemporaryDirectory(prefix="acid-bootanim-") as tmp:
            built = adapt_default_animation(
                default, profile, Path(tmp) / "bootanimation.zip")
            return self.save(name or default.name, built.path,
                             preview=default.preview_path,
                             description=default.description,
                             metadata={"default_id": default.id})

    # -- export -----------------------------------------------------------
    def export(self, entry_id: str, out_path: str | Path,
               format: str = "zip",
               target_path: str = "/system/media/bootanimation.zip"
               ) -> ExportResult:
        """Export a library/default animation as zip, mtz or Magisk module."""
        entry = self.get(entry_id)
        fmt = format.lower()
        if fmt == "zip":
            out = Path(out_path)
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(entry.path, out)
            return ExportResult(path=str(out), size_bytes=out.stat().st_size)
        if fmt == "mtz":
            return build_xiaomi_mtz(entry.path, out_path, title=entry.name)
        if fmt in ("magisk", "module"):
            return build_magisk_module(entry.path, out_path,
                                       target_path=target_path)
        raise ValueError(f"Neznámý formát exportu: {format!r} "
                         "(zip / mtz / magisk)")
