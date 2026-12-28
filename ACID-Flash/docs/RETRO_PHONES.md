# Retro telefony

Nová větev ACID FLASH pro klasické (feature) telefony – Nokia, Sony
Ericsson, Motorola, Samsung, Siemens, LG a další, včetně platforem
MediaTek/Spreadtrum, na kterých běží řada levných modelů. Stránka
**Retro telefony** v hlavní navigaci (skupina RETRO) má pět záložek:
Modely, Tajné kódy, Detekce a správa, Obsah a Firmware a servis.

Základní zásady větve:

- **Offline katalogy.** Modely, kódy, nástroje, zdroje firmware a
  obsahu, kabely/ovladače, custom úpravy, průvodci i přehled jiného OS
  jsou přibalené v aplikaci (`src/core/data/retro_models.json.gz`,
  `retro_codes.json`, `retro_catalogs.json`, `retro.meta.json`).
  Aplikace sama nic nestahuje; webové odkazy se otevírají až po
  kliknutí uživatele.
- **Žádné obcházení zámků.** Aplikace negeneruje odblokovací kódy,
  neobchází SIM lock, FRP ani jiné zámky a nenabízí postupy k jejich
  prolomení (viz hranice u tajných kódů níže).
- **Firmware se automaticky neflashuje.** Záložka Firmware a servis
  vede průvodcem pro danou platformu a katalogem nástrojů; samotný
  zápis dělá uživatel ověřeným nástrojem platformy.
- **Destruktivní akce s potvrzením.** Odeslání SMS a přidání kontaktu
  přes AT vyžadují explicitní potvrzení, rizikové kódy varování.

## Platformy

Katalog modelů pokrývá mimo jiné:

- **Nokia** – DCT3/DCT4 (klasické modely typu 3310, 1100), BB5,
  Series 40 (S40) a Series 60 / Symbian (S60). Firmware se skládá
  z částí MCU/PPM/CNT a musí sedět RM kód konkrétního modelu.
- **Sony Ericsson** – platformy DB2010/DB2020 (A1) a DB3150/DB3210/
  DB3350 (A2) s fastport konektorem. Firmware = MAIN (`.mbn`) + FS
  (`.fbn`) + CDA custom pack, musí sedět CID.
- **Motorola** – P2K platformy s mini-USB, bootloader režim
  (`*` + `#` + zapnutí), Java aplikace někdy vyžadují povolení
  v seem úpravách.
- **Samsung, LG, Siemens, Alcatel/TCL, Huawei, ZTE, Philips, Sharp**
  – servisní režimy a nástroje se liší podle čipsetu modelu
  (Infineon, Qualcomm, MediaTek, Spreadtrum…), katalog u modelu
  uvádí platformu, konektor, formát firmware a doporučený nástroj.
- **MediaTek (MTK) a Spreadtrum/Unisoc** – čipsety mnoha levných
  telefonů; COM port v zapnutém stavu, preloader/BROM resp. bootrom
  režim pro flash. Před flashováním zálohovat NVRAM/IMEI oblast.

U každého modelu katalog uvádí značku, platformu, rok, displej,
podporu Javy (MIDP/CLDC), konektor, baterii, pásma, poslední známý
firmware, jeho formát a nástroj, rizika a odkazy. Záznam v katalogu
není zárukou kompatibility konkrétní regionální varianty – před
zásahem vždy ověřit přesný model (u Nokie RM kód, u Sony Ericssonu
CID a CDA).

## Kabely a ovladače

Záložka Detekce a správa doporučí podle platformy kabel, ovladač,
režim připojení a nástroj; katalog kabelů/ovladačů je i v záložce
Firmware a servis. Typické případy:

- **USB kabel výrobce** (Nokia CA-53/CA-101, Sony Ericsson
  DCU-60/DCU-65 fastport, Motorola mini-USB…) + PC Suite / ovladač
  výrobce; telefon v režimu PC Suite / COM port se pak řídí AT
  příkazy.
