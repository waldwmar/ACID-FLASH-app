# ACID FLASH v0.68.0

## Párování s ACID FLASH APK (protokol 2)
- Desktopový párovací server pro Android aplikaci **ACID FLASH APK v0.2.0** (repozitář waldwmar/ACID-FLASH-apk): párování přes QR kód s tokenem v místní síti, registrace telefonu, stav operací, potvrzení citlivých operací na telefonu a příjem zálohovacích balíčků z telefonu.
- **Soubory oběma směry**: nabídka souborů z PC ke stažení do telefonu a příjem souborů z telefonu do PC.
- **APK fronta z PC**: aplikace zařazené na PC si telefon stáhne, ověří SHA-256, nainstaluje a výsledek instalace ohlásí zpět na PC.
- **Zálohy**: seznam záloh uložených na PC a jejich stažení do telefonu pro obnovu.
- **Sdílená historie** operací a přenosů na PC i v telefonu, zrušení operace z telefonu.
- **Vzdálené spuštění z telefonu**: požadavky na zálohu, instalaci, debloat nebo reboot se předávají do desktopového rozhraní; citlivé operace z desktopu dál čekají na potvrzení na telefonu.
- Ochrana před path traversal u přenášených souborů. Žádné obcházení zámků účtů ani FRP.

## Poznámky
- Pro funkce PC↔telefon je potřeba ACID FLASH APK v0.2.0 a obě zařízení ve stejné místní síti.
- Binárky nejsou podepsané, Windows SmartScreen může varovat. Ověřte SHA256SUMS.txt.
- Funkce zatím nejsou ověřené na fyzickém zařízení; testy a Windows CI procházejí.
