# ACID FLASH v0.62.0

Windows desktopový servisní nástroj pro diagnostiku, správu, zálohování a firmware práci s Android zařízeními přes ADB/Fastboot, sekundárně iOS diagnostika. Open source pod licencí **GPL-3.0-only**. Externí nástroje jsou přibalené — žádné samostatné stahování není potřeba.

## Ke stažení

- **ACID-FLASH-Setup-0.62.0-x64.exe** — instalátor pro Windows x64 (Inno Setup), externí nástroje součástí
- **ACID-FLASH-Portable-0.62.0-x64.zip** — portable build bez instalace, externí nástroje součástí
- **SHA256SUMS.txt** — SHA-256 kontrolní součty obou souborů

Binárky zatím nejsou podepsané, takže Windows SmartScreen může při prvním spuštění varovat. Před spuštěním si ověřte kontrolní součet.

## Co je nového

### Nová větev Boot animace

- Aplikace sama vytvoří ideální boot animaci podle připojeného zařízení: rozlišení displeje, RAM/SoC výkonnostní třída, cesta a formát původní animace. Malé centrované plátno, 30 fps, krátké intro + bezešvá smyčka, paletové PNG a STORED ZIP — jednoduché, v co nejlepší kvalitě a bez sekání.
- **Galerie 25 hotových defaultních animací** přibalených přímo v aplikaci včetně animovaných náhledů: logo ACID FLASH, pulzující kruh, spinner, gradientní vlna, částice, vlna, progress bar, minimalistický bod, ripple kruhy, neonová mřížka, ekvalizér, orbitální body, **Matrix rain**, **pentagram**, **temný sigil** s kozlí hlavou, ninja s harpunou **„GET OVER HERE!“**, minimalistické jablko ve stylu Apple a osm animací inspirovaných konzolemi **Xbox, Xbox 360, Xbox One a PlayStation 1–5**. Vše je vlastní kresba — žádné originální assety; jablko i konzolové animace jsou neoficiální animace ve stylu / inspirované konzolemi, ne oficiální assety Apple, Microsoftu ani Sony. Vybranou animaci aplikace sama přizpůsobí zařízení.
- **Vlastní soubor v jakémkoli formátu**: obrázek, GIF, animovaný WebP/APNG i video (MP4/MOV/WebM/AVI/MKV). Aplikace z něj sama navrhne a vytvoří animaci. Video zpracovává ffmpeg — při prvním použití se po potvrzení stáhne z oficiálního LGPL zdroje s ověřením SHA-256; vše ostatní funguje plně offline.
- Náhled přehrávání přímo v UI, volitelný zvuk `audio.wav`, knihovna animací s importem/exportem (zip, Magisk modul, Xiaomi `.mtz`).
- **Instalace systemless přes Magisk/KernelSU/APatch modul** se zálohou původní animace (soubor i metadata); obnovení původního stavu = odebrání modulu. OEM bind-mount režim pro `/my_product` a podobné oddíly, přímý zápis jen expertně po ověření zapisovatelnosti (opsané potvrzení, rollback), ověření po restartu.
- Export pro Xiaomi jako `.mtz` bez rootu.
- **Samsung QMG aplikace negeneruje** (proprietární, nezdokumentovaná komprese) a netvrdí opak: nabízí PNG export pro Samsung Theme Designer a expertní instalaci hotových QMG souborů se zálohou a silným varováním.
- 1120 automatizovaných testů.

## Poznámky

- ACID FLASH záměrně neobsahuje žádné obcházení FRP, Activation Lock, MDM, Knox ani finance locků — pouze diagnostiku, sběr důkazů a oficiální/autorizované cesty. Flashování vyžaduje odemčený bootloader nebo oficiální cestu.
- Zatím neověřeno na fyzickém zařízení — prosím testujte nejdřív na náhradním zařízení a hlaste problémy.