- **USB-serial kabely** (čipy Prolific PL2303, FTDI, Silicon Labs
  CP210x, WCH CH340) pro starší modely se sériovým rozhraním
  (FBUS/MBUS, UART). Aplikace podle VID/PID pozná, že jde o kabel,
  ne o telefon, a doporučí ovladač čipu. U levných kopií čipů pozor
  na nekompatibilní ovladače (žlutý trojúhelník, kód 10).
- **Servisní kabely a boxy** pro flash režim (Nokia FBUS, Samsung
  UART apod.) – aplikace je jen katalogizuje, nepřibaluje je ani
  proprietární servisní software.

Identifikace USB VID:PID funguje offline z vestavěné retro mapy
výrobců, známých servisních režimů a čipů kabelů; neznámé VID
aplikace přizná a odkáže na obecnou USB databázi (Databáze zařízení)
nebo identifikaci přes COM port a AT příkaz `ATI`.

## Offline katalogy

Data čte modul `src/core/retro_catalog.py` (`RetroCatalog`):

- `retro_models.json.gz` – modely (značka, model, typ, rok,
  platforma, displej, Java, konektor, baterie, pásma, firmware,
  rizika, odkazy);
- `retro_codes.json` – tajné/servisní kódy (viz policy níže);
- `retro_catalogs.json` – sekce `tools`, `firmware_sources`,
  `content_sources`, `cables_drivers`, `custom_mods`, `guides`,
  `other_os`;
- `retro.meta.json` – počty a hashe dat.

Chybějící nebo poškozený soubor katalogu neznamená pád aplikace –
příslušné seznamy jsou prázdné a stránka to ohlásí. Všechny seznamy
jsou kopie, UI nemůže přibalená data přepsat.

## Tajné kódy a policy hranice zámků

Záložka Tajné kódy filtruje podle značky, textu a maximálního rizika.
U každého kódu je vidět riziko (0–4, resp. info/low/medium/high/
critical) a policy. Kódy se **pouze zobrazují a kopírují** – aplikace
je nikdy sama nevytočí ani neodešle do telefonu.

Policy se vynucuje už při načtení katalogu, bez ohledu na obsah
datového souboru. Kód se do UI dostane, jen když:

- jeho `lock_effect` je `none`, `shows_status`,
  `official_code_entry` (kód jen otevře oficiální zadávací obrazovku
  telefonu pro kód, který uživatel legitimně má – nikdy ho
  nepočítá) nebo `factory_reset`, a současně
- jeho `policy` je `allow`, `allow_with_warning` nebo `warning_only`.

Cokoli, co by generovalo odblokovací kód nebo obcházelo zámek, se
při načtení zahodí a do UI se nedostane. Počet zahozených kódů
katalog eviduje pro diagnostiku.

Varování v UI:

- u rizika **3 a vyššího** (high/critical) se zobrazí výrazné
  varování a kopírování kódu vyžaduje potvrzení;
- u **factory resetu** a kódů se ztrátou dat varování výslovně
  upozorní na smazání kontaktů, SMS a nastavení a na nutnost zálohy
  a ověření modelu.

## Detekce a správa: AT, Gammu, OBEX

Modul `src/core/retro_device.py`:

- **COM porty** – výpis přes pyserial (závislost `pyserial>=3.5`),
  včetně popisu, výrobce a VID/PID; port lze zadat i ručně
  (`COM3`, `/dev/ttyUSB0`). Baud rate se volí v UI (výchozí 115200).
- **AT klient** (`ATClient` nad sériovým transportem) – identifikace
  (`ATI`, výrobce/model/revize; IMEI se zobrazuje jen maskované
  a používá se z něj jen TAC pro identifikaci typu), baterie
  (`AT+CBC`), signál (`AT+CSQ`), kontakty (`AT+CPBR`), přidání
  kontaktu (`AT+CPBW`), seznam SMS a odeslání SMS v textovém režimu
  (`AT+CMGF=1`, `AT+CMGL`, `AT+CMGS`). Odeslání SMS i přidání
  kontaktu vyžadují potvrzení v UI; odeslání může být zpoplatněno
  operátorem. Rozsah AT sady se liší model od modelu – co telefon
  neumí, ohlásí chybu, aplikace nic nepředstírá.
