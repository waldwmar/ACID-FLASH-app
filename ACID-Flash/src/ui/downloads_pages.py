"""Záložka Ke stažení: ruční odkazy na vše, co se nestahuje samo."""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import tkinter as tk
import webbrowser
from tkinter import filedialog, messagebox, ttk

from src.core import downloads_catalog as dc
from src.ui.theme import BG, FONT_FAMILY as FONT, MUTED, PANEL, PANEL2, TEXT


class DownloadsPagesMixin:
    """Vyžaduje _card, _button, clear_content, _section_heading,
    _first_run_dialog, content, root a status."""

    def _downloads_page(self):
        self.clear_content()
        self._section_heading(
            "Ke stažení",
            "Vše, co aplikace nestahuje automaticky: proprietární "
            "ovladače a nástroje výrobců, firmware a ROM podle přesného "
            "zařízení, GApps, retro firmware a databáze jen k odkazu. "
            "U každé položky je přímý oficiální odkaz a důvod, proč "
            "se stahuje ručně.")
        self._dl_items = dc.collect_links()
        self._dl_filtered = list(self._dl_items)
        self._dl_category = tk.StringVar(value="Vše")
        self._dl_query = tk.StringVar()

        top = self._card(self.content, "Automatické stažení",
                         "Externí nástroje, databáze a katalogy, které "
                         "aplikace umí stáhnout sama z oficiálních "
                         "zdrojů s ověřením hashů.")
        top.pack(fill="x", pady=(0, 10))
        row = tk.Frame(top, bg=PANEL)
        row.pack(fill="x", padx=14, pady=12)
        self._button(row, "Stáhnout vše automatické",
                     lambda: self._first_run_dialog(forced=True),
                     True).pack(side="left")
        counts = dc.category_counts(self._dl_items)
        tk.Label(row, text="Ručních položek: "
                 f"{len(self._dl_items)} (" + ", ".join(
                     f"{name} {counts[name]}" for name in dc.CATEGORIES)
                 + ")", bg=PANEL, fg=MUTED, font=(FONT, 10),
                 wraplength=620, justify="left").pack(side="left", padx=14)

        filter_card = self._card(self.content, "Hledání a kategorie", "")
        filter_card.pack(fill="x", pady=(0, 10))
        filters = tk.Frame(filter_card, bg=PANEL)
        filters.pack(fill="x", padx=14, pady=12)
        tk.Label(filters, text="Hledat:", bg=PANEL, fg=TEXT,
                 font=(FONT, 11, "bold")).pack(side="left")
        entry = tk.Entry(filters, textvariable=self._dl_query, bg=PANEL2,
                         fg=TEXT, insertbackground=TEXT, relief="flat",
                         font=(FONT, 12), width=34)
        entry.pack(side="left", padx=8)
        entry.bind("<KeyRelease>", lambda _e: self._dl_refresh())
        categories = tk.Frame(filter_card, bg=PANEL)
        categories.pack(fill="x", padx=14, pady=(0, 12))
        self._dl_category_buttons = {}
        for name in ("Vše",) + dc.CATEGORIES:
            button = self._button(
                categories, name,
                lambda n=name: self._dl_set_category(n),
                primary=(name == "Vše"))
            button.pack(side="left", padx=3, pady=2)
            self._dl_category_buttons[name] = button

        body = tk.Frame(self.content, bg=BG)
        body.pack(fill="both", expand=True)
        list_card = self._card(body, "Položky ke stažení", "")
        list_card.pack(side="left", fill="both", expand=True)
        tree = ttk.Treeview(list_card, columns=("name", "category"),
                            show="headings", height=18)
        tree.heading("name", text="NÁZEV")
        tree.heading("category", text="KATEGORIE")
        tree.column("name", width=430, anchor="w")
        tree.column("category", width=150, anchor="w")
        tree.pack(fill="both", expand=True, padx=14, pady=12)
        tree.bind("<<TreeviewSelect>>", lambda _e: self._dl_show_detail())
        tree.bind("<Double-1>", lambda _e: self._dl_open())
        self._dl_tree = tree

        detail = self._card(body, "Detail položky", "")
        detail.pack(side="left", fill="both", expand=True, padx=(10, 0))
        self._dl_detail = tk.Text(detail, bg=PANEL, fg=TEXT, relief="flat",
                                  font=(FONT, 11), wrap="word", height=16)
        self._dl_detail.pack(fill="both", expand=True, padx=14, pady=12)
        actions = tk.Frame(detail, bg=PANEL)
        actions.pack(fill="x", padx=14, pady=(0, 12))
        self._button(actions, "Otevřít odkaz v prohlížeči",
                     self._dl_open, True).pack(side="left")
        self._button(actions, "Kopírovat odkaz",
                     self._dl_copy).pack(side="left", padx=8)
        actions2 = tk.Frame(detail, bg=PANEL)
        actions2.pack(fill="x", padx=14, pady=(0, 12))
        self._dl_download_btn = self._button(
            actions2, "Stáhnout do aplikace", self._dl_download, True)
        self._dl_download_btn.pack(side="left")
        self._button(actions2, "Importovat stažený soubor…",
                     self._dl_import).pack(side="left", padx=8)
        self._button(actions2, "Otevřít cílovou složku",
                     self._dl_open_target).pack(side="left")
        self._dl_refresh()

    def _dl_set_category(self, name):
        self._dl_category.set(name)
        for key, button in self._dl_category_buttons.items():
            color = self._active_color()
            active = key == name
            button.configure(bg=color if active else PANEL2,
                             fg="#111111" if active else TEXT)
        self._dl_refresh()

    def _dl_refresh(self):
        self._dl_filtered = dc.search_links(
            self._dl_query.get(), self._dl_category.get(), self._dl_items)
        tree = self._dl_tree
        tree.delete(*tree.get_children())
        for index, item in enumerate(self._dl_filtered):
            tree.insert("", "end", iid=str(index),
                        values=(item.name, item.category))
        if self._dl_filtered:
            tree.selection_set("0")
            tree.focus("0")
        self._dl_show_detail()
        self.status.set(f"Ke stažení: {len(self._dl_filtered)} položek")

    def _dl_selected(self):
        selection = self._dl_tree.selection()
        if not selection:
            return None
        index = int(selection[0])
        if 0 <= index < len(self._dl_filtered):
            return self._dl_filtered[index]
        return None

    def _dl_show_detail(self):
        item = self._dl_selected()
        widget = self._dl_detail
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        if item is None:
            widget.insert("end", "Žádná položka neodpovídá hledání.")
        else:
            lines = [item.name, f"Kategorie: {item.category}", ""]
            if item.description:
                lines += [item.description, ""]
            lines += [f"Proč manuálně: {item.reason}", ""]
            if item.license:
                lines.append(f"Licence: {item.license}")
            if item.size:
                lines.append(f"Velikost: {item.size}")
            lines += ["", "Odkaz:",
                      item.url or "— oficiální veřejný odkaz neexistuje —",
                      "", "Kam soubor patří a návod:",
                      dc.install_guide(item)]
            widget.insert("end", "\n".join(lines))
        widget.configure(state="disabled")
        if hasattr(self, "_dl_download_btn"):
            self._dl_download_btn.configure(
                state="normal" if item is not None
                and dc.is_direct_download(item) else "disabled")

    def _dl_download(self):
        item = self._dl_selected()
        if item is None:
            return
        self.status.set(f"Stahuji do aplikace: {item.name}…")
        def worker():
            try:
                dest = dc.download_into_app(item)
                message = f"Staženo do {dest}"
            except Exception as exc:
                message = f"Stažení se nepodařilo: {exc}"
            self.root.after(0, lambda: self.status.set(message))
        threading.Thread(target=worker, daemon=True).start()

    def _dl_import(self):
        item = self._dl_selected()
        if item is None:
            return
        path = filedialog.askopenfilename(
            title=f"Vyber stažený soubor: {item.name}", parent=self.root)
        if not path:
            return
        try:
            dest = dc.import_file(item, path)
        except Exception as exc:
            messagebox.showerror("Ke stažení", str(exc), parent=self.root)
            return
        self.status.set(f"Importováno do {dest}")
        messagebox.showinfo(
            "Ke stažení",
            f"Soubor je uložený na správném místě:\n{dest}\n\n"
            + dc.install_guide(item), parent=self.root)

    def _dl_open_target(self):
        item = self._dl_selected()
        if item is None:
            return
        target = dc.target_dir(item)
        target.mkdir(parents=True, exist_ok=True)
        try:
            if sys.platform.startswith("win"):
                os.startfile(target)  # noqa: S606 - otevření složky
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(target)])
            else:
                subprocess.Popen(["xdg-open", str(target)])
        except Exception as exc:
            messagebox.showinfo("Ke stažení", f"Cílová složka:\n{target}\n{exc}",
                                parent=self.root)
        self.status.set(f"Cílová složka: {target}")

    def _dl_open(self):
        item = self._dl_selected()
        if item is None:
            return
        if not item.url:
            messagebox.showinfo(
                "Ke stažení",
                "Pro tuto položku neexistuje oficiální veřejný odkaz. "
                "Důvod je v detailu položky.", parent=self.root)
            return
        webbrowser.open(item.url)
        self.status.set(f"Otevřen odkaz: {item.name}")

    def _dl_copy(self):
        item = self._dl_selected()
        if item is None or not item.url:
            messagebox.showinfo("Ke stažení",
                                "Položka nemá odkaz ke kopírování.",
                                parent=self.root)
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(item.url)
        self.status.set("Odkaz zkopírován do schránky.")
