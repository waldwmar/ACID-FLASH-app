# ACID FLASH v0.67.0

## Zálohování telefonu
- Nová záložka **Zálohování telefonu** (68. modul, sekce ANDROID): celková záloha jedním kliknutím s výběrem částí, kontakty do vCard/CSV, SMS a historie hovorů do CSV/JSON, nastavení celého telefonu a přehled přihlášených účtů jen pro čtení.
- **Aplikace se všemi daty**: APK balíčky vč. splitů a s rootem uživatelská data a nastavení z `/data/data` a `/data/user_de`, aby šly přenést do jiného telefonu a nainstalovat i s daty; obnova s vlastníkem a SELinux kontextem, kontrola kompatibility (ABI, verze Androidu, root), selektivní výběr aplikací a pokračování po přerušení.
- **Soubory**: přírůstková záloha fotek, hudby, videí a dokumentů jen změněných souborů s SHA-256 indexem.
- **Wi-Fi hesla**: záloha všech uložených sítí s rootem z `WifiConfigStore.xml`, export šifrovaný i nešifrovaný (výchozí nešifrovaný s varováním), bez rootu QR sdílení sítě a Google záloha/Seedvault.
- **Správce hesel a authenticator**: návody pro Google Password Manager, Bitwarden, 1Password, KeePass, Authy, Google/Microsoft Authenticator a Aegis; vlastní export se ukládá do balíčku.
- Přenosový balíček s manifestem a SHA-256 hashi, historie a plán záloh, offline české návody vč. limitů Androidu.

## Bez rootu
- Nová podzáložka **Bez rootu** s maticí možností pro konkrétní zařízení (detekce root/Shizuku/Seedvault/companion) a zálohou všeho možného jedním kliknutím: kontakty, SMS, hovory, nastavení, účty, APK bez dat a soubory.
- Spuštění Shizuku přes ADB jedním kliknutím, stav Auto Backup/Seedvault přes bmgr, pokus o data aplikace přes adb backup s poctivým vysvětlením limitů.
- Companion aplikace v telefonu rozšířena o zálohovací exporty (kontakty vCard, SMS/hovory JSON, seznam aplikací, ZIP) a stažení přes Wi-Fi i USB.
- Soukromá data aplikací bez rootu nejdou (sandbox Androidu) – návod CZ popisuje nejlepší alternativy a přenos do jiného telefonu bez rootu.

## Šifrování volitelné
- Šifrování všech balíčků a exportů je volitelné a výchozí vypnuté; nešifrovaná záloha je plnohodnotná volba jen s krátkým varováním. Šifrovaná možnost (scrypt + AES-256-GCM, `.acidbak`) zůstává.

## Poznámky
- Tokeny účtů jsou vázané na zařízení a přenést nejdou; bankovní a 2FA aplikace si po obnově často vynutí nové ověření.
- Binárky nejsou podepsané, Windows SmartScreen může varovat. Ověřte SHA256SUMS.txt.
- Funkce zatím nejsou ověřené na fyzickém zařízení; testy a Windows CI procházejí.