- **Gammu** – volitelný externí nástroj pro správu kontaktů/SMS.
  Aplikace ho nepřibaluje; záložka zjistí, zda je `gammu` v PATH,
  a případně ukáže cestu. Bez Gammu funguje AT správa výše.
- **OBEX** – přenos souborů (JAR/JAD, témata, obrázky, vCard) přes
  Bluetooth/USB OBEX aplikace sama neimplementuje. K tomu slouží
  PC Suite výrobce, MyPhoneExplorer (Sony Ericsson a další) nebo
  prostý Bluetooth OBEX push z operačního systému, pokud ho model
  podporuje. Katalog zdrojů obsahu a nástrojů na tyto cesty odkazuje.

## Obsah: hry, aplikace, témata

Záložka Obsah obsahuje katalog zdrojů her/aplikací a dalšího obsahu
(odkazy se otevírají až po kliknutí; autorská práva k hrám a
aplikacím zůstávají jejich tvůrcům, aplikace žádný obsah nepřibaluje)
a lokální nástroje modulu `src/core/retro_content.py`:

- **Kontrola JAR** – manifest MIDletu (název, verze, výrobce,
  MIDlet-1, profil MIDP/CLDC, oprávnění) a varování, např. chybějící
  vstupní třída. Před instalací ověřit verzi MIDP/CLDC a rozlišení
  displeje modelu.
- **Kontrola firmware souborů** – Sony Ericsson (MAIN/FS/CDA, CID)
  a Nokia (MCU/PPM/CNT, očekávané RM lze zadat) – kontrola, zda sada
  souborů patří k sobě a k modelu, před použitím v servisním
  nástroji. Soubory se jen čtou, nic se neflashuje.
- **Generátor JAD** – deskriptor k JAR (název/verze/výrobce
  z manifestu, skutečná velikost a URL JAR souboru).
- **Generátory témat** – Nokia `.nth` (ZIP + `theme.xml`) a Sony
  Ericsson `.thm` (TAR + `Theme.xml`) z vlastního obrázku,
  s přepočtem na typické rozlišení displeje.

## Firmware a servis

Záložka Firmware a servis nabízí:

- **Průvodce podle platformy** – postup, požadavky, rizika a nástroj
  pro danou platformu (např. Nokia BB5 přes Phoenix/JAF/BEST, Sony
  Ericsson A1/A2 přes XS++/SETool/A2 uploader, Motorola P2K přes
  RSD Lite, MTK přes SP Flash Tool). Proprietární servisní nástroje
  aplikace nepřibaluje, jen je katalogizuje a odkazuje.
- **Katalog nástrojů** – PC Suite výrobců, MyPhoneExplorer, Gammu
  a servisní nástroje s poznámkami k platformám a licencím.
- **Zdroje firmware** – kde firmware legálně hledat; před stažením
  a použitím vždy ověřit přesný model, region/jazyk (PPM/CDA/CNT),
  verzi a hash, a zálohovat data i původní firmware/NVRAM, kde to
  platforma umožňuje. Downgrade a cizí region mohou telefon
  poškodit nebo uzamknout.
- **Custom úpravy** – viz níže.
- **Kabely a ovladače** – stejný katalog jako doporučení v záložce
  Detekce a správa.

## Custom úpravy

Katalog custom úprav (patchování firmware, seem úpravy Motoroly,
úpravy menu/ikon, odstranění brandingu operátora, povolení Java
instalace apod.) u každé položky uvádí platformu, nástroj, obtížnost
a rizika. Úpravy zásadně vyžadují zálohu původního firmware a dat;
špatný patch nebo cizí verze firmware může telefon brick-nout a
obnova pak často vyžaduje servisní box. Aplikace úpravy sama
neprovádí – jen je katalogizuje a odkazuje na postupy. Úpravy, které
by obcházely zámky nebo ochranu operátora/výrobce, do katalogu
nepatří.

## Jiný OS

Sekce Jiný OS vysvětluje, co na retro telefonech reálně jde a nejde:
na uzavřených platformách (DCT/BB5, A1/A2, P2K…) jiný operační
systém nainstalovat nelze – firmware je podepsaný/monolitický a
bootloader cizí kód nespustí. Výjimky a blízké cesty katalog popisuje
jednotlivě, například Symbian S60 aplikace a custom firmware,
Java MIDP aplikace jako „druhý život“ telefonu, Rockbox na
podporovaných přehrávačích, případně Linux na vybraných modelech
s otevřenějším hardwarem. Cílem je realistické očekávání, ne slib
Androidu na Nokii 3310.

