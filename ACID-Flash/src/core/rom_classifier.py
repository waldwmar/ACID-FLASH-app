"""Klasifikace ROM balíčku podle obsahu a názvu + extrakce codename.

Reuse: :class:`src.core.rom_inspector.RomInspector` (jen čtení seznamu
položek a metadat). Nic se neextrahuje ani neflashuje.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from src.core.rom_inspector import RomInspector

# package_type hodnoty odpovídají rom_catalog.PACKAGE_TYPES
LABELS = {
    "ota_ab": "A/B OTA (payload.bin)",
    "ota_non_ab": "Non-A/B recovery OTA",
    "ota_hybrid": "Hybridní OTA (payload + updater-script)",
    "factory_zip": "Factory ZIP",
    "fastboot_zip": "Fastboot ZIP",
    "fastboot_tgz": "Xiaomi fastboot TGZ",
    "initial_images": "Initial images (GrapheneOS/CalyxOS)",
    "gsi_system": "GSI system image",
    "odin_tar": "Odin tar.md5 (Samsung)",
    "sp_flash": "SP Flash Tool (scatter, MediaTek)",
    "recovery_zip": "Recovery ZIP",
    "unknown": "Neznámý balíček",
}


@dataclass
class RomClassification:
    path: str
    package_type: str
    label: str
    codenames: list[str] = field(default_factory=list)
    pre_device: list[str] = field(default_factory=list)
    has_payload: bool = False
    has_updater_script: bool = False
    partition_images: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    metadata: dict[str, str] = field(default_factory=dict)


def codename_from_filename(name: str) -> list[str]:
    """Heuristiky názvů: lineage-…-panther-signed, husky-factory-…, …-husky-v10."""
    lower = name.lower()
    found: list[str] = []
    patterns = (
        r"lineage-[\d.]+-\d{8}-\w+-([a-z0-9_]+)(?:-signed)?\.zip",
        r"^([a-z0-9_]+)-(?:factory|ota_update)-",
        r"crdroidandroid-[\d.]+-\d{8}-([a-z0-9_]+)-",
        r"^([a-z0-9_]+)-ota-",
    )
    for pattern in patterns:
        m = re.search(pattern, lower)
        if m and m.group(1) not in found:
            found.append(m.group(1))
    return found


def classify(path: str | Path) -> RomClassification:
    target = Path(path).expanduser()
    if not target.is_file():
        raise FileNotFoundError(f"Soubor neexistuje: {target}")
    name = target.name
    lower = name.lower()
    result = RomClassification(str(target.resolve()), "unknown", LABELS["unknown"])
    result.codenames = codename_from_filename(name)

    # Jednoduché typy dle názvu/přípony bez otevírání archivu.
    if lower.endswith(".tar.md5") or (lower.endswith(".tar") and
            re.search(r"^(ap|bl|cp|csc|home_csc)_", lower)):
        result.package_type = "odin_tar"
        result.notes.append("Samsung Odin balíček — flash přes Download mode.")
        return _finish(result)
    if lower in ("system.img",) or re.match(r"system(-td)?-.*\.img(\.xz)?$", lower) \
            or lower.endswith(".img.xz"):
        result.package_type = "gsi_system"
        result.notes.append("GSI system image; xz je nutné před flashem rozbalit.")
        return _finish(result)
    if lower == "payload.bin":
        result.package_type, result.has_payload = "ota_ab", True
        return _finish(result)

    report = RomInspector().inspect(target)
    names = [entry.lower().replace("\\", "/") for entry, _ in report.entries]
    basenames = [n.rsplit("/", 1)[-1] for n in names]
    result.has_payload = report.payload_found
    result.has_updater_script = any("updater-script" in n for n in names)
    result.partition_images = report.partition_images
    result.pre_device = report.target_devices
    result.metadata = dict(report.metadata)
    for device in report.target_devices + report.target_products:
        if device not in result.codenames:
            result.codenames.append(device)

    has_scatter = any(b.endswith("_scatter.txt") or b == "scatter.txt" for b in basenames)
    has_flash_script = any(b in ("flash-all.sh", "flash-all.bat", "flash_all.sh",
                                 "flash_all.bat") for b in basenames)
    has_android_info = "android-info.txt" in basenames
    nested_image_zip = any(re.match(r"image-[a-z0-9_]+-.*\.zip$", b) for b in basenames)
    initial = any("initial" in n for n in names) or \
        ({"boot.img", "dtbo.img", "vbmeta.img"} <= set(basenames) and not result.has_payload)

    if has_scatter:
        result.package_type = "sp_flash"
        result.notes.append("MediaTek scatter — SP Flash Tool / mtkclient.")
    elif lower.endswith((".tgz", ".tar.gz")) and (
            has_flash_script or any(n.startswith("images/") for n in names)):
        result.package_type = "fastboot_tgz"
        result.notes.append("Xiaomi fastboot TGZ (flash_all skripty + images/).")
    elif result.has_payload and result.has_updater_script:
        result.package_type = "ota_hybrid"
    elif result.has_payload:
        result.package_type = "ota_ab"
    elif nested_image_zip and (has_flash_script or has_android_info):
        result.package_type = "factory_zip"
        result.notes.append("Pixel factory ZIP (vnořený image-*.zip).")
    elif has_flash_script and report.partition_images:
        result.package_type = "fastboot_zip"
    elif initial and report.partition_images:
        result.package_type = "initial_images"
        result.notes.append("Sada počátečních obrazů (boot/dtbo/vbmeta…) pro fastboot.")
    elif result.has_updater_script:
        result.package_type = "ota_non_ab"
    elif target.suffix.lower() == ".zip" and report.entries:
        result.package_type = "recovery_zip"
    if result.pre_device:
        result.notes.append(f"pre-device: {', '.join(result.pre_device)}")
    return _finish(result)


def _finish(result: RomClassification) -> RomClassification:
    result.label = LABELS.get(result.package_type, LABELS["unknown"])
    return result
