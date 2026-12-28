# Changelog

## Unreleased
- Záložka **Ke stažení** i first-run stahování nyní u každé položky přesně určí, kam se soubor nainstaluje/uloží: cílová složka aplikace (%LOCALAPPDATA%\ACIDFlash\drivers, data, tools, rom, gapps, retro, downloads), tlačítko **Stáhnout do aplikace** u přímých oficiálních odkazů na soubor (stažení rovnou do cílové složky, archiv se bezpečně rozbalí), u manuálních položek přesný český návod kam soubor po stažení zkopírovat/nainstalovat, tlačítko **Importovat stažený soubor…** (aplikace vybraný soubor sama zkopíruje/rozbalí na správné místo podle typu položky) a **Otevřít cílovou složku**. Dialog prvního spuštění u každé položky ukazuje, kam se uloží.
- Matrix rain vrácen na původní zelenou (modro-fialový déšť zrušen) a rozhraní je průhlednější: téměř černé skleněné panely s lehkým zeleným nádechem, širší mezery mezi panely a slabé zelené znaky deště v okrajích obsahu, takže déšť prosvítá a text zůstává bílý a čitelný (Tkinter neumí alfa průhlednost widgetů).
- Nová záložka **Ke stažení** (sekce Nástroje): přímé oficiální odkazy na vše, co se nestahuje automaticky – proprietární ovladače a nástroje výrobců, OEM a licencované servisní nástroje, databáze jen k odkazu (GSMArena, upstream zdroje offline snapshotů), ROM a recovery podle přesného zařízení, GApps a služby, retro firmware/nástroje/kabely/mody a ostatní externí aplikace a služby. Kategorie Ovladače / Databáze / Nástroje / ROM a recovery / GApps a služby / Retro / Ostatní, hledání, detail s popisem, důvodem ručního stažení, licencí a velikostí, otevření odkazu v prohlížeči a kopírování; u položek bez oficiálního veřejného zdroje poctivá poznámka místo odkazu. Tlačítko Stáhnout vše automatické otevře first-run dialog.
- Nové barevné schéma podle Tomášova návrhu: černé pozadí s modro-fialovým Matrix rain, zaoblené karty s plným barevným záhlavím a okrajem a černým tělem, pevné barvy sekcí (Domů fialová, Vzdálené operace žlutá, Android modrá, Firmware & Boot růžová/magenta, Apple červená, Nástroje a Retro zelená, Workflow fialová), levá navigace s glitch logem, barevnými pruhy sekcí a tečkami u položek, horní lišta s drobečkovou navigací, hledáním funkce a modrou pilulkou připojeného zařízení, mřížka barevných karet sekcí na Přehledu. Záložky, tlačítka, posuvníky a ttk styly v barvě aktivní sekce; písmo JetBrains Mono a průhlednost/Matrix rain zachovány, střídání barev zůstává odstraněné.
- Opravy po testu na Windows: průhlednější skleněné rozhraní (téměř černé panely, jasnější a hustší Matrix rain prosvítající kolem panelů i v mezerách, odstraněno neprůhledné tělo přes celé okno); větší a lépe umístěné tlačítko OBNOVIT v hlavičce; vráceno písmo JetBrains Mono (registrace bez FR_PRIVATE + WM_FONTCHANGE a pojmenovaná písma Tk, takže ho Windows/Tk skutečně najdou a platí všude).
- Oprava USB připojení telefonu (opakovaný popup povolení ladění USB a následné odpojení): příčinou bylo střídání více adb binárek (přibalená/spravovaná/SDK/scrcpy), kdy každá jiná verze zabíjela adb server a nový server znovu žádal RSA autorizaci, plus nestabilní prostředí klíče (HOME/ANDROID_SDK_HOME). Nyní jedna kanonická adb binárka pro celou aplikaci vč. scrcpy (env ADB), stabilní klíč v %USERPROFILE%\.android, žádné kill-server v běžném obnovení, debounce obnovování, čekání na autorizaci s českým návodem, automatické opakování po 3 s a grace perioda, kdy zařízení při krátkém výpadku ze seznamu nezmizí.
- Automatická aktualizace aplikace: při spuštění (nastavitelné v Nastavení, výchozí zapnuto) kontrola nejnovějšího GitHub Release z kterékoli nainstalované verze, nabídka aktualizace, stažení instalátoru, ověření SHA-256 podle SHA256SUMS.txt a spuštění instalátoru po potvrzení; v Nastavení tlačítko Zkontrolovat aktualizace teď. Běžící exe se tiše nepřepisuje.
- Opravy UI po testu na Windows: výrazné široké posuvníky v barvě sekce (navigace modulů, obsah stránky svisle i vodorovně, stromy a texty), ovládání tažením i kolečkem myši kdekoli v obsahu (Shift+kolečko vodorovně); záložky uvnitř stránek s celými názvy, jasně odlišenou aktivní záložkou a zalomením do více řad místo ořezávání; odstraněno střídání/posouvání odstínů barev sekcí (barvy pevné, přepínač v hlavičce i nastavení pryč, Matrix rain volba zůstává).
- Po instalaci/prvním spuštění aplikace sama nabídne stažení všech dodatečných souborů a databází (externí nástroje, ffmpeg, databáze telefonů a katalogy, balíčky ovladačů, Android cmdline-tools) s přehledem chybějících položek a velikostmi, tlačítkem Stáhnout vše, průběhem, přerušením a přeskočením; stahuje se jen z oficiálních zdrojů s ověřením SHA-256, kde je známý, ovladače se jen stáhnou (instalace dál v záložce ovladačů). V Nastavení nové tlačítko Zkontrolovat a stáhnout vše. Opraveno i ukládání nastavení pozadí a velikosti písma.
- Vrácen jednotný průvodce všemi záložkami z v0.66.0 (tlačítka Návod CZ / Verze a odkazy / Automatizace v hlavičce každé záložky, `guide_center`, `guide_catalog.json`, `guide_pages`, `GUIDE_CENTER.md`) na původní stav před touto změnou. Ostatní funkce zůstávají beze změny.

## 0.68.0
- Propojení PC↔telefon rozšířeno na plnou kompatibilitu s mobilní aplikací (protokol 2 v `src/core/mobile_pairing.py`): obousměrný přenos souborů (nabídka z PC / příjem z telefonu), APK fronta z PC se stažením do telefonu a hlášením výsledku instalace, seznam záloh na PC a jejich stažení do telefonu pro obnovu, sdílená historie operací a přenosů, zrušení operace z telefonu, callback pro požadavky z telefonu (záloha/instalace/debloat/reboot) do desktop UI a ochrana před path traversal. Citlivé operace z desktopu dál čekají na potvrzení na telefonu; žádné obcházení zámků účtů/FRP.
- Párovací server pro Android aplikaci ACID FLASH APK (`src/core/mobile_pairing.py`): QR párování s tokenem v místní síti, registrace telefonu, stav operací, potvrzení citlivých operací na telefonu a příjem zálohovacích balíčků z telefonu. Mobilní aplikace žije v repozitáři waldwmar/ACID-FLASH-apk.

## 0.67.0
- Zálohování telefonu bez rootu maximalizováno: nová podzáložka Bez rootu s maticí možností pro konkrétní zařízení (detekce root/Shizuku/Seedvault/companion), záloha všeho možného jedním kliknutím (kontakty, SMS, hovory, nastavení, účty, APK bez dat, soubory), spuštění Shizuku přes ADB, stav Auto Backup/Seedvault přes bmgr, pokus o data aplikace přes adb backup s poctivým vysvětlením limitů a stažení exportu companion aplikace přes USB. Companion aplikace rozšířena o zálohovací exporty v telefonu (kontakty vCard, SMS/hovory JSON, seznam aplikací, ZIP) a stažení přes Wi-Fi; přidán AndroidManifest s oprávněními. Šifrování všech balíčků a exportů je volitelné a výchozí vypnuté, nešifrovaná záloha je plnohodnotná volba jen s krátkým varováním. Soukromá data aplikací bez rootu nejdou (sandbox) – návod CZ popisuje nejlepší alternativy a přenos do jiného telefonu bez rootu.
- Nová záložka **Zálohování telefonu** (68. modul, sekce ANDROID): celková záloha jedním kliknutím s výběrem částí, kontakty do vCard/CSV, SMS a hovory do CSV/JSON, nastavení celého telefonu a přehled účtů jen pro čtení, aplikace se všemi daty (APK vč. splitů + s rootem data z /data/data a /data/user_de, obnova do jiného telefonu s vlastníkem a SELinux kontextem, kontrola kompatibility), přírůstková záloha souborů (fotky/hudba/videa) s SHA-256 indexem, záloha všech Wi-Fi hesel s rootem z WifiConfigStore.xml s volbou šifrovaného i nešifrovaného exportu (výchozí nešifrovaný s varováním) a QR návodem bez rootu, návody pro správce hesel a authenticator s uložením vlastního exportu do balíčku. Přenosový balíček s manifestem a hashi; šifrování celkové zálohy, Wi-Fi exportu i exportu hesel/authenticatoru je volitelné a výchozí vypnuté (scrypt + AES-256-GCM), nešifrovaná záloha je plnohodnotná volba jen s krátkým varováním, historie a plán záloh, offline české návody vč. limitů Androidu (sandbox, scoped storage, allowBackup, tokeny účtů). Podrobnosti v `docs/PHONE_BACKUP.md`; bez HW neověřeno.

