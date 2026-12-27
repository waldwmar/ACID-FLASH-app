# ACID FLASH v0.60.0

Windows desktop service toolkit for Android device diagnostics, management, backup and firmware work over ADB/Fastboot, with secondary iOS diagnostics. Open source under **GPL-3.0-only**. External tools are bundled — no separate downloads needed.

## Downloads

- **ACID-FLASH-Setup-0.60.0-x64.exe** — Windows x64 installer (Inno Setup), external tools included
- **ACID-FLASH-Portable-0.60.0-x64.zip** — portable build, no installation, external tools included
- **SHA256SUMS.txt** — SHA-256 checksums for both files

The binaries are not code-signed yet, so Windows SmartScreen may warn on first run. Verify the checksum before running.

## What's new — database of all phones, offline

- **55,193 Android devices** from the Google Play supported-devices list (brand, marketing name, codename, model) bundled in the app — practically every certified Android phone, tablet, TV box and watch that exists.
- **812 LineageOS specification records** (SoC, RAM, storage, display, battery, release year, variants) with links to the LineageOS wiki and GSMArena search.
- **USB identification for every manufacturer**: VID/PID database with mode mapping (ADB, fastboot, MTP, EDL, BROM/Preloader, Download mode) — a dead phone on USB now gets a name and a mode, not just a hex pair.
- **277,523 IMEI TAC codes** for identification from IMEI (only the first 8 digits are used for the lookup, the IMEI itself is never stored).
- **190 iOS models** by product type.
- Connected devices are identified by codename+model over ADB (now including chipset properties), by product in fastboot, or by USB VID/PID. Search covers name, model, codename, TAC and VID:PID.
- Your own per-model service notes (firmware sources, test points, known issues) with JSON import/export.
- Everything works offline (~3 MB of data); updates are optional and explicit.
- 945 automated tests, verified green on Windows CI.

## Notes

- ACID FLASH deliberately contains **no FRP, Activation Lock, MDM, Knox or finance-lock bypasses** — diagnostics, evidence collection and official/authorized routes only.
- Not yet verified on a physical device — please test on a spare device first and report issues.
