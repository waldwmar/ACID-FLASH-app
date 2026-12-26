# ACID FLASH v0.57.0

Windows desktop service toolkit for Android device diagnostics, management, backup and firmware work over ADB/Fastboot, with secondary iOS diagnostics. Open source under **GPL-3.0-only**. External tools are bundled — no separate downloads needed.

## Downloads

- **ACID-FLASH-Setup-0.57.0-x64.exe** — Windows x64 installer (Inno Setup), external tools included
- **ACID-FLASH-Portable-0.57.0-x64.zip** — portable build, no installation, external tools included
- **SHA256SUMS.txt** — SHA-256 checksums for both files

The binaries are not code-signed yet, so Windows SmartScreen may warn on first run. Verify the checksum before running.

## What's new

- **BusyBox / Device Policy audit is back.** This read-only diagnostic tab (Device Management → BusyBox / Správa politik) was lost during the 0.47.1 source reconstruction and has been restored from 0.47.0: BusyBox detection in PATH and via `su`, version and applet listing, root availability, and Device Owner / Profile Owner / policy controller parsing from `dumpsys device_policy`. Serial-scoped, installs nothing, changes no policies, and is not evidence of FRP state.
- **Changelog history restored** back to 0.7.0 (51 versions).
- 897 automated tests, verified green on Windows CI.

## Notes

- ACID FLASH deliberately contains **no FRP, Activation Lock, MDM, Knox or finance-lock bypasses** — diagnostics, evidence collection and official/authorized routes only.
- Destructive operations are serial-scoped and confirmation-gated. Always keep a verified backup before flashing.
- Not yet verified on a physical device — please test on a spare device first and report issues.
