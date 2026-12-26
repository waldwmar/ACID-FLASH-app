# ACID FLASH v0.59.0

Windows desktop service toolkit for Android device diagnostics, management, backup and firmware work over ADB/Fastboot, with secondary iOS diagnostics. Open source under **GPL-3.0-only**. External tools are bundled — no separate downloads needed.

## Downloads

- **ACID-FLASH-Setup-0.59.0-x64.exe** — Windows x64 installer (Inno Setup), external tools included
- **ACID-FLASH-Portable-0.59.0-x64.zip** — portable build, no installation, external tools included
- **SHA256SUMS.txt** — SHA-256 checksums for both files

The binaries are not code-signed yet, so Windows SmartScreen may warn on first run. Verify the checksum before running.

## What's new — Debloater overhaul, fully offline

- **Complete catalog inside the app.** The full UAD-NG catalog (5,417 packages with descriptions, dependencies and risk levels) is bundled, so every debloater feature works offline. Catalog updates remain optional and explicit.
- **Removed packages are visible again** — a dedicated state/filter with one-click restore.
- **Import selections** from CSV/txt, including UAD-NG lists; matches are highlighted, missing packages reported.
- **Automatic journal + undo.** Every batch is journaled before it runs; the last batch can be reverted from the history view.
- **Disable-first workflow** — disabling is now the recommended primary action, with a test-first prompt before uninstalling riskier packages.
- **Name, version and size columns**, sortable, with a selection size total.
- **APK backup before removal** (base + splits, SHA-256 manifest), used for restore when install-existing fails.
- **Dynamic protection** of the device's current launcher, dialer, SMS app, browser, assistant and keyboard; OTA/update packages are flagged.
- **Presets** — named selections with device metadata and a diff preview before applying; built-in levels derived from UAD risk levels.
- **Expert root mode:** true deletion from /system on rooted devices — mandatory APK backup first (no backup, no deletion), typed confirmation, critical packages stay protected even with root, Magisk overlay fallback when /system is read-only, restore from backup in the UI.
- 937 automated tests, verified green on Windows CI.

## Notes

- ACID FLASH deliberately contains **no FRP, Activation Lock, MDM, Knox or finance-lock bypasses** — diagnostics, evidence collection and official/authorized routes only.
- Root deletion from /system is expert-only and can break OTA updates; keep the APK backup and be ready to reflash.
- Not yet verified on a physical device — please test on a spare device first and report issues.
