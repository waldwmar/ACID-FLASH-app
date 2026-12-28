# Balíčky 1–3: workflow, diagnostika, automatizace

## Balíček 1 – Důvěra, bezpečnost a workflow
- Frozen build: PyInstaller collecty pro keyring/pyserial/pyusb/libusb/segno,
  ikona vlastní kresbou (`assets/acid-flash.ico`, generuje
  `scripts/build_icon.py`), version info exe, pin závislostí horní hranicí.
- `ACID-Flash.exe --help / --version / --selftest / --cli / --mcp`;
  CI po buildu spouští `--selftest` (smoke test sestavené aplikace).
  Na Windows je exe windowed; výstup selftestu nemusí být vidět,
  rozhoduje návratový kód – v CI zatím neověřeno.
- Stránka **Servisní workflow**: panel Připojeno / Co dál?, kontrola
  aktualizací přes GitHub Releases API (jen po kliknutí), bezpečnostní
  semafor, Undo centrum (evidence předzásahových záloh), průvodce
  „Telefon se nepřipojuje“, lidská vysvětlení chyb, servisní protokol
  HTML/PDF, diagnostický balíček, QR štítky zakázek (segno), globální
  vyhledávání. Historie zařízení ukládá jen hashovaný otisk.
- Režimy začátečník/expert/servis a checklist před vydáním jsou v core
  API (`workflow_center.visible_sections`, `release_checklist`).

## Balíček 2 – Diagnostika, zálohy a dotáhnutí katalogů
- Stránka **Diagnostika a zálohy**: HW testovací sada, plán migrace
  (média/kontakty/SMS/APK/dokumenty, šifrování přes ACID VAULT),
  TWRP plán (dočasný boot, záloha oddílů), IMEI screening (bez API
  klíče jen evidence, IMEI maskované), panic analyzátor, scrcpy presety,
  EU opravitelnost a katalog dílů, PDU SMS kódování/dekódování.
- Core dále: graf baterie SVG, analýza úložiště, audit oprávnění,
  detekce adware/stalkerware příznaků, bezpečnostní postoj, iOS
  záloha/obnova příkazy pro přibalený idevicebackup2, IPSW asistent,
  manifest zálohy s hashi, retro OBEX PUT paket a Gammu příkazy,
  Obtainium/F-Droid update tracker.
- Read-only **MCP server** (`--mcp`, JSON-RPC stdio) a **CLI**
  (`--cli <nástroj> [json]`) s JSON výstupem.

## Balíček 3 – Automatizace, simulátor a komunita
- Stránka **Automatizace a komunita**: simulace flash plánu +
  obnovovací plán, pravidlový expert na závady, simulátor scénářů,
  katalog postupů, ověření komunitních datových balíčků (bez kódu,
  manifest + hashe), generátor servisního USB, lokalizace.
- Core dále: recepty a záznamník akcí (jen povolené akce), import
  datových balíčků, lokalizace EN/SK/PL/DE/UK (vestavěné překlady
  hlavních řetězců + gettext `.po` katalogy v `locale/`), přístupnost
  (škálování písma, kontrast, omezení pohybu), podepsané pluginy
  (Ed25519; bez platného podpisu se nespouští), týmový režim s rolemi
  a audit logem.
- UI se začalo dělit: nové stránky jsou v `src/ui/workflow_pages.py`
  jako mixin; zbytek monolitu zatím zůstává.
- Companion Android aplikace: zdroj v `companion/`; APK se zde
  nesestavuje (chybí Android SDK), neověřeno na zařízení.

## Neověřeno bez HW
Skutečné operace se zařízeními (iOS záloha, OBEX přenos, HW testy,
scrcpy presety), frozen build na Windows včetně selftestu a ikony,
companion APK.
