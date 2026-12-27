# ACID FLASH v0.61.0

Windows desktop service toolkit for Android device diagnostics, management, backup and firmware work over ADB/Fastboot, with secondary iOS diagnostics. Open source under **GPL-3.0-only**. External tools are bundled — no separate downloads needed.

## Downloads

- **ACID-FLASH-Setup-0.61.0-x64.exe** — Windows x64 installer (Inno Setup), external tools included
- **ACID-FLASH-Portable-0.61.0-x64.zip** — portable build, no installation, external tools included
- **SHA256SUMS.txt** — SHA-256 checksums for both files

The binaries are not code-signed yet, so Windows SmartScreen may warn on first run. Verify the checksum before running.

## What's new

### Integrated USB drivers with mode-based selection

- Detects each device's driver state (OK / missing / wrong binding / not starting / bad signature) and recommends the right driver for its mode, not its brand.
- Inbox Windows drivers where they suffice; Google USB for ADB/fastboot/recovery; Samsung for Download mode; **Qualcomm QUD bundled offline** for EDL 9008; MediaTek VCOM via Windows Update; Apple Devices for normal/Recovery/DFU; expert Zadig bundled offline.
- Drivers that cannot be bundled are downloaded from the official source after your confirmation, with signature/hash verification, a restore point, backup and rollback. Service set installs the whole workshop kit in one click.

### ROM branch

- Recognizes the connected device and offers **official and unofficial ROMs in EU/Global versions**: LineageOS, crDroid, Evolution X, GrapheneOS, Pixel factory/OTA/beta, Xiaomi EEA/Global recovery and fastboot, /e/OS, CalyxOS, iodéOS, xiaomi.eu, GSI and more, with beta channels as an explicit filter.
- Direct download with resume and hash verification, package classification, and recipe-based flashing (sideload, factory, fastboot/fastbootd, hybrid, GSI/DSU) with anti-rollback, region and mandatory-backup gates. Scripts from packages are never executed.
- **Samsung firmware via FUS** (model + CSC, EUX default; Samsung now requires a device IMEI/serial for the download step) and **Odin protocol** for Download mode, EDL Firehose and SP Flash planning.
- Catalog of official OEM tools (Samsung Smart Switch, Sony Xperia Companion, Motorola Software Fix, Huawei HiSuite, OnePlus/OPPO/realme guidance) with install detection and official sources.
- 1038 automated tests, verified green on Windows CI.

## Notes

- ACID FLASH deliberately contains **no FRP, Activation Lock, MDM, Knox or finance-lock bypasses** — diagnostics, evidence collection and official/authorized routes only. Flashing requires an unlocked bootloader or an official path.
- Not yet verified on a physical device — please test on a spare device first and report issues.