## Offline grafika (vlastní kresba)

Stránka Retro telefony má přibalenou vlastní offline grafiku
(`src/core/data/retro_graphics/`, manifest s popisy a SHA-256 hashi;
generuje opakovatelný `scripts/build_retro_graphics.py`). Vše je
kreslené v Pillow – žádné cizí fotografie ani obrázky, značky jsou
uvedené jen jako textový popis typu zařízení. API pro UI je
`src/core/retro_graphics.py`; chybějící grafika stránku neshodí,
jen se obrázky nezobrazí.

- **Obrázky telefonů** (13, 480×640 PNG) podle typu/platformy:
  Nokia candybar, Communicator/QWERTY, Nokia slider, dotykový
  Symbian (5800 styl), Sony Ericsson candybar a Walkman slider,
  obecné véčko, Motorola RAZR styl, Samsung slider, Siemens
  candybar, MTK a Spreadtrum feature phone a obecný retro telefon.
  U detailu modelu v záložce Modely se obrázek vybírá podle značky,
  platformy a tvaru z katalogu (tvar má přednost před značkou,
  fallback je obecný telefon); displej nese typické rozlišení.
- **Grafické postupy tlačítek** (10 animovaných GIF 360×480 +
  krokové PNG) v záložce Tajné kódy: Sony Ericsson servisní menu
  `>*<<*<*` a stav zámků `<**<` (jen zobrazení stavu), Nokia hard
  formát (zelené + `*` + `3` + Power) a formát `*#7370#`, Motorola
  bootloader `*` + `#` + Power, MTK boot key a Spreadtrum boot
  (držení tlačítka + USB), Samsung full reset `*2767*3855#`
  s varovným rámečkem (okamžitý reset bez potvrzení), Siemens
  tovární nastavení `*#9999#` a LG servisní menu `2945#*#`.
  Klávesnice zvýrazňuje aktuální tlačítko, je vidět číslo kroku,
  popis kroku i riziko 0–4; postupy lze přehrát i procházet po
  krocích. Žádný postup negeneruje odblokovací kód – policy
  (`service_menu` / `shows_status` / `factory_reset` / `boot_mode`)
  se vynucuje při načtení manifestu. Výběr kódu v tabulce
  odpovídající postup sám otevře.
- **Schémata a diagramy** (8, 720×520) v záložkách Detekce
  a správa a Firmware a servis: pinout Nokia Pop-Port (14
  kontaktů) a Sony Ericsson FastPort (12 kontaktů), rozdíl
  DKU-2 vs. CA-42, Siemens DCA-510/Lumberg, mini-USB Motorola
  P2K, diagram připojení telefon–kabel–PC, grafická stupnice
  rizika 0–4 a časová osa platforem 1999–2012. Pinouty jsou
  orientační schémata – před pájením vlastního kabelu ověř
  zapojení konkrétního modelu.
- **Ikony platforem** (6, 240×240): Nokia DCT/BB5, Sony Ericsson
  A1/A2, MediaTek MTK, Spreadtrum/Unisoc, Motorola P2K a Siemens.

## Neověřeno bez hardwaru

Větev je ověřená testy katalogů, parserů AT odpovědí a generátorů
souborů a GUI smoke testem, **ne na fyzických retro telefonech**.
Neověřené zůstává zejména:

- skutečná AT komunikace s konkrétními modely (rozsahy AT sad,
  kódování SMS/kontaktů, chování při chybách),
- výpis COM portů a ovladače kabelů na reálném Windows,
- instalace vygenerovaných témat/JAD a kontrola firmware sad proti
  reálným balíčkům jednotlivých výrobců,
- postupy průvodců na živých zařízeních včetně flash režimů.

Před zásahem do vzácného kusu proto zálohovat vše, co zálohovat jde,
a postup nejdřív ověřit na postradatelném telefonu stejné platformy.
