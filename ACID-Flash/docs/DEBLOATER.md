# Android Debloater (rootless + expert root mode)

ACID FLASH Debloater manages preinstalled Android packages through an already-authorized ADB connection. The normal mode does not need root, bootloader unlock, recovery mode, or a resident phone application. It is user/profile-scoped: choose the Android user ID before viewing or changing package state.

**Everything works offline.** The complete UAD-NG catalogue (all package descriptions, dependencies and removal levels) ships inside the application as `src/core/data/uad_lists.json` (snapshot date and SHA-256 in `src/core/data/uad_lists.meta.json`). The only network action is the explicit catalogue update button; when offline it reports the error and the bundled/downloaded catalogue stays in use. Presets, import/export, the journal, backups, restore and root deletion never touch the network.

## Workflow

1. Enable Developer options and USB debugging or Wireless debugging on the device. Pair/connect it through the existing **Bezdrátové ADB** workflow when using Wi-Fi. Approve the host key on the phone.
2. Open **Debloater**, select an ADB device and load Android users. ACID FLASH asks ActivityManager for the active foreground user and falls back to the older `am get-current-user` command if needed. Confirm the selected Android user/profile, then load packages. The default list contains system packages only.
3. The catalogue card shows which copy is in use: the bundled snapshot (with its date) or a downloaded cache under `%APPDATA%\ACIDFlash\cache\uad_lists.json` (a valid downloaded cache wins). **Stáhnout / aktualizovat databázi** performs an explicit GET to the UAD-NG community `uad_lists.json`; after the update the UI reports how many records were added, removed and changed compared with the previous copy.
4. Review the package description, removal level, source, dependencies and `neededBy` relationships. Search and filter by source, level and state — including **Odebráno** (packages removed for this profile, discovered via `pm list packages -s -u`). Click a column heading to sort. The selection survives filter changes. `Unknown` means the package was not found in the community database, not that it is safe.
5. **Disable-first is the recommended path**: the primary action is **Vypnout vybrané (doporučeno)**. When uninstalling Advanced-or-riskier packages, the confirmation dialog first offers to disable them and test the phone for a few days instead.
6. Select packages and choose **Vypnout**, **Odebrat pro tento profil**, **Povolit** or **Obnovit vybrané odebrané** (restore of removed packages via `install-existing`, with `enable` fallback). Expert, Unsafe and unknown packages additionally require the option to be enabled and the typed confirmation `RIZIKO`.
7. **Import výběru** loads a CSV/txt file (one package per line, or the first CSV column — compatible with the ACID FLASH export and UAD-NG exports), selects the matches and reports packages missing from the current profile plus invalid lines. The file is size-limited and package names are validated. Import itself changes nothing on the device.
8. Export the selection or save a snapshot before changing packages. The snapshot records system-package enabled/disabled/removed states for the selected serial and Android user ID; it does not back up APK files, private app data, settings or account data.

## Package metadata: name, version, APK size

After the package list loads, metadata loads asynchronously in the background (the list is usable immediately and stays unchanged if a query fails): `pm list packages -f -s -u` for base APK paths, one `dumpsys package` for version name/code, and one `ls -l` sweep over the app directories (`/system/app`, `priv-app`, `/product`, `/vendor`, `/system_ext`, `/odm`, `/data/app`) for base+split APK sizes, with a chunked `stat` fallback. Results are cached per device+profile for 10 minutes. The table shows name, package, version, size (sortable), recommendation, source and state, plus the total APK size of the current selection.

The application label is best-effort: it is shown only when the device's `dumpsys` output carries one (`nonLocalizedLabel=`/`applicationLabel=`). Resolved resource labels are not part of `dumpsys`; getting them for every package would mean pulling and parsing hundreds of APKs (hundreds of MB, minutes of transfer), so ACID FLASH deliberately does not do that and falls back to the package identifier.

## Dynamic protection of default roles and OTA warnings

