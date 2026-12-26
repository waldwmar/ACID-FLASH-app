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

## Data fetched at runtime on explicit user request (not bundled)
- **LineageOS Device Wiki** device data, CC BY-SA 3.0. See
  `docs/DEVICE_DATABASE.md`.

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

Not bundled: AOSP partition tools (lpdump/lpadd/lpunpack/lpmake/simg2img),
ideviceinstaller, irecovery and idevicerestore have no trustworthy official
Windows build; proprietary vendor tools (Octoplus, Chimera, Mi Unlock,
Dr.Fone, ...) are not redistributable. User-supplied copies remain supported
and user-configured paths take precedence over the bundled tools.
