"""Záložky nových nástrojů ve stylu TWRP/Magisk/OrangeFox: KernelSU,
APatch, LSPosed, Shizuku, GApps, microG a obchody, Zálohy a soukromí,
OEM flash nástroje, Kritické oddíly, Doplňky a mody.

Každá záložka má podzáložky Verze a stažení / Moduly a doplňky / Nastavení /
Návody CZ / Automatická instalace. Mixin pro AcidFlashApp.
"""
from __future__ import annotations

import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from src.core import tool_center as tc
from src.ui.theme import BG, FONT_FAMILY as FONT, MUTED, PANEL, PANEL2, TEXT

TOOL_PAGES = {
    "KernelSU": "kernelsu",
    "APatch": "apatch",
    "LSPosed": "lsposed",
    "Shizuku": "shizuku",
    "GApps": "gapps",
    "microG a obchody": "microg",
    "Zálohy a soukromí": "backup_privacy",
    "OEM flash nástroje": "oem_flash",
    "Kritické oddíly": "critical_partitions",
    "Doplňky a mody": "extras",
}


class ToolPagesMixin:
    """Vyžaduje _card, _button, clear_content, _section_heading,
    _selected_device_for, _start_background_task, _set_text, content, status
    a atribut tool_center."""

    def _tc_state(self, tool):
        state = getattr(self, "_tc_states", None)
        if state is None:
            state = self._tc_states = {}
        return state.setdefault(tool, {"versions": [], "modules": []})

    def _tc_text(self, parent, height=12):
        widget = tk.Text(parent, height=height, bg=PANEL, fg=TEXT,
                         insertbackground=TEXT, relief="flat",
                         font=(FONT, 11), wrap="word")
        widget.pack(fill="both", expand=True, padx=14, pady=12)
        return widget

    def _tool_page(self, section):
        tool = TOOL_PAGES[section]
        info = tc.tool_info(self.tool_center.catalog, tool)
        self.clear_content()
        self._section_heading(section, info["description"])
        notebook = self._notebook(self.content)
        notebook.pack(fill="both", expand=True)
        tabs = {}
        for key, label in (("versions", "Verze a stažení"),
                           ("modules", "Moduly a doplňky"),
                           ("settings", "Nastavení"),
                           ("guides", "Návody CZ"),
                           ("install", "Automatická instalace")):
            frame = tk.Frame(notebook, bg=BG)
            notebook.add(frame, text=label)
            tabs[key] = frame
        self._tc_versions_tab(tool, info, tabs["versions"])
        self._tc_modules_tab(tool, info, tabs["modules"])
        self._tc_settings_tab(tool, info, tabs["settings"])
        self._tc_guides_tab(tool, tabs["guides"])
        self._tc_install_tab(tool, info, tabs["install"])

    # --- verze a stažení -------------------------------------------------------
    def _tc_versions_tab(self, tool, info, parent):
        state = self._tc_state(tool)
        card = self._card(parent, f"{info['short']} – verze a přímé odkazy",
                          "Offline katalog je přibalený; online seznam se načte "
                          "z oficiálního zdroje. Proprietární balíčky se "
                          "nepřibalují, jen odkazují.")
        card.pack(fill="x", pady=(0, 10))
        row = tk.Frame(card, bg=PANEL)
        row.pack(fill="x", padx=14, pady=12)
        if info.get("github_repo"):
            self._button(row, "Načíst verze online",
                         lambda: self._tc_fetch_versions(tool), True).pack(side="left")
        if info.get("official"):
            self._button(row, "Oficiální web",
                         lambda: webbrowser.open(info["official"])).pack(
                             side="left", padx=8)
        if info.get("devices"):
            self._button(row, "Stažení / zařízení",
                         lambda: webbrowser.open(info["devices"])).pack(side="left")
        if info.get("source"):
            self._button(row, "Zdrojový kód",
                         lambda: webbrowser.open(info["source"])).pack(
                             side="left", padx=8)
        list_card = self._card(parent, "Dostupné verze",
                               "Vyber verzi a stáhni ji přímo z oficiálního "
                               "zdroje, nebo otevři odkaz.")
        list_card.pack(fill="both", expand=True)
        tree = ttk.Treeview(list_card, columns=("version", "file", "note"),
                            show="headings", height=8)
        for col, label, width in (("version", "VERZE", 200), ("file", "SOUBOR", 300),
                                  ("note", "POZNÁMKA", 380)):
            tree.heading(col, text=label)
            tree.column(col, width=width, anchor="w")
        tree.pack(fill="both", expand=True, padx=14, pady=10)
        state["versions_tree"] = tree
        self._tc_fill_versions(tool, tc.offline_versions(self.tool_center.catalog, tool))
        actions = tk.Frame(list_card, bg=PANEL)
        actions.pack(fill="x", padx=14, pady=(0, 12))
        self._button(actions, "Stáhnout vybranou verzi",
                     lambda: self._tc_download(tool), True).pack(side="left")
        self._button(actions, "Otevřít odkaz",
                     lambda: self._tc_open_version(tool)).pack(side="left", padx=8)
        state["versions_output"] = self._tc_text(list_card, height=5)
        self._set_text(state["versions_output"],
                       "Offline katalog. Online verze (kde existují) načteš "
                       "tlačítkem nahoře; hash se ověří, pokud je známý.")

    def _tc_fill_versions(self, tool, entries):
        state = self._tc_state(tool)
        state["versions"] = list(entries)
        tree = state.get("versions_tree")
        if tree is None or not tree.winfo_exists():
            return
        tree.delete(*tree.get_children())
        for index, entry in enumerate(entries):
            tree.insert("", "end", iid=str(index),
                        values=(entry.version, entry.filename or "—", entry.note))

    def _tc_selected_version(self, tool):
        state = self._tc_state(tool)
        tree = state.get("versions_tree")
        selected = tree.selection() if tree and tree.winfo_exists() else ()
        if not selected:
            messagebox.showinfo("ACID FLASH", "Vyber nejprve verzi ze seznamu.",
                                parent=self.root)
            return None
        return state["versions"][int(selected[0])]

    def _tc_fetch_versions(self, tool):
        self._start_background_task(
            "Načítání verzí z oficiálního zdroje",
            lambda: tc.fetch_versions(self.tool_center.catalog, tool),
            lambda r, e: self._tc_fetch_done(tool, r, e))

    def _tc_fetch_done(self, tool, result, error):
        state = self._tc_state(tool)
        if error:
            messagebox.showerror("Verze online", str(error), parent=self.root)
            return
        self._tc_fill_versions(tool, result)
        if state.get("versions_output") is not None:
            self._set_text(state["versions_output"],
                           f"Načteno {len(result)} souborů z oficiálních releases.")
        self.status.set(f"Verze načteny: {len(result)}")

    def _tc_open_version(self, tool):
        entry = self._tc_selected_version(tool)
        if entry and entry.url:
            webbrowser.open(entry.url)

    def _tc_download(self, tool):
        entry = self._tc_selected_version(tool)
        if not entry:
            return
        if not entry.filename:
            if entry.url:
                webbrowser.open(entry.url)
            return
        folder = filedialog.askdirectory(title="Kam stáhnout soubor", parent=self.root)
        if not folder:
            return
        destination = Path(folder) / entry.filename
        self._start_background_task(
            f"Stahování {entry.filename}",
            lambda: tc.download_file(self.tool_center.catalog, tool, entry.url,
                                     destination, entry.sha256),
            lambda r, e: self._tc_download_done(tool, r, e))

    def _tc_download_done(self, tool, result, error):
        state = self._tc_state(tool)
        if error:
            messagebox.showerror("Stahování", str(error), parent=self.root)
            return
        state["downloaded"] = result["path"]
        if state.get("versions_output") is not None:
            self._set_text(state["versions_output"],
                           f"Staženo: {result['path']}\nVelikost: {result['size']} B\n"
                           f"SHA-256: {result['sha256']}\nHash ověřen: "
                           f"{'ano' if result['hash_verified'] else 'ne (nebyl známý)'}")
        self.status.set("Soubor stažen z oficiálního zdroje.")

    # --- moduly a doplňky --------------------------------------------------------
    def _tc_modules_tab(self, tool, info, parent):
        state = self._tc_state(tool)
        card = self._card(parent, f"{info['short']} – moduly, aplikace a doplňky",
                          "Offline katalog s přímými odkazy; online katalog "
                          "modulů se načte z oficiálního repozitáře.")
        card.pack(fill="both", expand=True, pady=(0, 10))
        row = tk.Frame(card, bg=PANEL)
        row.pack(fill="x", padx=14, pady=10)
        if tool == "lsposed":
            self._button(row, "Načíst katalog modulů online",
                         self._tc_fetch_lsposed, True).pack(side="left")
        if tool in tc.ROOT_TOOLS:
            self._button(row, "Nainstalovat modul ZIP přes ADB…",
                         lambda: self._tc_install_root_module(tool), True).pack(side="left")
            self._button(row, "Seznam modulů v telefonu",
                         lambda: self._tc_root_modules(tool)).pack(side="left", padx=8)
        if tool == "lsposed":
            self._button(row, "Nainstalovat APK modul…",
                         self._tc_install_apk_module).pack(side="left", padx=8)
        tree = ttk.Treeview(card, columns=("name", "description"),
                            show="headings", height=10)
        tree.heading("name", text="NÁZEV")
        tree.column("name", width=280, anchor="w")
        tree.heading("description", text="POPIS")
        tree.column("description", width=620, anchor="w")
        tree.pack(fill="both", expand=True, padx=14, pady=10)
        state["modules_tree"] = tree
        state["modules"] = tc.catalog_items(self.tool_center.catalog, tool)
        self._tc_fill_modules(tool)
        actions = tk.Frame(card, bg=PANEL)
        actions.pack(fill="x", padx=14, pady=(0, 12))
        self._button(actions, "Otevřít odkaz vybraného",
                     lambda: self._tc_open_module(tool), True).pack(side="left")
        state["modules_output"] = self._tc_text(parent, height=6)
        self._set_text(state["modules_output"],
                       "Moduly běží s vysokým oprávněním. Instaluj jen "
                       "z důvěryhodných zdrojů a měj připravenou obnovu.")

    def _tc_fill_modules(self, tool):
        state = self._tc_state(tool)
        tree = state.get("modules_tree")
        if tree is None or not tree.winfo_exists():
            return
        tree.delete(*tree.get_children())
        for index, module in enumerate(state["modules"]):
            tree.insert("", "end", iid=str(index), values=(
                module.get("name", ""), (module.get("description", "") or "")[:140]))

    def _tc_open_module(self, tool):
        state = self._tc_state(tool)
        tree = state.get("modules_tree")
        selected = tree.selection() if tree and tree.winfo_exists() else ()
        if not selected:
            messagebox.showinfo("Moduly", "Vyber položku ze seznamu.", parent=self.root)
            return
        url = state["modules"][int(selected[0])].get("url", "")
        if url:
            webbrowser.open(url)
        else:
            messagebox.showinfo("Moduly", "Položka nemá přímý odkaz; viz návody CZ.",
                                parent=self.root)

    def _tc_fetch_lsposed(self):
        self._start_background_task(
            "Načítání katalogu LSPosed modulů",
            lambda: tc.fetch_lsposed_modules(self.tool_center.catalog),
            self._tc_fetch_lsposed_done)

    def _tc_fetch_lsposed_done(self, result, error):
        state = self._tc_state("lsposed")
        if error:
            messagebox.showerror("Katalog modulů", str(error), parent=self.root)
            return
        state["modules"] = result
        self._tc_fill_modules("lsposed")
        self.status.set(f"Katalog LSPosed modulů: {len(result)} položek.")

    def _tc_install_root_module(self, tool):
        device = self._selected_device_for(mode="ADB", require_ready=True)
        if not device:
            return
        path = filedialog.askopenfilename(
            title="Vybrat ZIP modulu", parent=self.root,
            filetypes=[("Modul ZIP", "*.zip"), ("Všechny soubory", "*.*")])
        if not path:
            return
        if not messagebox.askyesno(
                "Instalovat modul",
                f"Nainstalovat modul {Path(path).name} na {device.serial}?\n\n"
                "Instalační skripty poběží s rootem a mohou způsobit bootloop. "
                "Změna se projeví po restartu.",
                icon="warning", parent=self.root):
            return
        self._start_background_task(
            "Instalace modulu",
            lambda: self.tool_center.install_root_module(
                device.serial, tool, path, confirmed=True),
            lambda r, e: self._tc_simple_done("Instalace modulu", r, e))

    def _tc_root_modules(self, tool):
        device = self._selected_device_for(mode="ADB", require_ready=True)
        if not device:
            return

        def work():
            modules = self.tool_center.root_modules(device.serial, tool)
            if not modules:
                return "Žádné moduly nebyly nalezeny."
            return "\n".join(
                f"{m.get('id')}  {m.get('name', '')}  {m.get('version', '')}  "
                f"[{'zapnutý' if m.get('enabled') else 'VYPNUTÝ'}]"
                for m in modules)
        self._start_background_task(
            "Seznam modulů", work,
            lambda r, e: self._tc_output_show(tool, "modules_output", r, e))

    def _tc_install_apk_module(self):
        device = self._selected_device_for(mode="ADB", require_ready=True)
        if not device:
            return
        path = filedialog.askopenfilename(
            title="Vybrat APK modul LSPosed", parent=self.root,
            filetypes=[("APK", "*.apk"), ("Všechny soubory", "*.*")])
        if not path:
            return
        if not messagebox.askyesno(
                "Instalovat APK modul",
                f"Nainstalovat {Path(path).name} na {device.serial}? Scope "
                "pak nastav v LSPosed Manageru co nejužší.",
                parent=self.root):
            return
        self._start_background_task(
            "Instalace APK modulu",
            lambda: self.tool_center.install_apk(device.serial, path, confirmed=True),
            lambda r, e: self._tc_simple_done("Instalace APK modulu", r, e))

    # --- nastavení -----------------------------------------------------------------
    def _tc_settings_tab(self, tool, info, parent):
        state = self._tc_state(tool)
        card = self._card(parent, f"{info['short']} – nastavení",
                          "Čtení a změna nastavení přes ADB/root tam, kde je "
                          "to bezpečné; zbytek vysvětlují návody.")
        card.pack(fill="x", pady=(0, 10))
        for setting in info.get("settings", []):
            tk.Label(card, text=setting["name"], bg=PANEL, fg=TEXT,
                     font=(FONT, 12, "bold")).pack(anchor="w", padx=14, pady=(10, 0))
            tk.Label(card, text=setting["description"], bg=PANEL, fg=MUTED,
                     font=(FONT, 11), wraplength=820, justify="left").pack(
                         anchor="w", padx=14)
        row = tk.Frame(card, bg=PANEL)
        row.pack(fill="x", padx=14, pady=12)
        if tool in tc.ROOT_TOOLS:
            self._button(row, "Stav rootu a modulů",
                         lambda: self._tc_root_status(tool), True).pack(side="left")
            self._button(row, "Zapnout/vypnout modul…",
                         lambda: self._tc_module_toggle(tool)).pack(side="left", padx=8)
            self._button(row, "Odebrat modul…",
                         lambda: self._tc_module_remove(tool)).pack(side="left")
        elif tool == "lsposed":
            self._button(row, "Stav LSPosed a Zygisku",
                         self._tc_lsposed_status, True).pack(side="left")
        elif tool == "shizuku":
            self._button(row, "Stav Shizuku", self._tc_shizuku_status, True).pack(side="left")
            self._button(row, "Oprávněné aplikace",
                         self._tc_shizuku_apps).pack(side="left", padx=8)
        elif tool == "gapps":
            self._button(row, "Rozpoznat zařízení a doporučit balíček",
                         self._tc_gapps_recommend, True).pack(side="left")
        elif tool == "backup_privacy":
            self._button(row, "Diagnostika Play Integrity / Widevine",
                         self._tc_integrity, True).pack(side="left")
        elif tool == "critical_partitions":
            self._button(row, "Načíst kritické oddíly z telefonu",
                         self._tc_list_partitions, True).pack(side="left")
        elif tool == "oem_flash":
            self._button(row, "Stav Heimdallu", self._tc_heimdall, True).pack(side="left")
        state["settings_output"] = self._tc_text(parent, height=12)
        self._set_text(state["settings_output"],
                       "Připoj telefon (ADB) a načti stav. Root akce vyžadují "
                       "root oprávnění pro ADB shell.")

    def _tc_output_show(self, tool, key, result, error):
        state = self._tc_state(tool)
        widget = state.get(key)
        if error:
            if widget is not None and widget.winfo_exists():
                self._set_text(widget, f"CHYBA\n{error}")
            messagebox.showerror("ACID FLASH", str(error), parent=self.root)
            return
        if widget is not None and widget.winfo_exists():
            self._set_text(widget, result if isinstance(result, str) else
                           "\n".join(f"{k}: {v}" for k, v in result.items()))
        self.status.set("Hotovo.")

    def _tc_simple_done(self, title, result, error):
        if error:
            messagebox.showerror(title, str(error), parent=self.root)
            self.status.set(f"{title}: selhalo.")
        else:
            messagebox.showinfo(title, str(result), parent=self.root)
            self.status.set(f"{title}: hotovo.")

    def _tc_device(self):
        return self._selected_device_for(mode="ADB", require_ready=True)

    def _tc_root_status(self, tool):
        device = self._tc_device()
        if device:
            self._start_background_task(
                "Stav rootu",
                lambda: self.tool_center.root_status(device.serial, tool),
                lambda r, e: self._tc_output_show(tool, "settings_output", r, e))

    def _tc_module_toggle(self, tool):
        device = self._tc_device()
        if not device:
            return
        module_id = simpledialog.askstring(
            "Modul", "ID modulu (ze seznamu modulů):", parent=self.root)
        if not module_id:
            return
        choice = messagebox.askyesnocancel(
            "Modul", f"Zapnout modul {module_id}? (Ano = zapnout, Ne = vypnout)",
            parent=self.root)
        if choice is None:
            return
        self._start_background_task(
            "Změna modulu",
            lambda: self.tool_center.set_root_module_enabled(
                device.serial, tool, module_id, choice),
            lambda r, e: self._tc_simple_done("Modul", r, e))

    def _tc_module_remove(self, tool):
        device = self._tc_device()
        if not device:
            return
        module_id = simpledialog.askstring(
            "Odebrat modul", "ID modulu k odebrání po restartu:", parent=self.root)
        if not module_id:
            return
        if not messagebox.askyesno(
                "Odebrat modul", f"Opravdu odebrat modul {module_id}?",
                icon="warning", parent=self.root):
            return
        self._start_background_task(
            "Odebrání modulu",
            lambda: self.tool_center.remove_root_module(
                device.serial, tool, module_id, confirmed=True),
            lambda r, e: self._tc_simple_done("Odebrání modulu", r, e))

    def _tc_lsposed_status(self):
        device = self._tc_device()
        if device:
            self._start_background_task(
                "Stav LSPosed",
                lambda: self.tool_center.lsposed_status(device.serial),
                lambda r, e: self._tc_output_show("lsposed", "settings_output", r, e))

    def _tc_shizuku_status(self):
        device = self._tc_device()
        if device:
            self._start_background_task(
                "Stav Shizuku",
                lambda: self.tool_center.shizuku_status(device.serial),
                lambda r, e: self._tc_output_show("shizuku", "settings_output", r, e))

    def _tc_shizuku_apps(self):
        device = self._tc_device()
        if device:
            self._start_background_task(
                "Oprávněné aplikace",
                lambda: "\n".join(
                    self.tool_center.shizuku_authorized_apps(device.serial))
                or "Žádné aplikace třetích stran.",
                lambda r, e: self._tc_output_show("shizuku", "settings_output", r, e))

    def _tc_gapps_recommend(self):
        device = self._tc_device()
        if not device:
            return

        def work():
            info = self.tool_center.gapps_device_info(device.serial)
            recs = tc.recommend_gapps(
                self.tool_center.catalog, info["android"], info["abi"],
                info["free_system_mb"])
            lines = [f"Zařízení: {info['codename']}  Android {info['android']}  "
                     f"ABI {info['abi']}  volné /system: "
                     f"{info['free_system_mb']} MB", ""]
            lines += [f"{'✓' if r.fits else '✗'} {r.package} {r.variant} – "
                      f"{r.note} ({r.url})" for r in recs] or \
                     ["Pro tuto verzi Androidu/ABI katalog nic nenabízí."]
            return "\n".join(lines)
        self._start_background_task(
            "Doporučení GApps", work,
            lambda r, e: self._tc_output_show("gapps", "settings_output", r, e))

    def _tc_integrity(self):
        device = self._tc_device()
        if device:
            self._start_background_task(
                "Diagnostika Play Integrity / Widevine",
                lambda: self.tool_center.integrity_diagnostics(device.serial),
                lambda r, e: self._tc_output_show(
                    "backup_privacy", "settings_output", r, e))

    def _tc_list_partitions(self):
        device = self._tc_device()
        if device:
            self._start_background_task(
                "Kritické oddíly",
                lambda: "\n".join(
                    self.tool_center.list_critical_partitions(device.serial))
                or "Žádné známé kritické oddíly nebyly nalezeny.",
                lambda r, e: self._tc_output_show(
                    "critical_partitions", "settings_output", r, e))

    def _tc_heimdall(self):
        self._tc_output_show("oem_flash", "settings_output",
                             tc.heimdall_status(), None)

    # --- návody ---------------------------------------------------------------------
    def _tc_guides_tab(self, tool, parent):
        entries = tc.guides(self.tool_center.catalog, tool)
        card = self._card(parent, "České návody a vysvětlivky",
                          "Offline přibalené v aplikaci – fungují i bez internetu.")
        card.pack(fill="x", pady=(0, 10))
        row = tk.Frame(card, bg=PANEL)
        row.pack(fill="x", padx=14, pady=12)
        var = tk.StringVar(value=entries[0]["title"] if entries else "")
        combo = ttk.Combobox(row, textvariable=var, state="readonly", width=56,
                             values=[e["title"] for e in entries])
        combo.pack(side="left")
        output = self._tc_text(parent, height=22)

        def show(_event=None):
            entry = next((e for e in entries if e["title"] == var.get()), None)
            if entry:
                self._set_text(output, entry["title"] + "\n" + "=" * 60 +
                               "\n\n" + entry["body"])
        combo.bind("<<ComboboxSelected>>", show)
        show()

    # --- automatická instalace --------------------------------------------------------
    def _tc_install_tab(self, tool, info, parent):
        state = self._tc_state(tool)
        card = self._card(parent, f"Automatizovaná instalace – {info['short']}",
                          "Průvodce s pojistkami: rozpoznání zařízení, plán, "
                          "potvrzení a teprve pak provedení.")
        card.pack(fill="x", pady=(0, 10))
        row = tk.Frame(card, bg=PANEL)
        row.pack(fill="x", padx=14, pady=12)
        if tool in tc.ROOT_TOOLS:
            self._button(row, "Rozpoznat kernel a sestavit plán",
                         lambda: self._tc_root_plan(tool), True).pack(side="left")
            self._button(row, "Otevřít Bootloader & Root",
                         lambda: self.select_section("Bootloader & Root")).pack(
                             side="left", padx=8)
        elif tool == "shizuku":
            self._button(row, "Spustit Shizuku přes ADB",
                         self._tc_start_shizuku, True).pack(side="left")
            self._button(row, "Stav Shizuku", self._tc_shizuku_status).pack(
                side="left", padx=8)
        elif tool == "gapps":
            self._button(row, "Sideload ZIPu GApps…",
                         self._tc_sideload_gapps, True).pack(side="left")
        elif tool == "critical_partitions":
            self._button(row, "Zálohovat oddíl…",
                         self._tc_backup_partition, True).pack(side="left")
            self._button(row, "Obnovit oddíl ze zálohy…",
                         self._tc_restore_partition).pack(side="left", padx=8)
        elif tool == "oem_flash":
            self._button(row, "Pixel factory image – ověřit a plán…",
                         self._tc_pixel_plan, True).pack(side="left")
            self._button(row, "Otevřít ROM / Flash",
                         lambda: self.select_section("ROM")).pack(side="left", padx=8)
        elif tool == "lsposed":
            self._button(row, "Stav závislostí (Zygisk/LSPosed)",
                         self._tc_lsposed_status, True).pack(side="left")
            self._button(row, "Otevřít Magisk & Zygisk",
                         lambda: self.select_section("Magisk & Zygisk")).pack(
                             side="left", padx=8)
        else:
            self._button(row, "Otevřít APK Manager",
                         lambda: self.select_section("APK Manager"), True).pack(side="left")
        state["install_output"] = self._tc_text(parent, height=16)
        guide = tc.guides(self.tool_center.catalog, tool)
        self._set_text(state["install_output"],
                       guide[0]["body"] if guide else "")

    def _tc_root_plan(self, tool):
        device = self._tc_device()
        if device:
            self._start_background_task(
                "Plán instalace rootu",
                lambda: self.tool_center.root_autoinstall_plan(device.serial, tool),
                lambda r, e: self._tc_output_show(tool, "install_output", r, e))

    def _tc_start_shizuku(self):
        device = self._tc_device()
        if not device:
            return
        if not messagebox.askyesno(
                "Spustit Shizuku",
                f"Spustit službu Shizuku na {device.serial} přes ADB?",
                parent=self.root):
            return
        self._start_background_task(
            "Spuštění Shizuku",
            lambda: self.tool_center.start_shizuku(device.serial, confirmed=True),
            lambda r, e: self._tc_output_show("shizuku", "install_output", r, e))

    def _tc_sideload_gapps(self):
        device = self._selected_device_for(require_ready=True)
        if not device:
            return
        path = filedialog.askopenfilename(
            title="Vybrat ZIP GApps", parent=self.root,
            filetypes=[("GApps ZIP", "*.zip"), ("Všechny soubory", "*.*")])
        if not path:
            return
        typed = simpledialog.askstring(
            "Potvrzení sideloadu",
            "Telefon musí být v recovery režimu ADB sideload a GApps se "
            "flashují hned po ROM před prvním spuštěním.\n"
            "Pro potvrzení napiš SIDELOAD:", parent=self.root) or ""
        if typed.strip().upper() != "SIDELOAD":
            return
        self._start_background_task(
            "Sideload GApps",
            lambda: self.tool_center.sideload_zip(
                device.serial, path, confirmed=True, typed_confirmation=typed),
            lambda r, e: self._tc_output_show("gapps", "install_output", r, e))

    def _tc_backup_partition(self):
        device = self._tc_device()
        if not device:
            return
        partition = simpledialog.askstring(
            "Záloha oddílu",
            "Oddíl (" + ", ".join(tc.CRITICAL_PARTITIONS) + "):",
            parent=self.root)
        if not partition:
            return
        folder = filedialog.askdirectory(title="Kam uložit zálohu", parent=self.root)
        if not folder:
            return
        if not messagebox.askyesno(
                "Záloha oddílu",
                f"Zálohovat oddíl {partition} z {device.serial} přes root?",
                parent=self.root):
            return

        def work():
            backup = self.tool_center.backup_partition(
                device.serial, partition.strip(), folder, confirmed=True)
            return (f"Záloha hotová:\n{backup.path}\nVelikost: {backup.size} B\n"
                    f"SHA-256: {backup.sha256}\nManifest: {backup.manifest_path}")
        self._start_background_task(
            "Záloha kritického oddílu", work,
            lambda r, e: self._tc_output_show(
                "critical_partitions", "install_output", r, e))

    def _tc_restore_partition(self):
        device = self._tc_device()
        if not device:
            return
        path = filedialog.askopenfilename(
            title="Vybrat image zálohy oddílu (manifest .json vedle něj)",
            parent=self.root,
            filetypes=[("Image oddílu", "*.img"), ("Všechny soubory", "*.*")])
        if not path:
            return
        typed = simpledialog.askstring(
            "Potvrzení obnovy",
            "Obnova přepíše kritický oddíl. Aplikace ověří hash a shodu "
            "zařízení s manifestem; cizí zálohu odmítne.\n"
            "Pro potvrzení napiš OBNOVIT:", parent=self.root) or ""
        if typed.strip().upper() != "OBNOVIT":
            return
        self._start_background_task(
            "Obnova kritického oddílu",
            lambda: self.tool_center.restore_partition(
                device.serial, path, confirmed=True, typed_confirmation=typed),
            lambda r, e: self._tc_output_show(
                "critical_partitions", "install_output", r, e))

    def _tc_pixel_plan(self):
        path = filedialog.askopenfilename(
            title="Vybrat Pixel factory image ZIP", parent=self.root,
            filetypes=[("Factory image ZIP", "*.zip"), ("Všechny soubory", "*.*")])
        if not path:
            return
        try:
            plan = tc.pixel_flash_plan(path)
        except tc.ToolCenterError as exc:
            messagebox.showerror("Pixel factory image", str(exc), parent=self.root)
            return
        self._tc_output_show("oem_flash", "install_output", plan, None)
