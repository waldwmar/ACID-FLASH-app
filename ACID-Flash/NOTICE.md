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

## Data fetched at runtime on explicit user request (not bundled)

- **Universal Android Debloater Next Generation (UAD-NG)** package catalogue,
  GPL-3.0. See `NOTICE-UAD-NG.md` for details and attribution.
- **LineageOS Device Wiki** device data, CC BY-SA 3.0. See
  `docs/DEVICE_DATABASE.md`.

## Optional components (not bundled, install separately)

- **pyiosbackup**, GPL-3.0 – optional decryption of encrypted iOS backups with
  the owner's known password. Review its license before redistributing it with
  a packaged application.

## External tools (not bundled, supplied by the user)

ACID FLASH invokes tools the user installs separately, such as Android
Platform-Tools (`adb`/`fastboot`), Android SDK tools, scrcpy, bundletool,
libimobiledevice utilities and payload-dumper-go. Those tools remain under
their own licenses; ACID FLASH does not redistribute them.
