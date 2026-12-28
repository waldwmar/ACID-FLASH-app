"""Centrální téma ACID FLASH.

Barevné schéma podle Tomášova návrhu: černé pozadí s Matrix rain,
zaoblené karty s barevným záhlavím a okrajem a černým tělem, levá
navigace s barevnými pruhy sekcí a tečkami u položek, glitch logo,
písmo JetBrains Mono přibalené offline. Barvy sekcí jsou pevné
(střídání/posouvání odstínů bylo na přání odstraněno). Výrazné
vlastní posuvníky a záložky (AcidScrollbar, AcidNotebook), aby šly
na Windows dobře vidět i ovládat.
"""
from __future__ import annotations

import random
import sys
import tkinter as tk
from pathlib import Path

FONT_FAMILY = "JetBrains Mono"
FONT_FALLBACKS = ("Consolas", "DejaVu Sans Mono", "Courier New")

# Základní plochy podle návrhu: černé pozadí a černé tělo karet,
# aby Matrix rain kolem panelů i v mezerách jasně prosvítal
# (Tkinter neumí alfa průhlednost widgetů, sklo dělá barva panelů
# a mezery mezi nimi).
BG = "#000300"
# Průhledné „sklo“: Tkinter neumí alfa průhlednost widgetů, proto
# jsou panely téměř černé s lehkým zeleným nádechem, mezi panely
# jsou široké mezery a Matrix rain kolem nich i v mezerách jasně
# prosvítá; text zůstává bílý/světle zelený a dobře čitelný.
PANEL = "#021006"
PANEL2 = "#061a0c"
TEXT = "#f2fff5"
MUTED = "#b9d6c0"
BORDER = "#1d5c33"
GLASS_STIPPLE = "gray75"  # pro plátna nad deštěm (poloprůhledný efekt)
# Původní zelená barva Matrix rain.
RAIN_COLORS = ("#00ff41", "#00e639", "#22ff66", "#00b32d", "#7dff9a")
RAIN_HEAD = "#eaffef"
# Text na plné barvě sekce (záhlaví karet, pruhy navigace, aktivní
# záložky a primární tlačítka) je v návrhu tmavý.
ON_COLOR = "#05070d"
# Modrá pilulka připojeného zařízení v hlavičce.
DEVICE_BLUE = "#1f6bff"
DEVICE_PILL_BG = "#174a9e"

# Pevné barvy sekcí přesně podle přiloženého návrhu.
SECTION_COLORS = {
    "DOMŮ": "#9b24f2",              # fialová
    "VZDÁLENÉ OPERACE": "#f5e216",  # žlutá
    "ANDROID": "#1f7aff",           # modrá
    "FIRMWARE & BOOT": "#f224eb",   # růžová / magenta
    "TERMINÁL & PLATFORM": "#20e070",  # zelená
    "APPLE": "#f33525",             # červená
    "NÁSTROJE": "#2bf225",          # zelená
    "RETRO": "#24f262",             # zelená
    "WORKFLOW": "#7b2ff2",          # fialová
    "PŘEDVOLBY": "#c084fc",         # světle fialová
}

BACKGROUND_MODES = ("animated", "static", "off")
BACKGROUND_LABELS = {
    "animated": "Animované Matrix rain",
    "static": "Nehybná Matrix tapeta",
    "off": "Vypnuto",
}


def darken(hex_color: str, factor: float = 0.28) -> str:
    value = hex_color.lstrip("#")
    r, g, b = (int(value[i:i + 2], 16) for i in (0, 2, 4))
    return "#%02x%02x%02x" % (round(r * factor), round(g * factor),
                              round(b * factor))


def section_color(group: str) -> str:
    """Pevná barva sekce (střídání odstínů bylo odstraněno)."""
    return SECTION_COLORS.get(group, "#24f262")


def on_color(_hex_color: str = "") -> str:
    """Barva textu na plné barvě sekce (v návrhu vždy tmavá)."""
    return ON_COLOR


