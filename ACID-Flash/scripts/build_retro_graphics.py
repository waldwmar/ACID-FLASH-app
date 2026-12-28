"""Generate the bundled offline retro-phone graphics (own drawing only).

Writes hand-drawn (Pillow) illustrations into
``src/core/data/retro_graphics/``:

- ``phone_<id>.png``      phone illustrations by brand/platform/form factor
                          (480x640, palette PNG),
- ``seq_<id>.gif``        animated button sequences for service/boot modes
                          (360x480) plus ``seq_<id>_step<N>.png`` step frames,
- ``diagram_<id>.png``    cable/connector schematics, connection diagram,
                          risk scale and platform timeline (720x520),
- ``icon_<id>.png``       platform icons (240x240),
- ``manifest.json``       catalogue with Czech titles/descriptions, file
                          names, dimensions and SHA-256 hashes.

No third-party photos or artwork are used; brand names appear only as
plain text labels identifying the depicted device type.  The output is
committed to the repository so the Retro page works fully offline;
rerun this script whenever the drawings change:

    python scripts/build_retro_graphics.py [--out DIR]

The generator is deterministic on a given machine (no timestamps, no
randomness).  Czech diacritics need a Unicode font: common system fonts
(DejaVu Sans, Noto Sans, Arial, Segoe UI) are searched; without one the
labels fall back to text without diacritics instead of tofu boxes.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PIL import Image, ImageDraw, ImageFont  # noqa: E402

DEFAULT_OUT = ROOT / "src" / "core" / "data" / "retro_graphics"

# Palette shared with the app UI (dark panel + green/teal accents).
BG = (13, 20, 24)
PANEL = (20, 31, 37)
PANEL2 = (28, 43, 51)
TEXT = (237, 245, 247)
MUTED = (154, 174, 181)
ACCENT = (155, 229, 100)
ACCENT2 = (65, 199, 185)
BORDER = (44, 65, 72)
RED = (232, 84, 84)
ORANGE = (245, 150, 60)
YELLOW = (245, 205, 80)
GREEN_CALL = (70, 200, 110)

# ---------------------------------------------------------------- fonts
_FONT_CANDIDATES = (
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
     "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ("/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
     "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf"),
    ("C:/Windows/Fonts/segoeui.ttf", "C:/Windows/Fonts/segoeuib.ttf"),
    ("C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/arialbd.ttf"),
    ("/System/Library/Fonts/Supplemental/Arial.ttf",
     "/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
)
_FONT_FILES: tuple[str, str] | None = None
for _regular, _bold in _FONT_CANDIDATES:
    if Path(_regular).is_file():
        _FONT_FILES = (_regular, _bold if Path(_bold).is_file() else _regular)
        break
HAS_UNICODE_FONT = _FONT_FILES is not None
_FONT_CACHE: dict[tuple[int, bool], ImageFont.ImageFont] = {}


def font(size: int, bold: bool = False):
    key = (int(size), bool(bold))
    if key not in _FONT_CACHE:
        if _FONT_FILES is not None:
            _FONT_CACHE[key] = ImageFont.truetype(
                _FONT_FILES[1 if bold else 0], int(size))
        else:
            try:
                _FONT_CACHE[key] = ImageFont.load_default(size=int(size))
            except TypeError:
                _FONT_CACHE[key] = ImageFont.load_default()
    return _FONT_CACHE[key]


def T(text: str) -> str:
    """Text as drawable with the available font (strip accents if needed)."""
    if HAS_UNICODE_FONT:
        return text
    folded = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in folded if not unicodedata.combining(ch))


# ------------------------------------------------------------ draw helpers
def canvas(width: int, height: int) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    img = Image.new("RGB", (width, height), BG)
    draw = ImageDraw.Draw(img)
    for x in range(12, width, 24):  # subtle dotted grid, deterministic
        for y in range(12, height, 24):
            draw.point((x, y), fill=(24, 36, 42))
    return img, draw


def rr(draw, box, radius, fill=None, outline=None, width=1):
    draw.rounded_rectangle(box, radius=radius, fill=fill,
                           outline=outline, width=width)


def text_w(draw, text, fnt) -> int:
    box = draw.textbbox((0, 0), T(text), font=fnt)
    return box[2] - box[0]


def center_text(draw, cx, y, text, fnt, fill=TEXT):
    draw.text((cx - text_w(draw, text, fnt) / 2, y), T(text), font=fnt, fill=fill)


def wrap(draw, text, fnt, max_width) -> list[str]:
    lines, current = [], ""
    for word in T(text).replace("\n", " \n ").split():
        if word == "\n":
            lines.append(current)
            current = ""
            continue
        trial = f"{current} {word}".strip()
        if current and text_w(draw, trial, fnt) > max_width:
            lines.append(current)
            current = word
        else:
            current = trial
    if current:
        lines.append(current)
    return lines


def wrapped(draw, x, y, text, fnt, max_width, fill=TEXT, leading=4,
            align_center=False, max_lines=None) -> int:
    lines = wrap(draw, text, fnt, max_width)
    if max_lines:
        lines = lines[:max_lines]
    height = fnt.size + leading if hasattr(fnt, "size") else 16
    for line in lines:
        if align_center:
            center_text(draw, x + max_width / 2, y, line, fnt, fill)
        else:
            draw.text((x, y), line, font=fnt, fill=fill)
        y += height
    return y


def fit_font(draw, text, max_width, start=26, bold=True, minimum=13):
    size = start
    while size > minimum and text_w(draw, text, font(size, bold)) > max_width:
        size -= 1
    return font(size, bold)


def header(draw, width, title, subtitle=""):
    center_text(draw, width / 2, 14, title,
                fit_font(draw, title, width - 40, 26))
    if subtitle:
        center_text(draw, width / 2, 48, subtitle, font(15), MUTED)
    draw.line((30, 76, width - 30, 76), fill=BORDER, width=2)


def shade(color, factor):
    return tuple(max(0, min(255, int(c * factor))) for c in color)


def gradient(draw, box, top, bottom):
    x0, y0, x1, y1 = box
    steps = max(1, (y1 - y0) // 4)
    for i in range(steps + 1):
        y = y0 + i * 4
        ratio = i / steps
        color = tuple(int(top[c] + (bottom[c] - top[c]) * ratio)
                      for c in range(3))
        draw.rectangle((x0, y, x1, min(y + 3, y1)), fill=color)


def signal_bars(draw, x, y, color=TEXT):
    for i in range(4):
        h = 4 + i * 3
        draw.rectangle((x + i * 6, y + 13 - h, x + i * 6 + 4, y + 13),
                       fill=color)


def battery_icon(draw, x, y, color=TEXT):
    draw.rectangle((x, y, x + 22, y + 11), outline=color, width=2)
    draw.rectangle((x + 23, y + 3, x + 26, y + 8), fill=color)
    draw.rectangle((x + 2, y + 2, x + 16, y + 9), fill=ACCENT)


KEYPAD_ROWS = (("1", ""), ("2", "ABC"), ("3", "DEF"), ("4", "GHI"),
               ("5", "JKL"), ("6", "MNO"), ("7", "PQRS"), ("8", "TUV"),
               ("9", "WXYZ"), ("*", ""), ("0", "+"), ("#", ""))


def numeric_keypad(draw, x, y, w, key_h=34, gap=6, key_fill=PANEL2,
                   key_text=TEXT, highlight=None, pressed=(), etched=False):
    """Draw a 3x4 numeric keypad; return {key: box} for highlighting."""
    highlight = set(highlight or ())
    pressed = set(pressed or ())
    boxes = {}
    key_w = (w - 2 * gap) / 3
    for index, (key, letters) in enumerate(KEYPAD_ROWS):
        row, col = divmod(index, 3)
        kx = x + col * (key_w + gap)
        ky = y + row * (key_h + gap)
        box = (kx, ky, kx + key_w, ky + key_h)
        boxes[key] = box
        if key in highlight:
            fill, fg = ACCENT, (10, 20, 12)
        elif key in pressed:
            fill, fg = shade(ACCENT, 0.45), TEXT
        else:
            fill, fg = key_fill, key_text
        if etched:
            draw.rectangle(box, fill=fill, outline=shade(key_fill, 0.6))
        else:
            rr(draw, box, 8, fill=fill, outline=shade(fill, 0.65))
        label = key + (f" {letters}" if letters and key_w > 52 else "")
        center_text(draw, kx + key_w / 2, ky + key_h / 2 - 10, label,
                    font(16, bold=True), fg)
        if key in highlight:
            rr(draw, (kx - 3, ky - 3, kx + key_w + 3, ky + key_h + 3),
               10, outline=YELLOW, width=3)
    return boxes


def nav_cluster(draw, cx, y, w, style="dpad", highlight=None, pressed=()):
    """Softkeys + call/end + centre control; return {name: box}."""
    highlight = set(highlight or ())
    pressed = set(pressed or ())
    boxes = {}
    half = w / 2
    pills = (("left", cx - half, "—", MUTED), ("right", cx + 6, "—", MUTED),
             ("green", cx - half, "✆", GREEN_CALL),
             ("red", cx + 6, "✆", RED))
    # softkeys row, then call/end row flanking the centre control
    for name, px, label, color in pills[:2]:
        box = (px, y, px + half - 6, y + 24)
        boxes[name] = box
        fill = ACCENT if name in highlight else (
            shade(ACCENT, 0.45) if name in pressed else PANEL2)
        rr(draw, box, 8, fill=fill, outline=BORDER)
        center_text(draw, px + (half - 6) / 2, y + 3, label, font(15, True),
                    (10, 20, 12) if name in highlight else color)
        if name in highlight:
            rr(draw, (box[0] - 3, box[1] - 3, box[2] + 3, box[3] + 3),
               10, outline=YELLOW, width=3)
    for name, px, label, color in pills[2:]:
        box = (px, y + 32, px + half - 38, y + 60)
        boxes[name] = box
        fill = ACCENT if name in highlight else (
            shade(ACCENT, 0.45) if name in pressed else PANEL2)
        rr(draw, box, 10, fill=fill, outline=BORDER)
        center_text(draw, (box[0] + box[2]) / 2, y + 36, label,
                    font(17, True), color if name not in highlight
                    else (10, 20, 12))
        if name in highlight:
            rr(draw, (box[0] - 3, box[1] - 3, box[2] + 3, box[3] + 3),
               12, outline=YELLOW, width=3)
    cy = y + 46
    if style == "joystick":
        draw.ellipse((cx - 17, cy - 17, cx + 17, cy + 17), fill=PANEL2,
                     outline=BORDER, width=2)
        draw.ellipse((cx - 8, cy - 8, cx + 8, cy + 8), fill=ACCENT2)
    elif style == "rocker":
        rr(draw, (cx - 30, cy - 15, cx + 30, cy + 15), 12, fill=PANEL2,
           outline=BORDER, width=2)
        draw.ellipse((cx - 9, cy - 9, cx + 9, cy + 9), outline=ACCENT2,
                     width=3)
    elif style != "none":
        rr(draw, (cx - 30, cy - 20, cx + 30, cy + 20), 14, fill=PANEL2,
           outline=BORDER, width=2)
        draw.ellipse((cx - 11, cy - 11, cx + 11, cy + 11), fill=PANEL,
                     outline=ACCENT2, width=3)
    boxes["center"] = (cx - 30, cy - 20, cx + 30, cy + 20)
    return boxes


def screen(draw, box, resolution, operator, top_color, bottom_color,
           touch=False, big_clock=True):
    x0, y0, x1, y1 = box
    rr(draw, (x0 - 6, y0 - 6, x1 + 6, y1 + 6), 10, fill=(8, 10, 12),
       outline=BORDER, width=2)
    gradient(draw, box, top_color, bottom_color)
    draw.rectangle((x0, y0, x1, y0 + 20), fill=(10, 16, 20))
    signal_bars(draw, x0 + 6, y0 + 3)
    battery_icon(draw, x1 - 34, y0 + 4)
    if x1 - x0 >= 110:
        center_text(draw, (x0 + x1) / 2, y0 + 2, operator, font(12), MUTED)
    if big_clock:
        center_text(draw, (x0 + x1) / 2, y0 + 34, "12:45",
                    font(38 if x1 - x0 > 150 else 30, bold=True))
        if y1 - y0 >= 140:
            center_text(draw, (x0 + x1) / 2, y0 + 78, "po 12. 5.", font(14))
    if touch:
        labels = ("Tel.", "Zprávy", "Foto", "Hudba", "Web", "Menu")
        cols = 3
        cell_w = (x1 - x0 - 24) / cols
        for i, label in enumerate(labels):
            row, col = divmod(i, cols)
            ix = x0 + 12 + col * cell_w
            iy = y1 - 118 + row * 52
            rr(draw, (ix + 4, iy, ix + cell_w - 4, iy + 34), 8,
               fill=(255, 255, 255), outline=None)
            # translucent look via light panel colour
            rr(draw, (ix + 4, iy, ix + cell_w - 4, iy + 34), 8,
               fill=shade(bottom_color, 1.5))
            center_text(draw, ix + cell_w / 2, iy + 8, label, font(12, True))
    else:
        draw.rectangle((x0, y1 - 22, x1, y1), fill=(10, 16, 20))
        draw.text((x0 + 8, y1 - 19), T("Menu"), font=font(13, True),
                  fill=ACCENT)
        label = T("Kontakty" if x1 - x0 >= 110 else "Kont.")
        draw.text((x1 - 8 - text_w(draw, label, font(13, True)), y1 - 19),
                  label, font=font(13, True), fill=ACCENT)
    if resolution:
        res_y = y1 - 44 if not touch else y0 + 112
        if not touch and y1 - y0 < 140:
            res_y = y1 - 44
        center_text(draw, (x0 + x1) / 2, res_y, resolution,
                    font(14, True), YELLOW)


def speaker(draw, cx, y, w=54):
    for i in range(5):
        x = cx - w / 2 + i * (w / 4)
        draw.ellipse((x - 2, y - 2, x + 2, y + 2), fill=MUTED)


# ------------------------------------------------------------- phone art
# brand/platform/form metadata drives phone_image() selection in
# src/core/retro_graphics.py; keep the keywords Czech+English.
PHONES = [
    dict(id="nokia_candybar", title="Nokia candybar (klasický)",
         brand="Nokia", platforms=["dct3", "dct4", "bb5", "s40",
         "series 40"], forms=["candybar", "bar", "klasicky"],
         tags=["3310", "6230", "6300", "pop-port", "ca-53"],
         form="candybar", body=(52, 84, 110), accent=(120, 190, 230),
         brand_text="NOKIA", resolution="128 × 160", operator="S40",
         nav="dpad", screen_h=150,
         caption="Klasický tvar, barevný displej, Pop-Port / CA-53, "
                 "firmware MCU+PPM+CNT podle RM kódu."),
    dict(id="nokia_communicator", title="Nokia Communicator (QWERTY)",
         brand="Nokia", platforms=["s80", "s60", "symbian", "communicator"],
         forms=["qwerty", "communicator", "klavesnice"],
         tags=["9300", "9500", "e90", "e61", "e71"],
         form="qwerty", body=(70, 74, 82), accent=(170, 180, 195),
         brand_text="NOKIA", resolution="640 × 200", operator="Symbian",
         nav="none", screen_h=110,
         caption="Otevřený komunikátor: široký displej nahoře, plná "
                 "QWERTY klávesnice dole, Symbian aplikace."),
    dict(id="nokia_slider", title="Nokia slider (vysouvací)",
         brand="Nokia", platforms=["s40", "series 40", "bb5", "s60",
         "symbian"], forms=["slider", "vysouvaci"],
         tags=["5300", "6111", "n95", "6500 slide"],
         form="slider", body=(96, 60, 120), accent=(210, 160, 240),
         brand_text="NOKIA", resolution="240 × 320", operator="S40 / S60",
         nav="dpad", screen_h=170,
         caption="Vysouvací konstrukce: displej a navigace na horním dílu, "
                 "číselná klávesnice se vysune dolů."),
    dict(id="nokia_touch_symbian", title="Dotykový Symbian (5800 styl)",
         brand="Nokia", platforms=["s60", "symbian", "s60v5"],  # not "touch": Alcatel One Touch
         forms=["touch", "dotykovy", "dotyk"],
         tags=["5800", "5530", "n97", "x6", "5230"],
         form="touch", body=(40, 44, 52), accent=(90, 200, 220),
         brand_text="NOKIA", resolution="360 × 640", operator="S60 5th",
         nav="none", screen_h=300,
         caption="Velký dotykový displej, jen tři tlačítka pod ním, "
                 "Symbian S60 5th edition, stylus v těle."),
    dict(id="sony_ericsson_candybar", title="Sony Ericsson candybar",
         brand="Sony Ericsson", platforms=["a1", "a2", "db2010", "db2020",
         "db3150", "db3210", "semc"], forms=["candybar", "bar", "klasicky"],
         tags=["k750", "k800", "w800", "fastport", "dcu-60"],
         form="candybar", body=(58, 58, 64), accent=(150, 220, 160),
         brand_text="Sony Ericsson", resolution="176 × 220",
         operator="A1 / A2", nav="joystick", screen_h=160,
         caption="Joystick uprostřed, FastPort dole, firmware "
                 "MAIN+FS+CDA musí sedět CID a CDA."),
    dict(id="sony_ericsson_walkman_slider",
         title="Sony Ericsson slider (Walkman styl)",
         brand="Sony Ericsson", platforms=["a1", "a2", "db2020", "db3150",
         "walkman"], forms=["slider", "vysouvaci"],
         tags=["w580", "w760", "w910", "w595", "walkman"],
         form="slider", body=(46, 46, 52), accent=ORANGE,
         brand_text="Sony Ericsson", resolution="240 × 320",
         operator="Walkman", nav="rocker", screen_h=170, walkman=True,
         caption="Walkman slider: oranžové hudební prvky, ovládání "
                 "přehrávače na horním dílu, FastPort."),
    dict(id="flip_generic", title="Véčko (flip) – obecný tvar",
         brand="", platforms=["flip"], forms=["flip", "vecko", "clamshell"],
         tags=["vecko", "flip"],
         form="flip", body=(120, 44, 64), accent=(245, 170, 190),
         brand_text="", resolution="176 × 220", operator="Flip",
         nav="dpad", screen_h=140,
         caption="Otevírací véčko: displej v horním dílu, klávesnice "
                 "v dolním, pant uprostřed, vnější mini displej."),
    dict(id="motorola_razr_flip", title="Motorola RAZR styl (tenké véčko)",
         brand="Motorola", platforms=["p2k", "motorola"],
         forms=["flip", "vecko", "clamshell", "razr"],
         tags=["razr", "v3", "v3i", "krzr"],
         form="razr", body=(150, 158, 168), accent=(210, 220, 232),
         brand_text="MOTOROLA", resolution="176 × 220", operator="P2K",
         nav="dpad", screen_h=140, etched=True,
         caption="Tenké kovové véčko, plochá leptaná klávesnice, "
                 "mini-USB, bootloader režim * + # + zapnutí."),
    dict(id="samsung_slider", title="Samsung slider",
         brand="Samsung", platforms=["samsung", "swift", "agere", "sysol"],
         forms=["slider", "vysouvaci"], tags=["d900", "u600", "e250"],
         form="slider", body=(36, 40, 48), accent=(120, 170, 255),
         brand_text="SAMSUNG", resolution="240 × 320", operator="Samsung",
         nav="dpad", screen_h=170,
         caption="Tenký slider, dotyková navigační plocha u některých "
                 "modelů, servisní kódy a nástroje podle čipsetu."),
    dict(id="siemens_candybar", title="Siemens candybar",
         brand="Siemens", platforms=["siemens", "benq-siemens", "x65",
         "x75", "egold", "sgold"], forms=["candybar", "bar", "klasicky"],
         tags=["c65", "cx65", "s65", "m65", "dca-510", "lumberg"],
         form="candybar", body=(88, 96, 104), accent=(190, 220, 200),
         brand_text="SIEMENS", resolution="132 × 176", operator="x65/x75",
         nav="joystick", screen_h=140, antenna=True,
         caption="Klasický Siemens s joystickem, konektor Lumberg, "
                 "kabel DCA-510 (USB-serial + nabíjení)."),
    dict(id="mtk_feature", title="MTK čínský feature phone",
         brand="", platforms=["mtk", "mediatek", "mt62", "mt65"],
         forms=["candybar", "bar", "klasicky", "feature"],
         tags=["mtk", "mediatek", "dual sim", "cinsky"],
         form="candybar", body=(150, 40, 40), accent=YELLOW,
         brand_text="", resolution="240 × 320", operator="MTK • Dual SIM",
         nav="dpad", screen_h=140, dualsim=True, big_speaker=True,
         caption="Levný MTK telefon: Dual SIM, velký reproduktor, "
                 "svítilna, preloader/BROM režim přes USB COM."),
    dict(id="spreadtrum_feature", title="Spreadtrum / Unisoc feature phone",
         brand="", platforms=["spreadtrum", "unisoc", "sc65", "sc77"],
         forms=["candybar", "bar", "klasicky", "feature"],
         tags=["spreadtrum", "unisoc", "sc6531"],
         form="candybar", body=(44, 92, 140), accent=(160, 220, 255),
         brand_text="", resolution="128 × 160", operator="Spreadtrum",
         nav="dpad", screen_h=140, dualsim=True,
         caption="Základní Spreadtrum telefon: velké písmo, Dual SIM, "
                 "boot režim držením Vol- při připojení USB."),
    dict(id="generic_retro", title="Retro telefon (obecný)",
         brand="", platforms=[], forms=["candybar", "bar", "klasicky"],
         tags=["generic", "obecny"],
         form="candybar", body=(70, 84, 92), accent=ACCENT2,
         brand_text="", resolution="176 × 220", operator="Retro",
         nav="dpad", screen_h=150,
         caption="Obecný retro telefon – náhradní obrázek, když katalog "
                 "nezná značku, platformu ani tvar modelu."),
]


def _phone_caption(draw, spec):
    wrapped(draw, 36, 552, spec["caption"], font(15), 408, MUTED,
            align_center=True, max_lines=4)


def _body(draw, box, color, radius=26):
    rr(draw, (box[0] + 4, box[1] + 6, box[2] + 4, box[3] + 6), radius,
       fill=(6, 9, 11))
    rr(draw, box, radius, fill=color, outline=shade(color, 1.35), width=2)
    rr(draw, (box[0] + 7, box[1] + 7, box[2] - 7, box[3] - 7), radius - 6,
       outline=shade(color, 0.72), width=2)


def draw_phone(spec) -> Image.Image:
    img, draw = canvas(480, 640)
    header(draw, 480, spec["title"],
           "Vlastní kresba – orientační tvar, ne fotografie modelu")
    body, accent = spec["body"], spec["accent"]
    form = spec["form"]
    cx = 240
    if form == "qwerty":
        _body(draw, (36, 150, 444, 300), shade(body, 1.1), 18)
        speaker(draw, cx, 168, 70)
        screen(draw, (66, 182, 414, 182 + spec["screen_h"]),
               spec["resolution"], spec["operator"],
               shade(accent, 0.35), shade(body, 0.8))
        _body(draw, (36, 312, 444, 486), body, 18)
        draw.rectangle((36, 300, 444, 312), fill=shade(body, 0.55))
        rows = ("1234567890", "QWERTYUIOP", "ASDFGHJKL", "ZXCVBNM,.?")
        for r, row in enumerate(rows):
            kw = 372 / len(row)
            for c, ch in enumerate(row):
                kx, ky = 54 + c * kw, 330 + r * 38
                rr(draw, (kx + 2, ky, kx + kw - 2, ky + 30), 6,
                   fill=PANEL2, outline=BORDER)
                center_text(draw, kx + kw / 2, ky + 5, ch, font(15, True))
        center_text(draw, cx, 120, spec["brand_text"], font(20, True), accent)
    elif form in ("flip", "razr"):
        w = 196
        x0, x1 = cx - w / 2, cx + w / 2
        _body(draw, (x0, 92, x1, 316), body, 24 if form == "flip" else 14)
        speaker(draw, cx, 112)
        if spec["brand_text"]:
            center_text(draw, cx, 122, spec["brand_text"], font(15, True),
                        accent)
        screen(draw, (x0 + 22, 146, x1 - 22, 146 + spec["screen_h"]),
               spec["resolution"], spec["operator"],
               shade(accent, 0.35), shade(body, 0.75))
        # hinge + outer mini display hint
        rr(draw, (x0 + 14, 316, x1 - 14, 340), 8, fill=shade(body, 0.55),
           outline=BORDER)
        center_text(draw, cx, 320, "pant", font(12), MUTED)
        _body(draw, (x0, 340, x1, 540), shade(body, 0.92),
              24 if form == "flip" else 14)
        nav_cluster(draw, cx, 350, w - 36, "dpad")
        numeric_keypad(draw, x0 + 18, 420, w - 36, key_h=24, gap=5,
                       key_fill=shade(body, 1.25) if spec.get("etched")
                       else PANEL2,
                       key_text=(20, 24, 28) if spec.get("etched") else TEXT,
                       etched=bool(spec.get("etched")))
    elif form == "touch":
        w = 200
        x0, x1 = cx - w / 2, cx + w / 2
        _body(draw, (x0, 92, x1, 540), body, 22)
        speaker(draw, cx, 110)
        center_text(draw, cx, 120, spec["brand_text"], font(16, True), accent)
        screen(draw, (x0 + 16, 148, x1 - 16, 148 + spec["screen_h"]),
               spec["resolution"], spec["operator"],
               shade(accent, 0.3), shade(body, 0.7), touch=True)
        for i, (label, color) in enumerate((("✆", GREEN_CALL),
                                            ("▦", ACCENT2), ("✆", RED))):
            bx = x0 + 22 + i * 58
            rr(draw, (bx, 478, bx + 46, 514), 10, fill=PANEL2, outline=BORDER)
            center_text(draw, bx + 23, 485, label, font(18, True), color)
        draw.line((x1 + 12, 180, x1 + 26, 420), fill=MUTED, width=5)
        center_text(draw, x1 + 34, 430, "stylus", font(12), MUTED)
    else:  # candybar / slider
        w = 196
        x0, x1 = cx - w / 2, cx + w / 2
        top_y = 92
        if form == "slider":
            _body(draw, (x0 + 6, 300, x1 - 6, 540), shade(body, 0.78), 22)
            numeric_keypad(draw, x0 + 24, 402, w - 48, key_h=28, gap=5)
            _body(draw, (x0, top_y, x1, 392), body, 24)
            draw.line((x0 + 10, 380, x1 - 10, 380), fill=accent, width=3)
        else:
            _body(draw, (x0, top_y, x1, 540), body, 26)
        if spec.get("antenna"):
            draw.line((x1 - 18, top_y + 4, x1 + 8, top_y - 34),
                      fill=shade(body, 1.3), width=9)
            draw.ellipse((x1 + 2, top_y - 42, x1 + 14, top_y - 30),
                          fill=accent)
        speaker(draw, cx, top_y + 18)
        if spec["brand_text"]:
            center_text(draw, cx, top_y + 28, spec["brand_text"],
                        font(16, True), accent)
        screen_y = top_y + 54
        screen(draw, (x0 + 20, screen_y, x1 - 20,
                      screen_y + spec["screen_h"]),
               spec["resolution"], spec["operator"],
               shade(accent, 0.35), shade(body, 0.75))
        nav_y = screen_y + spec["screen_h"] + 16
        if spec.get("walkman"):
            draw.ellipse((x0 + 10, top_y + 10, x0 + 40, top_y + 40),
                         fill=ORANGE)
            center_text(draw, x0 + 25, top_y + 15, "W", font(17, True),
                        (30, 16, 4))
            center_text(draw, x1 - 28, top_y + 14, "♪♫", font(15, True),
                        ORANGE)
        nav_cluster(draw, cx, nav_y, w - 36, spec["nav"])
        if form == "candybar":
            numeric_keypad(draw, x0 + 18, nav_y + 72, w - 36,
                           key_h=26 if spec.get("dualsim") else 30, gap=6)
        if spec.get("dualsim"):
            rr(draw, (x0 + 12, 500, x0 + 92, 526), 8, fill=YELLOW)
            center_text(draw, x0 + 52, 504, "DUAL SIM", font(13, True),
                        (40, 30, 4))
            draw.ellipse((x1 - 40, 500, x1 - 14, 526), fill=(255, 246, 190),
                         outline=YELLOW, width=2)
            center_text(draw, x1 - 27, 530, "svítilna", font(11), MUTED)
        if spec.get("big_speaker"):
            for i in range(4):
                draw.line((x0 + 108, 504 + i * 6, x1 - 48, 504 + i * 6),
                          fill=MUTED, width=3)
    _phone_caption(draw, spec)
    return img


# ---------------------------------------------------------- sequences
# policy: service_menu / shows_status / factory_reset / boot_mode only.
# Nothing here generates or computes any unlock code.
def _digits(code, labels=None):
    steps = []
    for ch in code:
        steps.append(dict(keys=[ch], token=ch,
                          label=(labels or {}).get(
                              ch, f"Stiskni tlačítko {ch}.")))
    return steps


SEQUENCES = [
    dict(id="se_service_menu", title="Sony Ericsson – servisní menu",
         brand="Sony Ericsson", platform="A1 / A2", risk=1,
         policy="service_menu", code=">*<<*<*",
         intro="Na pohotovostní obrazovce mačkej šipky a hvězdičku "
               "v tomto pořadí. Nic se nemaže.",
         result="Otevře se servisní menu (info o telefonu, testy, "
                "nastavení). V menu nic neměň bez důvodu.",
         steps=[dict(keys=["right"], token=">",
                     label="Šipka / joystick doprava."),
                dict(keys=["*"], token="*", label="Hvězdička *."),
                dict(keys=["left"], token="<",
                     label="Šipka / joystick doleva."),
                dict(keys=["left"], token="<",
                     label="Znovu doleva."),
                dict(keys=["*"], token="*", label="Hvězdička *."),
                dict(keys=["left"], token="<", label="Doleva."),
                dict(keys=["*"], token="*",
                     label="Hvězdička * – menu se otevře.")]),
    dict(id="se_locks_status", title="Sony Ericsson – stav zámků",
         brand="Sony Ericsson", platform="A1 / A2", risk=1,
         policy="shows_status", code="<**<",
         intro="Postup jen zobrazí stav zámků telefonu. Žádný kód se "
               "nepočítá ani nezadává.",
         result="Telefon ukáže přehled zámků a jejich stav. Obrazovku "
                "zavři tlačítkem zpět, nic nezadávej.",
         steps=[dict(keys=["left"], token="<",
                     label="Šipka / joystick doleva."),
                dict(keys=["*"], token="*", label="Hvězdička *."),
                dict(keys=["*"], token="*", label="Znovu hvězdička *."),
                dict(keys=["left"], token="<",
                     label="Doleva – zobrazí se stav zámků.")]),
    dict(id="nokia_hard_format", title="Nokia – hard formát (tři tlačítka)",
         brand="Nokia", platform="S60 / Symbian", risk=4,
         policy="factory_reset", code="Zelené + * + 3 + Power",
         intro="VAROVÁNÍ: formát smaže všechna data v paměti telefonu. "
               "Nejdřív zálohuj a nabij baterii.",
         result="Drž tlačítka, dokud se neobjeví logo / nápis "
                "Formatting. Pak telefon nech doběhnout.",
         warning="Smaže kontakty, SMS i nastavení v telefonu!",
         steps=[dict(keys=["red"], token="Vypnout",
                     label="Telefon úplně vypni (červené tlačítko)."),
                dict(keys=["green"], token="Zelené",
                     label="Stiskni a DRŽ zelené tlačítko hovoru."),
                dict(keys=["green", "*"], token="+ *",
                     label="Přidej a drž hvězdičku *."),
                dict(keys=["green", "*", "3"], token="+ 3",
                     label="Přidej a drž číslici 3."),
                dict(keys=["green", "*", "3", "power"], token="+ Power",
                     label="Stále drž vše a stiskni zapínací tlačítko."),
                dict(keys=["green", "*", "3", "power"], token="Držet",
                     label="Drž, dokud neuvidíš logo / Formatting.")]),
    dict(id="nokia_format_code", title="Nokia – formát kódem *#7370#",
         brand="Nokia", platform="S60 / Symbian", risk=4,
         policy="factory_reset", code="*#7370#",
         intro="VAROVÁNÍ: po zadání a potvrzení PINem (výchozí 12345) "
               "se telefon zformátuje. Nejdřív zálohuj.",
         result="Telefon se zeptá na kód zámku a po potvrzení se "
                "zformátuje do továrního stavu.",
         warning="Smaže kontakty, SMS i nastavení v telefonu!",
         steps=_digits("*#7370#")),
    dict(id="motorola_bootloader", title="Motorola – bootloader režim",
         brand="Motorola", platform="P2K", risk=2,
         policy="boot_mode", code="* + # + Power",
         intro="Na vypnutém telefonu podrž * a # a zapni. Slouží "
               "k zobrazení verze bootloaderu / flash režimu.",
         result="Displej ukáže Boot Loader a verzi SW. Vypneš "
                "vyjmutím baterie nebo dlouhým podržením Power.",
         steps=[dict(keys=["red"], token="Vypnout",
                     label="Telefon úplně vypni."),
                dict(keys=["*"], token="*",
                     label="Stiskni a DRŽ hvězdičku *."),
                dict(keys=["*", "#"], token="+ #",
                     label="Přidej a drž křížek #."),
                dict(keys=["*", "#", "power"], token="+ Power",
                     label="Stále drž * a # a stiskni zapínání."),
                dict(keys=["power"], token="Pustit",
                     label="Po zobrazení Boot Loader tlačítka pusť.")]),
    dict(id="mtk_boot_key", title="MTK – boot key + USB (preloader/BROM)",
         brand="", platform="MediaTek MTK", risk=2,
         policy="boot_mode", code="Držet boot key + USB",
         intro="Boot key bývá Vol- (u některých modelů tlačítko hovoru "
               "nebo Vol+). Připrav si ovladač MTK VCOM v PC.",
         result="PC najde nový COM port (preloader/BROM). Teprve pak "
                "spouštěj flash nástroj; před zápisem zálohuj NVRAM.",
         steps=[dict(keys=["red"], token="Vypnout",
                     label="Telefon vypni a vyndej / vrať baterii."),
                dict(keys=["vol-"], token="Držet Vol-",
                     label="Stiskni a DRŽ boot key (obvykle Vol-)."),
                dict(keys=["vol-", "usb"], token="+ USB",
                     label="Stále drž a připoj USB kabel k PC."),
                dict(keys=["vol-", "usb"], token="Držet",
                     label="Drž, dokud PC nenajde COM port."),
                dict(keys=["usb"], token="Pustit",
                     label="Po detekci portu tlačítko pusť.")]),
    dict(id="spreadtrum_boot", title="Spreadtrum – boot režim (Vol- + USB)",
         brand="", platform="Spreadtrum / Unisoc", risk=2,
         policy="boot_mode", code="Držet Vol- + USB",
         intro="Připrav si ovladač Spreadtrum/SCI v PC a flash nástroj "
               "pro přesný model. Baterie nabitá.",
         result="PC najde port SCI / Spreadtrum. Před jakýmkoli "
                "zápisem zálohuj původní firmware a NV data.",
         steps=[dict(keys=["red"], token="Vypnout",
                     label="Telefon úplně vypni."),
                dict(keys=["vol-"], token="Držet Vol-",
                     label="Stiskni a DRŽ tlačítko hlasitosti dolů."),
                dict(keys=["vol-", "usb"], token="+ USB",
                     label="Stále drž Vol- a připoj USB kabel."),
                dict(keys=["vol-", "usb"], token="Držet",
                     label="Drž, dokud PC nenajde Spreadtrum port."),
                dict(keys=["usb"], token="Pustit",
                     label="Po detekci portu tlačítko pusť.")]),
    dict(id="samsung_full_reset", title="Samsung – full reset *2767*3855#",
         brand="Samsung", platform="Samsung (starší)", risk=4,
         policy="factory_reset", code="*2767*3855#",
         intro="POZOR: u podporovaných modelů reset proběhne OKAMŽITĚ "
               "po posledním #, bez potvrzení. Nejdřív zálohuj!",
         result="Telefon se okamžitě resetuje do továrního stavu "
                "včetně smazání uživatelských dat.",
         warning="Okamžitý reset bez potvrzení – smaže data!",
         steps=_digits("*2767*3855#")),
    dict(id="siemens_factory_reset", title="Siemens – tovární nastavení",
         brand="Siemens", platform="Siemens x65/x75 aj.", risk=3,
         policy="factory_reset", code="*#9999#",
         intro="Kód vrací nastavení telefonu do továrních hodnot. "
               "Zálohuj si kontakty a nastavení, ověř model.",
         result="Po zadání kódu telefon obnoví tovární nastavení; "
                "případnou výzvu potvrď podle displeje.",
         warning="Vrátí nastavení do továrních hodnot.",
         steps=_digits("*#9999#")),
    dict(id="lg_service_menu", title="LG – servisní menu (starší GSM)",
         brand="LG", platform="LG GSM", risk=2,
         policy="service_menu", code="2945#*#",
         intro="Pro starší LG GSM modely. V servisním menu nic "
               "neměň, pokud přesně nevíš, co položka dělá.",
         result="Otevře se servisní menu (verze SW, testy). "
                "Odejdi tlačítkem zpět / červeným tlačítkem.",
         steps=_digits("2945#*#")),
]

RISK_COLORS = [(90, 200, 110), (150, 220, 90), (245, 205, 80),
               (245, 150, 60), (232, 84, 84)]


def _seq_phone(draw, highlight, pressed, pulse=0):
    """Simplified phone for sequence frames; highlight = set of keys."""
    x0, x1, y0, y1 = 95, 265, 112, 388
    cx = 180
    # side / top buttons first (under body edge)
    for name, box, label in (
            ("power", (222, 100, 252, 112), "Power"),
            ("vol-", (82, 170, 95, 216), "Vol-")):
        fill = ACCENT if name in highlight else PANEL2
        rr(draw, box, 4, fill=fill, outline=YELLOW if name in highlight
           else BORDER, width=3 if name in highlight else 1)
        if name == "power":
            center_text(draw, 204, 84, label, font(12, True),
                        YELLOW if name in highlight else MUTED)
        else:
            draw.text((38, 188), "Vol-", font=font(12, True),
                      fill=YELLOW if name in highlight else MUTED)
    _body(draw, (x0, y0, x1, y1), (58, 74, 86), 22)
    speaker(draw, cx, y0 + 16, 44)
    screen(draw, (x0 + 18, y0 + 28, x1 - 18, y0 + 92), "",
           "GSM", (30, 70, 80), (24, 44, 60), big_clock=False)
    center_text(draw, cx, y0 + 46, "12:45", font(24, True))
    boxes = nav_cluster(draw, cx, y0 + 102, 134, "dpad",
                        highlight=highlight, pressed=pressed)
    boxes.update(numeric_keypad(draw, x0 + 18, y0 + 170, 134, key_h=21,
                                gap=5, highlight=highlight,
                                pressed=pressed))
    if "usb" in highlight:
        draw.line((cx, y1, cx, y1 + 18), fill=YELLOW, width=6)
        rr(draw, (cx - 16, y1 + 16, cx + 16, y1 + 32), 4, fill=PANEL2,
           outline=YELLOW, width=3)
        draw.text((cx + 22, y1 + 16), T("USB → PC"), font=font(13, True),
                  fill=YELLOW)
    if pulse:
        for key in highlight:
            box = boxes.get(key)
            if box:
                rr(draw, (box[0] - 6 - pulse, box[1] - 6 - pulse,
                          box[2] + 6 + pulse, box[3] + 6 + pulse),
                   12, outline=shade(YELLOW, 0.75), width=2)
    return boxes


def draw_sequence_frame(seq, step_index, pulse=0) -> Image.Image:
    """step_index: -1 intro, 0..n-1 steps, n final frame."""
    img, draw = canvas(360, 480)
    steps = seq["steps"]
    risk = seq["risk"]
    if seq.get("warning"):
        draw.rectangle((3, 3, 356, 476), outline=RED, width=5)
    center_text(draw, 180, 12, seq["title"],
                fit_font(draw, seq["title"], 336, 19, minimum=14))
    # code tokens with the current one highlighted
    tokens = [s["token"] for s in steps]
    fnt = font(17, True)
    widths = [text_w(draw, tok, fnt) + 10 for tok in tokens]
    total = sum(widths)
    if total > 336:  # shrink long codes (Samsung) to fit
        fnt = font(14, True)
        widths = [text_w(draw, tok, fnt) + 8 for tok in tokens]
        total = sum(widths)
    x = (360 - total) / 2
    for i, tok in enumerate(tokens):
        if i == step_index:
            rr(draw, (x, 56, x + widths[i] - 4, 84), 6, fill=ACCENT)
            fg = (10, 20, 12)
        elif 0 <= step_index and i < step_index or step_index >= len(steps):
            fg = shade(ACCENT, 0.75)
        else:
            fg = MUTED
        center_text(draw, x + (widths[i] - 4) / 2, 60, tok, fnt, fg)
        x += widths[i]
    # risk badge
    rr(draw, (16, 88, 118, 110), 8, fill=PANEL2, outline=BORDER)
    draw.ellipse((24, 94, 36, 106), fill=RISK_COLORS[risk])
    draw.text((42, 91), T(f"riziko {risk}/4"), font=font(13, True), fill=TEXT)
    if step_index < 0:
        highlight, pressed = set(), set()
        badge, description = "Úvod", seq["intro"]
    elif step_index >= len(steps):
        highlight = set()
        pressed = {k for s in steps for k in s["keys"]}
        badge, description = "Hotovo", seq["result"]
    else:
        highlight = set(steps[step_index]["keys"])
        pressed = {k for s in steps[:step_index] for k in s["keys"]}
        pressed -= highlight
        badge = f"Krok {step_index + 1}/{len(steps)}"
        description = steps[step_index]["label"]
    rr(draw, (242, 88, 344, 110), 8, fill=ACCENT if step_index >= 0
       else PANEL2, outline=BORDER)
    center_text(draw, 293, 91, badge, font(13, True),
                (10, 20, 12) if step_index >= 0 else TEXT)
    _seq_phone(draw, highlight, pressed, pulse=pulse)
    if step_index >= len(steps):
        draw.ellipse((146, 196, 214, 264), fill=(24, 60, 36),
                     outline=ACCENT, width=4)
        draw.line((162, 230, 176, 246), fill=ACCENT, width=7)
        draw.line((176, 246, 200, 214), fill=ACCENT, width=7)
    # progress dots
    for i in range(len(steps)):
        dx = 180 - (len(steps) - 1) * 11 + i * 22
        fill = ACCENT if i <= step_index else PANEL2
        draw.ellipse((dx - 6, 424, dx + 6, 436), fill=fill, outline=BORDER)
    wrapped(draw, 20, 442, description, font(14), 320,
            align_center=True, max_lines=3)
    return img


# ------------------------------------------------------------- diagrams
def _pin_table(draw, x, y, rows, col_w=330, row_h=30):
    """rows: list of (pin label, Czech function, colour)."""
    for i, (pin, label, color) in enumerate(rows):
        ry = y + i * row_h
        rr(draw, (x, ry, x + 52, ry + row_h - 5), 6, fill=color)
        center_text(draw, x + 26, ry + 3, pin, font(15, True), (12, 18, 20))
        draw.text((x + 62, ry + 3), T(label), font=font(15), fill=TEXT)


def _connector_bar(draw, x, y, w, count, colors, label):
    rr(draw, (x, y, x + w, y + 64), 12, fill=PANEL2, outline=BORDER, width=2)
    step = w / count
    for i in range(count):
        cx = x + step * i + step / 2
        rr(draw, (cx - step / 2 + 4, y + 10, cx + step / 2 - 4, y + 40), 4,
           fill=colors[i % len(colors)])
        center_text(draw, cx, y + 44, str(i + 1), font(13, True), MUTED)
    center_text(draw, x + w / 2, y + 72, label, font(14), MUTED)


def diagram_pop_port():
    img, draw = canvas(720, 520)
    header(draw, 720, "Nokia Pop-Port – pinout (14 kontaktů)",
           "DKU-2 / CA-53 používají USB piny, starší modely FBUS")
    colors = [RED, MUTED, ACCENT2, YELLOW, RED, ACCENT, ACCENT, MUTED,
              ORANGE, ORANGE, (150, 190, 255), (150, 190, 255),
              (190, 150, 255), (190, 150, 255)]
    _connector_bar(draw, 60, 92, 600, 14, colors,
                   "pohled na konektor telefonu, číslování 1–14")
    draw.ellipse((60, 196, 96, 232), outline=YELLOW, width=3)
    draw.ellipse((72, 208, 84, 220), fill=YELLOW)
    draw.text((106, 202), T("vedle bývá kulatý nabíjecí konektor "
                             "(2 mm / 3,5 mm podle modelu)"),
              font=font(15), fill=TEXT)
    _pin_table(draw, 60, 248, [
        ("1–2", "nabíjení: Vin + GND (charger)", RED),
        ("3–4", "ACI detekce příslušenství + napájení Vout", ACCENT2),
        ("5", "USB VBUS 5 V z datového kabelu", YELLOW),
        ("6–7", "data: FBUS Rx/Tx, u USB modelů USB D+/D-", ACCENT),
        ("8", "datová zem GND", MUTED),
        ("9–10", "mikrofon handsfree (Mic− / Mic+)", ORANGE),
        ("11–14", "stereo sluchátka L−/L+ a R−/R+", (150, 190, 255)),
    ], row_h=34)
    wrapped(draw, 60, 494, "Orientační schéma – před pájením ověř "
            "pinout konkrétního modelu.", font(13), 600, MUTED)
    return img


def diagram_fastport():
    img, draw = canvas(720, 520)
    header(draw, 720, "Sony Ericsson FastPort – pinout (12 kontaktů)",
           "Kabely DCU-60 / DCU-65, nabíječky CST-60 a handsfree")
    colors = [RED, MUTED, ORANGE, ORANGE, (150, 190, 255),
              (190, 150, 255), ACCENT2, YELLOW, MUTED, ACCENT, ACCENT, RED]
    # side hooks
    for hx in (44, 656):
        rr(draw, (hx, 100, hx + 20, 150), 5, fill=PANEL2, outline=BORDER)
    _connector_bar(draw, 70, 92, 580, 12, colors,
                   "pohled na konektor telefonu, háčky po stranách drží zástrčku")
    _pin_table(draw, 60, 216, [
        ("1", "USB +5 V vstup", RED),
        ("2", "SP_REF reference audia", MUTED),
        ("3–4", "mikrofon / AUX vstup L+R", ORANGE),
        ("5–6", "sluchátka L / R (DFMS / DTMS)", (150, 190, 255)),
        ("7", "video / strobe", ACCENT2),
        ("8", "VPPFLASH / detekce handsfree (zkrat na 9)", YELLOW),
        ("9", "GND zem", MUTED),
        ("10–11", "data: CTMS/CFMS, u USB modelů USB D+/D-", ACCENT),
        ("12", "nabíjení baterie +5 V", RED),
    ], row_h=30)
    wrapped(draw, 60, 494, "Flash A1/A2: vypnutý telefon, drž C "
            "(nebo 2+5) a připoj kabel.", font(13), 600, MUTED)
    return img


def _cable_box(draw, x, y, title, lines, accent):
    rr(draw, (x, y, x + 300, y + 250), 14, fill=PANEL, outline=BORDER,
       width=2)
    center_text(draw, x + 150, y + 14, title, font(21, True), accent)
    # phone -> cable -> PC mini diagram
    rr(draw, (x + 24, y + 62, x + 74, y + 142), 10, fill=(58, 74, 86),
       outline=BORDER)
    rr(draw, (x + 32, y + 74, x + 66, y + 106), 4, fill=shade(accent, 0.5))
    draw.line((x + 74, y + 120, x + 196, y + 120), fill=accent, width=5)
    rr(draw, (x + 196, y + 76, x + 272, y + 150), 6, fill=PANEL2,
       outline=BORDER)
    center_text(draw, x + 234, y + 96, "PC", font(20, True))
    center_text(draw, x + 234, y + 122, "USB", font(13), MUTED)
    wrapped(draw, x + 20, y + 162, lines, font(15), 260, TEXT, max_lines=5)


def diagram_dku2_vs_ca42():
    img, draw = canvas(720, 520)
    header(draw, 720, "Nokia DKU-2 vs. CA-42 – nejsou zaměnitelné",
           "Stejný Pop-Port, úplně jiná elektronika v kabelu")
    _cable_box(draw, 40, 100, "DKU-2 (USB)",
               "Přímý USB kabel bez čipu. Jen pro telefony s USB "
               "(S40/S60 s USB). V PC se objeví jako USB zařízení / "
               "COM port přes ovladač Nokie.", ACCENT)
    _cable_box(draw, 380, 100, "CA-42 (USB-serial)",
               "V zástrčce je USB-serial čip (Prolific PL2303). Pro "
               "telefony bez USB – komunikuje FBUS sériově. V PC "
               "vytvoří COM port čipu, ne telefonu.", ORANGE)
    rr(draw, (110, 362, 280, 412), 10, fill=PANEL2, outline=ACCENT, width=2)
    center_text(draw, 195, 370, "kabel = jen dráty", font(15, True), ACCENT)
    center_text(draw, 195, 390, "D+ / D− / VBUS / GND", font(13), MUTED)
    rr(draw, (430, 362, 640, 412), 10, fill=PANEL2, outline=ORANGE, width=2)
    center_text(draw, 535, 370, "kabel = čip PL2303", font(15, True), ORANGE)
    center_text(draw, 535, 390, "USB → sériový FBUS Rx/Tx", font(13), MUTED)
    wrapped(draw, 60, 430, "Špatný kabel = telefon se nepřipojí, i když "
            "zástrčka pasuje. CA-53/CA-101 jsou novější USB kabely "
            "(micro-USB / Pop-Port) pro USB modely. Levné kopie CA-42 "
            "s falešným PL2303 mívají problém s ovladačem (kód 10).",
            font(15), 600, TEXT, max_lines=4)
    return img


def diagram_dca510():
    img, draw = canvas(720, 520)
    header(draw, 720, "Siemens DCA-510 – USB-serial kabel (Lumberg)",
           "Pro Siemens x65/x75 a další s konektorem Lumberg")
    _connector_bar(draw, 110, 96, 500, 12,
                   [MUTED, RED, ACCENT, ACCENT, YELLOW, MUTED, ORANGE,
                    ORANGE, ACCENT2, MUTED, RED, MUTED],
                   "zástrčka Lumberg – kontakty pro data, audio a nabíjení")
    _cable_box(draw, 60, 216, "DCA-510",
               "USB-serial čip (obvykle PL2303) + možnost nabíjení "
               "telefonu z USB. V PC vytvoří COM port.", ACCENT2)
    rr(draw, (400, 216, 680, 466), 14, fill=PANEL, outline=BORDER, width=2)
    center_text(draw, 540, 230, "Příbuzní kabelu", font(20, True), ACCENT2)
    wrapped(draw, 424, 268,
            "DCA-500: sériový kabel na COM port PC (bez USB čipu).\n"
            "DCA-540: nativní USB kabel pro modely s USB.\n"
            "DCA-510: USB-serial + nabíjení – univerzální pro AT "
            "správu i servisní režimy starších Siemensů.\n"
            "Ovladač hledej podle čipu kabelu (PL2303 apod.), "
            "ne podle telefonu.",
            font(15), 232, TEXT, max_lines=11)
    return img


def diagram_mini_usb_p2k():
    img, draw = canvas(720, 520)
    header(draw, 720, "Motorola P2K – mini-USB (5 pinů)",
           "RAZR V3 a další P2K modely: AT režim, P2K režim, bootloader")
    # trapezoid mini-B plug
    draw.polygon([(210, 110), (510, 110), (470, 190), (250, 190)],
                 fill=PANEL2, outline=BORDER)
    for i, color in enumerate((RED, MUTED, ACCENT, YELLOW, MUTED)):
        cx = 262 + i * 49
        rr(draw, (cx - 16, 128, cx + 16, 158), 4, fill=color)
        center_text(draw, cx, 164, str(i + 1), font(14, True), MUTED)
    center_text(draw, 360, 202, "mini-USB B zástrčka, pohled zepředu",
                font(14), MUTED)
    _pin_table(draw, 110, 240, [
        ("1", "VBUS +5 V (nabíjení / detekce kabelu)", RED),
        ("2", "D− USB data", ACCENT),
        ("3", "D+ USB data", ACCENT),
        ("4", "ID (u telefonu obvykle nezapojen)", YELLOW),
        ("5", "GND zem", MUTED),
    ], row_h=32)
    wrapped(draw, 110, 416, "Režimy: zapnutý telefon = AT/modem a P2K "
            "rozhraní (ovladač Motorola), vypnutý + * + # + Power = "
            "bootloader pro flash. Ovladač instaluj před připojením "
            "v bootloader režimu.", font(15), 500, TEXT, max_lines=4)
    return img


def diagram_connection():
    img, draw = canvas(720, 520)
    header(draw, 720, "Připojení telefon – kabel – PC",
           "Co se v PC objeví, závisí na kabelu a režimu telefonu")
    # phone
    rr(draw, (50, 150, 170, 380), 20, fill=(58, 74, 86), outline=BORDER,
       width=2)
    screen(draw, (68, 176, 152, 268), "", "retro", (30, 70, 80),
           (24, 44, 60), big_clock=False)
    center_text(draw, 110, 204, "12:45", font(22, True))
    numeric_keypad(draw, 68, 286, 84, key_h=18, gap=4)
    center_text(draw, 110, 396, "TELEFON", font(16, True), ACCENT2)
    # cable middle
    draw.line((170, 265, 470, 265), fill=ACCENT, width=7)
    rr(draw, (250, 196, 400, 246), 10, fill=PANEL, outline=ACCENT, width=2)
    center_text(draw, 325, 204, "KABEL", font(16, True), ACCENT)
    center_text(draw, 325, 224, "USB / USB-serial", font(13), MUTED)
    wrapped(draw, 216, 286, "Pop-Port • FastPort • Lumberg • mini-USB • "
            "micro-USB", font(14), 220, MUTED, align_center=True,
            max_lines=3)
    # PC
    rr(draw, (470, 160, 670, 330), 10, fill=PANEL2, outline=BORDER, width=2)
    rr(draw, (486, 176, 654, 300), 6, fill=(16, 28, 34))
    for i, line in enumerate(("COM3  retro telefon", "AT  →  OK",
                              "ovladač: OK")):
        draw.text((498, 192 + i * 34), T(line), font=font(16, True),
                  fill=ACCENT if i else TEXT)
    draw.rectangle((545, 330, 595, 356), fill=PANEL2)
    draw.rectangle((505, 356, 635, 366), fill=PANEL2)
    center_text(draw, 570, 396, "PC + OVLADAČ", font(16, True), ACCENT2)
    modes = (("PC Suite / COM", "zapnutý telefon, AT příkazy"),
             ("Flash / boot", "vypnutý + boot key / kód"),
             ("Jen nabíjení", "špatný kabel nebo režim"))
    for i, (title, note) in enumerate(modes):
        x = 50 + i * 220
        rr(draw, (x, 436, x + 200, 496), 10, fill=PANEL, outline=BORDER)
        center_text(draw, x + 100, 442, title, font(15, True),
                    (ACCENT, YELLOW, RED)[i])
        wrapped(draw, x + 10, 464, note, font(12), 180, MUTED,
                align_center=True, max_lines=2)
    return img


def diagram_risk_scale():
    img, draw = canvas(720, 520)
    header(draw, 720, "Stupnice rizika kódů a postupů (0–4)",
           "Stejná stupnice jako v záložce Tajné kódy")
    rows = [
        ("0 – info", "Jen zobrazení informace (IMEI, verze SW).", ACCENT),
        ("1 – nízké", "Servisní menu / stav zámků, nic se nemění.",
         RISK_COLORS[1]),
        ("2 – střední", "Boot/flash režim, změny nastavení – čti popis.",
         RISK_COLORS[2]),
        ("3 – vysoké", "Tovární nastavení, ztráta nastavení. Zálohuj!",
         RISK_COLORS[3]),
        ("4 – kritické", "Formát / full reset – smaže data, někdy i bez "
         "potvrzení. Záloha + ověření modelu povinné.", RISK_COLORS[4]),
    ]
    for i, (title, note, color) in enumerate(rows):
        y = 104 + i * 78
        rr(draw, (60, y, 660, y + 64), 12, fill=PANEL, outline=BORDER)
        rr(draw, (60, y, 252, y + 64), 12, fill=color)
        draw.text((76, y + 6), T(title), font=font(19, True),
                  fill=(12, 18, 20))
        for seg in range(5):
            sx = 76 + seg * 34
            rr(draw, (sx, y + 40, sx + 28, y + 52), 4,
               fill=(12, 18, 20) if seg <= i else shade(color, 0.72))
        wrapped(draw, 270, y + 10, note, font(15), 372, TEXT, max_lines=3)
    return img


def diagram_timeline():
    img, draw = canvas(720, 520)
    header(draw, 720, "Časová osa platforem 1999–2012",
           "Orientační období hlavního rozšíření, ne přesné hranice")
    rows = [
        ("Nokia DCT3", 1999, 2003, (120, 190, 230)),
        ("Nokia DCT4 / S40", 2001, 2009, (90, 160, 220)),
        ("Nokia BB5 / S60", 2005, 2012, (70, 130, 210)),
        ("Symbian dotykový", 2008, 2012, (90, 200, 220)),
        ("Sony Ericsson A1", 2004, 2008, (150, 220, 160)),
        ("Sony Ericsson A2", 2007, 2010, (110, 200, 130)),
        ("Motorola P2K", 2004, 2009, (190, 200, 215)),
        ("Siemens x65/x75", 2004, 2006, (190, 220, 200)),
        ("MTK feature phone", 2007, 2012, YELLOW),
        ("Spreadtrum", 2009, 2012, (160, 220, 255)),
    ]
    x0, x1 = 210, 680
    def year_x(year):
        return x0 + (year - 1999) / (2012 - 1999) * (x1 - x0)
    for year in range(1999, 2013):
        x = year_x(year)
        draw.line((x, 96, x, 470), fill=(30, 44, 52))
        if year % 2 == 1 or year == 2012:
            center_text(draw, x, 476, str(year), font(12), MUTED)
    for i, (label, start, end, color) in enumerate(rows):
        y = 104 + i * 37
        draw.text((36, y + 4), T(label), font=font(15, True), fill=TEXT)
        rr(draw, (year_x(start), y, year_x(end), y + 24), 8, fill=color)
        center_text(draw, (year_x(start) + year_x(end)) / 2, y + 3,
                    f"{start}–{end}", font(12, True), (12, 18, 20))
    return img


DIAGRAMS = [
    dict(id="pop_port_pinout", title="Nokia Pop-Port – pinout",
         description="14 kontaktů Pop-Portu: nabíjení, ACI, USB/FBUS "
                     "data, mikrofon a stereo audio.",
         tags=["nokia", "pop-port", "dku-2", "ca-42", "ca-53", "kabel"],
         draw=diagram_pop_port),
    dict(id="fastport_pinout", title="Sony Ericsson FastPort – pinout",
         description="12 kontaktů FastPortu pro DCU-60/DCU-65, "
                     "nabíjení, audio a data A1/A2.",
         tags=["sony ericsson", "fastport", "dcu-60", "dcu-65", "kabel"],
         draw=diagram_fastport),
    dict(id="dku2_vs_ca42", title="DKU-2 vs. CA-42",
         description="Přímý USB kabel vs. USB-serial kabel s čipem "
                     "PL2303 – stejná zástrčka, jiná elektronika.",
         tags=["nokia", "dku-2", "ca-42", "pl2303", "kabel"],
         draw=diagram_dku2_vs_ca42),
    dict(id="dca510_siemens", title="Siemens DCA-510 (Lumberg)",
         description="USB-serial kabel s nabíjením pro Siemens "
                     "x65/x75, srovnání s DCA-500 a DCA-540.",
         tags=["siemens", "dca-510", "lumberg", "kabel"],
         draw=diagram_dca510),
    dict(id="mini_usb_p2k", title="Motorola P2K – mini-USB pinout",
         description="5 pinů mini-USB a režimy P2K telefonu "
                     "(AT, P2K, bootloader).",
         tags=["motorola", "p2k", "mini-usb", "razr", "kabel"],
         draw=diagram_mini_usb_p2k),
    dict(id="connection_diagram", title="Připojení telefon–kabel–PC",
         description="Jak spolu souvisí telefon, kabel, ovladač "
                     "a režim připojení (COM/AT, flash, nabíjení).",
         tags=["pripojeni", "kabel", "pc", "com", "ovladac"],
         draw=diagram_connection),
    dict(id="risk_scale", title="Stupnice rizika 0–4",
         description="Grafické varování: co znamená riziko 0 až 4 "
                     "u kódů a postupů.",
         tags=["riziko", "varovani", "risk"],
         draw=diagram_risk_scale),
    dict(id="platform_timeline", title="Časová osa platforem 1999–2012",
         description="Období platforem DCT/BB5, A1/A2, P2K, Siemens, "
                     "MTK a Spreadtrum.",
         tags=["casova osa", "platformy", "historie"],
         draw=diagram_timeline),
]

ICONS = [
    dict(id="nokia_dct_bb5", title="Ikona Nokia DCT / BB5",
         platform="Nokia DCT/BB5", color=(70, 140, 210), glyph="N",
         sub="DCT • BB5 • S40/S60"),
    dict(id="sony_ericsson_a1_a2", title="Ikona Sony Ericsson A1 / A2",
         platform="Sony Ericsson A1/A2", color=(90, 190, 120), glyph="SE",
         sub="A1 • A2 • FastPort"),
    dict(id="mtk", title="Ikona MediaTek MTK", platform="MediaTek MTK",
         color=(210, 70, 60), glyph="MTK", sub="preloader • BROM"),
    dict(id="spreadtrum", title="Ikona Spreadtrum / Unisoc",
         platform="Spreadtrum/Unisoc", color=(60, 130, 200), glyph="SPD",
         sub="bootrom • Vol- + USB"),
    dict(id="motorola_p2k", title="Ikona Motorola P2K",
         platform="Motorola P2K", color=(150, 160, 175), glyph="P2K",
         sub="mini-USB • bootloader"),
    dict(id="siemens", title="Ikona Siemens", platform="Siemens",
         color=(100, 170, 150), glyph="S", sub="x65/x75 • Lumberg"),
]


def draw_icon(spec) -> Image.Image:
    img, draw = canvas(240, 240)
    color = spec["color"]
    rr(draw, (18, 18, 222, 222), 34, fill=PANEL, outline=color, width=4)
    # mini phone glyph
    rr(draw, (88, 34, 152, 132), 14, fill=shade(color, 0.55),
       outline=color, width=3)
    rr(draw, (98, 46, 142, 92), 6, fill=(16, 28, 34))
    center_text(draw, 120, 56, spec["glyph"], font(19, True), color)
    numeric_keypad(draw, 98, 98, 44, key_h=7, gap=3)
    wrapped(draw, 24, 146, spec["platform"], font(18, True), 192, TEXT,
            align_center=True, max_lines=2)
    center_text(draw, 120, 196, spec["sub"], font(13), MUTED)
    return img


# ---------------------------------------------------------------- build
def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _save_png(img: Image.Image, path: Path, colors: int = 128) -> dict:
    quantized = img.quantize(colors=colors, method=Image.MEDIANCUT)
    quantized.save(path, format="PNG", optimize=True)
    return dict(file=path.name, format="PNG", width=img.width,
                height=img.height, size=path.stat().st_size,
                sha256=_sha256(path))


def _save_gif(frames, durations, path: Path) -> dict:
    palette_frames = [f.quantize(colors=96, method=Image.MEDIANCUT)
                      for f in frames]
    palette_frames[0].save(
        path, format="GIF", save_all=True, append_images=palette_frames[1:],
        duration=durations, loop=0, optimize=True)
    return dict(file=path.name, format="GIF", width=frames[0].width,
                height=frames[0].height, frames=len(frames),
                size=path.stat().st_size, sha256=_sha256(path))


def build(out_dir: Path) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    graphics, sequences = [], []

    for spec in PHONES:
        entry = _save_png(draw_phone(spec),
                          out_dir / f"phone_{spec['id']}.png")
        entry.update(id=spec["id"], kind="phone", title=spec["title"],
                     description=spec["caption"], brand=spec["brand"],
                     platforms=spec["platforms"], forms=spec["forms"],
                     tags=spec["tags"], resolution=spec["resolution"])
        graphics.append(entry)

    for spec in DIAGRAMS:
        entry = _save_png(spec["draw"](),
                          out_dir / f"diagram_{spec['id']}.png")
        entry.update(id=spec["id"], kind="diagram", title=spec["title"],
                     description=spec["description"], brand="",
                     platforms=[], forms=[], tags=spec["tags"])
        graphics.append(entry)

    for spec in ICONS:
        entry = _save_png(draw_icon(spec), out_dir / f"icon_{spec['id']}.png")
        entry.update(id=spec["id"], kind="icon", title=spec["title"],
                     description=f"Ikona platformy {spec['platform']} "
                                 f"({spec['sub']}).",
                     brand="", platforms=[spec["platform"].casefold()],
                     forms=[], tags=[spec["platform"].casefold()])
        graphics.append(entry)

    for seq in SEQUENCES:
        frames = [draw_sequence_frame(seq, -1)]
        durations = [1000]
        step_entries = []
        for index, step in enumerate(seq["steps"]):
            frame = draw_sequence_frame(seq, index)
            frames.append(frame)
            durations.append(620)
            frames.append(draw_sequence_frame(seq, index, pulse=3))
            durations.append(380)
            saved = _save_png(frame, out_dir / f"seq_{seq['id']}"
                                               f"_step{index + 1}.png",
                              colors=96)
            saved.update(n=index + 1, keys=step["keys"],
                         token=step["token"], label=step["label"])
            step_entries.append(saved)
        frames.append(draw_sequence_frame(seq, len(seq["steps"])))
        durations.append(1600)
        gif = _save_gif(frames, durations, out_dir / f"seq_{seq['id']}.gif")
        sequences.append(dict(
            id=seq["id"], title=seq["title"], brand=seq["brand"],
            platform=seq["platform"], risk=seq["risk"],
            policy=seq["policy"], code=seq["code"], intro=seq["intro"],
            result=seq["result"], warning=seq.get("warning", ""),
            gif=gif, steps=step_entries))

    counts = dict(
        phones=sum(1 for g in graphics if g["kind"] == "phone"),
        diagrams=sum(1 for g in graphics if g["kind"] == "diagram"),
        icons=sum(1 for g in graphics if g["kind"] == "icon"),
        sequences=len(sequences),
        sequence_steps=sum(len(s["steps"]) for s in sequences),
    )
    total = (sum(g["size"] for g in graphics)
             + sum(s["gif"]["size"] + sum(st["size"] for st in s["steps"])
                   for s in sequences))
    manifest = dict(
        version=1,
        generated_by="scripts/build_retro_graphics.py",
        note="Vlastní kresba (Pillow), žádné cizí fotografie ani obrázky. "
             "Značky jsou uvedené jen jako textový popis typu zařízení.",
        counts=counts, total_bytes=total,
        graphics=graphics, sequences=sequences)
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=1) + "\n",
        encoding="utf-8")
    return manifest


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT,
                        help="output directory (default: %(default)s)")
    args = parser.parse_args(argv)
    manifest = build(args.out)
    counts = manifest["counts"]
    print(f"Retro grafika: {counts['phones']} telefonů, "
          f"{counts['sequences']} sekvencí "
          f"({counts['sequence_steps']} kroků), "
          f"{counts['diagrams']} schémat, {counts['icons']} ikon; "
          f"celkem {manifest['total_bytes'] / 1024:.0f} KiB "
          f"v {args.out}")
    if not HAS_UNICODE_FONT:
        print("POZOR: nenašel se Unicode font, popisky jsou bez "
              "diakritiky.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
