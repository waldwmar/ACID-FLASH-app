# ACID FLASH v0.58.0

Windows desktop service toolkit for Android device diagnostics, management, backup and firmware work over ADB/Fastboot, with secondary iOS diagnostics. Open source under **GPL-3.0-only**. External tools are bundled — no separate downloads needed.

## Downloads

- **ACID-FLASH-Setup-0.58.0-x64.exe** — Windows x64 installer (Inno Setup), external tools included
- **ACID-FLASH-Portable-0.58.0-x64.zip** — portable build, no installation, external tools included
- **SHA256SUMS.txt** — SHA-256 checksums for both files

The binaries are not code-signed yet, so Windows SmartScreen may warn on first run. Verify the checksum before running.

## What's new

- **One-click emulator setup.** No Android SDK yet? The wizard on the Android SDK & Emulator page downloads the official Android Command-line Tools from Google (pinned build, SHA-256 verified, no admin rights), installs the emulator and a system image (default API 37.0 google_apis x86_64, ~1+ GB download) with sdkmanager running on the bundled JRE, creates an AVD, boots it and connects over ADB. Google SDK licenses are accepted only after your explicit confirmation. No Android Studio or JDK required.
- **Genymotion Desktop integration.** Detects an existing Genymotion installation, lists virtual devices via gmtool, starts/stops them and connects over ADB. Genymotion Personal Use is free with a Genymotion account (personal use only, proprietary — not bundled; the app links you to the official download).
- 912 automated tests, verified green on Windows CI.

## Notes

- ACID FLASH deliberately contains **no FRP, Activation Lock, MDM, Knox or finance-lock bypasses** — diagnostics, evidence collection and official/authorized routes only.
- Destructive operations are serial-scoped and confirmation-gated. Always keep a verified backup before flashing.
- Not yet verified on a physical device — please test on a spare device first and report issues.