Together with metadata, ACID FLASH detects the current default launcher, dialer, SMS app, browser and assistant (`cmd role get-role-holders --user`, with `cmd package resolve-activity` fallbacks for older Android/OEMs), the default keyboard (`settings get secure default_input_method`) and the voice-interaction service. Holders become hard-protected for that device+profile — in normal mode and in root mode — and the UI shows why (🔒 in the state column, the reason in the detail and in the refusal message). Change the default app in Android settings first, reload the list, then retry. Likely OEM OTA/firmware-update packages (package-name patterns such as `ota`/`softwareupdate`, or a UAD description mentioning OTA/firmware updates) get a ⚠ OTA warning in the table, detail, preset preview and the batch confirmation; they are never auto-selected as Recommended or into built-in presets, but the warning alone does not block an explicit action.

## APK backup before removal

The **Zálohovat APK před vypnutím/odebráním** checkbox (on by default) pulls base+split APKs of every package in a disable/uninstall batch before the first device change, into `%APPDATA%\ACIDFlash\debloat-backups\<serial>\<package>\<timestamp>\` — the same unified format as the root/Magisk backups (`backup.json` with kind `pre-remove`, version name/code, original paths, file list, total size and SHA-256 per file; older backups without the new fields stay readable). If any backup fails, the batch does not run. Backup directories are recorded in the journal note. Restore uses the same **Obnovit ze zálohy** list for all backup kinds, and when `install-existing`/`enable` fails during a restore batch, ACID FLASH automatically falls back to installing the newest local backup (`install`/`install-multiple -r -d`, SHA-256 verified).

## Presets / profiles

**Uložit preset z výběru** stores the current selection with metadata (manufacturer, model and Android version from `getprop`, note, date) under `%APPDATA%\ACIDFlash\debloat-presets\`. **Presety…** lists two built-in UAD-level presets derived from the current listing — *Jen doporučené (Recommended)* and *Doporučené + Advanced* (protected/default-role, OTA, already-removed and depended-upon packages are always excluded) — plus saved presets. Selecting a preset shows a diff preview before applying: packages missing on this device, already removed, protected (not selectable), risky Expert/Unsafe/unknown, OTA warnings, and packages selected additionally beyond the preset. Applying a preset only marks the selection; nothing changes on the device until an action button is used, and the usual risk/`RIZIKO` gates still apply. Presets work fully offline and can be exported/imported as a single JSON file (`acid-flash-debloat-preset-v1`, validated, size-limited).

## Journal and undo

Every batch change (including snapshot apply and undo itself) is journalled **before** the first device change to `%APPDATA%\ACIDFlash\debloat-history\` as JSON: serial, profile/user ID, action, packages, previous states, timestamps and, after completion, per-package results. If the journal cannot be written, the batch does not run. **Historie / Vrátit poslední dávku** lists the journal for the current device/profile and can undo the last batch — removed packages are restored, disabled ones re-enabled, enabled ones disabled again — with the same confirmation and preflight as normal actions (including `RIZIKO` when the undo would disable/remove expert or depended-upon packages).

## ADB operations

The principal operations are equivalent to the Android Package Manager commands below, with the selected serial explicitly passed to ADB:

```text
adb -s SERIAL shell pm list packages --user USER
adb -s SERIAL shell pm list packages -s --user USER
adb -s SERIAL shell pm list packages -d --user USER
adb -s SERIAL shell pm list packages -s -u --user USER
adb -s SERIAL shell pm uninstall -k --user USER PACKAGE
adb -s SERIAL shell pm disable-user --user USER PACKAGE
adb -s SERIAL shell pm enable --user USER PACKAGE
adb -s SERIAL shell cmd package install-existing --user USER PACKAGE
```

`pm uninstall -k --user USER` removes the preinstalled package for that user and asks Android to keep its data/cache. It does not erase the system partition or permanently remove the system APK. `install-existing` can restore a preinstalled package still present in the firmware. Major OTA updates or a factory reset may restore OEM apps or reset the profile state. Known Package Manager failures are translated into Czech with a suggested alternative action; the original message is always shown too.

## Safety behavior

- The module hard-protects Android core services, Google Play Services / Play Store, Settings, System UI, core telephony, common OEM launchers and common input methods — in root mode too. On top of that, the device's current default launcher/dialer/SMS/browser/keyboard/assistant are detected per device+profile and hard-protected dynamically, and likely OTA/firmware-update packages carry an explicit warning.
- Packages listed by UAD-NG as `Unsafe`, `Expert` or `Unknown` are not eligible for normal bulk removal. Overriding this requires an explicit UI option and typed confirmation.
- A package with installed dependents is blocked unless the same explicit risky-operation override is used. The check is transitive: indirect dependents (recursive `neededBy`) block as well, unless they are part of the same batch being removed together.
- Only preinstalled system packages are eligible for removal or disabling in this workspace. User-installed applications belong in APK Manager. The selected user ID is passed to every package listing and state-changing command; this is important on devices with work profiles or secondary users.
- A community `Recommended` label is not a guarantee for every Android version, OEM, region or carrier. Review the package description and dependencies. Remove only apps you understand and replace default launcher / keyboard / dialer / SMS functions before considering any vendor alternative.
- The application does not bypass Android Package Manager, device-owner policy, OEM protections, signature checks, FRP, MDM or other security controls. If Android refuses an operation, the refusal is displayed.
- This is not a complete device backup. Keep personal files backed up before package changes; a misconfigured system may still require an OS reset or firmware repair.

## Expert root mode: real deletion from /system

> **Expert / risky.** This physically deletes APK files from the system partition. OTA updates may fail afterwards and recovery may require reflashing the firmware. The normal profile uninstall/disable remains the recommended path.

Available only when the device has working root (`su` returns `uid=0`); **Zjistit root / Magisk** reports root, Magisk version and whether `/system` is mounted read-only. When root is missing, the UI explains why and points back to `uninstall --user` / disable.

- One package at a time, serial-scoped, hard-protected packages refused even with root, typed confirmation `SMAZAT`, and the same risk-level/`neededBy` preflight as normal actions.
- **Mandatory backup first**: base + split APKs are pulled to `%APPDATA%\ACIDFlash\debloat-backups\<serial>\<package>\<timestamp>\` with `backup.json` metadata (original paths, SHA-256). If any APK cannot be backed up, nothing is deleted.
- The partition (`/system`, `/product`, `/vendor`, `/system_ext`, `/odm`) is remounted read-write, the app directory/APKs are deleted, the partition is remounted read-only and the result is verified with `pm path`. The action is journalled (with the backup path), so **Vrátit poslední dávku** can restore it from the backup. A reboot is offered afterwards.
- Modern devices with dynamic partitions keep `/system` read-only inside `super`; remount then fails and direct deletion is impossible. If Magisk is present, **Skrýt přes Magisk modul** is the alternative: it creates a `.replace` overlay in `/data/adb/modules/acid_flash_debloat/` (backup first, reboot to apply) without touching the partition. Removing the overlay (undo, or restore from backup) brings the package back after reboot. Without Magisk, the UI explains the situation and offers disable / profile uninstall instead.
- **Obnovit ze zálohy** lists local backups for the device and restores them: with root the APKs are copied back to their original location (permissions/SELinux context restored, then `install-existing`); without root they are installed via `adb install(-multiple) -r -d`. Backup integrity is verified against the stored SHA-256 before restoring.

## Community database and network privacy

The complete UAD-NG catalogue snapshot is bundled with ACID FLASH (GPL-3.0, see `NOTICE-UAD-NG.md`), so the Debloater is fully functional offline. Updating is explicit: the GET request contains no device serial, model, installed-package list, phone data or account information. Its JSON response is validated and cached locally; a failed update keeps the previous catalogue and reports the added/removed/changed counts only after a successful one.
