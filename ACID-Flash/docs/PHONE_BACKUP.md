# Zálohování telefonu

Nová záložka v sekci ANDROID (68. modul). Podzáložky: Bez rootu, Celková záloha,
Kontakty a zprávy, Nastavení a účty, Aplikace s daty, Soubory, Wi-Fi hesla,
Hesla a authenticator, Návody CZ a odkazy. Offline české návody a katalog
nástrojů jsou v `src/core/data/phone_backup_catalog.json`, logika
v `src/core/phone_backup.py`, UI v `src/ui/backup_pages.py`.

## Bez rootu

Podzáložka **Bez rootu** maximalizuje zálohu bez rootu: matice možností
pro konkrétní zařízení (root/Shizuku/Seedvault/companion detekce),
záloha všeho možného jedním kliknutím, spuštění Shizuku přes ADB, stav
Auto Backup/Seedvault přes `bmgr`, stažení exportu companion aplikace
přes USB. Companion (`companion/`) exportuje v telefonu kontakty, SMS,
hovory a seznam aplikací a nabídne ZIP přes Wi-Fi. Soukromá data
aplikací bez rootu nejdou (sandbox) – alternativy Seedvault/Auto
Backup, vlastní zálohy aplikací, Shizuku u podporovaných aplikací.

## Co umí

- **Kontakty a zprávy**: export kontaktů do vCard/CSV, SMS a historie hovorů
  do CSV/JSON přes content provider; návody pro WhatsApp/Telegram/Signal.
  Když Android shellu čtení nepovolí, aplikace to řekne a nabídne
  SMS Backup & Restore.
- **Nastavení a účty**: systémová nastavení (system/secure/global), seznam
  aplikací, přehled přihlášených účtů jen pro čtení (název + typ), s rootem
  Wi-Fi sítě a tapeta.
- **Aplikace se všemi daty**: APK balíčky vč. splitů, verze a instalátor;
  s rootem data z `/data/data` a `/data/user_de` (tar), obnova do jiného
  telefonu přes `install-multiple` + vrácení dat s vlastníkem a SELinux
  kontextem. Selektivní výběr aplikací, odhad velikosti, pokračování po
  přerušení, kontrola kompatibility cíle (ABI, verze Androidu, root).
- **Soubory**: fotky, hudba, videa, dokumenty, stažené a média
  WhatsApp/Telegramu; přírůstková záloha jen změněných souborů s indexem
  SHA-256.
- **Wi-Fi hesla**: s rootem čtení všech uložených sítí z
  `WifiConfigStore.xml`; export volitelně šifrovaný heslem, nebo
  nešifrovaný čitelný JSON/CSV (výchozí, s varováním). Bez rootu návod na
  QR sdílení sítě (Android 10+) a přenos přes Google zálohu/Seedvault.
  Obnova: plán s ručním přidáním/QR payloady, root zápis jen s varováním.
  Jen vlastní zařízení.
- **Hesla a authenticator**: návody pro Google Password Manager, Bitwarden,
  1Password, KeePass, Authy, Google/Microsoft Authenticator a Aegis;
  vlastní export lze uložit do balíčku; šifrování je volitelné a
  výchozí vypnuté, nešifrovaný export je plnohodnotná volba s varováním. Hesla ani TOTP semena
  se nikdy nedolují z cizích aplikací.
- **Celková záloha jedním kliknutím** s výběrem částí, historie záloh,
  plán pravidelné zálohy, ověření integrity.

## Přenosový balíček

Složka/ZIP s `manifest.json` (zařízení, Android, ABI, aplikace s verzemi
a SHA-256 každého souboru). Šifrování heslem je volitelné a výchozí
vypnuté u celkové zálohy, Wi-Fi exportu i exportu hesel/authenticatoru
(scrypt + AES-256-GCM, přípona `.acidbak`); nešifrovaný balíček je
plnohodnotná volba, jen s krátkým varováním v UI. Spolupráce s Neo Backup,
Swift Backup a Seedvault je popsaná v návodech.

## Limity poctivě

- Bez rootu soukromá data aplikací zálohovat nelze (sandbox);
  `adb backup` je od Androidu 12 prakticky mrtvé a většina aplikací má
  `allowBackup=false`.
- Tokeny účtů jsou vázané na zařízení (Keystore) a přenést nejdou;
  bankovní a 2FA aplikace si po obnově často vynutí nové ověření.
- Scoped storage skrývá soukromé složky aplikací bez rootu.
- Bez HW neověřeno: skutečná záloha/obnova na fyzickém telefonu,
  čtení WifiConfigStore.xml na různých výrobcích, content provider
  oprávnění podle verze Androidu.
