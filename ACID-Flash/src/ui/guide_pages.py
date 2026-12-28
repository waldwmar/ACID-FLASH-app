"""Jednotný průvodce záložkou: tlačítka v hlavičce každé stránky a okno
s podzáložkami Návod CZ / Verze a odkazy / Moduly a katalog / Nastavení /
Automatizace – stejný styl jako TWRP/Magisk/OrangeFox záložky.
"""
from __future__ import annotations

import tkinter as tk
import webbrowser
from tkinter import filedialog, messagebox, ttk

from src.core import guide_center as gc
from src.ui.theme import BG, FONT_FAMILY as FONT, MUTED, PANEL, TEXT


class GuidePagesMixin:
    """Vyžaduje _button, _card, content, status, active_section, root."""

    def _guide_catalog(self):
        catalog = getattr(self, "_guide_catalog_cache", None)
        if catalog is None:
            catalog = self._guide_catalog_cache = gc.load_catalog()
        return catalog

    def _guide_buttons(self, parent, section):
        row = tk.Frame(parent, bg=PANEL)
        row.pack(anchor="w", padx=16, pady=(0, 12))
        self._button(row, "📖 Návod CZ",
                     lambda: self._open_guide(section, 0), True).pack(side="left")
        self._button(row, "⇩ Verze a odkazy",
                     lambda: self._open_guide(section, 1)).pack(side="left", padx=8)
        self._button(row, "⚙ Automatizace",
                     lambda: self._open_guide(section, 4)).pack(side="left")

    def _guide_text_widget(self, parent, text):
        widget = tk.Text(parent, bg=PANEL, fg=TEXT, relief="flat",
                         font=(FONT, 12), wrap="word")
        widget.pack(fill="both", expand=True, padx=14, pady=12)
        widget.insert("1.0", text)
        widget.configure(state="disabled")
        return widget

    def _open_guide(self, section, tab_index=0):
        try:
            guide = gc.guide_for(self._guide_catalog(), section)
        except gc.GuideCenterError as exc:
            messagebox.showerror("Návod", str(exc), parent=self.root)
            return
        window = tk.Toplevel(self.root)
        window.title(f"{section} – průvodce")
        window.geometry("980x720")
        window.configure(bg=BG)
        notebook = ttk.Notebook(window)
        notebook.pack(fill="both", expand=True, padx=12, pady=12)
        tabs = []
        for label in ("Návod CZ", "Verze a odkazy", "Moduly a katalog",
                      "Nastavení", "Automatizace"):
            frame = tk.Frame(notebook, bg=BG)
            notebook.add(frame, text=label)
            tabs.append(frame)
        steps = "\n".join(f"{i}. {s}" for i, s in enumerate(guide["steps"], 1))
        self._guide_text_widget(tabs[0],
            f"{guide['description']}\n\nPostup krok za krokem:\n{steps}\n\n"
            f"Pojmy a vysvětlivky:\n{guide['concepts']}\n\n"
            f"Řešení problémů:\n{guide['troubleshooting']}")
        links_frame = tabs[1]
        self._guide_text_widget(links_frame,
            "Přímé odkazy na oficiální zdroje (verze a stažení):\n\n" +
            "\n".join(f"• {link['label']}\n  {link['url']}"
                      for link in guide["links"]))
        row = tk.Frame(links_frame, bg=BG)
        row.pack(fill="x", padx=14, pady=(0, 12))
        for link in guide["links"][:4]:
            self._button(row, link["label"][:34],
                         lambda url=link["url"]: webbrowser.open(url)).pack(
                             side="left", padx=(0, 8))
        self._guide_text_widget(tabs[2], guide["catalog"])
        self._guide_text_widget(tabs[3], guide["settings"])
        self._guide_text_widget(tabs[4],
            guide["automation"] +
            "\n\nAutomatické akce běží s pojistkami a potvrzeními přímo "
            "v záložce; destruktivní kroky vyžadují opsané potvrzení.")
        actions = tk.Frame(window, bg=BG)
        actions.pack(fill="x", padx=12, pady=(0, 12))
        self._button(actions, "↻ Obnovit zařízení",
                     lambda: (self.refresh_devices(),
                              self.status.set("Zařízení obnovena."))).pack(side="left")
        self._button(actions, "Uložit návod jako text",
                     lambda: self._export_guide(section, guide)).pack(
                         side="left", padx=8)
        self._button(actions, "Zavřít", window.destroy, True).pack(side="right")
        notebook.select(tab_index)

    def _export_guide(self, section, guide):
        path = filedialog.asksaveasfilename(
            parent=self.root, title="Uložit návod",
            defaultextension=".txt",
            initialfile=f"navod-{section}.txt",
            filetypes=[("Text", "*.txt")])
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(gc.guide_text(guide, section))
            self.status.set(f"Návod uložen: {path}")
        except OSError as exc:
            messagebox.showerror("Návod", str(exc), parent=self.root)