## 0.66.0
- Jednotný průvodce všemi záložkami: každá z 67 záložek má v hlavičce tlačítka Návod CZ / Verze a odkazy / Automatizace a průvodce s podzáložkami Návod CZ (postup krok za krokem, pojmy, řešení problémů, vše česky a offline), Verze a odkazy (přímé odkazy na oficiální zdroje), Moduly a katalog, Nastavení a Automatizace – stejný styl jako TWRP/Magisk/OrangeFox. Offline katalog `src/core/data/guide_catalog.json`, logika `src/core/guide_center.py`, UI `src/ui/guide_pages.py`, export návodu do textu; test hlídá, že žádná záložka nemá chybějící návod. Podrobnosti v `docs/GUIDE_CENTER.md`.
- Tři balíčky nových záložek ve stylu TWRP/Magisk/OrangeFox (verze a přímé odkazy z oficiálních zdrojů, moduly/doplňky, nastavení, offline české návody, automatizovaná instalace s pojistkami): (1) Root ekosystém – KernelSU a APatch (GitHub releases, rozpoznání kernelu GKI/KMI, moduly přes ksud/apd, plán instalace), LSPosed s online katalogem modulů a stavem závislostí, Shizuku se spuštěním přes ADB jedním kliknutím a katalogem aplikací; (2) Google služby – GApps katalog NikGapps/MindTheGapps/LiteGapps/FlameGApps s doporučením podle Androidu/ABI/místa a sideload instalací (proprietární, jen odkazy/stahování z oficiálních zdrojů), microG + F-Droid/Aurora/Obtainium, Zálohy a soukromí (Neo Backup, NetGuard/AFWall) a diagnostika Play Integrity/Widevine jen pro čtení bez fix modulů; (3) další recovery SHRP/PitchBlack/LineageOS Recovery v recovery centeru, OEM flash nástroje (Heimdall, Pixel factory průvodce bez spouštění flash-all, MiFlash/SP Flash katalog), Kritické oddíly (záloha/obnova vlastních EFS/modemst/persist/modem s SHA-256 manifestem a odmítnutím cizí zálohy) a katalog Doplňky a mody (custom kernely, GCam, audio, boot logo, fonty). Offline katalog v `src/core/data/tool_catalog.json`, podrobnosti v `docs/ROOT_GAPPS_RECOVERY.md`; bez HW neověřeno.
- TWRP, Magisk a nová záložka OrangeFox (sekce Firmware & boot) s jednotnou strukturou: verze a přímé odkazy ke stažení z oficiálních zdrojů (twrp.me/dl.twrp.me, GitHub releases Magisku, orangefox.download) s rozpoznáním zařízení a codename, online seznam buildů pro model a stažením z aplikace (jen oficiální hosté, ověření SHA-256 pokud je známý); katalog Magisk modulů z Alt Repa se stažením a instalací ZIPu přes ADB, doplňky a témata TWRP/OrangeFox; nastavení (Magisk Zygisk/DenyList/SuList přes magisk --sqlite a --denylist, čtení/záloha .twrps a .fox_settings); offline české návody a vysvětlivky (instalace, aktualizace, záloha/obnova, sideload, řešení problémů, pojmy oddíly/A/B sloty/vbmeta/šifrování); automatizovaná instalace recovery s pojistkami (kontrola codename/slotu/odemčeného bootloaderu, dočasný boot bez zápisu, trvalý flash jen po opsaném potvrzení FLASH). Offline katalog v `src/core/data/recovery_catalog.json`, podrobnosti v `docs/TWRP_MAGISK_ORANGEFOX.md`; bez HW neověřeno.

## 0.65.0
- Kompletní redesign rozhraní podle schváleného návrhu: Matrix rain pozadí s volbou animované / nehybná tapeta / vypnuto (omezené FPS, jen pozadí), písmo JetBrains Mono přibalené offline (SIL OFL 1.1, `assets/fonts/`), větší a škálovatelné v Nastavení, nové glitch logo a ikona aplikace, každá sekce ve vlastní výrazné barvě jasně odlišené od pozadí (Domů tyrkysová, Vzdálené růžová, Android zelená, Firmware modrá, Apple fialová, Nástroje oranžová, Retro žlutá, Workflow mint) a odstíny všech sekcí se postupně plynule posouvají společně (nastavitelná rychlost, lze vypnout); přehledná levá navigace celými názvy, vyhledávání, stav telefonu nahoře a drobečková orientace na každé stránce. Centrální téma v `src/ui/theme.py`.
- Boot animace: galerie s animovanými náhledy všech 25 přibalených animací v mřížce (výběr kliknutím, zvýraznění vybrané), opravené chybějící náhledy. Retro telefony: přehlednější databáze – filtr roku, počet zobrazených modelů a řazení podle značky a modelu.
- Firemní správa (MDM/Device Owner/pracovní profil): nová stránka Firemní správa – detekce Device Ownera/Profile Ownera, uživatelů a pracovních profilů, účtů, Knox a zero-touch příznaků (jen čtení), průvodce Device Owner vs. pracovní profil/zero-touch/Knox, vytvoření pracovního profilu přes ADB s Profile Ownerem bez vymazání, nastavení Device Ownera přes dpm set-device-owner s kontrolou předpokladů a opsaným potvrzením (typicky po továrním resetu), řízený tovární reset s varováním na FRP a zálohu, odebrání pracovního profilu, přehled politik a tiché instalace přes správce. Žádné obcházení MDM/Knox zámků cizích zařízení. Podrobnosti v `docs/ENTERPRISE_MANAGEMENT.md`; bez HW neověřeno.
- APK instalace bez potvrzení: fronta více APK/XAPK/APEX (výběr, schránka, drag&drop při tkinterdnd2, stažení z URL se SHA-256), průběh/výsledek pro každý soubor, opakování neúspěšných a historie; volby -r/-d/-g/-t a Android user i pro split sady, volitelná session instalace install-create/write/commit; lidské překlady chyb INSTALL_FAILED_* s řešením; diagnostika potvrzení podle značky (Xiaomi Instalace přes USB, ColorOS, Samsung Auto Blocker, Huawei, vivo, Play Protect, Device Owner) a přehled legitimních cest bez potvrzení (ADB/Wireless ADB/Device Owner/Shizuku/root). Play Protect ani dialogy výrobce se neobcházejí. Bez HW neověřeno.

## 0.64.0
- Balíček 1 – Důvěra, bezpečnost a workflow: PyInstaller collecty pro keyring/pyserial/pyusb/libusb/segno, ikona vlastní kresbou + version info exe, pin závislostí, `--help/--version/--selftest/--cli/--mcp` režimy a CI smoke test sestavené aplikace; nová stránka Servisní workflow (Připojeno / Co dál?, kontrola aktualizací, bezpečnostní semafor, Undo centrum, průvodce připojením, vysvětlení chyb, servisní protokol HTML/PDF, diagnostický balíček, QR štítky, globální vyhledávání, historie zařízení s hashovaným otiskem).
- Balíček 2 – Diagnostika, zálohy a dotáhnutí katalogů: nová stránka Diagnostika a zálohy (HW testy, migrace, TWRP plán, IMEI screening s maskováním, panic analyzátor, scrcpy presety, EU opravitelnost, PDU SMS), core pro graf baterie, audit oprávnění, adware příznaky, iOS zálohu/IPSW, retro OBEX/Gammu, update tracker; read-only MCP server a CLI s JSON výstupem.
- Balíček 3 – Automatizace, simulátor a komunita: nová stránka Automatizace a komunita (simulace flashe + obnovovací plán, expert na závady, simulátor, postupy, datové balíčky bez kódu, servisní USB, lokalizace EN/SK/PL/DE/UK), recepty/záznamník, přístupnost, podepsané pluginy (Ed25519), týmový režim s audit logem, začátek dělení UI monolitu (`src/ui/workflow_pages.py`), zdroj companion Android aplikace (APK se nesestavuje). Podrobnosti v `docs/WORKFLOW_PACKAGES.md`; bez HW neověřeno.

