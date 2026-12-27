# Third-party notices

ACID FLASH itself is licensed under GPL-3.0-only (see `LICENSE`). It uses or
references the following third-party components and data. Their licenses apply
to those components, not to ACID FLASH as a whole.

## Python dependencies (installed from PyPI, see `requirements.txt`)

| Component | License |
|---|---|
| cryptography | Apache-2.0 OR BSD-3-Clause |
| pyzipper | MIT |
| py7zr | LGPL-2.1-or-later |
| google-auth | Apache-2.0 |
| keyring | MIT |

## Bundled data

- **Universal Android Debloater Next Generation (UAD-NG)** package catalogue:
  a complete snapshot of `uad_lists.json` is bundled at
  `src/core/data/uad_lists.json` for full offline use (GPL-3.0). An updated
  copy can be fetched on explicit user request. See `NOTICE-UAD-NG.md` for
  details and attribution.

- **Phone database** (`src/core/data/devices.json.gz`, `usb_ids.json.gz`,
  `tac.json.gz`, snapshot 2026-12-27): Google Play supported-devices list
  (factual identifiers, no licence stated by Google); LineageOS Device
  Wiki specs (CC BY-SA 3.0); Android ROM Compat bootloader/ROM data
  (CC BY-SA 4.0); usb.ids (GPL-2.0-or-later or BSD-3-Clause);
  android-udev-rules USB mode mapping (GPL-3.0-or-later); IMEI TAC data
  from MoazEb/tac-database (MIT, underlying data partly CC BY-SA,
  redistributed with attribution); iOS product types from AppleDB
  (MIT). See `docs/DEVICE_DATABASE.md` for sources and attribution.

## USB drivers fetched at runtime on explicit user request (not bundled)

Proprietary drivers are never bundled. On explicit user confirmation the
app downloads them from the official source and verifies the pinned
SHA-256 and/or Authenticode publisher before installing: Google USB Driver
(Android SDK License, via sdkmanager after licence consent), Samsung
Android USB Driver, Huawei HiSuite, Motorola Mobile Drivers (winget),
Apple Devices (Microsoft Store) and MediaTek VCOM (Windows Update).
Sony/LG/Unisoc are link/import only. See `docs/USB_DRIVERS.md`.

## Data fetched at runtime on explicit user request (not bundled)
- Updated **Google Play supported-devices** list, cached locally only
  when the user explicitly requests a catalog refresh.

## Optional components (not bundled, install separately)

- **pyiosbackup**, GPL-3.0 – optional decryption of encrypted iOS backups with
  the owner's known password. Review its license before redistributing it with
  a packaged application.

## Bundled external tools (in `tools/` at the repository root)

The repository and the Windows installer/portable ZIP ship verified copies
of the following tools under `tools/` (versions, sources and SHA-256 hashes
in `tools/tools-manifest.json`). Each remains under its own license, included
next to the binaries:

| Tool | Version | License |
|---|---|---|
| Android SDK Platform-Tools | 37.0.3 | Apache-2.0 |
| Android SDK Build-Tools (aapt/aapt2/apksigner/zipalign subset) | 36.1.0 | Apache-2.0 |
| scrcpy | 5.2 | Apache-2.0 |
| payload-dumper-go | 2.1.0 | MIT |
| libimobiledevice suite | v20261220-74585f8 | LGPL-2.1 |
| bundletool | 1.18.3 | Apache-2.0 |
| Eclipse Temurin JRE | 21.0.13.1+2 | GPL-2.0 with Classpath exception |
| Python embeddable distribution | 3.12.8 | PSF License |
| AOSP unpack_bootimg.py / avbtool.py | android-15.0.0_r1 | Apache-2.0 |
| Qualcomm QUD USB kernel drivers (EDL 9008) | 1.00.95.10 | BSD-3-Clause |
| Zadig / libwdi (expert WinUSB binding) | 2.9 / 1.5.1 | GPL-3.0 |

Not bundled: AOSP partition tools (lpdump/lpadd/lpunpack/lpmake/simg2img),
ideviceinstaller, irecovery and idevicerestore have no trustworthy official
Windows build; proprietary vendor tools (Octoplus, Chimera, Mi Unlock,
Dr.Fone, ...) are not redistributable. User-supplied copies remain supported
and user-configured paths take precedence over the bundled tools.

ROM branch: no ROM images and no proprietary vendor tools are bundled or
mirrored. The app downloads ROMs directly from the vendor/project at the
user's request and verifies hashes where published; source indexes are
queried online (LineageOS, crDroid, Evolution X, GrapheneOS, CalyxOS,
/e/OS, iodéOS, xiaomi.eu, TrebleDroid GSI, Google, Xiaomi, Fairphone,
ASUS, Nothing). The Samsung FUS and Odin protocol implementations are
original code written from public protocol descriptions (inspired by the
MIT-licensed Bifrost and Apache-2.0 samloader projects; no code copied).
Official vendor tools (Samsung Smart Switch, Sony Xperia Companion,
Motorola Software Fix, Huawei HiSuite) remain proprietary and are only
downloaded from official sources after user confirmation or linked.
