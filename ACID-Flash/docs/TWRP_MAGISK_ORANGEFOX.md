# TWRP, Magisk a OrangeFox

Záložky **TWRP & Recovery**, **Magisk & Zygisk** a nová **OrangeFox**
(sekce Firmware & boot) mají jednotnou strukturu:

- **Verze a stažení** – offline katalog verzí s přímými odkazy na oficiální
  zdroje (twrp.me/dl.twrp.me, GitHub releases topjohnwu/Magisk,
  orangefox.download), rozpoznání zařízení přes ADB/fastboot (codename,
  model, Android, slot, stav odemčení, oddíly), online seznam buildů pro
  konkrétní codename a stažení z aplikace. Stažení z neoficiálního hosta se
  odmítne; SHA-256 se ověří, pokud je známý.
- **Moduly a doplňky** – u Magisku katalog modulů z Magisk Modules Alt Repo
  (online index json-v2), stažení modulu a instalace ZIPu přes ADB
  (`magisk --install-module`) po potvrzení; odkazy na MMRL, Zygisk Next a
  další oficiální zdroje. U TWRP/OrangeFox doplňky, témata a vestavěné
  nástroje s odkazy.
- **Nastavení** – Magisk: čtení nastavení z `magisk.db` přes
  `magisk --sqlite`, přepínání Zygisk/DenyList/SuList, výpis a úpravy
  DenyListu. TWRP/OrangeFox: čtení a záloha `.twrps` / `.fox_settings`
  přes ADB, pokud recovery běží a úložiště je dešifrované.
- **Návody CZ** – offline přibalené české návody: instalace, aktualizace,
  záloha/obnova, sideload, řešení problémů a vysvětlení pojmů (oddíly,
  A/B sloty, vbmeta, šifrování FBE).
- **Automatická instalace** – průvodce pro TWRP/OrangeFox: rozpoznání
  fastboot zařízení, kontrola codename v názvu souboru, slotu a odemčeného
  bootloaderu, plán kroků s varováními, dočasný boot bez zápisu nebo
  trvalý flash po opsaném potvrzení `FLASH`. Před provedením se zařízení
  znovu ověří. Magisk se instaluje patchováním boot/init_boot v průvodci
  Bootloader & Root.
- Původní nástroje zůstávají: správa nainstalovaných Magisk modulů a
  kontrola Zygisk ZIPu (záložka Nainstalované moduly), TWRP manifest a
  generátor build skriptu (záložka Build a manifest).

Offline katalog a návody: `src/core/data/recovery_catalog.json`,
logika: `src/core/recovery_center.py`, UI: `src/ui/recovery_pages.py`.
Online se stahují jen soubory a aktualizace katalogu z oficiálních zdrojů.

Bez fyzického zařízení neověřeno: skutečné stažení buildů pro konkrétní
modely, flash/boot recovery, čtení nastavení z běžící recovery a instalace
modulů na telefonu.
