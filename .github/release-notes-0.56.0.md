# ACID FLASH v0.56.0

Windows desktop service toolkit for Android device diagnostics, management, backup and firmware work over ADB/Fastboot, with secondary iOS diagnostics. Open source under **GPL-3.0-only**.

## Downloads

- **ACID-FLASH-Setup-0.56.0-x64.exe** — Windows x64 installer (Inno Setup), external tools included
- **ACID-FLASH-Portable-0.56.0-x64.zip** — portable build, no installation, external tools included
- **SHA256SUMS.txt** — SHA-256 checksums for both files

The binaries are not code-signed yet, so Windows SmartScreen may warn on first run. Verify the checksum before running.

## What's new: bundled external tools

No more hunting for separate downloads — the tools ACID FLASH uses now ship in the repository (`tools/`) and inside the installer/portable ZIP, and the app finds them automatically (your own configured paths still take precedence):

- Android Platform-Tools 37.0.3 (adb, fastboot, …) and Build-Tools subset (aapt, aapt2, apksigner, zipalign)
- scrcpy 5.2
- payload-dumper-go 2.1.0
- libimobiledevice suite (idevice_id, ideviceinfo, idevicescreenshot, idevicesyslog, …)
- Google bundletool 1.18.3 with a bundled Temurin JRE 21 runtime
- Python embeddable 3.12.8 and AOSP `unpack_bootimg.py` / `avbtool.py`

Versions, sources, licenses and SHA-256 hashes are recorded in `tools/tools-manifest.json` and verified by CI on every build. License/NOTICE files ship next to the binaries.

Not bundled (no trustworthy Windows build exists): AOSP partition tools (lpdump, lpunpack, simg2img, …), ideviceinstaller, irecovery and idevicerestore — user-supplied copies remain supported. Proprietary vendor tools stay catalogue/launcher only.

## Also in this release

- Service Center is back in the main navigation
- Remote operations and USB diagnostics wired to the service-core layer (exact VID/PID classification for Qualcomm EDL / MediaTek BROM)
- Fixed build/launch scripts and hardened `.gitignore`
- 891 automated tests, verified green on Windows CI

## Notes

- ACID FLASH deliberately contains **no FRP, Activation Lock, MDM, Knox or finance-lock bypasses** — diagnostics, evidence collection and official/authorized routes only.
- Destructive operations are serial-scoped and confirmation-gated. Always keep a verified backup before flashing.
- Not yet verified on a physical device — please test on a spare device first and report issues.
