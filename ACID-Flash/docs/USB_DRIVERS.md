# USB ovladače – katalog, rozhodování a bezpečná instalace

Stránka **Ovladače USB** obsahuje průvodce, který pro každé připojené USB
zařízení určí správný ovladač. Rozhoduje **režim** (VID/PID + rozhraní), ne
značka telefonu: stejný Xiaomi potřebuje v ADB inbox WinUSB, ve fastbootu
Google ovladač, v EDL Qualcomm QUD a v BROM MediaTek VCOM.

## Jak se rozhoduje

PnP diagnostika čte kromě názvu a stavu i **problem code** a **navázaný
ovladač** (INF, verze, poskytovatel) přes `DEVPKEY_Device_*` vlastnosti:

| Stav | Význam | Akce |
|---|---|---|
| OK, MTP/RNDIS/funkční ADB | inbox ovladač Windows stačí | nic neinstalovat |
| kód 28 | ovladač chybí | instalace podle matice níže |
| kód 10/43 | zařízení nelze spustit | restart zařízení, kabel/port, pak přeinstalace |
| kód 52 | neplatný podpis | instalace podepsaného balíčku; ověřování podpisu se nikdy nevypíná |
| kód 22 | zařízení zakázané | povolit v PnP seznamu |
| špatná vazba | např. WinUSB/Zadig/Heimdall na Samsung Download nebo EDL | oprava se zálohou původního balíčku |

## Matice režim → ovladač

| Režim | Ovladač | Získání |
|---|---|---|
| MTP/PTP, RNDIS, funkční ADB | Windows inbox | nic |
| ADB/fastboot/recovery bez ovladače, Pixel | Google USB Driver | online přes sdkmanager po potvrzení SDK licence |
| Samsung Download/Odin (`04E8:685D`) | Samsung Android USB Driver | online z developer.samsung.com, ověření SHA-256 + podpisu, tichá instalace `/s` |
| Qualcomm EDL (`05C6:9008`) | Qualcomm QUD 1.00.95.10 (BSD-3) | **offline přibalený** v `tools/drivers/qualcomm-qud` (x64+ARM64) |
| MediaTek BROM/Preloader (`0E8D:0003/2000/2001`) | MediaTek VCOM | Windows Update / Microsoft Update Catalog |
| Unisoc download (`1782:4D00`) | Unisoc/SPRD SCI | jen katalog + import INF (oficiální veřejný zdroj neexistuje) |
| Sony Flashmode/fastboot | Sony Xperia ovladače | odkaz na oficiální zdroj, upřesnitelný podle modelu |
| Huawei/Honor HDB | HiSuite | online z consumer.huawei.com, ověření SHA-256, interaktivní instalace |
| Motorola ADB/fastboot | Motorola Mobile Drivers | winget `Motorola.MobileDrivers` |
| Apple normální/recovery/DFU | Apple Devices | Microsoft Store / winget `9NP83LWLPZ9K` |
| LG download/ADB | LG Mobile | jen katalog + import INF |
| libusb vazba na vyžádání nástroje | Zadig/libwdi (GPL-3) | **offline přibalený**, jen expertní akce s varováním |

Proprietární ovladače se nikdy nepřibalují. Katalog je v
`src/core/data/driver_catalog.json` (zdroj, verze, velikost, licence, způsob
získání, připnutý SHA-256 tam, kde ho lze ověřit) a lze ho explicitně
aktualizovat z repozitáře; offline kopie zůstává zálohou.

## Bezpečná instalace

- Nic se nestahuje ani neinstaluje bez potvrzení; dialog ukazuje zdroj,
  verzi a velikost. Google ovladač navíc vyžaduje potvrzení SDK licence.
- Stažené soubory se ověřují připnutým SHA-256 a/nebo Authenticode
  vydavatelem; při nesouladu se smažou a nic se neinstaluje.
- Před zásahem se pokusí vytvořit bod obnovení Windows a exportovat
  navázaný balíček (`pnputil /export-driver`) do
  `%LOCALAPPDATA%\ACIDFlash\drivers\backups`.
- Elevované kroky běží v jedné dávce s jedním UAC promptem; po instalaci
  se zařízení znovu ověří v PnP seznamu.
- Každá akce se zapisuje do historie
  (`%LOCALAPPDATA%\ACIDFlash\drivers\driver-history.json`); návrat
  přeinstaluje exportovaný původní balíček.
- **Servisní sada** připraví PC najednou: Qualcomm QUD, Samsung, MediaTek
  (Windows Update), Google, Motorola a Apple; Zadig se sám nespouští.
- ARM64: Qualcomm, Samsung, Google a Apple varianty existují; MediaTek a
  Motorola ARM64 nemají a aplikace to předem ohlásí.

## Zadig (expertní)

Zadig nahrazuje vazbu libovolného VID/PID WinUSB/libusbK a vkládá
self-signed certifikát do úložiště Windows. Špatná volba odpojí myš,
klávesnici nebo COM port. Spouští se jen samostatnou expertní akcí
s varováním a bodem obnovení; nikdy automaticky ani v servisní sadě.
