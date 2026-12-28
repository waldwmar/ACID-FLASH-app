"""Stránky balíčků 1–3 (workflow, diagnostika, automatizace).

Oddělené od monolitu app.py jako mixin – první krok rozdělení UI.
"""
from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from src.core import automation_community as auto
from src.core import diagnostics_backup as diag
from src.core import workflow_center as wf

from src.ui.theme import BG, FONT_FAMILY as FONT, MUTED, PANEL, TEXT

ACCENT = "#7b2ff2"  # fialová sekce Workflow podle návrhu


def _data_home() -> Path:
    home = Path.home() / ".acid-flash"
    home.mkdir(parents=True, exist_ok=True)
    return home


class WorkflowPagesMixin:
    """Vyžaduje metody _card, _button, _section_heading, clear_content,
    select_section a atributy content, status, devices, selected_device."""

    def _wf_text(self, parent, height=14):
        widget = tk.Text(parent, height=height, bg=PANEL, fg=TEXT,
                         insertbackground=TEXT, relief="flat",
                         font=(FONT, 11), wrap="word")
        widget.pack(fill="both", expand=True, padx=14, pady=12)
        return widget

    @staticmethod
    def _wf_set(widget, value):
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", value)
        widget.configure(state="disabled")

    # ---------------------------------------------------- balíček 1
    def _workflow_page(self):
        self.clear_content()
        self._section_heading(
            "Servisní workflow",
            "Připojeno / Co dál?, semafor rizika, Undo centrum, aktualizace, "
            "protokoly, vyhledávání a režimy uživatele.")
        card = self._card(self.content, "Připojeno / Co dál?",
                          "Doporučené kroky podle stavu zařízení.")
        card.pack(fill="x", pady=(0, 12))
        output = self._wf_text(card, height=10)
        row = tk.Frame(card, bg=PANEL)
        row.pack(fill="x", padx=14, pady=(0, 12))

        def show_steps():
            device = getattr(self, "selected_device", None)
            state = device.state if device else ""
            mode = device.mode if device else ""
            lines = wf.next_steps(state, mode)
            self._wf_set(output, "\n".join(f"• {line}" for line in lines))

        def check_update():
            try:
                info = wf.check_for_update()
                self._wf_set(output, info.to_text())
            except Exception as exc:  # offline je v pořádku
                self._wf_set(output, f"Kontrola aktualizací se nezdařila "
                                     f"(offline?): {exc}")

        def safety():
            action = simpledialog.askstring(
                "Bezpečnostní semafor", "Popiš akci (např. flash boot):",
                parent=self.root)
            if not action:
                return
            result = wf.safety_assessment(action)
            self._wf_set(output, result.label + "\n" +
                         "\n".join(f"• {r}" for r in result.reasons))

        def undo_list():
            center = wf.UndoCenter(_data_home() / "undo.json")
            entries = center.pending()
            if not entries:
                self._wf_set(output, "Undo centrum: žádné čekající zálohy.")
                return
            self._wf_set(output, "\n".join(
                f"{e.entry_id} | {e.action} | záloha: {e.backup_path} | "
                f"návrat: {e.restore_hint}" for e in entries))

        def guide():
            kind = simpledialog.askstring(
                "Telefon se nepřipojuje",
                "Režim: adb / fastboot / edl / ios / retro",
                initialvalue="adb", parent=self.root)
            if kind:
                self._wf_set(output, "\n".join(
                    f"{i}. {step}" for i, step in
                    enumerate(wf.connection_guide(kind), 1)))

        def explain():
            message = simpledialog.askstring(
                "Vysvětlení chyby", "Vlož text chyby:", parent=self.root)
            if message:
                self._wf_set(output, wf.explain_error(message))

        def protocol():
            path = filedialog.asksaveasfilename(
                parent=self.root, title="Servisní protokol",
                defaultextension=".html",
                filetypes=[("HTML", "*.html"), ("PDF", "*.pdf")])
            if not path:
                return
            device = getattr(self, "selected_device", None)
            fields = {"Zařízení": device.serial if device else "—",
                      "Režim": device.mode if device else "—"}
            items = wf.next_steps(device.state if device else "",
                                  device.mode if device else "")
            if path.lower().endswith(".pdf"):
                Path(path).write_bytes(
                    wf.service_protocol_pdf("Servisní protokol", fields, items))
            else:
                Path(path).write_text(
                    wf.service_protocol_html("Servisní protokol", fields, items),
                    encoding="utf-8")
            self.status.set(f"Protokol uložen: {path}")

        def diagnostic():
            path = filedialog.asksaveasfilename(
                parent=self.root, title="Diagnostický balíček",
                defaultextension=".zip", filetypes=[("ZIP", "*.zip")])
            if path:
                wf.diagnostic_bundle(Path(path))
                self.status.set(f"Diagnostický balíček: {path}")

        def qr_label():
            ticket = simpledialog.askstring("QR štítek", "Číslo zakázky:",
                                            parent=self.root)
            if not ticket:
                return
            path = filedialog.asksaveasfilename(
                parent=self.root, title="QR štítek", defaultextension=".png",
                filetypes=[("PNG", "*.png")])
            if path:
                device = getattr(self, "selected_device", None)
                wf.qr_png(wf.ticket_label_payload(
                    ticket, device.serial if device else "", "prijato"),
                    Path(path))
                self.status.set(f"QR štítek uložen: {path}")

        for label, command in [
                ("Co dál?", show_steps), ("Kontrola aktualizací", check_update),
                ("Bezpečnostní semafor", safety), ("Undo centrum", undo_list),
                ("Telefon se nepřipojuje", guide),
                ("Vysvětli chybu", explain), ("Servisní protokol", protocol),
                ("Diagnostický balíček", diagnostic), ("QR štítek", qr_label)]:
            self._button(row, label, command).pack(side="left", padx=(0, 6))

        search_card = self._card(self.content, "Vyhledávání v aplikaci",
                                 "Stránky, postupy a nástroje.")
        search_card.pack(fill="x", pady=(0, 12))
        query_var = tk.StringVar()
        entry = tk.Entry(search_card, textvariable=query_var, bg=PANEL,
                         fg=TEXT, insertbackground=TEXT, relief="flat")
        entry.pack(fill="x", padx=14, pady=8)
        results = self._wf_text(search_card, height=6)

        def search():
            from src.ui.app import NAV_ITEMS
            extra = [wf.SearchHit(p["title"], "Automatizace",
                                  ", ".join(p["tags"]))
                     for p in auto.COMMUNITY_PROCEDURES]
            hits = wf.global_search(query_var.get(), NAV_ITEMS, extra)
            self._wf_set(results, "\n".join(
                f"{h.title} → {h.section} ({h.detail})" for h in hits)
                or "Nic nenalezeno.")
        self._button(search_card, "Hledat", search).pack(
            anchor="w", padx=14, pady=(0, 12))
        show_steps()

    # ---------------------------------------------------- balíček 2
    def _diagnostics_backup_page(self):
        self.clear_content()
        self._section_heading(
            "Diagnostika a zálohy",
            "HW testy, baterie, oprávnění, iOS záloha, migrace, TWRP, "
            "IMEI screening, retro OBEX/PDU, scrcpy presety.")
        card = self._card(self.content, "HW testovací sada",
                          "Označ výsledek každého testu.")
        card.pack(fill="x", pady=(0, 12))
        output = self._wf_text(card, height=12)
        row = tk.Frame(card, bg=PANEL)
        row.pack(fill="x", padx=14, pady=(0, 12))

        def hw_list():
            self._wf_set(output, "\n".join(
                f"• {title}" for _, title in diag.HW_TESTS))

        def migration():
            plan = diag.migration_plan(list(diag.MIGRATION_CATEGORIES))
            self._wf_set(output, "\n".join(plan["steps"]) +
                         f"\n\n{plan['note']}")

        def twrp():
            codename = simpledialog.askstring(
                "TWRP", "Codename zařízení:", parent=self.root)
            if codename:
                plan = diag.twrp_plan(codename)
                self._wf_set(output, "\n".join(
                    plan["warnings"] + [plan["temp_boot_command"]] +
                    plan["sources"]))

        def imei():
            value = simpledialog.askstring(
                "IMEI screening", "IMEI (uloží se jen maskované):",
                parent=self.root)
            if value:
                result = diag.imei_screening(value)
                self._wf_set(output, f"{result['imei_masked']}\n"
                                     f"{result['status']}\n{result['detail']}")

        def panic():
            path = filedialog.askopenfilename(
                parent=self.root, title="Panic log",
                filetypes=[("Text", "*.txt *.log *.ips"), ("Vše", "*.*")])
            if path:
                text = Path(path).read_text(encoding="utf-8", errors="replace")
                self._wf_set(output, "\n".join(
                    diag.panic_analyzer(text)["hints"]))

        def scrcpy_presets():
            self._wf_set(output, "\n".join(
                f"{name}: {' '.join(diag.scrcpy_command(name))}"
                for name in diag.SCRCPY_PRESETS))

        def repair():
            self._wf_set(output, diag.EU_REPAIR_NOTE + "\n\n" + "\n".join(
                f"{r['brand']}: skóre {r['score']}/10 – {r['parts']}\n{r['url']}"
                for r in diag.REPAIR_CATALOG))

        def pdu():
            number = simpledialog.askstring("PDU SMS", "Číslo:", parent=self.root)
            text = simpledialog.askstring("PDU SMS", "Text:", parent=self.root)
            if number and text:
                self._wf_set(output, diag.encode_pdu_sms(number, text))

        for label, command in [
                ("HW testy", hw_list), ("Plán migrace", migration),
                ("TWRP plán", twrp), ("IMEI screening", imei),
                ("Panic analyzátor", panic), ("scrcpy presety", scrcpy_presets),
                ("EU opravitelnost", repair), ("PDU SMS", pdu)]:
            self._button(row, label, command).pack(side="left", padx=(0, 6))
        hw_list()

    # ---------------------------------------------------- balíček 3
    def _automation_page(self):
        self.clear_content()
        self._section_heading(
            "Automatizace a komunita",
            "Recepty, simulace flashe, expert na závady, simulátor, "
            "datové balíčky, lokalizace, servisní USB, pluginy, tým.")
        card = self._card(self.content, "Nástroje automatizace", "")
        card.pack(fill="x", pady=(0, 12))
        output = self._wf_text(card, height=12)
        row = tk.Frame(card, bg=PANEL)
        row.pack(fill="x", padx=14, pady=(0, 12))

        def simulate():
            result = auto.simulate_flash_plan(
                ["boot", "vbmeta"], bootloader_locked=False,
                backup_done=False, battery_percent=80)
            lines = (["Simulace: " + ("OK" if result["ok"] else "PROBLÉMY")]
                     + [f"• {p}" for p in result["problems"]]
                     + ["", "Obnovovací plán:"]
                     + [f"• {s}" for s in result["recovery_plan"]])
            self._wf_set(output, "\n".join(lines))

        def expert():
            symptom = simpledialog.askstring(
                "Expert na závady", "Popiš příznak:", parent=self.root)
            if symptom:
                self._wf_set(output, "\n".join(auto.fault_expert(symptom)))

        def scenarios():
            self._wf_set(output, "\n".join(
                f"{s['title']}: {s['lesson']}"
                for s in auto.SIMULATOR_SCENARIOS))

        def procedures():
            self._wf_set(output, "\n\n".join(
                p["title"] + "\n" + "\n".join(f"• {s}" for s in p["steps"])
                for p in auto.COMMUNITY_PROCEDURES))

        def data_pack():
            path = filedialog.askopenfilename(
                parent=self.root, title="Datový balíček komunity",
                filetypes=[("ZIP", "*.zip")])
            if path:
                result = auto.verify_data_pack(Path(path))
                self._wf_set(output, str(result))

        def usb():
            path = filedialog.askdirectory(
                parent=self.root, title="Servisní USB – cílová složka")
            if path:
                script = auto.write_portable_usb(Path(path))
                self.status.set(f"Servisní USB připraveno: {script}")

        def languages():
            self._wf_set(output, "Jazyky: " + ", ".join(auto.LANGUAGES) +
                         "\nPřeklady hlavních řetězců jsou vestavěné; "
                         "gettext katalogy generuje write_gettext_catalogs.")

        for label, command in [
                ("Simulace flashe", simulate), ("Expert na závady", expert),
                ("Simulátor scénáře", scenarios), ("Postupy", procedures),
                ("Ověřit datový balíček", data_pack),
                ("Servisní USB", usb), ("Lokalizace", languages)]:
            self._button(row, label, command).pack(side="left", padx=(0, 6))
        procedures()

    # ------------------------------------------------ firemní správa (MDM)
    def _enterprise_page(self):
        from src.core import enterprise_management as ent
        self.clear_content()
        self._section_heading(
            "Firemní správa",
            "MDM / Device Owner / pracovní profil na vlastním telefonu. "
            "Žádné obcházení zámků cizích zařízení.")
        card = self._card(self.content, "Stav a nastavení správy",
                          "Detekce jen čte; nastavení vyžaduje potvrzení, "
                          "Device Owner typicky i vymazání telefonu.")
        card.pack(fill="x", pady=(0, 12))
        output = self._wf_text(card, height=16)
        row = tk.Frame(card, bg=PANEL)
        row.pack(fill="x", padx=14, pady=(0, 6))
        row2 = tk.Frame(card, bg=PANEL)
        row2.pack(fill="x", padx=14, pady=(0, 12))

        def manager():
            return ent.EnterpriseManagement(self.service.adb)

        def serial():
            device = getattr(self, "selected_device", None)
            if not device:
                raise ent.EnterpriseError(
                    "Nejdřív vyber připojené zařízení.")
            return device.serial

        def run(action):
            try:
                self._wf_set(output, action())
            except Exception as exc:
                self._wf_set(output, str(exc))

        def detect():
            run(lambda: manager().status(serial()).to_text())

        def guide():
            self._wf_set(output, ent.GUIDE)

        def create_profile():
            component = simpledialog.askstring(
                "Pracovní profil",
                "Komponenta správcovské aplikace (balicek/.Trida):",
                parent=self.root)
            if not component:
                return
            if not messagebox.askyesno(
                    "Pracovní profil",
                    "Vytvořit pracovní profil a nastavit Profile Ownera?\n"
                    "Soukromý profil zůstane zachován.", parent=self.root):
                return
            run(lambda: manager().create_work_profile(
                serial(), component, confirm=True))

        def set_owner():
            component = simpledialog.askstring(
                "Device Owner",
                "Komponenta správcovské aplikace (balicek/.Trida):",
                parent=self.root)
            if not component:
                return
            typed = simpledialog.askstring(
                "Device Owner – potvrzení",
                "Nastavení Device Ownera typicky vyžaduje čerstvý reset "
                "a telefon se vymaže. Pro pokračování opiš: DEVICE OWNER",
                parent=self.root)
            if typed is None:
                return
            run(lambda: manager().set_device_owner(serial(), component, typed))

        def reset_plan():
            run(lambda: manager().factory_reset_plan(serial()))

        def reset():
            if not messagebox.askyesno(
                    "Tovární reset",
                    "Máš zálohu dat a odebrané účty (jinak FRP)?",
                    parent=self.root):
                return
            typed = simpledialog.askstring(
                "Tovární reset – potvrzení",
                "Telefon se vymaže. Pro pokračování opiš: VYMAZAT",
                parent=self.root)
            if typed is None:
                return
            run(lambda: manager().factory_reset(
                serial(), typed, backup_done=True))

        def remove_profile():
            user_id = simpledialog.askinteger(
                "Odebrat pracovní profil", "ID pracovního profilu:",
                parent=self.root)
            if user_id is None:
                return
            typed = simpledialog.askstring(
                "Odebrat pracovní profil – potvrzení",
                "Profil i jeho data se smažou. Opiš: ODEBRAT PROFIL",
                parent=self.root)
            if typed is None:
                return
            run(lambda: manager().remove_work_profile(
                serial(), user_id, typed))

        def silent():
            run(lambda: manager().silent_install_note(serial()))

        for label, command in [
                ("Zjistit stav správy", detect), ("Průvodce", guide),
                ("Tichá instalace – info", silent)]:
            self._button(row, label, command).pack(side="left", padx=(0, 6))
        for label, command in [
                ("Vytvořit pracovní profil", create_profile),
                ("Nastavit Device Ownera", set_owner),
                ("Plán resetu", reset_plan),
                ("Tovární reset…", reset),
                ("Odebrat pracovní profil", remove_profile)]:
            self._button(row2, label, command).pack(side="left", padx=(0, 6))
        guide()
