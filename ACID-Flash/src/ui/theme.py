"""Centrální téma ACID FLASH (redesign v0.65.0).

Schválený vzhled: Matrix rain pozadí (animované / nehybná tapeta /
vypnuto), písmo JetBrains Mono přibalené offline, glitch logo a každá
sekce ve vlastní výrazné barvě jasně odlišené od pozadí. Odstíny
všech sekcí se postupně plynule posouvají společně (nastavitelná
rychlost, lze vypnout), každá sekce si ale drží vlastní barvu.
"""
from __future__ import annotations

import colorsys
import random
import sys
import tkinter as tk
from pathlib import Path

FONT_FAMILY = "JetBrains Mono"
FONT_FALLBACKS = ("Consolas", "DejaVu Sans Mono", "Courier New")

# Základní plochy – tmavé, téměř neprůhledné panely nad Matrix pozadím,
# aby obsah zůstal čitelný a barevné sekce od pozadí jasně vystupovaly.
BG = "#050a08"
PANEL = "#0d1512"
PANEL2 = "#16211c"
TEXT = "#eafff2"
MUTED = "#9db8a9"
BORDER = "#24382e"

# Každá sekce (skupina navigace) má vlastní výraznou barvu.
SECTION_COLORS = {
    "DOMŮ": "#00e5cc",              # tyrkysová
    "VZDÁLENÉ OPERACE": "#ff4d9d",  # růžová
    "ANDROID": "#39ff6a",           # zelená
    "FIRMWARE & BOOT": "#33aaff",   # modrá
    "TERMINÁL & PLATFORM": "#b6ff00",  # limetková
    "APPLE": "#b26bff",             # fialová
    "NÁSTROJE": "#ff8a1e",          # oranžová
    "RETRO": "#ffd21e",             # žlutá
    "WORKFLOW": "#2effc4",          # mint
    "PŘEDVOLBY": "#8fa3b8",         # šedomodrá
}

BACKGROUND_MODES = ("animated", "static", "off")
BACKGROUND_LABELS = {
    "animated": "Animované Matrix rain",
    "static": "Nehybná Matrix tapeta",
    "off": "Vypnuto",
}


def shift_hue(hex_color: str, degrees: float) -> str:
    """Posuň odstín barvy o daný počet stupňů (0–360)."""
    value = hex_color.lstrip("#")
    r, g, b = (int(value[i:i + 2], 16) / 255 for i in (0, 2, 4))
    h, s, v = colorsys.rgb_to_hsv(r, g, b)
    h = (h + degrees / 360.0) % 1.0
    r, g, b = colorsys.hsv_to_rgb(h, s, v)
    return "#%02x%02x%02x" % (round(r * 255), round(g * 255), round(b * 255))


def darken(hex_color: str, factor: float = 0.28) -> str:
    value = hex_color.lstrip("#")
    r, g, b = (int(value[i:i + 2], 16) for i in (0, 2, 4))
    return "#%02x%02x%02x" % (round(r * factor), round(g * factor),
                              round(b * factor))


def section_color(group: str, hue_offset: float = 0.0) -> str:
    base = SECTION_COLORS.get(group, "#39ff6a")
    return shift_hue(base, hue_offset) if hue_offset else base


def assets_dir() -> Path:
    """Složka assets v dev i ve frozen (PyInstaller) buildu."""
    frozen = getattr(sys, "_MEIPASS", None)
    if frozen:
        candidate = Path(frozen) / "assets"
        if candidate.is_dir():
            return candidate
    return Path(__file__).resolve().parents[2] / "assets"


def register_bundled_fonts(root: tk.Tk) -> str:
    """Zaregistruj přibalené JetBrains Mono; vrať použitelný název písma.

    Windows: AddFontResourceExW načte TTF jen pro tento proces.
    Linux/X11: fontconfig přes fc-cache není potřeba – Tk si písmo
    najde, pokud je nainstalované; jinak spadneme na fallback a
    aplikace běží dál (písmo je přibalené pro Windows build).
    """
    fonts = assets_dir() / "fonts"
    if sys.platform.startswith("win"):
        try:
            import ctypes
            for name in ("JetBrainsMono-Regular.ttf", "JetBrainsMono-Bold.ttf"):
                path = fonts / name
                if path.is_file():
                    ctypes.windll.gdi32.AddFontResourceExW(str(path), 0x10, 0)
        except Exception:
            pass
    try:
        available = set(root.tk.call("font", "families"))
    except tk.TclError:
        available = set()
    if FONT_FAMILY in available or sys.platform.startswith("win"):
        return FONT_FAMILY
    for fallback in FONT_FALLBACKS:
        if fallback in available:
            return fallback
    return FONT_FAMILY