def rounded_rect(canvas, x1, y1, x2, y2, radius=14, **kwargs):
    """Zaoblený obdélník na plátně (karty, pruhy sekcí, posuvníky)."""
    radius = max(0, min(radius, (x2 - x1) // 2, (y2 - y1) // 2))
    points = [
        x1 + radius, y1, x2 - radius, y1, x2, y1, x2, y1 + radius,
        x2, y2 - radius, x2, y2, x2 - radius, y2, x1 + radius, y2,
        x1, y2, x1, y2 - radius, x1, y1 + radius, x1, y1,
    ]
    return canvas.create_polygon(points, smooth=True, **kwargs)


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
        # FR_PRIVATE (0x10) písmo schovalo před Tk – font families ho
        # neviděly a Windows spadly na výchozí sans, proto písmo
        # "zmizelo". Registrujeme bez FR_PRIVATE a pošleme
        # WM_FONTCHANGE, aby ho Tk/GDI skutečně našly.
        try:
            import ctypes
            added = 0
            for name in ("JetBrainsMono-Regular.ttf", "JetBrainsMono-Bold.ttf"):
                path = fonts / name
                if path.is_file():
                    added += ctypes.windll.gdi32.AddFontResourceExW(
                        str(path), 0, 0)
            if added:
                ctypes.windll.user32.SendMessageW(0xFFFF, 0x001D, 0, 0)
        except Exception:
            pass
    try:
        available = set(root.tk.call("font", "families"))
    except tk.TclError:
        available = set()
    chosen = FONT_FAMILY
    if FONT_FAMILY not in available and not sys.platform.startswith("win"):
        chosen = next((f for f in FONT_FALLBACKS if f in available),
                      FONT_FAMILY)
    # Pojmenovaná písma Tk + výchozí pro všechny widgety, ať JetBrains
    # Mono platí všude (vstupy, texty, stromy, nabídky), ne jen tam,
    # kde je font výslovně uvedený.
    try:
        import tkinter.font as tkfont
        for name, size, weight in (
                ("TkDefaultFont", 11, "normal"), ("TkTextFont", 11, "normal"),
                ("TkMenuFont", 11, "normal"), ("TkHeadingFont", 11, "bold"),
                ("TkCaptionFont", 11, "bold"), ("TkFixedFont", 11, "normal")):
            try:
                tkfont.nametofont(name).configure(
                    family=chosen, size=size, weight=weight)
            except tk.TclError:
                pass
        root.option_add("*Font", (chosen, 11))
    except Exception:
        pass
    return chosen


class MatrixRain(tk.Canvas):
    """Matrix rain pozadí: animované (omezené FPS), statické, nebo off.

    Kreslí se jen na plátno za obsahem; panely nad ním jsou neprůhledné,
    takže animace neruší čitelnost ani nezdržuje práci – tiká max
    ~12×/s a jen viditelné sloupce znaků.
    """

    GLYPHS = "アィウェオカキクケコサシスセソタチツテトナニヌネノ0123456789ABCDEF<>/\\|=+*"
    FPS_MS = 84  # ~12 FPS stačí a šetří CPU

    def __init__(self, parent, mode: str = "animated"):
        super().__init__(parent, bg=BG, highlightthickness=0, bd=0)
        self.mode = mode if mode in BACKGROUND_MODES else "animated"
        self._after = None
        self._columns: list[dict] = []
        self._rng = random.Random(20261228)
        self.bind("<Configure>", lambda _e: self._reset())
        self.bind("<Destroy>", lambda _e: self.stop())

    # -- veřejné API -------------------------------------------------
    def set_mode(self, mode: str) -> None:
        self.mode = mode if mode in BACKGROUND_MODES else "animated"
        self._reset()


    def stop(self) -> None:
        if self._after:
            try:
                self.after_cancel(self._after)
            except tk.TclError:
                pass
            self._after = None

    # -- kreslení ----------------------------------------------------
    def _color(self, bright: bool = False, column=None) -> str:
        if bright:
            return RAIN_HEAD
        # Původní zelený Matrix rain na černém pozadí.
        return (column or {}).get("color", RAIN_COLORS[0])

    def _reset(self) -> None:
        self.stop()
        self.delete("all")
        width, height = self.winfo_width(), self.winfo_height()
        if width < 50 or height < 50 or self.mode == "off":
            return
        step = 17
        self._columns = []
        for x in range(8, width, step):
            self._columns.append({
                "x": x,
                "y": self._rng.uniform(-height, height),
                "speed": self._rng.uniform(2.2, 5.2),
                "length": self._rng.randint(8, 20),
                "color": self._rng.choice(RAIN_COLORS),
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
                        fill=self._color(bright=(i == 0), column=column),
                        font=(FONT_FAMILY, 15, "bold" if i == 0 else "normal"))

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
                        fill=self._color(bright=(i == 0), column=column),
                        font=(FONT_FAMILY, 15, "bold" if i == 0 else "normal")))
        self._after = self.after(self.FPS_MS, self._tick)


class AcidScrollbar(tk.Canvas):
    """Široký, kontrastní posuvník (ttk na Windows byl téměř neviditelný).

    Kompatibilní s ttk.Scrollbar: orient, command, set(first, last),
    configure(command=...). Úchyt v barvě sekce, ovládání tažením,
    kliknutím do dráhy (stránkování) i kolečkem myši nad posuvníkem.
    """

    THICKNESS = 26
    MIN_THUMB = 44

    def __init__(self, parent, orient="vertical", command=None,
                 color="#24f262", **kwargs):
        self.orient = orient
        self._command = command
        self.color = color
        size = {("width" if orient == "vertical" else "height"): self.THICKNESS}
        super().__init__(parent, bg=PANEL2, highlightthickness=1,
                         highlightbackground=BORDER, bd=0, cursor="hand2",
                         **size, **kwargs)
        self._first, self._last = 0.0, 1.0
        self._drag_offset = None
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Button-1>", self._on_press)
        self.bind("<B1-Motion>", self._on_drag)
        self.bind("<ButtonRelease-1>", lambda _e: setattr(self, "_drag_offset", None))
        self.bind("<MouseWheel>", self._on_wheel)
        self.bind("<Button-4>", lambda _e: self._scroll_units(-3))
        self.bind("<Button-5>", lambda _e: self._scroll_units(3))

    # ttk kompatibilita
    def configure(self, cnf=None, **kwargs):
        if "command" in kwargs:
            self._command = kwargs.pop("command")
        if cnf and isinstance(cnf, dict) and "command" in cnf:
            cnf = dict(cnf); self._command = cnf.pop("command")
        return super().configure(cnf, **kwargs)
    config = configure

    def set(self, first, last):
        try:
            self._first, self._last = float(first), float(last)
        except (TypeError, ValueError):
            return
        self._draw()

    def set_color(self, color):
        self.color = color
        self._draw()

    def _length(self):
        return max(1, self.winfo_height() if self.orient == "vertical"
                   else self.winfo_width())

    def _thumb(self):
        length = self._length()
        span = max(0.0, min(1.0, self._last - self._first))
        size = max(self.MIN_THUMB, int(length * span)) if span < 1 else length
        start = int((length - size) * (self._first / (1 - span))
                    ) if span < 1 else 0
        return start, min(length, start + size)

    def _draw(self):
        self.delete("all")
        length, thick = self._length(), self.THICKNESS
        start, end = self._thumb()
        if self.orient == "vertical":
            rounded_rect(self, 3, 3, thick - 3, length - 3, 10,
                         fill=PANEL, outline=BORDER)
            rounded_rect(self, 4, start + 3, thick - 4, end - 3, 9,
                         fill=self.color, outline=TEXT, width=1)
            mid = (start + end) // 2
            for dy in (-7, 0, 7):
                self.create_line(8, mid + dy, thick - 8, mid + dy,
                                 fill=ON_COLOR, width=2)
        else:
            rounded_rect(self, 3, 3, length - 3, thick - 3, 10,
                         fill=PANEL, outline=BORDER)
            rounded_rect(self, start + 3, 4, end - 3, thick - 4, 9,
                         fill=self.color, outline=TEXT, width=1)
            mid = (start + end) // 2
            for dx in (-7, 0, 7):
                self.create_line(mid + dx, 8, mid + dx, thick - 8,
                                 fill=ON_COLOR, width=2)

    def _fraction_at(self, pos):
        length = self._length()
        start, end = self._thumb()
        size = end - start
        if length <= size:
            return 0.0
        return max(0.0, min(1.0, (pos - size / 2) / (length - size)))

    def _on_press(self, event):
        pos = event.y if self.orient == "vertical" else event.x
        start, end = self._thumb()
        if start <= pos <= end:
            self._drag_offset = pos - start
        else:
            self._drag_offset = (end - start) // 2
            self._move_to(pos)
        return "break"

    def _on_drag(self, event):
        if self._drag_offset is None:
            return
        pos = event.y if self.orient == "vertical" else event.x
        length = self._length()
        start, end = self._thumb()
        size = end - start
        if length > size and self._command:
            fraction = max(0.0, min(1.0, (pos - self._drag_offset) / (length - size)))
            self._command("moveto", fraction)
        return "break"

    def _move_to(self, pos):
        if self._command:
            self._command("moveto", self._fraction_at(pos))

    def _scroll_units(self, units):
        if self._command:
            self._command("scroll", units, "units")

    def _on_wheel(self, event):
        self._scroll_units(-3 if event.delta > 0 else 3)
        return "break"


class AcidNotebook(tk.Frame):
    """Záložky s celými názvy, výraznou aktivní záložkou a zalomením
    do více řad místo ořezávání (ttk.Notebook názvy na Windows ořezával).

    API jako ttk.Notebook: add(child, text=...), select(index|child).
    """

    def __init__(self, parent, color="#24f262", **kwargs):
        super().__init__(parent, bg=BG, **kwargs)
        self.color = color
        self._tabs = []          # (child, button)
        self._selected = -1
        self._bar = tk.Frame(self, bg=BG)
        self._bar.pack(fill="x", pady=(0, 8))
        self._page = tk.Frame(self, bg=PANEL, highlightthickness=2,
                              highlightbackground=color)
        self._page.pack(fill="both", expand=True)
        self._bar.bind("<Configure>", lambda _e: self._relayout())

    def add(self, child, text=""):
        index = len(self._tabs)
        button = tk.Button(
            self._bar, text=text.strip(), relief="flat", bd=0,
            bg=PANEL, fg=TEXT, activebackground=darken(self.color, 0.45),
            activeforeground=TEXT, padx=18, pady=11,
            font=(FONT_FAMILY, 12, "bold"), cursor="hand2",
            highlightthickness=2, highlightbackground=self.color,
            command=lambda i=index: self.select(i))
        self._tabs.append((child, button))
        if self._selected < 0:
            self._selected = 0
        self._relayout()
        self._show()

    def select(self, tab=None):
        if tab is None:
            return self._selected
        if isinstance(tab, int):
            index = tab
        else:
            index = next((i for i, (c, _b) in enumerate(self._tabs)
                          if c is tab), self._selected)
        if 0 <= index < len(self._tabs):
            self._selected = index
            self._show()
        return self._selected

    def index(self, tab):
        if isinstance(tab, int):
            return tab
        return next((i for i, (c, _b) in enumerate(self._tabs) if c is tab), -1)

    def tabs(self):
        return tuple(str(c) for c, _b in self._tabs)

    def set_color(self, color):
        self.color = color
        self._page.configure(highlightbackground=color)
        self._show()

    def _show(self):
        for i, (child, button) in enumerate(self._tabs):
            active = i == self._selected
            button.configure(
                bg=self.color if active else PANEL,
                fg=ON_COLOR if active else TEXT,
                highlightbackground=self.color)
            if active:
                child.pack(in_=self._page, fill="both", expand=True,
                           padx=4, pady=4)
            else:
                child.pack_forget()

    def _relayout(self):
        width = self._bar.winfo_width()
        if width < 50:
            width = max(800, self.winfo_width())
        x = y = 0
        row_height = 0
        for _child, button in self._tabs:
            button.update_idletasks()
            bw, bh = button.winfo_reqwidth() + 6, button.winfo_reqheight() + 6
            if x and x + bw > width:
                x, y, row_height = 0, y + row_height, 0
            button.place(x=x, y=y)
            x += bw
            row_height = max(row_height, bh)
        self._bar.configure(height=y + row_height)
