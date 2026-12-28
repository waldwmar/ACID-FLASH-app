"""Záložka Zálohování telefonu: kontakty a zprávy, nastavení a účty,
aplikace se všemi daty, soubory, Wi-Fi hesla, hesla a authenticator,
celková záloha a české návody. Mixin pro AcidFlashApp.
"""
from __future__ import annotations

import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from src.core import phone_backup as pb
from src.ui.theme import BG, FONT_FAMILY as FONT, MUTED, PANEL, TEXT


class BackupPagesMixin:
    """Vyžaduje _card, _button, clear_content, _section_heading,
    _selected_device_for, _start_background_task, _set_text, content."""

    def _pb_text(self, parent, height=10):
        widget = tk.Text(parent, height=height, bg=PANEL, fg=TEXT,
                         insertbackground=TEXT, relief="flat",
                         font=(FONT, 11), wrap="word")
        widget.pack(fill="both", expand=True, padx=14, pady=12)
        return widget

    def _pb_folder(self) -> Path | None:
        chosen = filedialog.askdirectory(
            title="Složka pro zálohu telefonu", parent=self.root)
        return Path(chosen) if chosen else None

    def _pb_run(self, label, action, output):
        def task():
            try:
                return action()
            except Exception as exc:  # zobrazit lidsky, ne padat
                return f"CHYBA: {exc}"
        self._start_background_task(
            label, task, lambda result: self._set_text(output, str(result)))

    def _phone_backup_page(self):
        catalog = pb.load_catalog()
        self.clear_content()
        self._section_heading("Zálohování telefonu", catalog["description"])
        notebook = self._notebook(self.content)
        notebook.pack(fill="both", expand=True)
        tabs = {}
        for key, label in (("noroot", "Bez rootu"),
                           ("full", "Celková záloha"),
                           ("contacts", "Kontakty a zprávy"),
                           ("settings", "Nastavení a účty"),
                           ("apps", "Aplikace s daty"),
                           ("files", "Soubory"),
                           ("wifi", "Wi-Fi hesla"),
                           ("passwords", "Hesla a authenticator"),
                           ("guides", "Návody CZ a odkazy")):
            frame = tk.Frame(notebook, bg=BG)
            notebook.add(frame, text=label)
            tabs[key] = frame
        self._pb_no_root_tab(tabs["noroot"])
        self._pb_full_tab(tabs["full"])
        self._pb_simple_tab(
            tabs["contacts"], "Kontakty, SMS a hovory",
            "Export kontaktů do vCard/CSV, SMS a historie hovorů do "
            "CSV/JSON. WhatsApp/Telegram/Signal postupy jsou v návodech.",
            [("Zálohovat kontakty", "kontakty"),
             ("Zálohovat SMS a hovory", "zpravy")])
        self._pb_simple_tab(
            tabs["settings"], "Nastavení celého telefonu a účty",
            "Systémová nastavení, seznam aplikací, přehled přihlášených "
            "účtů (jen čtení) a s rootem Wi-Fi sítě a tapeta. Tokeny "
            "účtů přenést nelze – na novém telefonu se přihlásíš znovu.",
            [("Zálohovat nastavení a účty", "nastaveni"),
             ("Zobrazit účty v zařízení", "ucty")])
        self._pb_apps_tab(tabs["apps"])
        self._pb_files_tab(tabs["files"])
        self._pb_wifi_tab(tabs["wifi"])
        self._pb_passwords_tab(tabs["passwords"], catalog)
        self._pb_guides_tab(tabs["guides"], catalog)

    # --- bez rootu ---
    def _pb_no_root_tab(self, parent):
        card = self._card(
            parent, "Zálohování bez rootu – maximum možného",
            "Kontakty, SMS, hovory, soubory, APK balíčky, nastavení a "
            "účty jdou bez rootu. Soukromá data aplikací bez rootu "
            "nejdou (sandbox) – nejlepší alternativy jsou Seedvault/"
            "Auto Backup, vlastní zálohy aplikací a Shizuku.")
        card.pack(fill="both", expand=True)
        row = tk.Frame(card, bg=PANEL)
        row.pack(fill="x", padx=14, pady=12)
        self._button(row, "Zjistit možnosti bez rootu",
                     self._pb_no_root_report, True).pack(side="left")
        self._button(row, "Zálohovat vše bez rootu",
                     self._pb_no_root_backup).pack(side="left", padx=8)
        self._button(row, "Spustit Shizuku přes ADB",
                     self._pb_start_shizuku).pack(side="left")
        row2 = tk.Frame(card, bg=PANEL)
        row2.pack(fill="x", padx=14, pady=(0, 12))
        self._button(row2, "Stav Google/Seedvault zálohy",
                     self._pb_backup_status).pack(side="left")
        self._button(row2, "Stáhnout export z companion aplikace",
                     self._pb_pull_companion).pack(side="left", padx=8)
        self._pb_noroot_output = self._pb_text(card, height=18)
        self._set_text(self._pb_noroot_output,
                       "Připoj telefon s povoleným laděním USB a zjisti "
                       "možnosti. Přenos do jiného telefonu bez rootu: "
                       "nainstaluj APK z balíčku, obnov kontakty/soubory/"
                       "nastavení, přihlas účty a authenticator, Wi-Fi "
                       "přidej přes QR/Google zálohu – podrobně v "
                       "návodu CZ Bez rootu.")

    def _pb_no_root_report(self):
        device = self._selected_device_for(mode="ADB")
        if not device:
            return
        def action():
            report = self.phone_backup.no_root_report(device.serial)
            lines = [f"Root: {'ano' if report['root'] else 'ne'}  "
                     f"Shizuku: {'ano' if report['shizuku'] else 'ne'}  "
                     f"Seedvault: {'ano' if report['seedvault'] else 'ne'}  "
                     f"Companion: {'ano' if report['companion'] else 'ne'}",
                     ""]
            for row in report["matrix"]:
                lines.append(f"[{row['bez_rootu']}] {row['cast']}")
                lines.append(f"    Jak: {row['jak']}")
                lines.append(f"    Alternativa: {row['alternativa']}")
            return "\n".join(lines)
        self._pb_run("Možnosti bez rootu", action, self._pb_noroot_output)

    def _pb_no_root_backup(self):
        device = self._selected_device_for(mode="ADB")
        if not device:
            return
        folder = self._pb_folder()
        if not folder:
            return
        def action():
            result = self.phone_backup.no_root_backup(
                device.serial, folder / "acid-flash-zaloha-bez-rootu")
            return "\n".join([f"Záloha: {result.path}", *result.notes])
        self._pb_run("Záloha bez rootu", action, self._pb_noroot_output)

    def _pb_start_shizuku(self):
        device = self._selected_device_for(mode="ADB")
        if not device:
            return
        self._pb_run("Spuštění Shizuku",
                     lambda: self.phone_backup.start_shizuku(device.serial),
                     self._pb_noroot_output)

    def _pb_backup_status(self):
        device = self._selected_device_for(mode="ADB")
        if not device:
            return
        def action():
            status = self.phone_backup.backup_status(device.serial)
            return ("Auto Backup povolen: "
                    f"{'ano' if status['enabled'] else 'ne'}\n"
                    "Transporty: "
                    + (", ".join(status["transports"]) or "žádné")
                    + "\nSeedvault/Google zálohu zapneš v Nastavení "
                      "telefonu; zálohuje jen aplikace, které zálohu "
                      "dovolí (allowBackup).")
        self._pb_run("Stav zálohy", action, self._pb_noroot_output)

    def _pb_pull_companion(self):
        device = self._selected_device_for(mode="ADB")
        if not device:
            return
        folder = self._pb_folder()
        if not folder:
            return
        def action():
            result = self.phone_backup.pull_companion_export(
                device.serial, folder)
            return "\n".join([f"Uloženo: {result.path}", *result.notes])
        self._pb_run("Companion export", action, self._pb_noroot_output)

    # --- celková záloha -----------------------------------------------------
    def _pb_full_tab(self, parent):
        card = self._card(
            parent, "Celková záloha jedním kliknutím",
            "Vyber části a složku. Šifrování balíčku je volitelné a "
            "výchozí vypnuté – nešifrovaná záloha je plnohodnotná, "
            "jen ji ulož na bezpečné místo. "
            "Balíček obsahuje manifest s hashi; záloha jde přerušit a "
            "znovu spustit do stejné složky (hotové soubory se přeskočí).")
        card.pack(fill="x", pady=(0, 10))
        self._pb_parts = {}
        labels = {"kontakty": "Kontakty", "zpravy": "SMS a hovory",
                  "nastaveni": "Nastavení a účty",
                  "aplikace": "Aplikace se všemi daty (data jen s rootem)",
                  "soubory": "Soubory (fotky, hudba, videa…)",
                  "wifi": "Wi-Fi hesla (jen s rootem)"}
        for key, label in labels.items():
            var = tk.BooleanVar(value=True)
            self._pb_parts[key] = var
            tk.Checkbutton(card, text=label, variable=var, bg=PANEL,
                           fg=TEXT, selectcolor=PANEL,
                           font=(FONT, 11)).pack(anchor="w", padx=16)
        self._pb_package_encrypt = tk.BooleanVar(value=False)
        tk.Checkbutton(
            card, text="Balíček šifrovat heslem (výchozí vypnuto)",
            variable=self._pb_package_encrypt, bg=PANEL, fg=TEXT,
            selectcolor=PANEL, font=(FONT, 11)).pack(anchor="w", padx=16)
        self._pb_wifi_encrypt = tk.BooleanVar(value=False)
        tk.Checkbutton(
            card, text="Wi-Fi hesla šifrovat heslem (výchozí vypnuto) "
                       "(jinak čitelný export)",
            variable=self._pb_wifi_encrypt, bg=PANEL, fg=TEXT,
            selectcolor=PANEL, font=(FONT, 11)).pack(anchor="w", padx=36)
        row = tk.Frame(card, bg=PANEL)
        row.pack(fill="x", padx=14, pady=12)
        self._button(row, "Spustit celkovou zálohu",
                     self._pb_full_backup, True).pack(side="left")
        self._button(row, "Historie záloh",
                     self._pb_history).pack(side="left", padx=8)
        self._button(row, "Plán pravidelné zálohy",
                     self._pb_schedule).pack(side="left")
        self._pb_full_output = self._pb_text(card, height=12)
        self._set_text(self._pb_full_output,
                       "Připoj a odemkni telefon, povol ladění USB a "
                       "spusť zálohu. Bez rootu se aplikace zálohují "
                       "bez soukromých dat – viz návod CZ.")

    def _pb_full_backup(self):
        device = self._selected_device_for(mode="ADB")
        if not device:
            return
        folder = self._pb_folder()
        if not folder:
            return
        password = None
        if self._pb_package_encrypt.get() or self._pb_wifi_encrypt.get():
            password = simpledialog.askstring(
                "Šifrování", "Heslo pro šifrování:", show="*",
                parent=self.root)
            if not password:
                return
        parts = {key: var.get() for key, var in self._pb_parts.items()}
        parts["wifi_sifrovat"] = self._pb_wifi_encrypt.get()
        target = folder / "acid-flash-zaloha-telefonu"

        def action():
            result = self.phone_backup.full_backup(
                device.serial, target, parts,
                password=password,
                encrypt_package=self._pb_package_encrypt.get(),
                progress=lambda label: None)
            return "\n".join([f"Záloha: {result.path}",
                              f"Velikost: {pb.human_size(result.bytes)}",
                              *result.notes])
        self._pb_run("Celková záloha telefonu", action,
                     self._pb_full_output)

    def _pb_history(self):
        folder = self._pb_folder()
        if not folder:
            return
        history = pb.PhoneBackup.read_history(folder)
        if not history:
            self._set_text(self._pb_full_output,
                           "V této složce není žádná historie záloh.")
            return
        self._set_text(self._pb_full_output, "\n".join(
            f"{h['created']}  {h.get('device', '')}  "
            f"části: {', '.join(h.get('parts', []))}  {h['path']}"
            for h in history))

    def _pb_schedule(self):
        self._set_text(self._pb_full_output,
                       pb.PhoneBackup.schedule_plan(
                           "20:00", "C:\\ACID-FLASH-zalohy"))

    # --- jednoduché části -----------------------------------------------------
    def _pb_simple_tab(self, parent, title, subtitle, actions):
        card = self._card(parent, title, subtitle)
        card.pack(fill="both", expand=True)
        row = tk.Frame(card, bg=PANEL)
        row.pack(fill="x", padx=14, pady=12)
        output = self._pb_text(card, height=14)
        for label, kind in actions:
            self._button(row, label,
                         lambda k=kind, o=output: self._pb_simple(k, o),
                         True).pack(side="left", padx=(0, 8))

    def _pb_simple(self, kind, output):
        device = self._selected_device_for(mode="ADB")
        if not device:
            return
        if kind == "ucty":
            def action():
                accounts = self.phone_backup.list_accounts(device.serial)
                return "\n".join(
                    [f"Účtů: {len(accounts)} (jen přehled, tokeny "
                     "přenést nelze)"]
                    + [f"- {a['name']}  ({a['type']})" for a in accounts])
            self._pb_run("Přehled účtů", action, output)
            return
        folder = self._pb_folder()
        if not folder:
            return

        def action():
            root = self.phone_backup.has_root(device.serial)
            if kind == "kontakty":
                result = self.phone_backup.backup_contacts(
                    device.serial, folder / "kontakty")
            elif kind == "zpravy":
                result = self.phone_backup.backup_messages(
                    device.serial, folder / "zpravy")
            else:
                result = self.phone_backup.backup_settings(
                    device.serial, folder / "nastaveni", root)
            return "\n".join([f"Uloženo: {result.path}", *result.notes])
        self._pb_run("Záloha části telefonu", action, output)

    # --- aplikace s daty --------------------------------------------------------
    def _pb_apps_tab(self, parent):
        card = self._card(
            parent, "Aplikace se všemi daty a nastaveními",
            "APK balíčky vč. splitů a s rootem i uživatelská data, aby "
            "šly přenést do jiného telefonu a nainstalovat i s daty. "
            "Bez rootu data zálohovat nelze (sandbox) – pomůže Neo "
            "Backup/Swift Backup/Seedvault, viz návod CZ.")
        card.pack(fill="both", expand=True)
        row = tk.Frame(card, bg=PANEL)
        row.pack(fill="x", padx=14, pady=12)
        self._button(row, "Načíst aplikace z telefonu",
                     self._pb_list_apps, True).pack(side="left")
        self._button(row, "Zálohovat vybrané aplikace",
                     self._pb_backup_apps).pack(side="left", padx=8)
        self._button(row, "Obnovit balíček do tohoto telefonu",
                     self._pb_restore_package).pack(side="left")
        self._pb_apps_tree = ttk.Treeview(
            card, columns=("package", "size"), show="headings", height=10,
            selectmode="extended")
        self._pb_apps_tree.heading("package", text="APLIKACE (BALÍČEK)")
        self._pb_apps_tree.heading("size", text="ODHAD VELIKOSTI")
        self._pb_apps_tree.column("package", width=520)
        self._pb_apps_tree.column("size", width=180)
        self._pb_apps_tree.pack(fill="both", expand=True, padx=14, pady=8)
        self._pb_apps_output = self._pb_text(card, height=7)
        self._set_text(self._pb_apps_output,
                       "Načti aplikace, vyber je (Ctrl+klik) a zálohuj. "
                       "Prázdný výběr = všechny aplikace.")

    def _pb_list_apps(self):
        device = self._selected_device_for(mode="ADB")
        if not device:
            return

        def action():
            root = self.phone_backup.has_root(device.serial)
            apps = self.phone_backup.list_apps(device.serial)
            rows = []
            for app in apps:
                size = self.phone_backup.app_size_estimate(
                    device.serial, app["package"], root)
                rows.append((app["package"], pb.human_size(size)))
            return rows

        def done(rows):
            if isinstance(rows, str):
                self._set_text(self._pb_apps_output, rows)
                return
            for item in self._pb_apps_tree.get_children():
                self._pb_apps_tree.delete(item)
            for package, size in rows:
                self._pb_apps_tree.insert("", "end", values=(package, size))
            self._set_text(self._pb_apps_output,
                           f"Aplikací: {len(rows)}")
        self._start_background_task("Načítání aplikací", action, done)

    def _pb_backup_apps(self):
        device = self._selected_device_for(mode="ADB")
        if not device:
            return
        folder = self._pb_folder()
        if not folder:
            return
        selected = [self._pb_apps_tree.item(i, "values")[0]
                    for i in self._pb_apps_tree.selection()]

        def action():
            root = self.phone_backup.has_root(device.serial)
            packages = selected or [a["package"] for a in
                                    self.phone_backup.list_apps(
                                        device.serial)]
            manifest = {"device": {**self.phone_backup.device_info(
                device.serial), "root": root}, "parts": ["aplikace"],
                "apps": []}
            notes = []
            for package in packages:
                try:
                    manifest["apps"].append(self.phone_backup.backup_app(
                        device.serial, package, folder / "aplikace", root))
                except Exception as exc:
                    notes.append(f"{package}: SELHALO – {exc}")
            pb.PhoneBackup.write_manifest(folder, manifest)
            with_data = sum(1 for a in manifest["apps"] if a.get("data"))
            return "\n".join(
                [f"Balíček: {folder}",
                 f"Aplikací: {len(manifest['apps'])}, s daty: {with_data}"
                 + ("" if root else " (bez rootu data nelze)"), *notes])
        self._pb_run("Záloha aplikací", action, self._pb_apps_output)

    def _pb_restore_package(self):
        device = self._selected_device_for(mode="ADB")
        if not device:
            return
        package = filedialog.askopenfilename(
            title="Balíček zálohy (.zip / .acidbak) nebo zruš pro složku",
            filetypes=[("Balíčky ACID FLASH", "*.zip *.acidbak")],
            parent=self.root)
        folder = None
        if package:
            target = self._pb_folder()
            if not target:
                return
            password = None
            if package.endswith(pb.ENCRYPTED_SUFFIX):
                password = simpledialog.askstring(
                    "Heslo balíčku", "Heslo šifrovaného balíčku:",
                    show="*", parent=self.root)
            try:
                folder = pb.PhoneBackup.unpack_package(
                    Path(package), target / "rozbaleno", password)
            except Exception as exc:
                messagebox.showerror("ACID FLASH", str(exc),
                                     parent=self.root)
                return
        else:
            folder = self._pb_folder()
            if not folder:
                return
        confirm = simpledialog.askstring(
            "Obnova aplikací",
            "Obnova nainstaluje aplikace a s rootem přepíše jejich data. "
            "Pro potvrzení napiš OBNOVIT:", parent=self.root)
        if confirm != "OBNOVIT":
            return

        def action():
            manifest = pb.PhoneBackup.read_manifest(folder)
            problems = pb.PhoneBackup.verify_package(folder)
            if problems:
                return "Balíček je poškozený:\n" + "\n".join(problems)
            root = self.phone_backup.has_root(device.serial)
            target_info = {**self.phone_backup.device_info(device.serial),
                           "root": root}
            lines = pb.compatibility_report(manifest, target_info)
            for app in manifest.get("apps", []):
                try:
                    notes = self.phone_backup.restore_app(
                        device.serial,
                        folder / "aplikace" / app["package"], app, root)
                    lines.append(f"{app['package']}: " + " ".join(notes))
                except Exception as exc:
                    lines.append(f"{app['package']}: SELHALO – {exc}")
            return "\n".join(lines) or "Hotovo."
        self._pb_run("Obnova aplikací", action, self._pb_apps_output)

    # --- soubory ------------------------------------------------------------------
    def _pb_files_tab(self, parent):
        card = self._card(
            parent, "Soubory: fotky, hudba, videa, dokumenty",
            "Přírůstková záloha – podruhé se stahují jen nové a změněné "
            "soubory, index obsahuje SHA-256.")
        card.pack(fill="both", expand=True)
        self._pb_media = {}
        for label in pb.MEDIA_FOLDERS:
            var = tk.BooleanVar(value=True)
            self._pb_media[label] = var
            tk.Checkbutton(card, text=label, variable=var, bg=PANEL,
                           fg=TEXT, selectcolor=PANEL,
                           font=(FONT, 11)).pack(anchor="w", padx=16)
        row = tk.Frame(card, bg=PANEL)
        row.pack(fill="x", padx=14, pady=12)
        self._button(row, "Zálohovat vybrané složky",
                     self._pb_backup_files, True).pack(side="left")
        self._pb_files_output = self._pb_text(card, height=10)

    def _pb_backup_files(self):
        device = self._selected_device_for(mode="ADB")
        if not device:
            return
        folder = self._pb_folder()
        if not folder:
            return
        labels = [label for label, var in self._pb_media.items() if var.get()]

        def action():
            result = self.phone_backup.backup_files(
                device.serial, labels, folder / "soubory")
            return "\n".join([f"Uloženo: {result.path}",
                              f"Staženo souborů: {result.files} "
                              f"({pb.human_size(result.bytes)})",
                              *result.notes])
        self._pb_run("Záloha souborů", action, self._pb_files_output)

    # --- Wi-Fi hesla ----------------------------------------------------------------
    def _pb_wifi_tab(self, parent):
        card = self._card(
            parent, "Wi-Fi hesla uložená v telefonu",
            "S rootem přečte všechna uložená Wi-Fi hesla z "
            "WifiConfigStore.xml. Bez rootu použij QR sdílení sítě "
            "(Android 10+) nebo Google zálohu/Seedvault – viz návod CZ. "
            "Jen vlastní zařízení.")
        card.pack(fill="both", expand=True)
        self._pb_wifi_encrypt_tab = tk.BooleanVar(value=False)
        tk.Checkbutton(
            card, text="Export šifrovat heslem (jinak čitelný JSON/CSV – "
                       "hesla budou v souboru vidět, ulož ho bezpečně)",
            variable=self._pb_wifi_encrypt_tab, bg=PANEL, fg=TEXT,
            selectcolor=PANEL, font=(FONT, 11),
            wraplength=820, justify="left").pack(anchor="w", padx=16)
        row = tk.Frame(card, bg=PANEL)
        row.pack(fill="x", padx=14, pady=12)
        self._button(row, "Zálohovat Wi-Fi hesla",
                     self._pb_backup_wifi, True).pack(side="left")
        self._button(row, "Plán obnovy z exportu",
                     self._pb_wifi_restore).pack(side="left", padx=8)
        self._pb_wifi_output = self._pb_text(card, height=14)
        self._set_text(self._pb_wifi_output,
                       "Výchozí export je nešifrovaný podle tvé volby; "
                       "zaškrtni šifrování, pokud soubor budeš někam "
                       "posílat nebo ukládat do cloudu.")

    def _pb_backup_wifi(self):
        device = self._selected_device_for(mode="ADB")
        if not device:
            return
        folder = self._pb_folder()
        if not folder:
            return
        password = None
        if self._pb_wifi_encrypt_tab.get():
            password = simpledialog.askstring(
                "Šifrování Wi-Fi exportu", "Heslo exportu:", show="*",
                parent=self.root)
            if not password:
                return

        def action():
            root = self.phone_backup.has_root(device.serial)
            result = self.phone_backup.backup_wifi(
                device.serial, folder / "wifi", root, password)
            return "\n".join([f"Uloženo: {result.path}", *result.notes])
        self._pb_run("Záloha Wi-Fi hesel", action, self._pb_wifi_output)

    def _pb_wifi_restore(self):
        chosen = filedialog.askopenfilename(
            title="Export Wi-Fi hesel",
            filetypes=[("Wi-Fi export", "*.json *.acidbak")],
            parent=self.root)
        if not chosen:
            return
        password = None
        if chosen.endswith(pb.ENCRYPTED_SUFFIX):
            password = simpledialog.askstring(
                "Heslo exportu", "Heslo šifrovaného exportu:", show="*",
                parent=self.root)
        try:
            networks = pb.PhoneBackup.import_wifi(Path(chosen), password)
        except Exception as exc:
            messagebox.showerror("ACID FLASH", str(exc), parent=self.root)
            return
        self._set_text(self._pb_wifi_output,
                       pb.PhoneBackup.wifi_restore_plan(networks, root=False))

    # --- hesla a authenticator --------------------------------------------------------
    def _pb_passwords_tab(self, parent, catalog):
        card = self._card(
            parent, "Správce hesel a authenticator",
            "Hesla ani TOTP semena se nedolují z cizích aplikací. "
            "Exportuj je přímo ve správci a export přidej do balíčku. "
            "Šifrování je volitelné a výchozí vypnuté; nešifrovaný "
            "export obsahuje hesla čitelně, ulož ho bezpečně.")
        card.pack(fill="both", expand=True)
        row = tk.Frame(card, bg=PANEL)
        row.pack(fill="x", padx=14, pady=12)
        self._pb_secret_encrypt = tk.BooleanVar(value=False)
        tk.Checkbutton(
            card, text="Export šifrovat heslem (výchozí vypnuto)",
            variable=self._pb_secret_encrypt, bg=PANEL, fg=TEXT,
            selectcolor=PANEL, font=(FONT, 11)).pack(anchor="w", padx=16)
        self._button(row, "Přidat export do balíčku",
                     self._pb_add_secret_export, True).pack(side="left")
        for link in catalog["links"]:
            if any(word in link["label"] for word in
                   ("Bitwarden", "Password", "Aegis")):
                self._button(row, link["label"],
                             lambda u=link["url"]: webbrowser.open(u)).pack(
                                 side="left", padx=8)
        output = self._pb_text(card, height=14)
        self._set_text(output, catalog["guides"]["hesla"]["text"])
        self._pb_passwords_output = output

    def _pb_add_secret_export(self):
        chosen = filedialog.askopenfilename(
            title="Export správce hesel / authenticatoru", parent=self.root)
        if not chosen:
            return
        folder = self._pb_folder()
        if not folder:
            return
        password = None
        if self._pb_secret_encrypt.get():
            password = simpledialog.askstring(
                "Šifrování exportu", "Heslo pro šifrování exportu:",
                show="*", parent=self.root)
            if not password:
                return
        target = pb.PhoneBackup.store_secret_export(
            Path(chosen), folder, password)
        self._set_text(
            self._pb_passwords_output,
            f"Uloženo {'šifrovaně' if password else 'nešifrovaně'}: "
            f"{target}\n" + ("Původní export teď bezpečně smaž."
                             if password else
                             "Export obsahuje hesla čitelně – ulož ho "
                             "na bezpečné místo a nesdílej ho."))

    # --- návody a odkazy ----------------------------------------------------------------
    def _pb_guides_tab(self, parent, catalog):
        card = self._card(parent, "České návody a oficiální odkazy",
                          "Návody jsou přibalené offline.")
        card.pack(fill="both", expand=True)
        row = tk.Frame(card, bg=PANEL)
        row.pack(fill="x", padx=14, pady=12)
        output = self._pb_text(card, height=16)
        for guide in catalog["guides"].values():
            self._button(
                row, guide["title"].split("–")[0].strip()[:28],
                lambda g=guide: self._set_text(
                    output, g["title"] + "\n\n" + g["text"])).pack(
                        side="left", padx=(0, 6), pady=2)
        links = tk.Frame(card, bg=PANEL)
        links.pack(fill="x", padx=14, pady=(0, 10))
        for link in catalog["links"]:
            self._button(links, link["label"],
                         lambda u=link["url"]: webbrowser.open(u)).pack(
                             side="left", padx=(0, 6), pady=2)
        first = next(iter(catalog["guides"].values()))
        self._set_text(output, first["title"] + "\n\n" + first["text"])
