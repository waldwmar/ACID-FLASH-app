# Root ekosystém, GApps a další recovery

Nové záložky ve stejném stylu jako TWRP/Magisk/OrangeFox: verze a přímé
odkazy ke stažení z oficiálních zdrojů, moduly/doplňky, nastavení, offline
české návody a automatizovaná instalace s pojistkami. Offline katalog je
v `src/core/data/tool_catalog.json` (nástroje) a
`src/core/data/recovery_catalog.json` (recovery), logika v
`src/core/tool_center.py` a `src/core/recovery_center.py`, UI v
`src/ui/tool_pages.py` a `src/ui/recovery_pages.py`.

## Balíček 1: Root ekosystém

- **KernelSU** a **APatch** (sekce Firmware & boot): verze z oficiálních
  GitHub releases se stažením z aplikace (jen oficiální hosté, SHA-256 pokud
  je známý), rozpoznání kernelu zařízení (GKI vs non-GKI, KMI z `uname -r`)
  a doporučení LKM/AnyKernel3, katalog modulů, instalace modulu ZIP přes ADB
  (`ksud module install` / `apd module install`) po potvrzení, seznam modulů
  v telefonu, zapnutí/vypnutí a odebrání modulu, plán automatizované
  instalace s pojistkami (stock boot, codename/slot, opsané potvrzení ve
  flash průvodci Bootloader & Root).
- **LSPosed**: verze, online katalog modulů z modules.lsposed.org, instalace
  APK modulů, stav závislostí (Zygisk Next / LSPosed v modulech), české
  návody včetně scope a rozdílu Zygisk vs Riru. Scope se nastavuje jen
  v LSPosed Manageru.
- **Shizuku** (sekce Android): verze, spuštění služby přes ADB jedním
  kliknutím (startovací skript), stav služby, seznam aplikací, katalog
  aplikací využívajících Shizuku (aShell You, App Ops, Canta, Ice Box).

## Balíček 2: Google služby a aplikace bez Google

- **GApps**: katalog NikGapps/MindTheGapps/LiteGapps/FlameGApps s variantami,
  doporučení podle verze Androidu, ABI a volného místa v `/system`,
  automatizovaná instalace přes recovery sideload s opsaným potvrzením
  SIDELOAD a kontrolou stavu zařízení. Google aplikace jsou proprietární:
  aplikace je nepřibaluje, jen odkazuje a na potvrzení stahuje z oficiálních
  zdrojů balíčků.
- **microG a obchody**: microG (GmsCore, FakeStore, DroidGuard), F-Droid,
  Aurora Store, Obtainium – verze, odkazy, návody včetně signature spoofingu
  a jeho rizik.
- **Zálohy a soukromí**: Neo Backup, NetGuard/AFWall+, Swift Backup jen
  odkazem, plán zálohy před flashem a **diagnostika Play Integrity/Widevine
  jen pro čtení** (verified boot, fingerprint, Widevine) s vysvětlením.
  Žádné Play Integrity Fix moduly ani obcházení atestace aplikace neobsahuje.

## Balíček 3: Další recovery, OEM nástroje, kritické oddíly

- **SHRP**, **PitchBlack**, **LineageOS Recovery** v recovery centeru stejně
  jako TWRP/OrangeFox: verze pro codename z oficiálních stránek, doplňky,
  nastavení, české návody, automatizovaná instalace (dočasný boot bez
  zápisu / trvalý flash po opsaném potvrzení FLASH, kontrola codename,
  slotu a odemčeného bootloaderu).
- **OEM flash nástroje**: Heimdall (open source, detekce instalace), Pixel
  factory image průvodce (ověření ZIPu a plán; flash-all skript se nikdy
  nespouští), katalog MiFlash/SP Flash Tool/Odin s návody – proprietární
  nástroje se nepřibalují.
- **Kritické oddíly**: záloha vlastních EFS/modemst1+2/fsg/fsc/persist/
  modem/nvram a dalších oddílů z allowlistu přes root `dd`, přenos do PC,
  SHA-256 manifest (oddíl, serial, codename) vedle image. Obnova vyžaduje
  opsané potvrzení OBNOVIT, shodu hashe i identity zařízení s manifestem;
  cizí zálohu aplikace odmítne.
- **Doplňky a mody**: katalog odkazů na custom kernely, GCam porty a
  configy, audio moduly, boot logo/splash, fonty/emoji a thermal/charging
  configy s varováními.

## Pojistky a legálnost

- Stahování jen z oficiálních hostů uvedených v katalogu, přes HTTPS,
  s ověřením SHA-256, pokud je známý.
- Proprietární balíčky (GApps, MiFlash, SP Flash Tool, Odin, Swift Backup,
  ViPER4Android) se nepřibalují do aplikace ani repozitáře.
- Flash/sideload/obnova oddílu nikdy bez výslovného potvrzení a kontrol
  zařízení; skripty z balíčků se nespouštějí.
- Bez fyzického zařízení neověřeno: skutečné stažení buildů pro konkrétní
  modely, flash recovery, instalace modulů, spuštění Shizuku, sideload
  GApps a záloha/obnova kritických oddílů na reálném telefonu.
