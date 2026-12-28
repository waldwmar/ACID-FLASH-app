# ACID FLASH v0.64.0

Windows desktopový servisní nástroj pro diagnostiku, správu, zálohování a firmware práci s Android zařízeními přes ADB/Fastboot, sekundárně iOS diagnostika. Open source pod licencí **GPL-3.0-only**. Externí nástroje jsou přibalené — žádné samostatné stahování není potřeba.

## Ke stažení

- **ACID-FLASH-Setup-0.64.0-x64.exe** — instalátor pro Windows x64 (Inno Setup), externí nástroje součástí
- **ACID-FLASH-Portable-0.64.0-x64.zip** — portable build bez instalace, externí nástroje součástí
- **SHA256SUMS.txt** — SHA-256 kontrolní součty obou souborů

Binárky zatím nejsou podepsané, takže Windows SmartScreen může při prvním spuštění varovat. Před spuštěním si ověřte kontrolní součet.

## Co je nového

Tři balíčky nových funkcí z hloubkového auditu aplikace:

### Servisní workflow

- Nová stránka **Servisní workflow**: panel „Připojeno / Co dál?“, bezpečnostní semafor před akcemi, **Undo centrum**, průvodce „Telefon se nepřipojuje“, lidská vysvětlení chyb a režimy začátečník/expert/servis.
- Kontrola aktualizací aplikace přes GitHub Releases API (jen po kliknutí), servisní protokol jako **HTML/PDF**, diagnostický balíček pro hlášení chyb s redakcí IMEI, **QR štítky zakázek**, globální vyhledávání napříč aplikací a historie zařízení jen s hashovaným otiskem (žádné citlivé identifikátory v plaintextu).

### Diagnostika a zálohy

- Nová stránka **Diagnostika a zálohy**: HW testovací sada, graf baterie, analýza úložiště, audit oprávnění a bezpečnostního stavu, detekce adware/stalkerware příznaků.
- **iOS záloha/obnova** přes přibalený idevicebackup2, IPSW asistent a panic analyzátor; **Android záloha/migrace** (média, kontakty, SMS, APK) se šifrovanou zálohou.
- **TWRP** stažení s dočasným bootem a plánem zálohy oddílů, **IMEI screening** (bez API klíče poskytovatele jen evidence, IMEI maskované), **scrcpy presety** (audio, záznam, virtuální displej, kamera), EU opravitelnost a katalog dílů, retro OBEX/Gammu a PDU SMS, Obtainium/F-Droid update tracker.
- Skutečný read-only **MCP server** (JSON-RPC přes stdio, 8 nástrojů) a **CLI** s JSON výstupem; nové režimy `--help/--version/--selftest/--cli/--mcp`.

### Automatizace a komunita

- Nová stránka **Automatizace a komunita**: recepty a záznamník akcí (jen povolené akce), **simulace flashovacího plánu** s obnovovacím plánem při selhání, pravidlový expert na časté závady, simulátor zařízení s tréninkovými scénáři.
- Komunitní datové balíčky bez kódu (manifest + ověření hashů, ochrana proti path traversal), **podepsané pluginy** Ed25519 (bez platného podpisu se nespouští), týmový režim s rolemi a audit logem, generátor servisního USB.
- **Lokalizace** EN/SK/PL/DE/UK (hlavní řetězce, gettext `.po` v `locale/`), přístupnost a škálování, začátek dělení UI monolitu a zdroj **companion Android aplikace** pro HW testy v `companion/` (APK se zatím nesestavuje).

### Opravy a důvěra

- **Opravený frozen build**: PyInstaller collecty pro keyring/pyserial/pyusb/libusb/segno/cryptography (retro detekce, Odin přes serial a credential store už v release tiše neselžou) a CI smoke test sestavené aplikace (`ACID-Flash.exe --selftest`).
- Vlastní **ikona aplikace** a version info exe, pin závislostí.
- 1184 automatizovaných testů.

## Poznámky

- ACID FLASH záměrně neobsahuje žádné obcházení FRP, Activation Lock, MDM, Knox ani finance locků — pouze diagnostiku, sběr důkazů a oficiální/autorizované cesty. Flashování vyžaduje odemčený bootloader nebo oficiální cestu.
- Nové funkce zatím nejsou ověřené na fyzickém zařízení (iOS záloha, OBEX přenos, HW testy, scrcpy presety) a lokalizace pokrývá hlavní řetězce, ne celé UI — prosím testujte nejdřív na náhradním zařízení a hlaste problémy.
