"""Záložky TWRP / Magisk / OrangeFox: verze, moduly, nastavení, české
návody a automatizovaná instalace. Mixin pro AcidFlashApp."""
from __future__ import annotations

import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from src.core import recovery_center as rc
from src.ui.theme import BG, FONT_FAMILY as FONT, MUTED, PANEL, PANEL2, TEXT


class RecoveryPagesMixin:
    """Vyžaduje _card, _button, _section_heading, clear_content,
    _selected_device_for, _start_background_task, _set_text, content, status
    a atribut recovery_center."""

    # --- pomocné -------------------------------------------------------------
    def _rc_text(self, parent, height=12):
        widget = tk.Text(parent, height=height, bg=PANEL, fg=TEXT,
                         insertbackground=TEXT, relief="flat",
                         font=(FONT, 11), wrap="word")
        widget.pack(fill="both", expand=True, padx=14, pady=12)
        return widget

    def _rc_state(self, tool):
        state = getattr(self, "_rc_states", None)
        if state is None:
            state = self._rc_states = {}
        return state.setdefault(tool, {"versions": [], "device": None, "plan": None})

    def _rc_notebook(self, tool, extra_tabs=()):
        info = rc.tool_info(self.recovery_center.catalog, tool)
        notebook = self._notebook(self.content)
        notebook.pack(fill="both", expand=True)
        tabs = {}
        for key, label in (("versions", "Verze a stažení"),
                           ("modules", "Moduly a doplňky"),
                           ("settings", "Nastavení"),
                           ("guides", "Návody CZ"),
                           ("install", "Automatická instalace")) + tuple(extra_tabs):
            frame = tk.Frame(notebook, bg=BG)
            notebook.add(frame, text=label)
            tabs[key] = frame
        self._rc_versions_tab(tool, info, tabs["versions"])
        self._rc_modules_tab(tool, info, tabs["modules"])
        self._rc_settings_tab(tool, info, tabs["settings"])
        self._rc_guides_tab(tool, tabs["guides"])
        self._rc_install_tab(tool, info, tabs["install"])
        return tabs

    # --- verze a stažení -------------------------------------------------------
    def _rc_versions_tab(self, tool, info, parent):
        state = self._rc_state(tool)
        card = self._card(parent, f"{info['short']} – verze a přímé odkazy",
                          info["description"] + " Offline katalog je přibalený; "
                          "online seznam se načte z oficiálního zdroje.")
        card.pack(fill="x", pady=(0, 10))
        row = tk.Frame(card, bg=PANEL)
        row.pack(fill="x", padx=14, pady=10)
        tk.Label(row, text="Codename", bg=PANEL, fg=TEXT).pack(side="left")
        codename_var = tk.StringVar(value=state.get("codename", ""))
        state["codename_var"] = codename_var
        tk.Entry(row, textvariable=codename_var, bg=PANEL2, fg=TEXT,
                 insertbackground=TEXT, relief="flat", width=20).pack(
                     side="left", padx=8, ipady=6)
        self._button(row, "Rozpoznat zařízení",
                     lambda: self._rc_detect(tool), True).pack(side="left")
        self._button(row, "Načíst verze online",
                     lambda: self._rc_fetch_versions(tool)).pack(side="left", padx=8)
        self._button(row, "Stránka zařízení",
                     lambda: self._rc_open_device_page(tool)).pack(side="left")
        links = tk.Frame(card, bg=PANEL)
        links.pack(fill="x", padx=14, pady=(0, 12))
        self._button(links, "Oficiální web",
                     lambda: webbrowser.open(info["official"])).pack(side="left")
        self._button(links, "Seznam zařízení / releases",
                     lambda: webbrowser.open(info["devices"])).pack(side="left", padx=8)
        self._button(links, "Zdrojový kód",
                     lambda: webbrowser.open(info["source"])).pack(side="left")

        list_card = self._card(parent, "Dostupné verze",
                               "Vyber verzi a stáhni ji přímo z oficiálního zdroje. "
                               "Hash se ověří, pokud je známý.")
        list_card.pack(fill="both", expand=True)
        cols = ("version", "file", "note")
        tree = ttk.Treeview(list_card, columns=cols, show="headings", height=8)
        for col, label, width in (("version", "VERZE", 170), ("file", "SOUBOR", 300),
                                  ("note", "POZNÁMKA", 380)):
            tree.heading(col, text=label)
            tree.column(col, width=width, anchor="w")
        tree.pack(fill="both", expand=True, padx=14, pady=10)
        state["versions_tree"] = tree
        self._rc_fill_versions(tool, rc.offline_versions(self.recovery_center.catalog, tool))
        actions = tk.Frame(list_card, bg=PANEL)
        actions.pack(fill="x", padx=14, pady=(0, 12))
        self._button(actions, "Stáhnout vybranou verzi",
                     lambda: self._rc_download(tool), True).pack(side="left")
        self._button(actions, "Otevřít odkaz",
                     lambda: self._rc_open_version(tool)).pack(side="left", padx=8)
        state["versions_output"] = self._rc_text(list_card, height=5)
        self._set_text(state["versions_output"],
                       "Offline katalog. Pro konkrétní build zadej codename "
                       "(nebo rozpoznaj zařízení) a načti verze online.")

    def _rc_fill_versions(self, tool, entries):
        state = self._rc_state(tool)
        state["versions"] = list(entries)
        tree = state.get("versions_tree")
        if tree is None or not tree.winfo_exists():
            return
        tree.delete(*tree.get_children())
        for index, entry in enumerate(entries):
            tree.insert("", "end", iid=str(index),
                        values=(entry.version, entry.filename or "—", entry.note))

    def _rc_selected_version(self, tool):
        state = self._rc_state(tool)
        tree = state.get("versions_tree")
        selected = tree.selection() if tree and tree.winfo_exists() else ()
        if not selected:
            messagebox.showinfo("ACID FLASH", "Vyber nejprve verzi ze seznamu.",
                                parent=self.root)
            return None
        return state["versions"][int(selected[0])]

    def _rc_detect(self, tool):
        device = self._selected_device_for(require_ready=True)
        if not device:
            return
        mode = device.mode.casefold()
        task = (lambda: self.recovery_center.detect_fastboot(device.serial)
                if mode == "fastboot" else
                self.recovery_center.detect_adb(device.serial))
        self._start_background_task(
            "Rozpoznání zařízení", task,
            lambda result, error: self._rc_detect_done(tool, result, error))

    def _rc_detect_done(self, tool, result, error):
        state = self._rc_state(tool)
        if error:
            messagebox.showerror("Rozpoznání zařízení", str(error), parent=self.root)
            return
        state["device"] = result
        if result.codename:
            state["codename"] = result.codename
            if state.get("codename_var") is not None:
                state["codename_var"].set(result.codename)
        text = (f"Zařízení: {result.serial} ({result.mode})\n"
                f"Codename: {result.codename or 'nezjištěn'}\n"
                f"Model: {result.model or '—'}  Android: {result.android or '—'}\n"
                f"Slot: {result.slot or '—'}  Bootloader odemčený: "
                f"{'ano' if result.unlocked else 'ne' if result.unlocked is False else 'nezjištěno'}\n"
                f"Oddíly: {', '.join(result.partitions) or '—'}")
        if state.get("versions_output") is not None:
            self._set_text(state["versions_output"], text)
        self.status.set(f"Rozpoznáno: {result.codename or result.serial}")

    def _rc_fetch_versions(self, tool):
        state = self._rc_state(tool)
        codename = state["codename_var"].get().strip() if state.get("codename_var") else ""
        if tool != "magisk" and not codename:
            messagebox.showinfo("ACID FLASH",
                                "Zadej codename zařízení, nebo ho rozpoznaj z telefonu.",
                                parent=self.root)
            return
        self._start_background_task(
            "Načítání verzí z oficiálního zdroje",
            lambda: rc.fetch_versions(self.recovery_center.catalog, tool, codename),
            lambda result, error: self._rc_fetch_done(tool, result, error))

    def _rc_fetch_done(self, tool, result, error):
        state = self._rc_state(tool)
        if error:
            messagebox.showerror("Verze online", str(error), parent=self.root)
            return
        self._rc_fill_versions(tool, result)
        if state.get("versions_output") is not None:
            self._set_text(state["versions_output"],
                           f"Načteno {len(result)} souborů z oficiálního zdroje.")
        self.status.set(f"Verze načteny: {len(result)}")

    def _rc_open_device_page(self, tool):
        state = self._rc_state(tool)
        codename = state["codename_var"].get().strip() if state.get("codename_var") else ""
        try:
            webbrowser.open(rc.device_page_url(
                self.recovery_center.catalog, tool, codename))
        except rc.RecoveryCenterError as exc:
            messagebox.showerror("Stránka zařízení", str(exc), parent=self.root)

    def _rc_open_version(self, tool):
        entry = self._rc_selected_version(tool)
        if entry:
            webbrowser.open(entry.url)

    def _rc_download(self, tool):
        entry = self._rc_selected_version(tool)
        if not entry:
            return
        if not entry.filename:
            webbrowser.open(entry.url)
            return
        folder = filedialog.askdirectory(title="Kam stáhnout soubor", parent=self.root)
        if not folder:
            return
        destination = Path(folder) / entry.filename
        self._start_background_task(
            f"Stahování {entry.filename}",
            lambda: rc.download_file(self.recovery_center.catalog, tool, entry.url,
                                     destination, entry.sha256),
            lambda result, error: self._rc_download_done(tool, result, error))

    def _rc_download_done(self, tool, result, error):
        state = self._rc_state(tool)
        if error:
            messagebox.showerror("Stahování", str(error), parent=self.root)
            return
        state["downloaded"] = result["path"]
        text = (f"Staženo: {result['path']}\nVelikost: {result['size']} B\n"
                f"SHA-256: {result['sha256']}\n"
                f"Hash ověřen proti katalogu: {'ano' if result['hash_verified'] else 'ne (nebyl známý)'}")
        if state.get("versions_output") is not None:
            self._set_text(state["versions_output"], text)
        if state.get("image_var") is not None and result["path"].casefold().endswith(".img"):
            state["image_var"].set(result["path"])
        self.status.set("Soubor stažen z oficiálního zdroje.")

    # --- moduly a doplňky ------------------------------------------------------
    def _rc_modules_tab(self, tool, info, parent):
        state = self._rc_state(tool)
        if tool == "magisk":
            card = self._card(parent, "Katalog modulů",
                              "Magisk Modules Alt Repo a další oficiální zdroje. "
                              "Katalog se načte online, odkazy fungují i offline.")
            card.pack(fill="both", expand=True, pady=(0, 10))
            row = tk.Frame(card, bg=PANEL)
            row.pack(fill="x", padx=14, pady=10)
            self._button(row, "Načíst katalog modulů online",
                         self._rc_fetch_modules, True).pack(side="left")
            for repo in info.get("module_repos", []):
                self._button(row, repo["name"],
                             lambda url=repo["url"]: webbrowser.open(url)).pack(
                                 side="left", padx=6)
            cols = ("name", "version", "author", "description")
            tree = ttk.Treeview(card, columns=cols, show="headings", height=9)
            for col, label, width in (("name", "MODUL", 240), ("version", "VERZE", 110),
                                      ("author", "AUTOR", 150),
                                      ("description", "POPIS", 380)):
                tree.heading(col, text=label)
                tree.column(col, width=width, anchor="w")
            tree.pack(fill="both", expand=True, padx=14, pady=10)
            state["modules_tree"] = tree
            state["modules"] = []
            actions = tk.Frame(card, bg=PANEL)
            actions.pack(fill="x", padx=14, pady=(0, 12))
            self._button(actions, "Stáhnout vybraný modul",
                         self._rc_download_module, True).pack(side="left")
            self._button(actions, "Nainstalovat modul ZIP přes ADB…",
                         self._rc_install_module_zip).pack(side="left", padx=8)
            note = self._card(parent, "Bezpečnost modulů",
                              "Modul běží s root oprávněním. Instaluj jen z důvěryhodných "
                              "zdrojů, ZIP před instalací zkontroluj v Root Platform "
                              "Manageru a měj připravenou obnovu při bootloopu.")
            note.pack(fill="x")
        else:
            card = self._card(parent, f"{info['short']} – doplňky a témata",
                              "Vestavěné nástroje a vzhled; odkazy na oficiální zdroje.")
            card.pack(fill="x")
            for addon in info.get("addons", []):
                row = tk.Frame(card, bg=PANEL)
                row.pack(fill="x", padx=14, pady=8)
                tk.Label(row, text=addon["name"], bg=PANEL, fg=TEXT,
                         font=(FONT, 12, "bold")).pack(anchor="w")
                tk.Label(row, text=addon["description"], bg=PANEL, fg=MUTED,
                         font=(FONT, 11), wraplength=820, justify="left").pack(anchor="w")
                self._button(row, "Otevřít odkaz",
                             lambda url=addon["url"]: webbrowser.open(url)).pack(
                                 anchor="w", pady=(6, 4))

    def _rc_fetch_modules(self):
        self._start_background_task(
            "Načítání katalogu modulů",
            lambda: rc.fetch_module_catalog(self.recovery_center.catalog),
            self._rc_fetch_modules_done)

    def _rc_fetch_modules_done(self, result, error):
        state = self._rc_state("magisk")
        if error:
            messagebox.showerror("Katalog modulů", str(error), parent=self.root)
            return
        state["modules"] = result
        tree = state.get("modules_tree")
        if tree is not None and tree.winfo_exists():
            tree.delete(*tree.get_children())
            for index, module in enumerate(result):
                tree.insert("", "end", iid=str(index), values=(
                    module["name"], module["version"], module["author"],
                    module["description"][:120]))
        self.status.set(f"Katalog modulů: {len(result)} položek.")

    def _rc_download_module(self):
        state = self._rc_state("magisk")
        tree = state.get("modules_tree")
        selected = tree.selection() if tree and tree.winfo_exists() else ()
        if not selected:
            messagebox.showinfo("Moduly", "Vyber modul z katalogu (nejdřív ho načti online).",
                                parent=self.root)
            return
        module = state["modules"][int(selected[0])]
        if not module["url"]:
            messagebox.showinfo("Moduly", "Modul nemá přímý odkaz ke stažení.",
                                parent=self.root)
            return
        folder = filedialog.askdirectory(title="Kam stáhnout modul", parent=self.root)
        if not folder:
            return
        filename = module["url"].rsplit("/", 1)[-1] or f"{module['id']}.zip"
        self._start_background_task(
            f"Stahování modulu {module['name']}",
            lambda: rc.download_file(self.recovery_center.catalog, "magisk",
                                     module["url"], Path(folder) / filename),
            lambda result, error: self._rc_download_done("magisk", result, error))

    def _rc_install_module_zip(self):
        device = self._selected_device_for(mode="ADB", require_ready=True)
        if not device:
            return
        path = filedialog.askopenfilename(
            title="Vybrat ZIP modulu Magisk", parent=self.root,
            filetypes=[("Magisk modul ZIP", "*.zip"), ("Všechny soubory", "*.*")])
        if not path:
            return
        if not messagebox.askyesno(
                "Instalovat modul",
                f"Nainstalovat modul {Path(path).name} na {device.serial} přes "
                "magisk --install-module?\n\nInstalační skripty poběží s rootem a "
                "mohou způsobit bootloop. Změna se projeví po restartu.",
                icon="warning", parent=self.root):
            return
        self._start_background_task(
            "Instalace Magisk modulu",
            lambda: self.recovery_center.install_magisk_module(
                device.serial, path, confirmed=True),
            lambda result, error: self._rc_simple_done("Instalace modulu", result, error))

    def _rc_simple_done(self, title, result, error):
        if error:
            messagebox.showerror(title, str(error), parent=self.root)
            self.status.set(f"{title}: selhalo.")
        else:
            messagebox.showinfo(title, str(result), parent=self.root)
            self.status.set(f"{title}: hotovo.")

    # --- nastavení -------------------------------------------------------------
    def _rc_settings_tab(self, tool, info, parent):
        state = self._rc_state(tool)
        card = self._card(parent, f"{info['short']} – nastavení",
                          "Čtení a změna nastavení přes ADB/root tam, kde je to bezpečné.")
        card.pack(fill="x", pady=(0, 10))
        for setting in info.get("settings", []):
            tk.Label(card, text=setting["name"], bg=PANEL, fg=TEXT,
                     font=(FONT, 12, "bold")).pack(anchor="w", padx=14, pady=(10, 0))
            tk.Label(card, text=setting["description"], bg=PANEL, fg=MUTED,
                     font=(FONT, 11), wraplength=820, justify="left").pack(
                         anchor="w", padx=14)
        row = tk.Frame(card, bg=PANEL)
        row.pack(fill="x", padx=14, pady=12)
        if tool == "magisk":
            self._button(row, "Načíst nastavení z telefonu",
                         self._rc_magisk_settings_read, True).pack(side="left")
            for key, label in (("zygisk", "Zygisk"), ("denylist", "DenyList"),
                               ("sulist", "SuList")):
                self._button(row, f"{label} zap/vyp",
                             lambda k=key: self._rc_magisk_setting_toggle(k)).pack(
                                 side="left", padx=6)
            deny = tk.Frame(card, bg=PANEL)
            deny.pack(fill="x", padx=14, pady=(0, 12))
            self._button(deny, "Vypsat DenyList",
                         self._rc_denylist_list).pack(side="left")
            self._button(deny, "Přidat balíček do DenyListu…",
                         lambda: self._rc_denylist_change(True)).pack(side="left", padx=8)
            self._button(deny, "Odebrat balíček z DenyListu…",
                         lambda: self._rc_denylist_change(False)).pack(side="left")
        else:
            self._button(row, "Načíst nastavení z recovery",
                         lambda: self._rc_recovery_settings_read(tool), True).pack(side="left")
            self._button(row, "Zálohovat nastavení do PC…",
                         lambda: self._rc_recovery_settings_backup(tool)).pack(
                             side="left", padx=8)
        state["settings_output"] = self._rc_text(parent, height=10)
        self._set_text(state["settings_output"],
                       "Připoj telefon (ADB) a načti nastavení. U recovery musí "
                       "recovery běžet a úložiště být dešifrované.")

    def _rc_settings_show(self, tool, result, error):
        state = self._rc_state(tool)
        widget = state.get("settings_output")
        if error:
            if widget is not None and widget.winfo_exists():
                self._set_text(widget, f"CHYBA\n{error}")
            messagebox.showerror("Nastavení", str(error), parent=self.root)
            return
        if widget is not None and widget.winfo_exists():
            self._set_text(widget, result if isinstance(result, str) else
                           "\n".join(f"{k} = {v}" for k, v in result.items()))
        self.status.set("Nastavení načteno.")

    def _rc_magisk_settings_read(self):
        device = self._selected_device_for(mode="ADB", require_ready=True)
        if device:
            self._start_background_task(
                "Čtení nastavení Magisku",
                lambda: self.recovery_center.magisk_settings(device.serial),
                lambda r, e: self._rc_settings_show("magisk", r, e))

    def _rc_magisk_setting_toggle(self, key):
        device = self._selected_device_for(mode="ADB", require_ready=True)
        if not device:
            return
        choice = messagebox.askyesnocancel(
            "Nastavení Magisku",
            f"Zapnout {key}? (Ano = zapnout, Ne = vypnout, Zrušit = beze změny)\n"
            "Změna se projeví po restartu.", parent=self.root)
        if choice is None:
            return
        self._start_background_task(
            f"Nastavení {key}",
            lambda: self.recovery_center.set_magisk_setting(device.serial, key, choice),
            lambda r, e: self._rc_simple_done("Nastavení Magisku", r, e))

    def _rc_denylist_list(self):
        device = self._selected_device_for(mode="ADB", require_ready=True)
        if device:
            self._start_background_task(
                "Výpis DenyListu",
                lambda: "\n".join(self.recovery_center.denylist(device.serial))
                or "DenyList je prázdný.",
                lambda r, e: self._rc_settings_show("magisk", r, e))

    def _rc_denylist_change(self, add):
        device = self._selected_device_for(mode="ADB", require_ready=True)
        if not device:
            return
        package = simpledialog.askstring(
            "DenyList", "Název balíčku (např. com.example.app):", parent=self.root)
        if not package:
            return
        self._start_background_task(
            "Změna DenyListu",
            lambda: self.recovery_center.denylist_change(device.serial, package, add),
            lambda r, e: self._rc_simple_done("DenyList", r, e))

    def _rc_recovery_settings_read(self, tool):
        device = self._selected_device_for(mode="ADB", require_ready=True)
        if device:
            self._start_background_task(
                "Čtení nastavení recovery",
                lambda: self.recovery_center.read_recovery_settings(device.serial, tool),
                lambda r, e: self._rc_settings_show(tool, r, e))

    def _rc_recovery_settings_backup(self, tool):
        device = self._selected_device_for(mode="ADB", require_ready=True)
        if not device:
            return
        destination = filedialog.asksaveasfilename(
            title="Uložit zálohu nastavení recovery", parent=self.root,
            initialfile=f"{tool}-settings-backup")
        if destination:
            self._start_background_task(
                "Záloha nastavení recovery",
                lambda: "Záloha uložena: " + self.recovery_center.backup_recovery_settings(
                    device.serial, tool, destination),
                lambda r, e: self._rc_simple_done("Záloha nastavení", r, e))

    # --- návody ----------------------------------------------------------------
    def _rc_guides_tab(self, tool, parent):
        entries = rc.guides(self.recovery_center.catalog, tool)
        card = self._card(parent, "České návody a vysvětlivky",
                          "Offline přibalené v aplikaci – fungují i bez internetu.")
        card.pack(fill="x", pady=(0, 10))
        row = tk.Frame(card, bg=PANEL)
        row.pack(fill="x", padx=14, pady=12)
        var = tk.StringVar(value=entries[0]["title"] if entries else "")
        combo = ttk.Combobox(row, textvariable=var, state="readonly", width=52,
                             values=[e["title"] for e in entries])
        combo.pack(side="left")
        output = self._rc_text(parent, height=22)

        def show(_event=None):
            entry = next((e for e in entries if e["title"] == var.get()), None)
            if entry:
                self._set_text(output, entry["title"] + "\n" + "=" * 60 +
                               "\n\n" + entry["body"])
        combo.bind("<<ComboboxSelected>>", show)
        show()

    # --- automatická instalace ---------------------------------------------------
    def _rc_install_tab(self, tool, info, parent):
        state = self._rc_state(tool)
        if tool == "magisk":
            card = self._card(parent, "Automatizovaná instalace Magisku",
                              "Patchování boot/init_boot a flash vede průvodce "
                              "Bootloader & Root; tady je rychlý přehled postupu.")
            card.pack(fill="x", pady=(0, 10))
            row = tk.Frame(card, bg=PANEL)
            row.pack(fill="x", padx=14, pady=12)
            self._button(row, "Otevřít průvodce Bootloader & Root",
                         lambda: self.select_section("Bootloader & Root"), True).pack(side="left")
            self._button(row, "Stáhnout Magisk APK (záložka Verze)",
                         lambda: self.status.set("Vyber verzi v záložce Verze a stažení.")).pack(
                             side="left", padx=8)
            output = self._rc_text(parent, height=16)
            guide = next((g for g in rc.guides(self.recovery_center.catalog, "magisk")
                          if g["title"].startswith("Instalace")), None)
            self._set_text(output, guide["body"] if guide else "")
            return
        card = self._card(parent, f"Automatizovaná instalace {info['short']}",
                          "Průvodce: rozpoznání zařízení → kontrola codename a slotu → "
                          "dočasný boot bez zápisu, nebo trvalý flash po opsaném potvrzení. "
                          "Jen s odemčeným bootloaderem.")
        card.pack(fill="x", pady=(0, 10))
        form = tk.Frame(card, bg=PANEL)
        form.pack(fill="x", padx=14, pady=10)
        tk.Label(form, text="Recovery .img", bg=PANEL, fg=TEXT).grid(
            row=0, column=0, sticky="w")
        image_var = tk.StringVar(value=state.get("downloaded", ""))
        state["image_var"] = image_var
        tk.Entry(form, textvariable=image_var, bg=PANEL2, fg=TEXT,
                 insertbackground=TEXT, relief="flat", width=52).grid(
                     row=0, column=1, padx=8, pady=4)
        self._button(form, "Vybrat…",
                     lambda: self._rc_pick_image(tool)).grid(row=0, column=2)
        tk.Label(form, text="Režim", bg=PANEL, fg=TEXT).grid(row=1, column=0, sticky="w")
        mode_var = tk.StringVar(value="boot")
        state["mode_var"] = mode_var
        ttk.Combobox(form, textvariable=mode_var, state="readonly", width=18,
                     values=("boot", "flash")).grid(row=1, column=1, sticky="w", padx=8, pady=4)
        tk.Label(form, text="boot = dočasný bez zápisu, flash = trvalý",
                 bg=PANEL, fg=MUTED).grid(row=1, column=2, sticky="w")
        tk.Label(form, text="Oddíl", bg=PANEL, fg=TEXT).grid(row=2, column=0, sticky="w")
        partition_var = tk.StringVar(value="recovery")
        state["partition_var"] = partition_var
        ttk.Combobox(form, textvariable=partition_var, state="readonly", width=18,
                     values=rc.PARTITIONS).grid(row=2, column=1, sticky="w", padx=8, pady=4)
        row = tk.Frame(card, bg=PANEL)
        row.pack(fill="x", padx=14, pady=(0, 12))
        self._button(row, "1. Rozpoznat fastboot zařízení",
                     lambda: self._rc_detect(tool), True).pack(side="left")
        self._button(row, "2. Sestavit plán",
                     lambda: self._rc_build_plan(tool)).pack(side="left", padx=8)
        self._button(row, "3. Provést plán…",
                     lambda: self._rc_execute_plan(tool)).pack(side="left")
        state["install_output"] = self._rc_text(parent, height=16)
        self._set_text(state["install_output"],
                       "Postup: stáhni správný build pro codename (záložka Verze), "
                       "přepni telefon do fastbootu, rozpoznaj zařízení, sestav plán "
                       "a teprve pak ho po potvrzení proveď. Doporučený první krok "
                       "je dočasný boot bez zápisu.")

    def _rc_pick_image(self, tool):
        state = self._rc_state(tool)
        path = filedialog.askopenfilename(
            title="Vybrat recovery image nebo ZIP", parent=self.root,
            filetypes=[("Recovery image/ZIP", "*.img *.zip"),
                       ("Všechny soubory", "*.*")])
        if not path:
            return
        if path.casefold().endswith(".zip"):
            try:
                extracted = rc.extract_recovery_image(
                    path, Path(path).parent / f"{Path(path).stem}-extracted")
                path = str(extracted)
                messagebox.showinfo("Recovery image",
                                    f"Z ZIPu byl vytažen soubor:\n{path}",
                                    parent=self.root)
            except rc.RecoveryCenterError as exc:
                messagebox.showerror("Recovery image", str(exc), parent=self.root)
                return
        state["image_var"].set(path)

    def _rc_build_plan(self, tool):
        state = self._rc_state(tool)
        device = state.get("device")
        if device is None or device.mode != "fastboot":
            messagebox.showinfo(
                "Plán instalace",
                "Nejdřív rozpoznaj zařízení ve fastboot režimu (krok 1).",
                parent=self.root)
            return
        try:
            plan = self.recovery_center.build_install_plan(
                tool, device, state["image_var"].get().strip(),
                state["mode_var"].get(), state["partition_var"].get())
        except rc.RecoveryCenterError as exc:
            messagebox.showerror("Plán instalace", str(exc), parent=self.root)
            return
        state["plan"] = plan
        lines = [f"PLÁN INSTALACE {tool.upper()}", "=" * 60,
                 f"Zařízení: {plan.serial}  Codename: {plan.codename}",
                 f"Image: {plan.image_path}",
                 f"Režim: {plan.mode}  Oddíl: {plan.partition}", "", "Kroky:"]
        lines += [f"{i}. {step}" for i, step in enumerate(plan.steps, 1)]
        lines += ["", "Varování:"] + [f"• {w}" for w in plan.warnings]
        self._set_text(state["install_output"], "\n".join(lines))
        self.status.set("Plán instalace sestaven – zkontroluj ho před provedením.")

    def _rc_execute_plan(self, tool):
        state = self._rc_state(tool)
        plan = state.get("plan")
        if plan is None:
            messagebox.showinfo("Instalace", "Nejdřív sestav plán (krok 2).",
                                parent=self.root)
            return
        typed = ""
        if plan.mode == "flash":
            typed = simpledialog.askstring(
                "Potvrzení flashe",
                f"Trvalý flash {plan.partition} na {plan.serial} "
                f"(codename {plan.codename}).\nPro potvrzení napiš FLASH:",
                parent=self.root) or ""
            if typed.strip().upper() != "FLASH":
                return
        elif not messagebox.askyesno(
                "Dočasný boot recovery",
                f"Dočasně nabootovat recovery na {plan.serial}? Nic se nezapisuje.",
                parent=self.root):
            return
        self._start_background_task(
            f"Instalace {tool}",
            lambda: self.recovery_center.execute_install_plan(
                plan, confirmed=True, typed_confirmation=typed),
            lambda r, e: self._rc_install_done(tool, r, e))

    def _rc_install_done(self, tool, result, error):
        state = self._rc_state(tool)
        if error:
            messagebox.showerror("Instalace", str(error), parent=self.root)
            if state.get("install_output") is not None:
                self._set_text(state["install_output"], f"INSTALACE SELHALA\n{error}")
            return
        if state.get("install_output") is not None:
            self._set_text(state["install_output"],
                           "HOTOVO\n" + str(result) +
                           "\n\nOvěř v recovery dotyk, úložiště a dešifrování /data.")
        self.status.set(f"Instalace {tool} dokončena.")
