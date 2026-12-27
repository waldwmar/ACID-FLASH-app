# Větev ROM – stažení a flashování

Stránka **ROM** rozpozná zařízení podle codename, prohledá oficiální i neoficiální zdroje a nabídne přímé stažení nebo oficiální odkaz. Vždy se preferují evropské (EEA/EUX/RETEU) nebo globální verze; beta kanály jsou explicitní volba.

## Zásady

- ROM se **nepřibalují ani nemirrorují**. Stahují se přímo od výrobce/projektu na pokyn uživatele, po potvrzení, s ověřením SHA-256/MD5, pokud ho zdroj uvádí.
- Skripty z balíčků (`.bat`/`.sh`) se **nikdy nespouštějí**; kroky vykonává aplikace vlastními adb/fastboot příkazy podle deklarativního receptu.
- Flash jen na **odemčený bootloader** nebo oficiální cestou (OTA sideload, oficiální nástroj). Žádné obcházení zámků, FRP ani autorizace výrobce.
- Před destruktivním flashem: kontrola codename a regionu, anti-rollback (Xiaomi anti index, Samsung binary, SPL), baterie a **povinná záloha** včetně boot/init_boot/vendor_boot/vbmeta.

## Zdroje

Oficiální: Google Pixel (factory/OTA/beta), Xiaomi/Redmi/POCO (recovery + fastboot, EEA `EUXM` / Global `MIXM`), Fairphone, ASUS, Nothing, Samsung přes vlastní FUS modul (model + CSC, výchozí EUX).
Neoficiální / jiné OS: LineageOS, crDroid, Evolution X, GrapheneOS, CalyxOS, /e/OS, iodéOS, xiaomi.eu, GSI (TrebleDroid). Katalog zdrojů je offline v `src/core/data/rom_sources.json`; indexy se stahují online při hledání.

## Typy balíčků a metody

A/B OTA (payload.bin) a non-A/B recovery ZIP přes sideload; factory ZIP (Pixel/GrapheneOS/CalyxOS) a fastboot ZIP přes fastboot/fastbootd včetně slotů; Xiaomi fastboot TGZ (nikdy `flash_all_lock` cross-region); hybrid xiaomi.eu; initial images + sideload; GSI `system.img` přes fastbootd nebo DSU; Samsung BL/AP/CP/CSC/HOME_CSC přes vlastní Odin protokol (CSC maže data, HOME_CSC je zachová); MediaTek scatter jen Download Only (nikdy Format All). Boot/init_boot/vendor_boot se extrahují z payloadu přesně odpovídajícího buildu.

## Samsung FUS a Odin

Vlastní implementace protokolu podle veřejného popisu (inspirace MIT Bifrost a Apache-2.0 samloader, žádný převzatý kód): dotaz na nejnovější firmware podle modelu+CSC, stažení `.enc4` s resume a ověřením CRC, dešifrování na ZIP. Samsung od 2026 může vyžadovat IMEI/serial zařízení shodný s modelem/CSC. Odin protokol: handshake, PIT, kontrola MD5 a SW REV, flash slotů s potvrzením; re-partition se neprovádí.

## Oficiální nástroje výrobců

Katalog v `src/core/data/oem_tools.json`: Samsung Smart Switch, Sony Xperia Companion, Motorola Software Fix, Huawei HiSuite, OnePlus/OPPO/realme oficiální OTA cesta. Proprietární nástroje se nepřibalují – stáhnou se z oficiálního zdroje po potvrzení, nebo se otevře oficiální odkaz. Odin a MSM Download Tool nejsou veřejně distribuované; aplikace to jasně uvádí a nabízí vlastní FUS/Odin protokol, resp. oficiální cestu.

## EDL a SP Flash

Qualcomm EDL: Sahara/Firehose s loaderem dodaným a ověřeným uživatelem; bez loaderu jen diagnostika. MediaTek: BROM handshake, parsování scatteru a validovaný Download Only plán (chráněné oddíly nvram/nvdata/seccfg/frp se nikdy nezařazují); zápis přes DA odkazuje na oficiální SP Flash Tool. Autorizace výrobce se neobchází.

## Ověření

Adaptéry, recepty, brány a protokoly jsou ověřené mock testy a živými indexy (LineageOS, crDroid, GrapheneOS, Xiaomi, GSI, FUS metadata). FUS stažení, Odin flash, EDL Firehose a MTK BROM zbývá ověřit na reálném zařízení.
