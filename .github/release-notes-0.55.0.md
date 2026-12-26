# ACID FLASH v0.55.0

First public release of **ACID FLASH**, a Windows desktop service toolkit for Android device diagnostics, management, backup and firmware work over ADB/Fastboot, with secondary iOS diagnostics. Open source under **GPL-3.0-only**.

## Downloads

- **ACID-FLASH-Setup-0.55.0-x64.exe** — Windows x64 installer (Inno Setup)
- **ACID-FLASH-Portable-0.55.0-x64.zip** — portable build, no installation
- **SHA256SUMS.txt** — SHA-256 checksums for both files

The binaries are not code-signed yet, so Windows SmartScreen may warn on first run. Verify the checksum before running.

## Highlights

- Device detection and Device Intelligence, live Logcat with crash analysis
- Bugreport, batterystats and Perfetto inspection
- APK Manager including split APK / XAPK / APKS, debloater with UAD-NG catalogue
- ADB file manager, ACID VAULT encrypted backups (scrypt + AES-256-GCM)
- Flash Engine and queue for up to 32 partitions, payload dumper, IMG / dynamic partition / AVB tooling
- Magisk / KernelSU / APatch workflows, Lock Service Center
- iOS diagnostics, backup and restore via external tools
- 884 automated tests, verified green on Windows CI

## Notes

- External tools (ADB/Fastboot platform tools, iOS utilities, vendor tools) are **not bundled**; ACID FLASH uses tools you provide or install.
- ACID FLASH deliberately contains **no FRP, Activation Lock, MDM, Knox or finance-lock bypasses** — diagnostics, evidence collection and official/authorized routes only.
- Destructive operations are serial-scoped and confirmation-gated. Always keep a verified backup before flashing.

## What's new in this repository

- P1 fixes: build/launch scripts, Service Center navigation, service-core and provider adapter integration, hardened `.gitignore`
- GPL-3.0-only license and third-party notices
- Fixed Windows CI (test working directory, Windows path handling) with verified EXE and installer builds
