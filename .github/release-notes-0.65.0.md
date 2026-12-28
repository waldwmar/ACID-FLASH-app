# ACID FLASH v0.65.0

Windows desktopový servisní nástroj pro diagnostiku, správu, zálohování a firmware práci s Android zařízeními přes ADB/Fastboot, sekundárně iOS diagnostika. Open source pod licencí **GPL-3.0-only**. Externí nástroje jsou přibalené — žádné samostatné stahování není potřeba.

## Ke stažení

- **ACID-FLASH-Setup-0.65.0-x64.exe** — instalátor pro Windows x64 (Inno Setup), externí nástroje součástí
- **ACID-FLASH-Portable-0.65.0-x64.zip** — portable build bez instalace, externí nástroje součástí
- **SHA256SUMS.txt** — SHA-256 kontrolní součty obou souborů

Binárky zatím nejsou podepsané, takže Windows SmartScreen může při prvním spuštění varovat. Před spuštěním si ověřte kontrolní součet.

## Co je nového

### Nový vzhled aplikace

- Kompletní redesign podle schváleného návrhu: **Matrix rain pozadí** s volbou v Nastavení — animované, nehybná tapeta, nebo vypnuto. Animace běží s omezeným FPS jen na pozadí a nezdržuje práci.
- Písmo **JetBrains Mono** přibalené offline (SIL Open Font License 1.1), větší pro lepší čitelnost a škálovatelné v Nastavení.
- Nové **glitch logo** a ikona aplikace s RGB posunem.
- **Každá sekce má vlastní výraznou barvu** jasně odlišenou od pozadí (Domů tyrkysová, Vzdálené operace růžová, Android zelená, Firmware & boot modrá, Apple fialová, Nástroje oranžová, Retro žlutá, Workflow mint) a odstíny všech sekcí se **postupně plynule posouvají** společně — rychlost jde nastavit nebo změnu vypnout.
- Přehledná levá navigace celými názvy modulů, vyhledávání, stav připojeného telefonu nahoře a drobečková orientace na každé stránce.
- **Boot animace**: galerie s animovanými náhledy všech 25 přibalených animací v mřížce, výběr kliknutím.
- **Retro telefony**: přehlednější databáze — filtr roku, počet zobrazených modelů a řazení podle značky a modelu.

### Instalace APK bez potvrzení

- Fronta více APK/XAPK/APEX najednou (výběr souborů, schránka, stažení z URL se SHA-256), průběh a výsledek pro každý soubor, opakování neúspěšných a historie instalací.
- Volby `-r/-d/-g/-t` a cílový Android uživatel i pro split sady, volitelná session instalace, APEX.
- Lidské překlady chyb `INSTALL_FAILED_*` s návrhem řešení a diagnostika „Proč vyskakuje potvrzení?“ podle značky (Xiaomi Instalace přes USB, ColorOS, Samsung Auto Blocker, Huawei, vivo, Play Protect) včetně jednorázového nastavení, aby příště potvrzení nebylo potřeba. Play Protect ani dialogy výrobce se neobcházejí.

### Firemní správa

- Nová stránka **Firemní správa**: detekce Device Ownera a pracovního profilu, účtů, Samsung Knox a zero-touch příznaků (jen čtení).
- Vytvoření pracovního profilu přes ADB bez vymazání telefonu, nastavení Device Ownera s kontrolou předpokladů a opsaným potvrzením (typicky po továrním resetu), řízený tovární reset s varováním na zálohu a FRP, odebrání pracovního profilu a přehled politik.
- Žádné obcházení MDM/Knox zámků cizích zařízení — jen nastavení správy na vlastním telefonu.

## Poznámky

- Nové funkce zatím nejsou ověřené na fyzickém zařízení; automatizované testy a Windows CI procházejí.