## 0.63.0
- Retro telefony – offline grafika vlastní kresbou (Pillow, žádné cizí fotky): 13 obrázků telefonů podle značky/platformy/tvaru u detailu modelu, 10 animovaných grafických postupů tlačítek (SE servisní menu a stav zámků, Nokia hard formát a *#7370#, Motorola bootloader, MTK/Spreadtrum boot, Samsung full reset s varováním, Siemens *#9999#, LG servisní menu) s přehráváním a krokováním v záložce Tajné kódy, 8 schémat kabelů/konektorů (Pop-Port, FastPort, DKU-2 vs. CA-42, DCA-510, mini-USB P2K, připojení telefon–kabel–PC, stupnice rizika, časová osa 1999–2012) a 6 ikon platforem v záložkách Detekce a Firmware; přibaleno v `src/core/data/retro_graphics/` s manifestem a hashi, generuje `scripts/build_retro_graphics.py`, API `src/core/retro_graphics.py`. Postupy negenerují odblokovací kódy (policy při načtení).
- Nová větev **Retro telefony** (stránka v navigaci, skupina RETRO) pro klasické telefony Nokia/Sony Ericsson/Motorola/Samsung/Siemens/LG a platformy MTK/Spreadtrum, ve třech balíčcích. **Balíček 1 – offline katalogy:** přibalená databáze retro modelů (platforma, displej, Java, konektor, firmware formát/nástroj, rizika, odkazy) s vyhledáváním a detailem, tajné/servisní kódy s filtrem značky a maximálního rizika, zobrazením rizika a policy a varováním u rizika 3+ a factory resetu; policy brána při načtení zahodí kódy, které by generovaly odblokovací kód nebo obcházely zámek, kódy se nikdy automaticky nevytočí. **Balíček 2 – detekce, správa a obsah:** identifikace USB VID:PID (vč. USB-serial kabelů), výpis COM portů, AT správa přes pyserial (identifikace s maskovaným IMEI, baterie, signál, kontakty, SMS; odeslání SMS a přidání kontaktu jen po potvrzení), doporučení kabelu/ovladače podle platformy, detekce Gammu; katalog zdrojů her/aplikací, kontrola JAR a firmware sad (Sony Ericsson MAIN/FS/CDA, Nokia MCU/PPM/CNT + RM), generátory JAD a témat Nokia `.nth` / Sony Ericsson `.thm`. **Balíček 3 – firmware a servis:** průvodci podle platformy, katalog servisních nástrojů, zdroje firmware, kabely/ovladače, custom úpravy a vysvětlení jiného OS (co na uzavřených platformách reálně jde a nejde); firmware se automaticky neflashuje a proprietární nástroje se nepřibalují. Vše offline z přibalených katalogů (`src/core/data/retro_*`), odkazy se otevírají až po kliknutí. Podrobnosti v `docs/RETRO_PHONES.md`; bez fyzických retro telefonů zatím neověřeno na hardwaru.

## 0.62.0
- Nová větev **Boot animace**: aplikace sama vytvoří ideální boot animaci podle zařízení (rozlišení, RAM/SoC výkonnostní třída, cesta a formát původní animace; malé centrované plátno, 30 fps, intro + bezešvá smyčka, paletové PNG, STORED ZIP). Uživatel si vybere z 25 hotových defaultních animací (vč. Matrix rain, pentagramu, temného sigilu s kozlí hlavou, ninji s harpunou „GET OVER HERE!“, minimalistického jablka ve stylu Apple a osmi animací inspirovaných konzolemi Xbox, Xbox 360, Xbox One a PlayStation 1–5 – vše vlastní kresba v Pillow, žádné originální assety; jablko i konzolové animace jsou neoficiální animace ve stylu/inspirované konzolemi, ne oficiální assety Apple, Microsoftu ani Sony) přibalených v aplikaci (`src/core/data/boot_animations/`, vč. animovaných náhledů a manifestu; generuje `scripts/build_boot_animations.py`) – aplikace vybranou sama přizpůsobí zařízení – nebo nahraje vlastní soubor v jakémkoli formátu (obrázek, GIF, animovaný WebP/APNG, video přes ffmpeg stažený po potvrzení z oficiálního LGPL zdroje s ověřením SHA-256; vše ostatní offline) a aplikace z něj sama navrhne a vytvoří animaci. Náhled přehrávání v UI, volitelný zvuk audio.wav, knihovna animací s importem/exportem (zip/Magisk modul/Xiaomi .mtz). Instalace systemless přes Magisk/KernelSU/APatch modul se zálohou původní animace a obnovou odebráním modulu, OEM bind-mount režim pro /my_product apod., přímý zápis jen expertně po ověření zapisovatelnosti (opsané potvrzení, rollback), ověření po restartu. Samsung QMG aplikace negeneruje (proprietární nezdokumentovaná komprese) – nabízí PNG export pro Theme Designer a expertní instalaci hotových QMG s varováním. Pillow přidán do závislostí, CI ověřuje přítomnost defaultních animací v dist. Podrobnosti v `docs/BOOT_ANIMATION.md`.

## 0.61.0
- Větev ROM: nová stránka ROM rozpozná zařízení podle codename a prohledá oficiální i neoficiální zdroje (LineageOS, crDroid, Evolution X, GrapheneOS, CalyxOS, /e/OS, iodéOS, xiaomi.eu, GSI, Pixel factory/OTA/beta, Xiaomi EEA/Global recovery+fastboot, Fairphone, ASUS, Nothing) s filtry oficiální/neoficiální, beta a EU/Global; přímé stažení GB souborů s resume a ověřením hashe, klasifikace balíčku (A/B OTA, recovery, factory, fastboot TGZ/ZIP, hybrid, GSI, Odin, SP Flash), receptový flash engine (fastboot/fastbootd/sideload, sloty, wipe, ověření bootu, žurnál, dry-run) s bezpečnostními bránami (codename, region, anti-rollback, unlock, baterie) a povinnou zálohou vč. boot oddílů; extrakce boot/init_boot z payloadu přesného buildu. Samsung FUS modul (firmware podle modelu+CSC EUX, stažení .enc4 s CRC, dešifrování) a vlastní Odin protokol (PIT, MD5, SW REV, CSC vs HOME_CSC). Oficiální nástroje výrobců v katalogu (Samsung Smart Switch, Sony Xperia Companion, Motorola Software Fix, Huawei HiSuite, OnePlus/OPPO/realme oficiální cesta; Odin/MSM nejsou veřejné – aplikace to uvádí a nabízí vlastní protokol/oficiální cestu), detekce instalace a stažení z oficiálního zdroje po potvrzení. EDL Firehose s uživatelem dodaným loaderem a MTK BROM/scatter Download Only plán. ROM ani proprietární nástroje se nepřibalují, skripty z balíčků se nespouštějí. Podrobnosti v `docs/ROM.md`.
- Integrované USB ovladače se správným rozhodováním podle režimu zařízení (ne značky): PnP diagnostika nově čte problem code a navázaný ovladač (INF/verze/poskytovatel), katalog ovladačů (`src/core/data/driver_catalog.json`) mapuje režim/VID/PID na správný ovladač a způsob legálního získání. MTP a funkční ADB zůstávají na inbox ovladači Windows; ADB/fastboot bez ovladače dostane Google USB Driver stažený přes sdkmanager po potvrzení SDK licence; Samsung Download, Huawei HiSuite se stahují z oficiálních zdrojů s ověřením SHA-256/podpisu; Motorola přes winget, Apple přes Microsoft Store, MediaTek VCOM přes Windows Update; Sony odkaz (upřesnitelný podle modelu), Unisoc/LG jen import INF. Offline přibalené: podepsaný Qualcomm QUD 1.00.95.10 pro EDL 9008 (BSD-3, x64+ARM64, `tools/drivers/qualcomm-qud`) a expertní Zadig 2.9/libwdi (GPL-3, `tools/drivers/zadig`, spouští se jen s varováním). Průvodce na stránce Ovladače USB ukazuje stav (OK/chybí/špatná vazba/kódy 10/22/28/43/52) a doporučenou akci jedním kliknutím; bezpečná instalace s bodem obnovení, zálohou navázaného balíčku, jedním UAC promptem pro dávku, ověřením po instalaci, historií a návratem; servisní sada připraví PC najednou; katalog lze explicitně aktualizovat online. Proprietární ovladače se nepřibalují a ověřování podpisu se nikdy nevypíná. Podrobnosti v `docs/USB_DRIVERS.md`.

## 0.60.0
- Databáze všech telefonů (plně offline, ~3 MB přibalených dat v `src/core/data/`): Google Play supported devices 55 193 Android zařízení (značka, marketingový název, codename, model) jako identitní vrstva místo dosavadních 79 ručních záznamů (ty zůstávají jako obohacení); specifikace z LineageOS wiki pro 812 zařízení (SoC, RAM, úložiště, displej, baterie, vydání, modelová čísla); bootloader/ROM informace z Android ROM Compat pro 982 codename; USB databáze usb.ids (3 430 výrobců / 20 587 produktů) + mapování Android USB režimů z android-udev-rules (395 VID:PID) napojené i na USB diagnostiku (Xiaomi/OPPO/OnePlus aj. už aplikace pozná, včetně EDL/BROM/Download/DFU); identifikace z IMEI TAC (277 523 kódů, používá se jen prvních 8 číslic, IMEI se neukládá); 190 iOS product types; vlastní servisní poznámky k modelům (firmware/testpoint/problémy) v `%APPDATA%\ACIDFlash\device-notes.json` s importem/exportem JSON. Identifikace připojeného zařízení přes codename+model, chipset z `ro.soc.model`/`ro.board.platform`, fastboot codename z `getvar product`. Volitelná explicitní aktualizace Google katalogu do cache, offline data zůstávají zálohou. Data generuje opakovatelný `scripts/build_device_data.py`, meta soubor nese datum/počty/SHA-256 a CI ověřuje přítomnost dat v dist. Licence a atribuce v `docs/DEVICE_DATABASE.md` a `NOTICE.md`; GSMArena data se nepřibalují, jen se na ni odkazuje.

## 0.59.0
- Android Debloater balíček 2: název/verze/velikost APK v tabulce (asynchronní načtení na pozadí s cache per zařízení+profil, řazení podle velikosti, součet velikostí výběru; název jen tam, kde ho zařízení uvádí v dumpsys – stahování všech APK kvůli labelům se záměrně nedělá); volitelná záloha base+split APK před vypnutím/odebráním (výchozí zapnuto, sjednocený formát s root zálohami vč. verze a SHA-256, při selhání zálohy se dávka neprovede, obnova instalací jako fallback, když install-existing selže); dynamická ochrana výchozích rolí (launcher, dialer, SMS, browser, klávesnice, asistent) pro dané zařízení/profil včetně root režimu s uvedením důvodu v UI a varování u OTA/aktualizačních balíčků výrobce; presety/profily s metadaty (výrobce, model, verze Androidu, poznámka, datum), náhledem rozdílů před aplikací, vestavěnými úrovněmi z UAD (Jen doporučené / +Advanced) a offline exportem/importem presetu jako souboru.
- Android Debloater: seznam odebraných balíčků pro profil (`pm list packages -s -u`, stav „Odebráno“ ve filtru) a jejich hromadná obnova; import výběru z CSV/txt (kompatibilní s exportem ACID FLASH i UAD-NG, hlášení chybějících/neplatných řádků); automatický žurnál dávek v `%APPDATA%\ACIDFlash\debloat-history` s historií a vrácením poslední dávky; disable-first postup (Vypnout jako doporučená primární akce, nabídka vypnutí před odebráním u Advanced a rizikovějších); řazení sloupců, „vybrat vše zobrazené“, zachování výběru při změně filtru, české překlady chyb Package Manageru a tranzitivní (rekurzivní) neededBy preflight.
- Kompletní katalog UAD-NG je nově přibalený v aplikaci (`src/core/data/uad_lists.json`, snapshot 2026-12-26, 5417 záznamů) – všechny funkce Debloateru fungují offline, aktualizace katalogu je jediná explicitní síťová akce a po stažení hlásí počet přidaných/odebraných/změněných záznamů. PyInstaller build katalog balí přes `--add-data` a CI ověřuje jeho přítomnost v dist.
- Expertní root režim Debloateru: skutečné mazání APK z /system (a /product, /vendor, /system_ext, /odm) přes `su` s detekcí rootu/Magisku, povinnou zálohou base+split APK do `%APPDATA%\ACIDFlash\debloat-backups` (bez zálohy se nemaže), tvrdou ochranou kritických balíčků i přes root, typovaným potvrzením, žurnálem, ověřením výsledku a nabídkou restartu. Když je systémový oddíl read-only (dynamické oddíly), nabídne skrytí přes Magisk overlay modul; obnova ze zálohy jde z UI (s rootem zpět na původní místo, bez rootu instalací).

## 0.58.0
- Přidán průvodce instalací Android emulátoru na jedno kliknutí (stránka Android SDK & Emulátor): stáhne oficiální SDK Command-line Tools 22.0 z dl.google.com (pin verze + ověření SHA-256, bezpečné rozbalení do %LOCALAPPDATA%\ACIDFlash\android-sdk bez admin práv), přes sdkmanager nainstaluje platform-tools, emulátor a systémový image (výchozí API 37.0 google_apis x86_64), vytvoří AVD, spustí emulátor a počká na ADB. Licence SDK se přijímají jen po explicitním potvrzení; sdkmanager běží s přibalenou Javou, systémové JDK není potřeba.
- Přidána integrace Genymotion Desktop přes gmtool: detekce instalace, seznam virtuálních zařízení, start/stop (funguje i ve free Personal Use verzi) a připojení přes adb connect. Genymotion je proprietární, nepřibaluje se; vytváření zařízení přes CLI je placené a nenabízí se.

## 0.57.0
- Vrácen Android Service Audit z verze 0.47.0, ztracený při rekonstrukci zdroje 0.47.1: read-only BusyBox audit (hledání binárky v PATH i přes `su`, verze, applety) a Device Policy audit (Device Owner / Profile Owner / policy controller z `dumpsys device_policy`) v záložce Správa zařízení → BusyBox / Správa politik. Jen diagnostika na vybraném sériovém čísle; nic se neinstaluje, nemění zásady a FRP se neobchází ani nepotvrzuje.
- Do CHANGELOGu vrácena historie verzí 0.7.0–0.48.0 z archivu 0.48.0, srovnaná sestupně a bez duplicit (sjednoceny i duplicitní záznamy 0.55.0, 0.43.0 a 0.39.0).

## 0.56.0
- Přibaleny externí nástroje přímo do repozitáře (`tools/` v kořeni) a do Windows instalátoru/portable ZIPu: Android Platform-Tools 37.0.3, Build-Tools subset (aapt/aapt2/apksigner/zipalign) 36.1.0, scrcpy 5.2, payload-dumper-go 2.1.0, libimobiledevice suite, bundletool 1.18.3, Temurin JRE 21, Python embeddable 3.12.8 a AOSP skripty unpack_bootimg/avbtool. Verze, zdroje, licence a SHA-256 hashe jsou v `tools/tools-manifest.json`; CI hashe ověřuje a nástroje kopíruje vedle exe. Aplikace přibalené nástroje najde automaticky (nový modul `src/core/bundled_tools.py`), uživatelské nastavení má přednost. AOSP partition tools, ideviceinstaller, irecovery a idevicerestore přibaleny nejsou (chybí důvěryhodný Windows build).
- Projekt je nově open source pod licencí GPL-3.0-only: přidán soubor `LICENSE`, souhrnný `NOTICE.md` s licencemi třetích stran a sekce License v README.
- Opraveno `build_windows.bat`: `compileall` už nekompiluje vytvořené `.venv`, jen `main.py`, `src` a `tests`.
- Opraveno `launch_windows.bat`: používá projektové `.venv` (vytvoří ho a nainstaluje závislosti při prvním spuštění) místo libovolného Pythonu 3 bez závislostí.
- Servisní centrum je opět dostupné z hlavní navigace (skupina NÁSTROJE); přidán test integrity navigace, který hlídá, že každá položka menu má ikonu a stránku.
- Zapojeny dosud izolované vrstvy: vzdálené operace jdou přes `GoogleAndroidManagementAdapter` (preflight + execute) a USB diagnostika klasifikuje EDL/BROM podle přesných VID/PID ze `src.service_core`.
- Rozšířen `.gitignore` o ochranu credentials (`.env`, service-account JSON, klíče), `.pytest_cache`, logy a lokální data aplikace.

## 0.55.0
- Rozšířeno Pokročilé servisní mazání o explicitně potvrzovaný Fastboot erase vybraných podporovaných oddílů s blokací FRP/ownership oddílů.
- Přidáno ovládání restartu autorizovaného Android zařízení do systému, recovery a bootloaderu.
- Přidáno otevření nativního Android nastavení účtů; změny účtů a autentizaci provádí vlastník přímo v systémovém UI.
- Zachován Fastboot flash, Fastboot -w, mazání dat aplikace a iOS erase/restore z předchozích verzí.
- Přidány testy nových servisních operací.
- Added live read-only ADB/Fastboot lock-evidence collection to Lock Service Center.
- Restricted collection to a fixed command allowlist; no generic `getvar all`, writes, resets, flashes, reboots or account operations.
- Added output redaction, timeouts, authorization attestation gate, documentation and tests.

## 0.53.0
- Added Lock Service Center for evidence-based FRP, Apple Activation Lock, MDM/Knox, finance, carrier/SIM and bootloader status diagnostics.
- Added authorization attestation and JSON service report export.
- Added official recovery guidance for account owners, OEMs, enterprise administrators and carriers.
- Explicitly excludes authentication bypass, MDM/Knox removal without administrator release, finance-lock defeat and credential circumvention.

## 0.52.0 – 2026-12-25
- Added timestamped Batterystats JSON snapshots with SHA-256 validation, same-device battery percentage trend analysis, percentage-point-per-hour intervals, GUI visualization and CSV export.
- Added three opt-in Perfetto profiles (UI Lag, CPU Scheduler, Graphics) filtered against categories reported by the selected Android device before recording.
- Added structured ANR timeline extraction from `am_anr` and `ANR in` evidence, including PID/reason/timestamp and exact-PID stack association in Bugreport Inspector.
- Added read-only ADB mDNS health summary for server metadata, backend, discovered TLS connect and pairing services.
- Added bounded, read-only local CLI version/help audit for Android platform and service tools.
- Fixed backward-compatible Perfetto UI rendering when a recording result does not expose optional category metadata; hardened Battery Trend input validation and older checkin row detection.
- Validation: 850 pytest/unittest tests passed, 96 subtests passed, compileall and Xvfb GUI section smoke passed. Physical device and Windows packaging verification remain separate.

## 0.51.0 – 2026-12-25
- Added Device Intelligence consolidated source-labelled diagnostics and JSON export.
- Added Firmware Lab orchestration for OTA/IMG inspection, SHA-256 and structured reports.
- Added USB Lab bounded ADB transfer test with SHA-256 validation and cleanup.
- Added Service Token Center using OS credential storage and existing Google OAuth refresh flow.
- Added documented provider adapter contract, conservative OEM unlock matrix, iOS Recovery Readiness and read-only MCP tool manifest.
- Preserved existing 0.50.0 functionality; no universal OEM/FRP/Activation Lock bypass claims.

## 0.50.0 – Statická kontrola servisních souborů a referenčních nástrojů
- Přidána karta **Nástroje → Kontrola souborů** pro APK, ZIP, PE/EXE, RAR, 7z a instalační skripty.
- Přidána read-only analýza Android binary XML manifestů bez povinného Android SDK.
- Přidány kontroly APK oprávnění, target SDK, sharedUserId, exportovaných komponent a Accessibility Service.
- Přidány statické DEX indicie pro token/IMEI, FRP/účet a erase/wipe řetězce; výstup je výslovně označen jako indicie, ne důkaz.
- Přidána kontrola ZIP CRC, traversal cest, duplicit, symlinků, kompresních poměrů a vnořených payloadů.
- Přidána statická PE architektura a detekce Authenticode tabulky; ve Windows se stav podpisu ověřuje přes `Get-AuthenticodeSignature` bez spuštění cílového EXE.
- Přidána karta **Pokročilé mazání**: explicitně potvrzené `pm clear` pro jednu aplikaci a Fastboot `-w` po ověření serial a unlocked stavu.
- iOS Diagnostika nově nabízí úplný erase/restore z lokálního IPSW přes `idevicerestore --erase --udid`; IPSW manifest se ověřuje před spuštěním, Apple signing a Activation Lock zůstávají v platnosti.
- Přidán audit všech nových referenčních souborů včetně Apeaksoft ZIPů, CROM, FRP_Bypass, GSF Login, Huawei AppGallery, DroidAide a Git instalátoru.
- Validace 0.50.0: 802 pytest/unittest testů, 96 subtestů, compileall a GUI smoke test prošly.
- Žádný dodaný APK/EXE nebyl spuštěn ani nainstalován. Žádné FRP/Activation Lock/MDM bypass nebo crack funkce nebyly přidány.

## 0.49.0 – ADB live monitoring, Perfetto, Batterystats and advanced Bugreport analysis
- Live Device Watch, Perfetto System Trace Recorder, read-only Batterystats History, QR Wireless Pairing and advanced Bugreport Analyzer.
- Background operations with bounded runtime, output limits and process cleanup.
- Validation: 780 pytest tests, 94 subtests, 780 unittest tests and GUI smoke test passed.

## 0.48.0 - Live Logcat and non-blocking Android diagnostics
- Added live Logcat capture for one explicitly selected ADB serial, with priority, tag and text filtering performed locally. No user-provided filter is interpolated into a shell command.
- Added a bounded output queue with oldest-line eviction and a visible skipped-line count to keep memory usage predictable during long sessions.
- Added start/stop controls and automatic process termination when leaving the Logcat page or closing the application.
- Moved one-shot Logcat snapshots to the background worker; long device responses no longer block the Tkinter event loop.
- Added an offline heuristic crash analyzer for Java FATAL EXCEPTION, ANR, native crash, watchdog, OutOfMemoryError and permission-denial patterns, including process/PID extraction and bounded stack evidence.
- The analyzer rejects inputs above 2 MB or 20,000 lines and explicitly states that no detected pattern does not prove a device is healthy.
- Added an offline Bugreport ZIP Inspector that validates archive paths, member count, expanded-size limits, reads the selected text report without extracting files, records archive SHA-256, extracts common build metadata, detects diagnostic sections and counts known fault patterns.
- Added before/after comparison of two Bugreport ZIPs, including metadata changes, issue-count deltas, added/removed diagnostic sections and a warning when identifiable device identity differs. Both reports are parsed locally in the background.
- Added 41 tests across stream monitor, Logcat analyzer, Bugreport Inspector, Bugreport comparison, UI integration and release metadata.
- Logcat content can include personal information. The UI warns users to review the output before sharing.

# ACID FLASH 0.47.2

## 0.47.2 - Responsive USB diagnostics
- Moved Windows Plug-and-Play USB discovery off the Tkinter UI thread and onto the existing background task queue.
- Added a clear in-progress state, non-blocking result rendering and explicit error reporting when the PowerShell PnP query fails.
- Made background task startup report whether a task actually started, so the USB page does not display a false loading state when another operation is already running.
- Added six GUI callback regression tests; this change does not install, remove or alter any Windows driver by itself.

# ACID FLASH 0.47.1

## 0.47.1 - Reconstructed Root Platform Manager
- Recovered the 0.47.0 feature scope from the surviving GitHub commit and technical specification; the original 0.47.0 ZIP remains unavailable, so this release is a reconstruction based on verified 0.46.0 source, not a byte-for-byte restoration.
- Added `src/core/root_platform_manager.py` to detect Magisk, KernelSU and APatch CLI tools on one selected authorized ADB device and inventory shared `/data/adb/modules` metadata without running module scripts.
- Added provider-specific install, enable, disable, uninstall and undo-uninstall operations. The implementation uses each selected provider's native CLI, validates module IDs, requires root authorization, stages ZIP files to a bounded temporary path and cleans up the staged file.
- Integrated a dedicated Root Platform Manager page with explicit provider selection, static ZIP inspection, hash and warning review, confirmation dialogs and serial-scoped background operations. No automatic reboot is triggered.
- Added 12 focused tests for provider discovery, multi-provider selection, root/ADB preflight, safe module IDs, provider command routing, explicit install confirmation and temporary-file cleanup.
- Safety: static inspection is heuristic, not antivirus. Module installation scripts execute on the Android device with root privileges only after the operator confirms the installation.

## 0.46.0 - Magisk / Zygisk, TWRP, Termux and Android platform tools
- Added a MagiskSU workspace: read-only discovery of installed Magisk version/modules plus scoped enable/disable and next-boot removal markers for one selected ADB device. It never directly deletes module directories or runs module installer scripts.
- Added static Zygisk Next release inspection, ABI inventory, README requirement extraction and embedded SHA-256 verification. The supplied release archive passed all 42 embedded file checksums.
- Added a TWRP manifest inspector, Fastboot recovery/boot/vendor_boot partition layout checks and a device-codename-specific Linux/WSL build-script generator for recoveryimage / bootimage / vendorbootimage.
- Added Termux app/plugin detection, APK signer SHA-256 comparison, Czech package selection and safe setup.sh generation/staging. Scripts are copied only and never run automatically.
- Added static AIDL / Stable AIDL source audit for @VintfStability, stability: "vintf" and interface versioning.
- Added GBL release ZIP inspection, manifest/build-id checks and a manual UEFI / AVB / Fastboot / A-B / dynamic partition compatibility checklist.
- Added Czech guides: MAGISK_CZ.md, TWRP_CZ.md, TERMUX_CZ.md and ANDROID_PLATFORM_CZ.md, plus an inventory of the uploaded reference archives.
- Uses public project references and official Android documentation. No Magisk/TWRP/Termux source tree or Zygisk Next binaries are bundled into ACID FLASH.

# Changelog

## 0.45.0 - Public tool catalogue and APK manifest component audit
- Added a searchable external-tool catalogue with explicit source/trust classifications for official Xiaomi channels, MiForge community tools, Termux ADB, third-party guides, an unverified commercial instant-unlock provider and a repository URL that returned 404. Entries are references only; no unverified binaries or services are automatically invoked.
- Added researched notes for MiForge MiUnlockTool: the tool requests a server-signed `encryptData(deviceToken)` from Xiaomi; the Xiaomi backend still checks eligibility and the mandatory waiting period. The repository advertises session saving, so the catalogue highlights credential/session risk.
- Added the APK Manifest & Component Inspector using Android SDK `apkanalyzer` or a text `AndroidManifest.xml`. It reports permissions, exported components, intent filters and provider authorities without decompiling private code or invoking components.
- Added 16 focused tests for external source classification, unverified-provider handling, manifest parsing, exported-component reporting and `apkanalyzer` process execution.
- The application does not bypass Xiaomi account approval, FRP, Find Device, waiting periods or other anti-theft controls and does not access private third-party APIs/components.

## 0.44.0 - Xiaomi Unlock Assistant and Magisk Module Inspector
- Added read-only Xiaomi / Redmi / POCO preflight for ADB and Fastboot, MIUI vs. HyperOS route guidance, Xiaomi official links and a Mi Unlock error-code explainer.
- Added optional launchers for a locally downloaded official Mi Unlock Windows executable and a separately installed MiForge CLI. Credentials, passwords, tokens and sessions are never captured or stored by ACID FLASH.
- Added Magisk module ZIP inspection: required module metadata, SHA-256, ZIP path / symlink / size checks and heuristic scanning of common risky shell commands. Module scripts are never executed.
- Added manual ADB staging of an inspected Magisk module ZIP into Downloads; final installation remains an explicit action inside the Magisk app.
- Hardened the generic bootloader unlock API and GUI: Xiaomi / Redmi / POCO, Samsung, Huawei / Honor and unknown OEMs are blocked from generic Fastboot unlock. Android manufacturer inspection is required before generic unlock is offered.
- Added 21 focused Xiaomi / Magisk module tests, Fastboot-only manufacturer guard tests and allowlisted Settings intent tests.
- Added the **Android Settings Shortcuts** page inspired by the supplied Hidden Settings reference APK; only documented `android.settings.*` intents are used.
- Added documentation for Xiaomi official unlock flow, MiForge server-side authorization, the Magisk Module Inspector, public Android Settings intents and supplied reference-file review.
- Xiaomi's server-controlled account approval and waiting period remain authoritative; no account protection, Mi Account, FRP, signature or waiting-period bypass is implemented.
- Validation: 625 full-suite unit tests passed, `compileall` succeeded, and the Bootloader & Root / Xiaomi / Magisk Module / Android Settings screens rendered under Xvfb. No physical Xiaomi unlock or Windows installer build was run.

## 0.43.0 - Encrypted Android Permission Profiles
- Added package/user-scoped capture of Android runtime permission grants and AppOps state.
- Added encrypted `.acidvault` export/import using the existing scrypt + AES-256-GCM vault format.
- Added a no-write profile preview and manifest-aware restore: runtime permissions missing from the target package manifest are skipped; Package Manager / OEM denials are individually reported.
- Added 18 focused tests for user isolation, parser safety, ADB argument scoping, encryption round-trip, bad passwords and restore results.
- Validation: 592 full-suite tests passed, compileall succeeded and the GUI section rendered under Xvfb. Physical-device behavior still depends on the Android release, target app manifest and OEM policy.
- Physical-device behavior still depends on the Android release, target app manifest and OEM policy.

## 0.41.0 - Rootless Android Debloater
- Added `src/core/debloater.py` for user-scoped system-package discovery, community metadata parsing, manual UAD-NG catalogue download/cache, risk/dependency preflight, reversible uninstall / disable / restore / enable operations, CSV selection export and state snapshots.
- Added a new Debloater workspace with ADB device and Android profile selection; current foreground user is queried from ActivityManager with an older-Android fallback; search and filters for source, removal level and enabled state; Czech descriptions; multi-select review; safe Recommended selection; and typed confirmation for Expert / Unsafe / unknown packages.
- System-package removal uses `pm uninstall -k --user USER PACKAGE`; the APK remains in the system image and can normally be restored through `cmd package install-existing --user USER PACKAGE`. Disable/enable uses `pm disable-user` / `pm enable`.
- Core Android services, common launchers and input methods are protected. UAD-NG community ratings remain advisory; the Android Package Manager and OEM restrictions remain authoritative. User-installed apps are left to APK Manager.
- Added `tests/test_debloater.py` for catalogue parsing/cache behavior, package/profile parsing, foreground-user detection and fallback, command construction, dependency and risk preflight, protected packages, snapshots, restore and export. The focused suite now has 21 tests.
- UAD-NG's package catalogue is fetched only by explicit user action and is not bundled. See `NOTICE-UAD-NG.md` for attribution and licensing notes.

## 0.40.0
- Added batch installation of a validated APK or split APK set on up to 16 selected authorized ADB devices.
- All targets are checked before the first install. Each installation result is reported independently, and a per-device install failure does not stop the rest of the batch.
- Sequential dispatch reduces USB contention and keeps the device serial explicit for every ADB operation.
- Added regression tests for invalid/duplicate targets, preflight failures, independent results and split APK deployment.

## 0.39.0 - Android screen mirroring and interactive control
- Added `src/core/scrcpy_manager.py` for explicit executable selection, version validation, safe option construction, serial-scoped launch, recording, and termination of only the process started by this application.
- Added a new **Zrcadlení a ovládání** workspace with connected ADB device selection, quality controls, audio toggle, optional screen-off mode, optional recording and status feedback.
- Added persistence for the selected scrcpy executable path.
- Added 12 focused scrcpy manager tests plus 2 settings persistence tests for command validation, version probing, process lifecycle and configuration storage.
- Validation: 529 unittest cases, compileall and GUI smoke check passed. Live scrcpy rendering and device input must still be verified on Windows with a real Android device.

## 0.38.0 - APK compatibility, AAB deployment and smoke testing
- Added `src/core/apk_compatibility.py`: read-only target device profile collection; AAPT badging inspection; min / target / max SDK, native ABI and required hardware feature preflight; `apksigner` signature verification and signer SHA-256 fingerprints.
- Added `src/core/app_bundle.py`: validates standard Android App Bundle inputs, verifies the bundletool JAR, builds a connected-device APK set with `bundletool build-apks`, checks the resulting `toc.pb` / APK entries and refuses output overwrites unless explicitly confirmed.
- Added `src/core/app_smoke_test.py`: serial-scoped installed-package check, launcher start, bounded 5–60 second observation and crash / ANR detection from newly observed logcat lines. It never clears the device log buffer or app data.
- Integrated APK signature / compatibility analysis, smoke testing and AAB-to-device build/install into the Android SDK & Emulator workspace.
- Added 20 focused unit tests covering compatibility, AAB generation and smoke-test outcomes.
- Validation: 515 unittest cases, compileall and GUI smoke test passed; actual AAPT, apksigner, bundletool, Windows Emulator and physical-device operations still require matching installed tools / hardware.

## 0.37.0 - Android SDK, Emulator and APK deployment
- Added `src/core/android_runtime.py` to discover the Android SDK root, ADB, Fastboot, Android CLI, legacy `sdkmanager`, `avdmanager` and the Android Emulator.
- Added an SDK workspace that can install the official Platform-Tools, Emulator, Android API platform and Google APIs / Play Store system image after an explicit confirmation of download and licence terms.
- Added AVD creation from installed system images, AVD listing, background emulator launch, boot-complete detection, cold boot, an explicit optional AVD data wipe, safe emulator-only shutdown and a hardware-acceleration check.
- Set Android 17 (API 37) as the default system-image level while keeping the API level selectable.
- Added an integrated APK deployment card that targets a connected, authorized physical Android device or a running emulator. It verifies the APK archive and manifest, displays package ID and SHA-256, installs/updates with serial-scoped ADB and can launch the package.
- Added optional Google Android CLI `install` deployment with an exact `--device` target and incremental delta installation. ADB remains the fallback for older SDK setups and test-only APKs.
- The existing APK Manager keeps its split APK, XAPK and bundletool `.apks` support.
- Added tests for tool discovery, SDK package path validation, legacy/new SDK manager command construction, AVD validation/creation, emulator launch, ADB target filtering, emulator shutdown and Android CLI APK command construction.
- Validation: 495 unittest cases passed; `compileall` and Tk GUI smoke test passed. Live Android Emulator execution and physical Windows USB testing remain hardware validation tasks.

## 0.36.0 - Licensed service-provider catalogue
- Added a Service Providers workspace focused on commercial phone-servicing software: Octoplus FRP Tool, Chimera Tool and UnlockTool.
- Added high-level capability / USB-mode / licensing prerequisite summaries and source links grounded in the vendors' public release material checked on 2026-12-22.
- Added configurable paths for locally installed provider EXEs and a safe launcher that starts the vendor application without shell invocation or invented CLI arguments.
- Added provider search, selected-device context and persisted executable paths.
- Added provider catalogue and settings-path tests. Direct API / SDK integration is not claimed because no documented public interface was established; vendor-specific operations remain in the vendor application.
- Validation: 473 unit tests passed; the provider page was smoke-tested under Xvfb with all three cards and search filtering.

## 0.35.0 - Remote Operations
- Added a focused Remote Operations workspace for owner-authorized remote management rather than retail/accounting workflows.
- Added Google Find Hub and Google Account Recovery launchers; the UI explains that Find Hub erase does not itself remove the previously synced Google Account / FRP requirement.
- Added ADB launch of Android account settings for an already-authorized connected phone. The account owner removes the Google Account manually in the on-device UI.
- Added Android Management API enterprise client using Google service-account JSON authentication, device listing, operation submission and strict ownership / management-mode gates.
- Added managed-device `LOCK`, `RESET_PASSWORD`, `REBOOT`, `WIPE` and `RELINQUISH_OWNERSHIP` commands.
- Added company-owned enterprise WIPE control for FRP reset data: preserve is selected by default; clearing is exposed only for company-owned enrolled devices and requires exact typed Device ID confirmation.
- Added password redaction, service-account path persistence (never private key contents), 13 unit tests, and remote operation workflow documentation.
- Removed Service Center from the primary navigation while retaining its code for later optional use.
- Validation: 466 unit tests passed; Remote Operations GUI smoke-tested under Xvfb. Live Google API actions were not called without a configured enterprise service account.

## 0.34.0 - Professional Service Center
- Added a local Service Center workspace for repair intake, buyback, trade-in, pawn device intake and technical inspection tickets.
- Added IMEI Luhn validation, duplicate IMEI/serial warnings and optional prefill from the currently selected ADB/Fastboot device. Device identifiers are never guessed when unavailable.
- Added a 35-point phone inspection checklist, per-check results/notes, A-F cosmetic grade, assigned technician and a guided repair status lifecycle.
- Added repair labour/parts line items with cost and sale price, intake / before / after / QC attachments and SHA-256 evidence hashes.
- Added external risk-check evidence records for GSMA Device Check, Phonecheck, M360 and NSYS. This release records results performed in those services; it does not pretend to have paid API credentials or return a clean status without an external result reference.
- Added an append-only local audit event table, duplicate device search, dashboard counts and printable HTML inspection report. Reports explicitly state that they are internal ACID FLASH records, not independent certification or secure-erasure proof.
- Added 16 service-center tests. Validation: 450 pytest/unittest tests and 46 subtests passed; compileall and the new Service Center GUI smoke test passed under Xvfb.

## 0.33.0 - Supported delta OTA reconstruction
- Extended OTA reconstruction beyond full payloads. Delta payloads with `SOURCE_COPY` and legacy `MOVE` operations can now be reconstructed when the exact original partition IMG is supplied.
- Added parsing of `old_partition_info`, source extents and optional source SHA-256 fields. The source IMG must match the declared size and, when provided by the manifest, its SHA-256; individual source-extent hashes are also checked.
- Added `ZERO` reconstruction for payload minor versions that support the operation. Source images are checked again before extraction to catch changes between inspection and export.
- Added a GUI folder selector for original partition images (`<partition>.img` or `.bin`). Full replace-only payloads remain extractable without source images.
- `DISCARD` is not converted into fabricated zeros because the AOSP format defines its readback as undefined. BSDIFF / SOURCE_BSDIFF / PUFFDIFF and other patch operations remain unsupported until their exact patch engines are integrated and validated.
- Validation: 434 pytest / unittest tests, 46 subtests, compileall and GUI section smoke tests passed.

## 0.32.0 - Leaf-style UI, OEM unlock and Magisk workflows
- Redesigned the main window with grouped searchable navigation, a persistent device selector, modern service cards and a clearer status footer inspired by Leaf Flasher's workflow (no source or assets copied).
- Added five colour palettes with manual selection and optional automatic rotation; preferences persist across launches.
- Added a device-aware bootloader unlock wizard and OEM guidance. Standard/legacy Fastboot request is available for supported devices; Samsung, Xiaomi/Redmi/POCO and Huawei/Honor are directed to their official vendor workflows rather than receiving an unsuitable generic Fastboot request. Device-side unlock confirmation and the usual factory reset remain required.
- Expanded Magisk workflow with package-ID validation and install/launch of the selected Magisk APK, stock boot image staging, Fastboot boot partition discovery, patched image pull and serial-scoped flash to boot/init_boot/vendor_boot/recovery. The selected APK's signing certificate is not verified by this module.
- Added a device-specific Dial Codes browser with search, explanation and copy support; dial codes are never auto-executed.
- Added searchable ADB/Fastboot command documentation with examples, categories and risk labels.
- Added OEM recommendation, ADB-to-Fastboot unlock flow and Fastboot partition discovery tests. Validation: 423 unit tests and 46 subtests passed; GUI smoke test passed under Xvfb.

## 0.31.0 - Super image comparison
- Added a metadata comparison tool for two super images, including added / removed / changed partitions, sizes from extent sectors, groups, readonly attributes and extent layout.
- Added group maximum size and physical block-device size comparison, metadata version / size / slot comparison, different slot selectors for both inputs and CSV export.
- Added sparse super support through the configured `simg2img`, parser validation and tests for comparison and identical images. Validation: 392 tests and 46 subtests passed.

## 0.30.0 - Incremental dynamic partition editing
- Added local AOSP `lpadd` support to add logical partitions or replace existing partition contents in a staged copy of `super.img`.
- Added `lpdump` preflight / postflight verification for partition and group metadata, plus `--readonly` and `--replace` controls.
- Added sparse image disk-space estimation, temporary directory redirection and source hash checks. The original super image is never modified.
- Added persistent `lpadd.exe` path and 15 tests for adding, replacing, metadata-only entries, validation, group assignment, failure cleanup and source preservation. Validation: 387 tests and 46 subtests passed.

## 0.29.0 - Dynamic super image builder
- Added local super image generation through AOSP `lpmake`, including logical partition definitions, group limits, metadata slots and device capacity.
- Added sparse Fastboot output with per-partition image inputs, raw / sparse logical-size validation, readonly attributes, alignment, super name, full-image mode, automatic slot suffixing and Virtual A/B metadata.
- Added staging output, no-overwrite publication, command/result logging and SHA-256 verification. The builder never flashes a connected device.
- Added tests for CLI arguments, group and partition constraints, capacity arithmetic, sparse and metadata-only outputs, failure cleanup and output collision handling. Validation: 372 tests and 42 subtests passed.

## 0.28.0 - Boot image and AVB inspection
- Added a Boot Image / AVB workspace using AOSP `unpack_bootimg.py` and `avbtool.py`.
- Added inspection and extraction of `ANDROID!` boot/recovery images and `VNDRBOOT` vendor_boot images. Output may include kernel, ramdisk, DTB, recovery DTBO, vendor ramdisk fragments and bootconfig depending on source image content.
- Added AVB metadata inspection, image verification with optional PEM public key and expected chained partition descriptors, and SHA-256 vbmeta digest calculation.
- Added persistent Python and AOSP script paths, background execution, staging-folder validation, no-overwrite publication and report export. The source image is never modified.
- Added tests for AOSP commands, image header types, extraction, symlink rejection, AVB failures and settings persistence.

## 0.27.0 - Dynamic partitions and super image tools
- Added an AOSP dynamic-partition workspace with offline `lpdump` inspection, logical partition enumeration and selective `lpunpack` extraction.
- Added serial-scoped Android diagnostics for active slots, dynamic-partition properties, super block-device links and logical mapper entries. lpdump attempts normal ADB shell first and then an existing `su` provider; it remains read-only.
- Added Android sparse-image detection and optional `simg2img` conversion before extraction. Additional super image fragments are passed to AOSP `lpunpack` through repeated `--image` arguments.
- Extraction runs in a private staging directory, rejects symlinks, empty results and missing requested partitions, cleans temporary converted images, and publishes only to a new output directory.
- Added persistent settings and GUI controls for `lpdump`, `lpunpack` and `simg2img`, plus automated coverage for command building, sparse / multi-image flows, validation and partial device diagnostics.

## 0.26.0 - Expanded user administration and APK installation controls
- Re-audited administrative workflows and removed additional app-side gates that limited normal device administration. Runtime permission, AppOps and package commands continue to target the explicitly selected serial and Android user; Android's own Package Manager and administrator policy return the final result.
- Added Android user/profile rename, guest mark-for-deletion, current/max user capacity reporting, and per-user restriction inspection (`pm get-user-restriction --all`) and set/clear (`pm set-user-restriction`). Restriction keys are operator-entered and validated for command safety; Android may reject policies owned by Device Owner/Profile Owner or OEM management.
- Added APK installation for a chosen Android user through `pm install --user`, with replace, allow-test (`-t`), grant declared runtime permissions (`-g`) and downgrade (`-d`) options. The selected-user workflow uses a unique temporary file in `/data/local/tmp` and attempts cleanup after installation.
- Expanded Fastboot partition label validation for user-selected custom names, including uppercase letters, digits, dot and hyphen characters. Flash / erase / format operations still revalidate the connected serial and preserve the FRP partition exclusion.
- Added operator-selected read-only Fastboot getvar queries, including `getvar all` and vendor-specific variables, with strict single-argument validation.
- Added automated tests for profile operations, user restrictions, user capacity, per-user APK install flags, broader custom Fastboot partition names and custom getvar queries. Full suite: 332 tests.

## 0.25.0 - iOS service controls and Android APK Set support
- Expanded iOS/iPadOS from read-only diagnostic discovery to device-paired service workflows: app inventory, IPA install/uninstall, restart/sleep/shutdown, Recovery, screenshot, Developer Mode, Developer Disk Image management, process listing, crash-report export and bounded syslog capture.
- Added XAPK package installation with validated archive paths and AndroidManifest metadata, split APK support and optional OBB transfer.
- Added `.apks` APK Set validation and installation through Google bundletool, explicitly targeting the selected ADB serial and configured ADB executable. bundletool selects device-compatible split variants.
- Added persistent settings for optional bundletool JAR and Java paths and corrected optional iOS tool-directory settings persistence.
- Added tests for APK Set metadata, ZIP path traversal, bundletool command construction, tool paths and settings persistence.

## 0.24.0 - Windows USB driver and PnP administration
- Added Windows Driver Manager through PnPUtil: enumerate driver-store packages, add/install one INF, install every INF under a selected folder tree, export one or all OEM driver packages, and remove a selected `oemNN.inf` package.
- Added selected USB device PnP controls: re-scan, restart, enable and disable using the exact currently selected Windows Instance ID.
- Added Fastboot temporary image boot (`fastboot boot`) and custom partition erase / format commands with a generic FRP-partition block.
- Added Android user / work-profile enumeration and selectable user IDs for permission grant/revoke, AppOps and package administration; free numeric entry remains available for vendor builds that hide profiles from `pm list users`.
- Added explicit `/uninstall` and separately opted-in `/force` driver removal; Windows signature checks, administrator permissions and device matching remain authoritative.
- No automatic driver downloads or silent driver trust. Added PnP, Fastboot maintenance and Android user parsing coverage; total suite currently 279 tests.

## 0.23.0 - Device access and Fastboot execution
- Expanded ADB File Manager to arbitrary absolute device paths with optional existing-su root mode, pull/push/mkdir/rename/delete, recursive deletion and explicit overwrite.
- Added install-existing, suspend and unsuspend package actions; AppOps operation names accept Android namespace values.
- Implemented actual Fastboot image flashing for common and custom partition names, with serial/mode/unlocked/capacity/SHA-256 revalidation immediately before write.
- Added standard and legacy bootloader unlock/lock, A/B slot switching and reboot controls with operator confirmation. FRP/activation-protection partitions remain excluded.
- 250 automated tests pass.

## 0.22.0
- Added advanced ADB privilege and shell management, including `su` detection, `adb root` / `adb unroot`, `adb remount`, and confirmed serial-scoped shell commands.
- Added runtime permission grant/revoke and AppOps administration. Android Package Manager / AppOps remain authoritative and errors are shown verbatim.
- Removed the app's third-party-only package action gate. Added package force-stop, enable, disable, clear-data, and uninstall for a selected Android user.
- Expanded the file manager to arbitrary absolute device paths and optional `su` mode. Added root TAR pull, privileged push, rename/move, delete, and folder creation.
- Added tests for privilege detection, permissions, AppOps, package actions, and broad path access.

# Changelog

## 0.21.0 - iPhone / iPad USB diagnostics
- Added optional iOS device discovery with `idevice_id -l` for USB-connected devices.
- Added selected-key device information through `ideviceinfo -u UDID -k KEY`; no full Lockdown property dump is requested.
- Added Recovery / DFU query through `irecovery -q`, filtering ECID, IMEI, nonce and other unique values from the displayed report.
- Added optional external tool-directory configuration and GUI report export; the tools are not bundled and Android Platform Tools remain independent.
- Added UDID validation, bounded command timeouts, per-key partial results and mocked automated tests.

## 0.20.0 - Android Package Inspector
- Added a read-only package inventory using `pm list packages -f -U`, with fallbacks for OEM / older Package Manager variants that do not support UID output.
- Added APK path, UID and system / third-party classification where the device exposes that information.
- Added per-package metadata inspection for version, Min / Target SDK, installer, data directory, install state, enabled state and split APK paths.
- Added requested-permission and explicitly granted-permission parsing, plus CSV export of the package inventory.
- Added serial / package validation, fixed ADB command argument lists and mocked tests for fallback and partial metadata.

## 0.19.0 - Fastboot diagnostics workspace
- Added a standalone Fastboot report workspace for a selected connected bootloader device.
- Added an explicit allow-list of read-only `fastboot getvar` properties covering product, variant, hardware revision, active slot, slot count, unlock/secure state, FastbootD mode, bootloader/baseband versions, download limit and battery state.
- Added a small fixed set of partition-size queries for boot_a, boot_b, vendor_boot_a and super.
- Added partial-result handling for unsupported variables and timeouts, serial validation, background execution and report export.
- No flash, erase, format, unlock, lock, slot-switch or other write command is exposed by this module.

## 0.18.0 - Network, storage and Android security diagnostics
- Added a dedicated Android network diagnostics panel for IP interfaces, routes, Wi-Fi, Android Connectivity state and DNS resolver properties.
- Added bounded ICMP probes to a fixed IP and a validated user-selected host to help distinguish routing from name-resolution symptoms.
- Added strict host validation, serial-scoped ADB argument lists, per-check timeouts and partial-report behavior when a diagnostic command is unavailable.
- Added read-only Android AppOps inspection for a validated package ID using `cmd appops get`; no permission or app-op modes are changed.
- Added boot/security inspection for Verified Boot, bootloader lock, vbmeta/verity, OEM unlock capability properties, and recognized Device Owner/Profile Owner/Active Admin status lines.
- Added read-only Android storage and partition inspection for `df`, `/proc/partitions`, mounted filesystems, Android storage disks/volumes and visible `/dev/block/by-name` entries.
- Added GUI navigation, selected-device handling, tool-path propagation and automated tests for command scoping, input validation and partial failures.

## 0.17.0 - Wireless ADB and device management
- Added Android 11+ Wireless debugging pairing, connect and disconnect using fixed ADB commands; the temporary six-digit pairing code is cleared from the UI after use and redacted from output.
- Added read-only Android process listing, foreground activity inspection, package metadata and per-package memory reports.
- Added explicit-confirmation restart actions for Android System, Recovery, Bootloader and FastbootD.
- Added read-only hardware and connectivity snapshot for battery, thermal service, RAM, storage, network routes, interfaces and Wi-Fi.
- Added bounded MP4 screen recording (5–120 seconds), local MP4 header validation, no-overwrite behavior and temporary device-file cleanup.
- Added serial validation, fixed command allow-lists and mocked automated tests for all new service modules.

## 0.16.0 - Android Logcat and Bugreport diagnostics
- Added bounded serial-scoped Logcat snapshots with priority, tag and text filters.
- Added read-only package permission inspection for a validated Android package ID.
- Added explicit bugreport ZIP collection with destination validation and no-overwrite behavior.
- Added direct PNG screenshot capture with signature validation and no-overwrite behavior.
- Added privacy warning because bugreports and logs may contain personal information.
- Added a dedicated Logcat & Bugreport UI workspace and automated tests.

## 0.15.0 - Encrypted Android backups and migration
- Added encrypted shared-storage backup workflow that keeps the persistent backup as an authenticated ACID VAULT file.
- Added password-authenticated restore from ACID VAULT with per-file SHA-256 checks and no-overwrite device writes.
- Added device-to-device data migration through an encrypted staging vault instead of persistent plaintext staging.
- Added passphrase preflight before beginning phone reads.
- Added integration tests for encrypted backup, restore, wrong-password rejection and encrypted migration.

## 0.14.0 - 7z AES and Android encryption diagnostics
- Added encrypted 7z creation with AES and encrypted headers using `py7zr`.
- Added encrypted 7z inspection and extraction with password checks, path and duplicate validation, symlink/special-file rejection, staging and expanded-size limits.
- Extended read-only Android diagnostics for FBE/FDE, metadata encryption, filename encryption mode and `vold.decrypt`.
- Hardened archive paths against Windows reserved device names, alternate data streams and invalid trailing dots/spaces.
- Added tests for 7z adapter flows and unsafe archive names.

## 0.13.0 - Encrypted data support
- Added ACID VAULT encrypted backup container using scrypt key derivation and AES-256-GCM authenticated encryption.
- Added streaming encryption/decryption, authenticated restore, path validation, symlink rejection, file-count and expanded-size limits, and no-overwrite restore.
- Added safe ZIP / ZipCrypto and optional WinZip AES inspection and extraction with traversal, symlink, duplicate-path and archive-size checks.
- Added optional known-password decryption of encrypted Apple MobileSync backups via the external `pyiosbackup` package; no password guessing or device-lock bypass.
- Added a dedicated encrypted-data workspace and an iOS encrypted-backup decrypt action.
- Added automated tests for vault round-trips, wrong passwords, tampering, ZIP traversal and symlink rejection, and the optional iOS adapter.
- Added `cryptography`, `pyzipper` and `py7zr` dependencies; documented the GPL-3.0 status of the optional `pyiosbackup` integration.

## 0.12.0 - Device-to-device shared data transfer
- Added direct migration between two distinct authorized ADB devices using the PC as a staging point.
- Reuses the fixed shared-storage folder allow-list and the SHA-256 verified backup manifest.
- Retains the intermediate PC backup so the transfer can be inspected or retried later.
- Refuses identical source/target serials, invalid folder selections and overwriting files on the destination.
- Added source and target device selectors to the data backup workspace and a transfer result summary.
- Added automated tests for successful transfer, same-device rejection, staging path validation and folder allow-list enforcement.

## 0.11.0 - APK Manager, WhatsApp media backup and iOS backup discovery
- Added binary AndroidManifest.xml parsing for APK package and split metadata.
- Added preflight validation for split APK sets: package consistency, exactly one base APK, unique split names, file-count and aggregate-size limits.
- Added serial-scoped `adb install-multiple -r` installation with a confirmation summary in the APK Manager.
- Added tests for manifest parsing, mismatch detection, duplicate split detection, command construction and unauthorized devices.
- Added optional WhatsApp / WhatsApp Business public-media backup and restore profiles for legacy and Android 11+ storage layouts; private message databases and credentials remain excluded.
- Added automatic discovery of valid local iTunes / Apple Devices backup folders in common Windows locations, with safe skipping of incomplete and symlinked folders.
- Added an ADB app launcher for installed packages using Android’s fixed `LAUNCHER` category; it does not expose arbitrary shell commands.
- Split APK installation accepts individually selected APK files; `.apks` / `.xapk` container extraction is not included.

## 0.10.0 - Shared data backup and restore
- Added a guided backup of selected Android shared-storage folders (DCIM, Pictures, Movies, Music, Download, Documents, Recordings and Ringtones).
- Added a versioned JSON manifest with per-file size and SHA-256 fingerprints.
- Added integrity-checked restore with path validation and overwrite protection.
- Explicitly excludes private app data, account information, credentials, protected partitions and deleted-file recovery.
- Added automated tests for backup, manifest validation, path traversal protection, integrity checks and no-overwrite restore.
- Added local iOS backup inspection for unencrypted Apple MobileSync backups, file-index search, CSV export and selected-file export with SHA-256. Encrypted backups are only detected, not decrypted.
- Added read-only BusyBox / `su` binary presence checks and heuristic USB interface labels for Qualcomm, MediaTek, Samsung, Apple and Unisoc modes.

## 0.9.2 - Windows build hardening
- Added a reproducible Windows x64 build script.
- Added Inno Setup installer definition.
- Added GitHub Actions Windows workflow with compile checks, unit tests, PyInstaller packaging, installer creation, and SHA-256 manifest.
- Documented local and CI build paths and distinguished packaging checks from physical Android device validation.

## 0.9.1 - Release hardening
- Added a centralized application version constant.
- Added per-user rotating logs and a Tkinter callback exception handler.
- Added Windows x64 GitHub Actions packaging for the portable build and Inno Setup installer.
- Updated the local Windows build script to run tests and produce a portable ZIP with SHA-256.
- Added Windows build documentation.

## 0.9.0
- Added APK Manager: list installed packages, inspect package metadata, inspect single APK archives, calculate APK SHA-256, install/update a single APK, and uninstall only third-party packages after explicit confirmation.
- Added local Firmware Manager: recursive scan for ZIP/7Z/TAR/TAR.GZ/TGZ/IMG/payload.bin files, streaming SHA-256 fingerprints, and CSV export.
- Added direct handoff from Firmware Manager to ROM Inspector, IMG Analyzer and Payload Dumper.
- Updated navigation and Platform Tools path propagation for the new APK manager.
- Added automated tests for APK validation/install/uninstall restrictions and local firmware catalogue/hash/export.

## 0.8.0
- Implemented ADB File Manager for `/sdcard` and `/storage/emulated/0`.
- Added directory browsing, background Pull, Push with overwrite protection, and folder creation.
- Added installed package list export to CSV.
- Added APK backup for readable base/split APK files with a backup manifest.
- Added extended read-only Android diagnostics (build, ABI, Verified Boot, battery, storage, display, SELinux).
- Added confirmation steps for transfers, fail-closed overwrite checks and background task handling.
- Added automated tests and workflow documentation.

## 0.7.0
- Added guarded Recovery ADB Sideload and read-only Windows USB/PnP diagnostics.
