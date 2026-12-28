# ACID FLASH v0.63.0

Windows desktopový servisní nástroj pro diagnostiku, správu, zálohování a firmware práci s Android zařízeními přes ADB/Fastboot, sekundárně iOS diagnostika. Open source pod licencí **GPL-3.0-only**. Externí nástroje jsou přibalené — žádné samostatné stahování není potřeba.

## Ke stažení

- **ACID-FLASH-Setup-0.63.0-x64.exe** — instalátor pro Windows x64 (Inno Setup), externí nástroje součástí
- **ACID-FLASH-Portable-0.63.0-x64.zip** — portable build bez instalace, externí nástroje součástí
- **SHA256SUMS.txt** — SHA-256 kontrolní součty obou souborů

Binárky zatím nejsou podepsané, takže Windows SmartScreen může při prvním spuštění varovat. Před spuštěním si ověřte kontrolní součet.

## Co je nového

### Nová větev Retro telefony

- Nová stránka **Retro telefony** pro klasické tlačítkové telefony (Nokia, Sony Ericsson, Motorola, Samsung, Siemens, LG a MTK/Spreadtrum feature phones) s pěti záložkami: Modely, Tajné kódy, Detekce a správa, Obsah, Firmware a servis. **Všechny katalogy jsou přibalené offline** — fungují bez internetu; online zůstávají jen samotná stažení přes odkazy z katalogů.
- **Offline databáze 1 349 modelů** (Nokia 269, Samsung 238, Sony Ericsson 138, Motorola 126 a další): platforma, displej, Java MIDP/CLDC, konektor a kabel, baterie, pásma, poslední verze firmware a formát/nástroj (kde je známá), rizika a externí odkazy, s vyhledáváním a detailem modelu.
- **250 tajných a servisních kódů** podle značky a platformy s úrovní rizika 0–4, policy a varováním u rizikových kódů a factory resetů. Kódy se nikdy automaticky nevytočí.
- **Detekce a AT správa**: identifikace podle USB VID/PID (včetně USB-serial kabelů), výpis COM portů, AT identifikace s maskovaným IMEI, doporučení kabelu a ovladače podle platformy, správa kontaktů a SMS přes AT příkazy s exportem vCard/CSV. Gammu se detekuje a spouští jako externí subprocess, pokud je nainstalované.
- **Offline katalogy**: 32 servisních nástrojů, 8 zdrojů firmware, 22 kabelů a ovladačů, 16 custom úprav a zdroje obsahu (Java ME a Symbian hry a aplikace s filtrem podle rozlišení a MIDP a varováním na SMS malware). Proprietární nástroje (Phoenix, SETool, JAF, RSD Lite apod.) se nepřibalují — jen katalog a odkaz.
- **9 firmware průvodců** krok za krokem podle platformy (Nokia BB5/DCT3/DCT4, Sony Ericsson A1/A2, Samsung SGH, Motorola P2K, Siemens x65, MTK, Spreadtrum) s varováními (záloha GDFS/fullflash/CRT, ověření RM/CID/CDA, zákaz downgrade u BB5, finalizace u Sony Ericssonu). Firmware se automaticky neflashuje.
- **Kontrola stažených souborů**: úplnost sad Sony Ericsson MAIN/FS/CDA a Nokia MCU/PPM/CNT včetně shody RM, JAR manifest a oprávnění, SHA-256. Generátory témat Nokia `.nth` a Sony Ericsson `.thm`, tapet, JAD souborů a zvonění RTTTL/MIDI.
- **Offline grafika vlastní kresbou** (Pillow, žádné cizí fotky): 13 obrázků telefonů zobrazených u detailu modelu, **10 grafických postupů tlačítek** pro vstup do servisních, reset a boot režimů (animované GIF s krokováním, např. Sony Ericsson `>*<<*<*`, Nokia hard formát, Motorola bootloader), 8 schémat kabelů a konektorů (Pop-Port, FastPort, DKU-2 vs. CA-42 a další) a ikony platforem.
- 1167 automatizovaných testů.

## Poznámky

- **Zámky u retro telefonů**: aplikace obsahuje jen servisní kódy, resety vlastního zařízení a šablony pro zadání oficiálního odblokovacího kódu operátora. Žádné SIM unlock kalkulačky, generátory master kódů ani změny IMEI — policy v katalogu to strojově vynucuje a hlídá test.
- ACID FLASH záměrně neobsahuje žádné obcházení FRP, Activation Lock, MDM, Knox ani finance locků — pouze diagnostiku, sběr důkazů a oficiální/autorizované cesty. Flashování vyžaduje odemčený bootloader nebo oficiální cestu.
- Retro větev zatím není ověřená na fyzických retro telefonech — prosím testujte nejdřív na náhradním zařízení a hlaste problémy.