class MatrixRain(tk.Canvas):
    """Matrix rain pozadí: animované (omezené FPS), statické, nebo off.

    Kreslí se jen na plátno za obsahem; panely nad ním jsou neprůhledné,
    takže animace neruší čitelnost ani nezdržuje práci – tiká max
    ~12×/s a jen viditelné sloupce znaků.
    """

    GLYPHS = "アィウェオカキクケコサシスセソタチツテトナニヌネノ0123456789ABCDEF<>/\\|=+*"
    FPS_MS = 84  # ~12 FPS stačí a šetří CPU

    def __init__(self, parent, mode: str = "animated", hue_offset: float = 0.0):
        super().__init__(parent, bg=BG, highlightthickness=0, bd=0)
        self.mode = mode if mode in BACKGROUND_MODES else "animated"
        self.hue_offset = hue_offset
        self._after = None
        self._columns: list[dict] = []
        self._rng = random.Random(20261228)
        self.bind("<Configure>", lambda _e: self._reset())
        self.bind("<Destroy>", lambda _e: self.stop())

    # -- veřejné API -------------------------------------------------
    def set_mode(self, mode: str) -> None:
        self.mode = mode if mode in BACKGROUND_MODES else "animated"
        self._reset()

    def set_hue_offset(self, degrees: float) -> None:
        self.hue_offset = degrees
        if self.mode == "static":
            self._draw_static()

    def stop(self) -> None:
        if self._after:
            try:
                self.after_cancel(self._after)
            except tk.TclError:
                pass
            self._after = None

    # -- kreslení ----------------------------------------------------
    def _color(self, bright: bool = False) -> str:
        return shift_hue("#d8ffe2" if bright else "#1fae4e", self.hue_offset)

    def _reset(self) -> None:
        self.stop()
        self.delete("all")
        width, height = self.winfo_width(), self.winfo_height()
        if width < 50 or height < 50 or self.mode == "off":
            return
        step = 22
        self._columns = []
        for x in range(8, width, step):
            self._columns.append({
                "x": x,
                "y": self._rng.uniform(-height, height),
                "speed": self._rng.uniform(2.2, 5.2),
                "length": self._rng.randint(6, 16),
                "items": [],
            })
        if self.mode == "static":
            self._draw_static()
        else:
            self._tick()

    def _draw_static(self) -> None:
        self.delete("all")
        height = self.winfo_height()
        for column in self._columns:
            y = column["y"] % max(height, 1)
            for i in range(column["length"]):
                yy = y - i * 20
                if 0 <= yy <= height:
                    self.create_text(
                        column["x"], yy, anchor="n",
                        text=self._rng.choice(self.GLYPHS),
                        fill=self._color(bright=(i == 0)),
                        font=(FONT_FAMILY, 13, "bold" if i == 0 else "normal"))

    def _tick(self) -> None:
        if self.mode != "animated" or not self.winfo_exists():
            return
        height = self.winfo_height()
        for column in self._columns:
            for item in column["items"]:
                self.delete(item)
            column["items"] = []
            column["y"] += column["speed"] * 4
            if column["y"] - column["length"] * 20 > height:
                column["y"] = self._rng.uniform(-160, -20)
                column["speed"] = self._rng.uniform(2.2, 5.2)
            for i in range(column["length"]):
                yy = column["y"] - i * 20
                if -20 <= yy <= height:
                    column["items"].append(self.create_text(
                        column["x"], yy, anchor="n",
                        text=self._rng.choice(self.GLYPHS),
                        fill=self._color(bright=(i == 0)),
                        font=(FONT_FAMILY, 13, "bold" if i == 0 else "normal")))
        self._after = self.after(self.FPS_MS, self._tick)
