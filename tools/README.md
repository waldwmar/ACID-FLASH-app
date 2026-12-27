# Bundled external tools

ACID FLASH ships the external tools it needs directly in this repository so
the Windows installer and portable ZIP work without separate downloads.
CI verifies every file against `tools-manifest.json` (SHA-256) and copies
this tree next to `ACID-Flash.exe` as `tools/`
(`ACID-Flash/scripts/prepare_bundled_tools.py`). The Temurin JRE is stored
as a single ZIP archive and extracted by CI into `tools/jre/`.

User-configured tool paths in the application always take precedence over
these bundled copies. `ACID_FLASH_TOOLS_DIR` can override the location.

| Directory | Tool | Version | License |
|---|---|---|---|
| `platform-tools/` | Android SDK Platform-Tools (adb, fastboot, …) | 37.0.3 | Apache-2.0 (see `NOTICE.txt`) |
| `build-tools/` | Android SDK Build-Tools subset (aapt, aapt2, apksigner, zipalign) | 36.1.0 | Apache-2.0 (see `NOTICE.txt`) |
| `scrcpy/` | scrcpy | 5.2 | Apache-2.0 (see `LICENSE.txt`) |
| `payload-dumper-go/` | payload-dumper-go | 2.1.0 | MIT (see `LICENSE`) |
| `libimobiledevice/` | libimobiledevice suite (idevice_id, ideviceinfo, …) | v20261220-74585f8 | LGPL-2.1 (see `LICENSE-LGPL-2.1.txt`) |
| `bundletool/` | bundletool | 1.18.3 | Apache-2.0 (see `LICENSE`) |
| `jre/` | Eclipse Temurin JRE | 21.0.13.1+2 | GPL-2.0 with Classpath exception (license inside archive) |
| `python/` | Python embeddable distribution | 3.12.8 | PSF License (see `LICENSE.txt`) |
| `aosp/` | AOSP `unpack_bootimg.py`, `avbtool.py` | android-15.0.0_r1 | Apache-2.0 (headers in files) |
| `drivers/qualcomm-qud/` | Qualcomm QUD signed drivers (EDL 9008, x64+ARM64) | 1.00.95.10 | BSD-3-Clause (see `LICENSE.txt`) |
| `drivers/zadig/` | Zadig / libwdi (expert WinUSB binding) | 2.9 / 1.5.1 | GPL-3.0 (see `COPYING.txt`) |

Sources and archive SHA-256 hashes are recorded in `tools-manifest.json`.

Proprietary USB drivers (Google, Samsung, MediaTek, Huawei, Motorola, Apple,
Sony, Unisoc, LG) are not bundled: the driver catalogue in the app downloads
them from the official source after user confirmation, or links/imports them.

Not bundled (no trustworthy official Windows build or proprietary):
AOSP partition tools (`lpdump`, `lpadd`, `lpunpack`, `lpmake`, `simg2img`),
`ideviceinstaller`, `irecovery`, `idevicerestore`, and vendor tools such as
Octoplus, Chimera or Mi Unlock. The application still supports pointing it
at user-supplied copies of those tools.

## Split files

`bundletool/bundletool-all-1.18.3.jar` and the Temurin JRE archive in
`jre/` exceed GitHub's 25 MB web-upload limit, so they are stored as
`.partNN` chunks. The build reassembles and hash-verifies them
automatically (`ACID-Flash/scripts/prepare_bundled_tools.py`). To join
manually on Windows:

```
copy /b bundletool-all-1.18.3.jar.part01+bundletool-all-1.18.3.jar.part02 bundletool-all-1.18.3.jar
```
