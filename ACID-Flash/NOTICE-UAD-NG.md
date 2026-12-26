# Universal Android Debloater Next Generation – attribution

ACID FLASH Debloater is an independently implemented Python/Tkinter module. It does **not** copy or link the UAD-NG Rust application code. The package catalogue originates from:

- Project: https://github.com/Universal-Debloater-Alliance/universal-android-debloater-next-generation
- Catalogue: `resources/assets/uad_lists.json`
- Raw catalogue: https://raw.githubusercontent.com/Universal-Debloater-Alliance/universal-android-debloater-next-generation/refs/heads/main/resources/assets/uad_lists.json
- Upstream repository license: GNU General Public License v3.0 (GPL-3.0).

The catalogue and its package descriptions / recommendations remain the work of the Universal Debloater Alliance contributors. ACID FLASH attributes the data to that project.

Since the offline Debloater update, ACID FLASH **redistributes a complete, unmodified snapshot** of `uad_lists.json` at `src/core/data/uad_lists.json` (snapshot date, entry count and SHA-256 in `src/core/data/uad_lists.meta.json`) so every Debloater function works without a network connection. The snapshot is redistributed under the upstream GPL-3.0 license, consistent with ACID FLASH's own GPL-3.0-only license. Users can additionally fetch a fresher copy on explicit request; that user-triggered cache is stored outside the application source tree (`%APPDATA%\ACIDFlash\cache\uad_lists.json`) and takes precedence over the bundled snapshot.

The UAD-NG project's own warning and documentation apply: package recommendations are community-maintained and may be incorrect or incomplete for an individual model, firmware, region or carrier. ACID FLASH adds additional preflight checks but cannot guarantee that removing a specific OEM package will be harmless.
