# Boot animace

Nová větev ACID FLASH pro vlastní boot animace. Uživatel si vybere
z hotových defaultních animací přibalených v aplikaci, nebo nahraje
vlastní soubor v jakémkoli formátu (obrázek, GIF, animovaný
WebP/APNG, video) – aplikace sama vytvoří ideální animaci podle
zařízení a nahraje ji do telefonu.

## Jak aplikace rozhoduje

Po rozpoznání zařízení (rozlišení displeje z `wm size`, RAM, SoC,
výrobce/model, cesta a formát původní animace, root správce) aplikace
sama zvolí parametry tak, aby animace byla v nejlepší kvalitě a
nesekala se:

- šablony a defaultní animace se vykreslují na malém centrovaném
  plátně (480–720 px podle výkonnostní třídy), vlastní média na
  plném rozlišení capnutém podle třídy (šířka 720/1080/1440);
- 30 fps (24 u slabých zařízení) – 60 fps se záměrně nepoužívá,
  dekódování během bootu ho nestíhá a animace se trhá;
- krátké intro (část `c`, dohraje vždy) + bezešvá smyčka (`p 0`);
- paletové PNG se společnou paletou (128/256 barev), supersampling
  2× + LANCZOS, `desc.txt` s LF, ZIP bez komprese (STORED) – jinak
  přehrávač ukáže černou obrazovku.

Kvalitu lze volitelně přepnout (auto / quality / balanced / small),
výchozí automatika je ideální pro zařízení.

## Defaultní animace

V `src/core/data/boot_animations/` je 25 hotových animací
(logo ACID FLASH, pulzující kruh, spinner, gradient, částice, vlna,
progress, minimalistický bod, ripple, neon mřížka, ekvalizér, orbit,
Matrix rain s padajícími znaky v několika vrstvách hloubky,
obrácený pentagram obkreslovaný světelnou stopou, temný sigil
s kozlí hlavou a svícemi, ninja vrhající řetěz s harpunou
„GET OVER HERE!“, minimalistické bílé jablko na černém pozadí
a osm animací inspirovaných konzolemi: Xbox se zelenou září,
Xbox 360 s tekutým kruhem na světlém pozadí, minimalistický
Xbox One, barevné logo PlayStation 1, modré věže PlayStation 2,
stříbrná vlna PlayStation 3 a minimalistická loga PlayStation 4
a PlayStation 5 s tvary △○×□).
Všechny jsou kreslené vlastními tvary v Pillow – žádné převzaté
obrázky, loga ani herní/konzolové assety; jablko i konzolové
animace jsou neoficiální animace ve stylu/inspirované konzolemi,
ne oficiální assety Apple, Microsoftu ani Sony
jako validované `bootanimation.zip` (720×720, 30 fps) s animovanými
náhledy a manifestem (hash, velikosti). Generuje je opakovatelný
`scripts/build_boot_animations.py`. Vybranou animaci aplikace sama
přizpůsobí zařízení (přeškálování + nové zabalení), pokud se
rozlišení/fps liší.

## Vlastní soubor

- Obrázek (PNG/JPG/WebP/BMP): jemný Ken Burns + fade intro +
  pulzující statická smyčka.
- GIF / animovaný WebP / APNG: převzorkování na cílové fps,
  ořez/přizpůsobení displeji, loopující zdroj = jeden cyklus jako
  smyčka, jinak intro max ~4 s + pulz posledního snímku.
- Video (MP4/MOV/WebM/AVI/MKV…): přes ffmpeg. ffmpeg se
  nepřibaluje (LGPL shared build má ~85 MB); aplikace ho při prvním
  videu po potvrzení stáhne z oficiálního zdroje
  (FFmpeg-Builds, LGPL-3.0), ověří SHA-256 proti `checksums.sha256`
  a uloží do `%LOCALAPPDATA%\ACIDFlash\ffmpeg`. Systémový ffmpeg
  v PATH se použije přednostně. Vše ostatní funguje offline.
- Volitelný zvuk `audio.wav` – podpora v přehrávačích je nejednotná.

## Instalace do telefonu

Přednostně systemless přes Magisk/KernelSU/APatch modul
`acid_flash_bootanim`: původní soubor se nepřepisuje, před instalací
se zálohuje (soubor + metadata: cesta, SHA-256, práva, SELinux
kontext, desc.txt) a obnova je odebrání modulu. Aplikace detekuje
skutečnou cestu původní animace podle priority
`/apex/com.android.bootanimation/etc/` > `/product/media/` >
`/my_product/media/` > `/oem/media/` > `/system/media/` (vč.
`bootanimation-dark.zip`).

- OEM cesty mimo overlay (`/my_product`, `/prism`, `/optics`, `/oem`,
  `/apex`): volitelný bind-mount režim – modul s `post-fs-data.sh`
  bind-mountne animaci na cílovou cestu. Nemusí fungovat na všech
  OEM (SELinux, načasování vůči startu bootanimation).
- Přímý zápis do oddílu je jen expertní režim: potvrzení + opsané
  `ZAPSAT`, ověření zapisovatelnosti (mount, verity, dynamické
  oddíly), povinná záloha, ověření hashe, rollback při selhání.
  Může rozbít OTA i verified boot.
- Xiaomi bez rootu: export `.mtz` pro Témata (experimentální).
- Po restartu lze ověřit `sys.boot_completed`, hash na cílové cestě
  a logcat řádky BootAnimation.

## Samsung QMG – poctivý stav

Samsung stock ZIP ignoruje a používá proprietární
`bootsamsung.qmg` + `bootsamsungloop.qmg`. Komprese Qmage není
veřejně zdokumentovaná, takže aplikace QMG soubory **negeneruje** a
netvrdí opak. Nabízí export PNG sekvence pro Samsung Theme Designer
a expertní instalaci hotových QMG souborů od uživatele modulem
(potvrzení + opsané `QMG`, záloha obou originálů, výrazné varování:
neověřeno na reálném zařízení, chybějící loop může způsobit
bootloop).

## Knihovna

Uživatelské animace se ukládají do
`%APPDATA%\ACIDFlash\bootanim-library` (zip + náhled + metadata),
lze je importovat (validovaný bootanimation.zip / vlastní soubor /
defaultní animace adaptovaná na zařízení) a exportovat
(zip / Magisk modul / .mtz). Defaultní animace jsou v knihovně jen
pro čtení.

## Závislosti

Pillow (HPND licence) je v `requirements.txt` a balí se do Windows
buildu; font je jen Pillow vestavěný, žádný externí soubor. CI
ověřuje přítomnost `src/core/data/boot_animations/` v dist.
