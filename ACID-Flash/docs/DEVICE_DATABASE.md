# Device Database — databáze všech telefonů

ACID FLASH ships a complete **offline** phone database in
`src/core/data/` (snapshot 2026-12-27, ~3 MB compressed). Nothing needs
the network; the only online action is the explicit
"Aktualizovat Google katalog" button, which caches a fresh Google list
in `%APPDATA%\ACIDFlash\cache` and keeps the bundled data as fallback.

## Layers

| Layer | Records | Content | Source / licence |
|---|---|---|---|
| Google Play supported devices | 55,193 | Retail branding, marketing name, codename (`ro.product.device`), model (`ro.product.model`) | `storage.googleapis.com/play_public/supported_devices.csv`, published by Google without a stated licence; factual identifiers only |
| LineageOS Device Wiki | 812 | SoC, RAM, storage, display, battery, release, model numbers, LineageOS versions | CC BY-SA 3.0, attributed to the LineageOS Device Wiki |
| Android ROM Compat | 982 codenames | Bootloader-unlock status, active custom ROMs | CC BY-SA 4.0, Android ROM Compat (https://android-rom-compat.peng.ly) |
| Curated records | 79 | Aliases and notes kept from earlier versions | LineageOS Device Wiki, CC BY-SA 3.0 |
| USB IDs | 3,430 vendors / 20,587 products | VID/PID vendor and product names | usb.ids (Linux USB ID Repository), GPL-2.0-or-later or BSD-3-Clause |
| Android USB modes | 395 VID:PID | ADB / Fastboot / MTP / PTP / RNDIS modes | android-udev-rules, GPL-3.0-or-later, plus curated EDL/BROM/Download/DFU IDs |
| IMEI TAC | 277,523 | Brand + model from the first 8 IMEI digits | MoazEb/tac-database (MIT; underlying data partly CC BY-SA, redistributed with attribution) |
| iOS product types | 190 | `iPhone14,2` → iPhone 13 Pro etc. | AppleDB (littlebyteorg/appledb), MIT |

After merging/deduplication the identity database holds ~46,000 device
records. Data files (`devices.json.gz`, `usb_ids.json.gz`,
`tac.json.gz`) carry counts and SHA-256 hashes in
`device_data.meta.json`; the Windows build verifies their presence in
the packaged app. Regenerate them with:

```
python scripts/build_device_data.py            # downloads sources
python scripts/build_device_data.py --source-dir DIR   # reuse downloads
```

(PyYAML is needed at build time only, for the LineageOS layer.)

## Identification cascade

1. **ADB** `getprop`: exact codename, narrowed by exact model; chipset
   from `ro.soc.model` / `ro.board.platform`.
2. **Fastboot** `getvar product` → codename.
3. **USB only** (dead phone): VID/PID → vendor, product and mode
   (EDL 9008, MediaTek BROM/Preloader, Samsung Download, DFU, ADB…).
   The USB diagnostics page uses the same database.
4. **IMEI/TAC**: only the first 8 digits are used for the lookup; the
   full IMEI is never stored.
5. Enrichment from the LineageOS/ROM layers when present.

User service notes (firmware sources, testpoints, known issues) are an
overlay keyed by codename in `%APPDATA%\ACIDFlash\device-notes.json`,
with JSON import/export from the database page.

## Important limits

- The Google list covers Google-certified Android devices (including
  tablets, TVs and watches, and regional variants). Uncertified/Chinese
  ROM devices without Google Play and old feature phones may be missing
  there; the TAC layer covers many of those.
- GSMArena/PhoneDB specifications are **not** bundled (their terms
  forbid redistribution); the app only links to a GSMArena search.
- A codename alone does not distinguish every regional, carrier,
  chipset, RAM/storage or board revision.
- A database match is not a ROM compatibility verdict and does not
  authorize flashing. Presence in the LineageOS layer does not
  guarantee a current build for every variant.
- TAC identifies the device type, not the individual unit or variant.

## Attribution

The LineageOS and Android ROM Compat data subsets remain under their
CC BY-SA licences (3.0 and 4.0 respectively); the TAC data is
redistributed with attribution as CC BY-SA; usb.ids is used under
BSD-3-Clause/GPL-2.0-or-later; android-udev-rules under
GPL-3.0-or-later; AppleDB and tac-database code under MIT. These
notices apply to the bundled data files, not to the independently
written ACID FLASH application code (GPL-3.0-only).
