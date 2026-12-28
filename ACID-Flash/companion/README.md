# ACID FLASH Companion (Android)

Zdrojový projekt companion aplikace: HW testy (dotyk, senzory, audio,
kamera) a **zálohování bez rootu** – export kontaktů (vCard), SMS a
hovorů (JSON) a seznamu aplikací do
`Android/data/cz.acidflash.companion/files`, ZIP zálohy a stažení přes
Wi-Fi (HTTP server v místní síti, port 8765) nebo USB (PC aplikace si
export stáhne přes ADB pull v záložce Zálohování telefonu > Bez rootu).

Soukromá data jiných aplikací ani Wi-Fi hesla companion bez rootu číst
nemůže (sandbox Androidu); Wi-Fi sítě se přenášejí QR sdílením
(Android 10+) nebo Google zálohou/Seedvaultem.

APK se v tomto repozitáři nesestavuje – vyžaduje Android SDK; sestavení:
otevři složku v Android Studiu nebo `gradle assembleDebug`
s nainstalovaným SDK. Neověřeno na zařízení.
