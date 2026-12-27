"""Receptový flash engine pro ROM balíčky (část B větve ROM).

Zásady, které tento modul nikdy neporušuje:

* Skripty z balíčků (flash-all.bat/.sh, flash_all.sh, update-binary, …) se
  **nikdy nespouštějí ani nečtou jako příkazy**. Recept je deklarativní seznam
  kroků odvozený z typu balíčku a seznamu obrazů; provádí se výhradně přes
  pevně dané argv příkazy adb/fastboot (serial-scoped, bez shellu).
* Flashování probíhá jen na odemčeném bootloaderu, nebo oficiální cestou
  (podepsaná OTA přes recovery sideload). Žádné obcházení zámků, FRP,
  anti-rollbacku ani autorizačních souborů (SP Flash SLA/DAA, Odin PIT apod.).
* Xiaomi ``flash_all_lock`` se nikdy negeneruje (zejména ne cross-region),
  SP Flash jen ``Download Only`` (nikdy ``Format All``), relock jen pro
  projekty s vlastními AVB klíči (GrapheneOS/CalyxOS) a jen explicitně.
* Destruktivní recept se nespustí bez hotové zálohy, nebo bez výslovného
  potvrzení operátora, že zálohu nemá. Každé provedení píše JSON žurnál.

Modul je záměrně samostatný: klasifikaci balíčku a stav zařízení dodává
volající (část A větve ROM / UI) jako :class:`PackageInfo` a
:class:`DeviceState`. Čtení payloadu deleguje na ``payload_dumper``,
zálohu uživatelských dat na ``device_data_backup`` / ``app_backup``.
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable, Mapping, Sequence

from src.core.flash_planner import FASTBOOTD_PARTITIONS, SLOT_AWARE_PARTITIONS

# ---------------------------------------------------------------------------
# Konstanty a drobné pomůcky
# ---------------------------------------------------------------------------

_SERIAL_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_PARTITION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_PROTECTED_PARTITIONS = {"frp", "frp_a", "frp_b", "frp_ab", "frp_config"}
_SCRIPT_SUFFIXES = {".bat", ".sh", ".cmd", ".exe", ".ps1", ".py", ".com"}
_IMAGE_SUFFIXES = {".img", ".bin", ".mbn", ".elf", ".sin", ".fls", ".img_sparse", ".sparse"}
_ALLOWED_FLASH_ARGS = {"--disable-verity", "--disable-verification", "--force"}

#: Oddíly, jejichž záloha / extrakce je před flashem povinná (pokud existují).
BOOT_PARTITIONS = ("boot", "init_boot", "vendor_boot", "vbmeta",
                   "vbmeta_system", "vbmeta_vendor", "dtbo", "recovery")

#: Projekty s vlastními AVB klíči, u kterých dává relock smysl.
RELOCK_PROJECTS = {"grapheneos", "calyxos"}

#: Pořadí zápisu obrazů: firmware/bootloader dřív než boot řetěz, super a
#: logické oddíly až ve fastbootd, userdata vždy nakonec.
_PARTITION_ORDER = (
    "preloader", "lk", "abl", "xbl", "xbl_config", "aop", "tz", "hyp",
    "devcfg", "qupfw", "keymaster", "cmnlib", "cmnlib64", "bluetooth",
    "dsp", "bootloader", "modem", "radio", "logo", "splash", "dtbo",
    "boot", "init_boot", "vendor_boot", "recovery", "vbmeta",
    "vbmeta_system", "vbmeta_vendor", "super", "system", "system_ext",
    "vendor", "product", "odm", "vendor_dlkm", "system_dlkm", "odm_dlkm",
    "cust", "cache", "metadata", "userdata",
)


class RomFlashError(RuntimeError):
    """Neplatný recept, zablokovaná brána nebo selhání provedení."""


def _meta(pairs: Iterable[tuple[str, str]] = ()) -> tuple[tuple[str, str], ...]:
    return tuple((str(k), str(v)) for k, v in pairs)


def _meta_dict(pairs: Iterable[tuple[str, str]]) -> dict[str, str]:
    return {k: v for k, v in pairs}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _is_protected(partition: str) -> bool:
    name = partition.casefold()
    base = name[:-2] if name.endswith(("_a", "_b")) else name
    return name in _PROTECTED_PARTITIONS or base == "frp" or name.startswith("frp_")


# ---------------------------------------------------------------------------
# Deklarativní kroky a recepty
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class FlashStep:
    """Jeden deklarativní krok receptu.

    ``action``: flash | update | sideload | reboot | wait_device |
    verify_boot | wipe | format_data | set_active | erase |
    delete_logical | create_logical | resize_logical | relock |
    manual | delegate | note.
    ``mode``: fastboot | fastbootd | recovery | adb (u delegovaných
    protokolů navíc download / preloader – ty orchestrátor sám neprovádí).
    """

    action: str
    description: str = ""
    partition: str = ""
    image: str = ""
    slot: str | None = None
    mode: str = "fastboot"
    wipe: bool = False
    format_data: bool = False
    set_active: str = ""
    reboot_to: str = ""
    verify_boot: bool = False
    destructive: bool = False
    args: tuple[str, ...] = ()
    timeout: int = 1800
    optional: bool = False
    metadata: tuple[tuple[str, str], ...] = ()

    @property
    def meta(self) -> dict[str, str]:
        return _meta_dict(self.metadata)

    @property
    def target_partition(self) -> str:
        """Název oddílu včetně slotu (boot + a → boot_a)."""
        if self.slot and self.partition and not self.partition.endswith(("_a", "_b")):
            return f"{self.partition}_{self.slot}"
        return self.partition


@dataclass(frozen=True)
class FlashRecipe:
    """Deklarativní recept pro jeden typ balíčku."""

    name: str
    package_type: str
    steps: tuple[FlashStep, ...]
    requires_unlocked: bool = True
    official_path: bool = False
    warnings: tuple[str, ...] = ()
    metadata: tuple[tuple[str, str], ...] = ()

    @property
    def meta(self) -> dict[str, str]:
        return _meta_dict(self.metadata)

    @property
    def destructive(self) -> bool:
        return any(step.destructive for step in self.steps)

    @property
    def modes(self) -> tuple[str, ...]:
        seen: list[str] = []
        for step in self.steps:
            if step.mode not in seen:
                seen.append(step.mode)
        return tuple(seen)

    def to_dict(self) -> dict:
        data = asdict(self)
        data["destructive"] = self.destructive
        return data


def _reboot(to: str, mode: str, description: str = "") -> FlashStep:
    return FlashStep("reboot", description or f"Restart do režimu {to}",
                     mode=mode, reboot_to=to, timeout=60)


def _wait(mode: str, description: str = "") -> FlashStep:
    return FlashStep("wait_device", description or f"Čekání na zařízení ({mode})",
                     mode=mode, timeout=180)


def _verify(description: str = "Ověření nastartování systému (boot_completed)") -> FlashStep:
    return FlashStep("verify_boot", description, mode="adb", verify_boot=True, timeout=600)


def _note(description: str, mode: str = "adb") -> FlashStep:
    return FlashStep("note", description, mode=mode, timeout=0)


def _normalize_images(
    images: Mapping[str, str | Path] | Iterable[tuple[str, str | Path]] | Iterable[str | Path],
) -> list[tuple[str, str, str | None]]:
    """Vrať seznam (oddíl, cesta, slot|None) v bezpečném pořadí zápisu."""
    items: list[tuple[str, str, str | None]] = []
    if isinstance(images, Mapping):
        pairs = list(images.items())
    else:
        pairs = []
        for entry in images:
            if isinstance(entry, (tuple, list)) and len(entry) == 2:
                pairs.append((entry[0], entry[1]))
            else:  # holá cesta – oddíl odvoď z názvu souboru
                pairs.append((Path(str(entry)).stem, entry))
    for partition, path in pairs:
        name = str(partition).strip()
        slot: str | None = None
        if name.endswith(("_a", "_b")) and name[:-2] in SLOT_AWARE_PARTITIONS:
            slot = name[-1]
            name = name[:-2]
        items.append((name, str(path), slot))
    order = {name: index for index, name in enumerate(_PARTITION_ORDER)}
    items.sort(key=lambda item: (order.get(item[0], len(order)), item[0], item[2] or ""))
    return items


def _flash_steps(
    images: Mapping[str, str | Path] | Iterable[tuple[str, str | Path]] | Iterable[str | Path],
    *,
    slot: str | None = "a",
    both_slots: bool = False,
    vbmeta_args: tuple[str, ...] = (),
    description_prefix: str = "Flash",
) -> list[FlashStep]:
    """Kroky zápisu obrazů; logické/super oddíly jdou do fastbootd."""
    steps: list[FlashStep] = []
    current_mode: str | None = None
    for partition, path, image_slot in _normalize_images(images):
        if partition == "update":  # Pixel factory image-*.zip → fastboot update
            steps.append(FlashStep(
                "update", f"{description_prefix} update balíčku {Path(path).name}",
                image=path, mode="fastboot", destructive=True, timeout=1800))
            current_mode = "fastboot"
            continue
        mode = "fastbootd" if partition in FASTBOOTD_PARTITIONS else "fastboot"
        if current_mode is not None and mode != current_mode:
            target = "fastbootd" if mode == "fastbootd" else "bootloader"
            steps.append(_reboot(target, current_mode))
            steps.append(_wait(mode))
        current_mode = mode
        slots: list[str | None]
        if image_slot:
            slots = [image_slot]
        elif partition in SLOT_AWARE_PARTITIONS:
            slots = ["a", "b"] if both_slots else [slot]
        else:
            slots = [None]
        for one_slot in slots:
            steps.append(FlashStep(
                "flash",
                f"{description_prefix} {partition}" + (f"_{one_slot}" if one_slot else ""),
                partition=partition, image=path, slot=one_slot, mode=mode,
                destructive=True,
                args=vbmeta_args if partition.startswith("vbmeta") else (),
                timeout=1800 if partition in {"super", "system", "vendor", "product"} else 600,
            ))
    return steps


def _wipe_step(mode: str = "fastboot") -> FlashStep:
    return FlashStep("wipe", "Factory reset (fastboot -w): smaže userdata i metadata",
                     mode=mode, wipe=True, format_data=True, destructive=True, timeout=600)


def _format_data_manual_step() -> FlashStep:
    return FlashStep(
        "manual",
        "V recovery zvol Factory reset → Format data/factory reset a potvrď "
        "(smaže všechna uživatelská data). Krok potvrzuje operátor.",
        mode="recovery", wipe=True, format_data=True, destructive=True, timeout=0,
        metadata=_meta((("manual_kind", "format_data"),)))


def _set_active_step(slot: str) -> FlashStep:
    return FlashStep("set_active", f"Nastavení aktivního slotu {slot}",
                     mode="fastboot", set_active=slot, slot=slot, timeout=60)


# --- Generátory receptů podle typu balíčku --------------------------------

def recipe_ab_ota_sideload(package: str | Path, *, wipe: bool = False,
                           official_signed: bool = True) -> FlashRecipe:
    """A/B OTA ZIP (payload.bin) přes recovery ADB sideload – oficiální cesta."""
    steps = [
        _note("Oficiální OTA cesta: podpis balíčku ověřuje recovery zařízení, "
              "odemčený bootloader není potřeba."),
        _reboot("recovery", "adb"),
        _wait("recovery"),
        FlashStep("manual", "V recovery zvol Apply update → Apply from ADB.",
                  mode="recovery", timeout=0,
                  metadata=_meta((("manual_kind", "sideload_menu"),))),
        FlashStep("sideload", f"ADB sideload {Path(str(package)).name}",
                  image=str(package), mode="recovery", destructive=True, timeout=3600),
    ]
    if wipe:
        steps.append(_format_data_manual_step())
    steps += [_reboot("system", "adb"), _verify()]
    return FlashRecipe(
        "A/B OTA sideload", "ab_ota_sideload", tuple(steps),
        requires_unlocked=not official_signed, official_path=official_signed,
        warnings=("Sideload zapisuje do neaktivního slotu; aktivní slot přepne "
                  "update_engine po úspěšné instalaci.",))


def recipe_non_ab_recovery_zip(package: str | Path, *, wipe: bool = False,
                               official_signed: bool = False) -> FlashRecipe:
    """Non-A/B recovery ZIP (updater-script). Skript se nespouští lokálně;
    instalaci provádí recovery v zařízení."""
    steps = [
        _reboot("recovery", "adb"),
        _wait("recovery"),
        FlashStep("manual", "V recovery zvol Apply update → Apply from ADB "
                            "(u custom recovery: ADB Sideload).",
                  mode="recovery", timeout=0,
                  metadata=_meta((("manual_kind", "sideload_menu"),))),
        FlashStep("sideload", f"ADB sideload {Path(str(package)).name}",
                  image=str(package), mode="recovery", destructive=True, timeout=3600),
    ]
    if wipe:
        steps.append(_format_data_manual_step())
    steps += [_reboot("system", "adb"), _verify()]
    warnings = []
    if not official_signed:
        warnings.append("Nepodepsaný/custom recovery ZIP vyžaduje odemčený "
                        "bootloader a custom recovery; stock recovery ho odmítne.")
    return FlashRecipe(
        "Non-A/B recovery ZIP", "non_ab_recovery_zip", tuple(steps),
        requires_unlocked=not official_signed, official_path=official_signed,
        warnings=tuple(warnings))


def recipe_factory_zip(images, *, project: str = "pixel", slot: str = "a",
                       both_slots: bool = False, wipe: bool = True,
                       relock: bool = False, relock_explicit: bool = False) -> FlashRecipe:
    """Factory obrazy (Pixel / GrapheneOS / CalyxOS) – deklarativně místo
    flash-all skriptu. Relock jen pro projekty s vlastními AVB klíči."""
    project = project.casefold()
    if relock and project not in RELOCK_PROJECTS:
        raise RomFlashError(
            f"Relock není povolen pro projekt {project!r}; smysl má jen u "
            "projektů s vlastními AVB klíči (GrapheneOS, CalyxOS).")
    if relock and not relock_explicit:
        raise RomFlashError("Relock vyžaduje výslovné potvrzení operátora "
                            "(relock_explicit=True).")
    steps: list[FlashStep] = [_reboot("bootloader", "adb"), _wait("fastboot")]
    steps += _flash_steps(images, slot=slot, both_slots=both_slots)
    if slot in {"a", "b"}:
        steps.append(_set_active_step(slot))
    if wipe:
        steps.append(_wipe_step("fastboot"))
    if relock:
        steps.append(FlashStep(
            "note", "Před relockem ověř, že systém nastartoval a OEM unlocking "
                    "je v nastavení povolený (jinak hrozí brick).", mode="fastboot"))
        steps.append(FlashStep(
            "relock", "Zamčení bootloaderu (fastboot flashing lock) – smaže data",
            mode="fastboot", destructive=True, timeout=300,
            metadata=_meta((("project", project), ("relock_explicit", "true")))))
    steps += [_reboot("system", "fastboot"), _verify()]
    return FlashRecipe(
        f"Factory ZIP ({project})", "factory_zip", tuple(steps),
        requires_unlocked=True,
        warnings=("flash-all skript z balíčku se nespouští; pořadí kroků je "
                  "deklarativní ekvivalent.",),
        metadata=_meta((("project", project),
                        ("relock_explicit", "true" if relock and relock_explicit else "false"))))


def recipe_xiaomi_fastboot_tgz(images, *, slot: str = "a", wipe: bool = True,
                               variant: str = "flash_all") -> FlashRecipe:
    """Xiaomi fastboot TGZ (rozbalené obrazy). Nikdy flash_all_lock."""
    variant = variant.casefold()
    if "lock" in variant:
        raise RomFlashError(
            "flash_all_lock se nikdy negeneruje – zamčení na ROM z jiného "
            "regionu zařízení trvale zablokuje (anti-rollback/region zámek).")
    if variant not in {"flash_all", "flash_all_except_data_storage"}:
        raise RomFlashError(f"Neznámá varianta Xiaomi fastboot balíčku: {variant!r}")
    if variant == "flash_all_except_data_storage":
        wipe = False
    steps: list[FlashStep] = [_reboot("bootloader", "adb"), _wait("fastboot")]
    steps += _flash_steps(images, slot=slot)
    steps.append(_set_active_step(slot))
    if wipe:
        steps.append(_wipe_step("fastboot"))
    steps += [_reboot("system", "fastboot"), _verify()]
    return FlashRecipe(
        "Xiaomi fastboot TGZ (flash_all)", "xiaomi_fastboot_tgz", tuple(steps),
        requires_unlocked=True,
        warnings=("flash_all.bat/.sh z balíčku se nespouští; kroky jsou "
                  "deklarativní. Bootloader zůstává odemčený.",
                  "Cross-region ROM nikdy nezamykej; ověř region v bezpečnostních branách."),
        metadata=_meta((("variant", variant), ("relock", "never"))))


def recipe_fastboot_zip(images, *, project: str = "iodeos", slot: str = "a",
                        wipe: bool = True) -> FlashRecipe:
    """Fastboot ZIP (iodéOS, /e/OS, …) vč. super/logických oddílů přes fastbootd."""
    steps: list[FlashStep] = [_reboot("bootloader", "adb"), _wait("fastboot")]
    steps += _flash_steps(images, slot=slot)
    steps.append(_set_active_step(slot))
    if wipe:
        # format data přes fastbootd (erase userdata + metadata)
        steps.append(FlashStep(
            "format_data", "Format data ve fastbootd (erase userdata + metadata)",
            mode="fastbootd", wipe=True, format_data=True, destructive=True, timeout=600))
    steps += [_reboot("system", "fastboot"), _verify()]
    return FlashRecipe(
        f"Fastboot ZIP ({project})", "fastboot_zip", tuple(steps),
        requires_unlocked=True,
        warnings=("super a logické oddíly se zapisují ve fastbootd; "
                  "instalační skript balíčku se nespouští.",),
        metadata=_meta((("project", project.casefold()),)))


def recipe_initial_images_sideload(initial_images, package: str | Path, *,
                                   slot: str = "a", wipe: bool = True,
                                   project: str = "lineageos") -> FlashRecipe:
    """Initial images (boot/vendor_boot/dtbo/vbmeta…) + recovery sideload ZIP.
    Používá LineageOS a hybridní xiaomi.eu."""
    steps: list[FlashStep] = [_reboot("bootloader", "adb"), _wait("fastboot")]
    steps += _flash_steps(initial_images, slot=slot, description_prefix="Initial flash")
    steps += [
        _reboot("recovery", "fastboot"),
        _wait("recovery"),
        FlashStep("manual", "V recovery zvol Apply update → Apply from ADB.",
                  mode="recovery", timeout=0,
                  metadata=_meta((("manual_kind", "sideload_menu"),))),
        FlashStep("sideload", f"ADB sideload {Path(str(package)).name}",
                  image=str(package), mode="recovery", destructive=True, timeout=3600),
    ]
    if wipe:
        steps.append(_format_data_manual_step())
    steps += [_reboot("system", "adb"), _verify()]
    return FlashRecipe(
        f"Initial images + sideload ({project})", "initial_images_sideload",
        tuple(steps), requires_unlocked=True,
        warnings=("Initial images musí pocházet ze stejného buildu jako "
                  "sideload balíček.",),
        metadata=_meta((("project", project.casefold()),)))


def recipe_hybrid_xiaomi_eu(initial_images, package: str | Path, *,
                            slot: str = "a", wipe: bool = True) -> FlashRecipe:
    """Hybridní xiaomi.eu: fastboot initial images + recovery ZIP sideload."""
    recipe = recipe_initial_images_sideload(
        initial_images, package, slot=slot, wipe=wipe, project="xiaomi.eu")
    return FlashRecipe(
        "Hybrid xiaomi.eu", "hybrid_xiaomi_eu", recipe.steps,
        requires_unlocked=True,
        warnings=recipe.warnings + (
            "xiaomi.eu se nikdy nezamyká; bootloader zůstává odemčený.",),
        metadata=_meta((("project", "xiaomi.eu"), ("relock", "never"))))


def recipe_gsi(system_image: str | Path, *, vbmeta_image: str | Path | None = None,
               slot: str = "a", wipe: bool = True, dsu: bool = False) -> FlashRecipe:
    """GSI system.img přes fastbootd, nebo DSU varianta jako nedestruktivní plán."""
    if dsu:
        steps = [
            _note("DSU (Dynamic System Updates): GSI běží jako dočasný systém "
                  "vedle stávající ROM, data ani oddíly se nepřepisují."),
            FlashStep("manual",
                      "V nastavení pro vývojáře → DSU Loader vyber GSI obraz "
                      f"{Path(str(system_image)).name}, potvrď instalaci a restart.",
                      mode="adb", timeout=0,
                      metadata=_meta((("manual_kind", "dsu_install"),
                                      ("plan_only", "true")))),
            _verify("Ověření nastartování DSU systému"),
            _note("DSU lze kdykoli zahodit restartem do původního systému."),
        ]
        return FlashRecipe(
            "GSI přes DSU (plán)", "gsi_dsu", tuple(steps),
            requires_unlocked=False,
            warnings=("DSU vyžaduje Treble zařízení a dostatek volného místa; "
                      "jde o plán, instalaci potvrzuje uživatel v systému.",),
            metadata=_meta((("plan_only", "true"),)))
    images: dict[str, str | Path] = {"system": system_image}
    if vbmeta_image:
        images["vbmeta"] = vbmeta_image
    steps: list[FlashStep] = [_reboot("bootloader", "adb"), _wait("fastboot")]
    steps += _flash_steps(
        images, slot=slot,
        vbmeta_args=("--disable-verity", "--disable-verification"))
    steps.append(_set_active_step(slot))
    if wipe:
        steps.append(FlashStep(
            "format_data", "Format data ve fastbootd (erase userdata + metadata)",
            mode="fastbootd", wipe=True, format_data=True, destructive=True, timeout=600))
    steps += [_reboot("system", "fastboot"), _verify()]
    return FlashRecipe(
        "GSI system.img", "gsi", tuple(steps), requires_unlocked=True,
        warnings=("GSI musí odpovídat architektuře a Treble/VNDK verzi zařízení; "
                  "vbmeta se flashuje s --disable-verity --disable-verification.",))


def recipe_odin(files: Mapping[str, str | Path], *, wipe: bool = False) -> FlashRecipe:
    """Odin plán (Samsung). Protokol provádí jiný modul – zde jen kroky."""
    slots = {str(k).upper(): str(v) for k, v in files.items()}
    unknown = set(slots) - {"BL", "AP", "CP", "CSC", "HOME_CSC", "USERDATA", "PIT"}
    if unknown:
        raise RomFlashError(f"Neznámé Odin sloty: {', '.join(sorted(unknown))}")
    if "CSC" in slots and "HOME_CSC" in slots:
        raise RomFlashError("CSC a HOME_CSC nelze flashovat zároveň; CSC maže "
                            "data, HOME_CSC je zachovává – vyber právě jedno.")
    if wipe and "HOME_CSC" in slots:
        raise RomFlashError("wipe=True je v rozporu s HOME_CSC (zachování dat).")
    if "PIT" in slots:
        raise RomFlashError("PIT soubor (re-partition) se negeneruje; změna "
                            "tabulky oddílů není součástí bezpečného plánu.")
    steps: list[FlashStep] = [
        FlashStep("manual", "Vypni zařízení a vstup do Download mode "
                            "(hlasitost dolů + Bixby/power), potvrď pokračování.",
                  mode="download", timeout=0,
                  metadata=_meta((("manual_kind", "download_mode"),))),
    ]
    for slot_name in ("BL", "AP", "CP", "CSC", "HOME_CSC", "USERDATA"):
        if slot_name not in slots:
            continue
        steps.append(FlashStep(
            "delegate", f"Odin flash {slot_name}: {Path(slots[slot_name]).name}",
            partition=slot_name, image=slots[slot_name], mode="download",
            wipe=slot_name == "CSC", format_data=slot_name == "CSC",
            destructive=True, timeout=3600,
            metadata=_meta((("protocol", "odin"), ("odin_slot", slot_name)))))
    steps.append(_verify("Ověření nastartování po Odin flashi"))
    return FlashRecipe(
        "Odin plán (Samsung)", "odin", tuple(steps), requires_unlocked=False,
        official_path=True,
        warnings=("Protokol Odin provádí samostatný modul; tento recept je "
                  "jen deklarativní plán. CSC maže data, HOME_CSC je zachovává.",
                  "Samsung binary (anti-rollback) a CSC region ověř v branách; "
                  "downgrade binary zařízení odmítne."),
        metadata=_meta((("protocol", "odin"), ("plan_only", "true"))))


def recipe_sp_flash(scatter_file: str | Path, images, *,
                    mode: str = "download_only") -> FlashRecipe:
    """SP Flash plán (MediaTek). Jen Download Only, nikdy Format All."""
    normalized = mode.casefold().replace(" ", "_").replace("-", "_")
    if normalized in {"format_all", "format_all_download", "firmware_upgrade"}:
        raise RomFlashError(
            f"Režim {mode!r} se nikdy negeneruje: Format All maže i NVRAM/"
            "IMEI a kalibrace. Povolený je jen Download Only.")
    if normalized != "download_only":
        raise RomFlashError(f"Neznámý SP Flash režim: {mode!r} (povolen jen download_only)")
    partitions = [name for name, _path, _slot in _normalize_images(images)]
    protected = [p for p in partitions if _is_protected(p)]
    if protected:
        raise RomFlashError(f"Chráněné oddíly nejsou cílem flashování: {protected}")
    steps = [
        FlashStep("manual", "Vypni zařízení; SP Flash Download Only čeká na "
                            "připojení v preloader režimu.",
                  mode="preloader", timeout=0,
                  metadata=_meta((("manual_kind", "preloader"),))),
        FlashStep("delegate",
                  f"SP Flash Download Only podle {Path(str(scatter_file)).name} "
                  f"({len(partitions)} oddílů: {', '.join(partitions)})",
                  image=str(scatter_file), mode="preloader", destructive=True,
                  timeout=3600,
                  metadata=_meta((("protocol", "sp_flash"),
                                  ("sp_mode", "download_only"),
                                  ("partitions", ",".join(partitions))))),
        _verify("Ověření nastartování po SP Flash"),
    ]
    return FlashRecipe(
        "SP Flash plán (Download Only)", "sp_flash", tuple(steps),
        requires_unlocked=False, official_path=True,
        warnings=("Nikdy Format All. Pokud zařízení vyžaduje autorizační "
                  "(SLA/DAA) soubor výrobce, bez něj se nepokračuje – "
                  "autorizace se neobchází.",),
        metadata=_meta((("protocol", "sp_flash"), ("plan_only", "true"))))


_RECIPE_BUILDERS: dict[str, Callable[..., FlashRecipe]] = {
    "ab_ota_sideload": recipe_ab_ota_sideload,
    "non_ab_recovery_zip": recipe_non_ab_recovery_zip,
    "factory_zip": recipe_factory_zip,
    "xiaomi_fastboot_tgz": recipe_xiaomi_fastboot_tgz,
    "fastboot_zip": recipe_fastboot_zip,
    "hybrid_xiaomi_eu": recipe_hybrid_xiaomi_eu,
    "initial_images_sideload": recipe_initial_images_sideload,
    "gsi": recipe_gsi,
    "gsi_dsu": lambda system_image, **kw: recipe_gsi(system_image, dsu=True, **kw),
    "odin": recipe_odin,
    "sp_flash": recipe_sp_flash,
}


def build_recipe(package_type: str, **kwargs) -> FlashRecipe:
    """Dispatcher podle typu balíčku (klasifikaci dodává část A / UI)."""
    builder = _RECIPE_BUILDERS.get(package_type.casefold())
    if builder is None:
        raise RomFlashError(
            f"Neznámý typ balíčku {package_type!r}; podporované: "
            + ", ".join(sorted(_RECIPE_BUILDERS)))
    return builder(**kwargs)


def validate_recipe(recipe: FlashRecipe) -> tuple[str, ...]:
    """Strukturální validace receptu; vrací seznam blokací (prázdný = OK)."""
    blockers: list[str] = []
    if not recipe.steps:
        blockers.append("Recept nemá žádné kroky.")
    project = recipe.meta.get("project", "")
    for index, step in enumerate(recipe.steps, start=1):
        label = f"Krok {index} ({step.action})"
        if step.partition and not _PARTITION_RE.fullmatch(step.partition):
            blockers.append(f"{label}: neplatný název oddílu {step.partition!r}.")
        if step.partition and _is_protected(step.partition):
            blockers.append(f"{label}: oddíl {step.partition} souvisí s FRP/"
                            "aktivační ochranou a není cílem flashování.")
        if step.slot not in (None, "a", "b"):
            blockers.append(f"{label}: slot musí být a nebo b.")
        if step.set_active and step.set_active not in {"a", "b"}:
            blockers.append(f"{label}: set_active musí být a nebo b.")
        bad_args = set(step.args) - _ALLOWED_FLASH_ARGS
        if bad_args:
            blockers.append(f"{label}: nepovolené fastboot argumenty {sorted(bad_args)}.")
        if step.image:
            suffix = Path(step.image).suffix.casefold()
            if suffix in _SCRIPT_SUFFIXES:
                blockers.append(f"{label}: skripty z balíčků se nikdy nespouštějí "
                                f"({Path(step.image).name}).")
            elif step.action == "flash" and suffix not in _IMAGE_SUFFIXES:
                blockers.append(f"{label}: flash očekává obraz oddílu, ne {suffix or 'soubor bez přípony'}.")
            elif step.action in {"sideload", "update"} and suffix != ".zip":
                blockers.append(f"{label}: {step.action} očekává ZIP balíček.")
        elif step.action in {"flash", "sideload", "update"}:
            blockers.append(f"{label}: chybí obraz/balíček.")
        if step.action == "relock":
            if project not in RELOCK_PROJECTS:
                blockers.append(f"{label}: relock je povolen jen pro projekty "
                                "s vlastními AVB klíči (GrapheneOS/CalyxOS).")
            if step.meta.get("relock_explicit") != "true" \
                    and recipe.meta.get("relock_explicit") != "true":
                blockers.append(f"{label}: relock vyžaduje výslovné potvrzení.")
        if step.meta.get("sp_mode") not in (None, "download_only"):
            blockers.append(f"{label}: SP Flash režim musí být download_only.")
    return tuple(blockers)


# ---------------------------------------------------------------------------
# Bezpečnostní brány
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class DeviceState:
    """Stav zařízení zjištěný volajícím (adb getprop / fastboot getvar)."""

    serial: str
    codename: str = ""
    product: str = ""
    region: str = ""               # např. Xiaomi region / Samsung CSC
    unlocked: bool | None = None   # None = nezjištěno
    battery_percent: int | None = None
    charging: bool = False
    current_slot: str = ""         # a / b / "" (non-A/B nebo nezjištěno)
    is_ab: bool | None = None
    arch: str = ""                 # arm64-v8a / armeabi-v7a / x86_64 …
    treble: bool | None = None
    build_fingerprint: str = ""
    build_incremental: str = ""
    security_patch: str = ""       # YYYY-MM-DD
    xiaomi_anti: int | None = None
    samsung_binary: int | None = None


@dataclass(frozen=True)
class PackageInfo:
    """Metadata balíčku z klasifikace (část A) / inspekce archivu."""

    package_type: str
    codenames: tuple[str, ...] = ()
    region: str = ""
    project: str = ""
    official_signed: bool = False
    requires_unlocked: bool | None = None   # None = odvodit z receptu
    anti_index: int | None = None           # Xiaomi anti-rollback index
    samsung_binary: int | None = None
    security_patch: str = ""
    incremental: bool = False
    source_build: str = ""                  # zdrojový build incremental OTA
    target_build: str = ""
    arch: str = ""                          # pro GSI
    requires_treble: bool = False
    requires_auth_file: bool = False        # SP Flash SLA/DAA apod.
    relock_requested: bool = False


@dataclass(frozen=True)
class GateResult:
    blockers: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    checks: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return not self.blockers


def _parse_spl(value: str) -> tuple[int, int, int] | None:
    match = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", (value or "").strip())
    if not match:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def evaluate_safety_gates(
    device: DeviceState,
    package: PackageInfo,
    recipe: FlashRecipe | None = None,
    *,
    relock_explicit: bool = False,
    min_battery: int = 30,
    warn_battery: int = 50,
) -> GateResult:
    """Vyhodnoť všechny bezpečnostní brány; nic nespouští ani nemění."""
    blockers: list[str] = []
    warnings: list[str] = []
    checks: list[str] = []
    ptype = package.package_type.casefold()
    destructive = recipe.destructive if recipe else True
    official = package.official_signed or bool(recipe and recipe.official_path)
    requires_unlocked = package.requires_unlocked
    if requires_unlocked is None:
        requires_unlocked = recipe.requires_unlocked if recipe else not official

    # Serial-scoped: bez platného sériového čísla se neflashuje nic.
    if not _SERIAL_RE.fullmatch(device.serial or ""):
        blockers.append("Sériové číslo zařízení chybí nebo je neplatné; "
                        "flash musí být serial-scoped.")
    else:
        checks.append(f"Cílové zařízení: {device.serial}.")

    # Codename balíčku vs zařízení.
    if package.codenames:
        targets = {c.casefold() for c in package.codenames}
        if not device.codename:
            blockers.append("Balíček cílí na " + ", ".join(package.codenames)
                            + ", ale codename zařízení není zjištěný.")
        elif device.codename.casefold() in targets:
            checks.append(f"Codename odpovídá: {device.codename}.")
        else:
            blockers.append(f"Codename nesouhlasí: zařízení {device.codename}, "
                            f"balíček očekává {', '.join(package.codenames)}.")
    elif destructive and not official:
        blockers.append("Balíček neuvádí cílové zařízení (codename) a nejde o "
                        "oficiální podepsanou cestu; kompatibilitu nelze ověřit.")
    else:
        warnings.append("Balíček neuvádí codename; shodu ověří až recovery/"
                        "zařízení při instalaci.")

    # Region / CSC.
    if package.region and device.region:
        if package.region.casefold() == device.region.casefold():
            checks.append(f"Region/CSC odpovídá: {device.region}.")
        elif ptype in {"xiaomi_fastboot_tgz", "hybrid_xiaomi_eu", "odin"} \
                or package.relock_requested:
            blockers.append(f"Region/CSC nesouhlasí: zařízení {device.region}, "
                            f"balíček {package.region}. Cross-region flash "
                            "(a zejména zamčení) může zařízení trvale zablokovat.")
        else:
            warnings.append(f"Region balíčku ({package.region}) se liší od "
                            f"zařízení ({device.region}).")
    elif ptype in {"xiaomi_fastboot_tgz", "odin"} and not (package.region and device.region):
        warnings.append("Region/CSC balíčku nebo zařízení není zjištěný; "
                        "cross-region riziko nelze vyloučit.")

    # Anti-rollback: Xiaomi anti index, Samsung binary, SPL downgrade.
    if package.anti_index is not None:
        if device.xiaomi_anti is None:
            warnings.append("Xiaomi anti-rollback index zařízení není zjištěný "
                            f"(balíček má anti={package.anti_index}).")
        elif package.anti_index < device.xiaomi_anti:
            blockers.append(f"Anti-rollback: balíček anti={package.anti_index} je "
                            f"nižší než zařízení anti={device.xiaomi_anti}; "
                            "flash by zařízení trvale zablokoval (brick).")
        else:
            checks.append(f"Xiaomi anti index OK ({package.anti_index} ≥ "
                          f"{device.xiaomi_anti}).")
    if package.samsung_binary is not None:
        if device.samsung_binary is None:
            warnings.append("Samsung binary verze zařízení není zjištěná "
                            f"(balíček má binary {package.samsung_binary}).")
        elif package.samsung_binary < device.samsung_binary:
            blockers.append(f"Samsung anti-rollback: balíček binary "
                            f"{package.samsung_binary} < zařízení "
                            f"{device.samsung_binary}; downgrade zařízení odmítne.")
        else:
            checks.append(f"Samsung binary OK ({package.samsung_binary} ≥ "
                          f"{device.samsung_binary}).")
    pkg_spl, dev_spl = _parse_spl(package.security_patch), _parse_spl(device.security_patch)
    if pkg_spl and dev_spl and pkg_spl < dev_spl:
        message = (f"Bezpečnostní záplata balíčku ({package.security_patch}) je "
                   f"starší než v zařízení ({device.security_patch}) – SPL downgrade.")
        if package.relock_requested or device.unlocked is not True:
            blockers.append(message + " Při zamčeném bootloaderu/relocku hrozí "
                                      "odmítnutí nebo brick.")
        else:
            warnings.append(message + " Na odemčeném zařízení obvykle projde, "
                                      "ale počítej s factory resetem.")
    elif package.security_patch and not dev_spl:
        warnings.append("SPL zařízení není zjištěná; downgrade nelze vyloučit.")

    # Unlock stav vs typ balíčku.
    if requires_unlocked:
        if device.unlocked is True:
            checks.append("Bootloader je odemčený.")
        elif device.unlocked is False:
            blockers.append("Bootloader je zamčený a tento typ balíčku vyžaduje "
                            "odemčený bootloader. Zámek se neobchází; použij "
                            "oficiální OTA cestu, nebo bootloader odemkni "
                            "postupem výrobce.")
        else:
            blockers.append("Stav odemčení bootloaderu není ověřený; "
                            "fastboot flash se bez něj nespustí.")
    elif official:
        checks.append("Oficiální podepsaná cesta (OTA sideload / Odin / SP Flash "
                      "Download Only) odemčený bootloader nevyžaduje.")

    # Autorizační soubory se neobcházejí.
    if package.requires_auth_file:
        blockers.append("Zařízení/balíček vyžaduje autorizační soubor výrobce "
                        "(např. SP Flash SLA/DAA). Bez oficiálního souboru se "
                        "nepokračuje a autorizace se neobchází.")

    # Baterie.
    if device.battery_percent is None:
        warnings.append("Stav baterie není zjištěný; před flashem nabij alespoň "
                        f"na {warn_battery} %.")
    elif device.battery_percent < min_battery and not device.charging:
        blockers.append(f"Baterie {device.battery_percent} % je pod minimem "
                        f"{min_battery} %; výpadek během zápisu může zařízení "
                        "poškodit. Nabij zařízení.")
    elif device.battery_percent < warn_battery:
        warnings.append(f"Baterie {device.battery_percent} %; doporučeno "
                        f"alespoň {warn_battery} % nebo nabíjení během flashe.")
    else:
        checks.append(f"Baterie OK ({device.battery_percent} %).")

    # Slot / A-B.
    if device.is_ab is not None:
        if ptype == "ab_ota_sideload" and not device.is_ab:
            blockers.append("A/B OTA balíček nelze instalovat na non-A/B zařízení.")
        elif ptype == "non_ab_recovery_zip" and device.is_ab:
            warnings.append("Non-A/B recovery ZIP na A/B zařízení; ověř, že "
                            "balíček je pro tento model určený.")
        elif device.is_ab:
            checks.append("Zařízení je A/B"
                          + (f", aktivní slot {device.current_slot}."
                             if device.current_slot else "."))
    elif ptype in {"ab_ota_sideload", "gsi", "fastboot_zip", "factory_zip"}:
        warnings.append("A/B uspořádání zařízení není zjištěné; slot kroky "
                        "receptu ověř ručně.")

    # Architektura / Treble pro GSI.
    if ptype in {"gsi", "gsi_dsu"} or package.requires_treble:
        if package.arch and device.arch:
            # arm64 GSI běží i na arm64 zařízení s 32bit userspace jen částečně;
            # vyžadujeme přesnou shodu deklarované architektury.
            if package.arch.casefold() == device.arch.casefold():
                checks.append(f"Architektura GSI odpovídá: {device.arch}.")
            else:
                blockers.append(f"Architektura GSI ({package.arch}) neodpovídá "
                                f"zařízení ({device.arch}).")
        elif package.arch or device.arch:
            warnings.append("Architektura GSI nebo zařízení není zjištěná.")
        if device.treble is False:
            blockers.append("Zařízení nepodporuje Treble; GSI na něm nenastartuje.")
        elif device.treble is None:
            warnings.append("Podpora Treble není zjištěná (ro.treble.enabled).")
        else:
            checks.append("Treble je podporováno.")

    # Incremental OTA: zdrojový build musí sedět přesně.
    if package.incremental:
        if not package.source_build:
            blockers.append("Incremental OTA neuvádí zdrojový build; nelze "
                            "ověřit, z jaké verze se aktualizuje.")
        elif not device.build_incremental and not device.build_fingerprint:
            blockers.append("Incremental OTA vyžaduje přesný zdrojový build "
                            f"{package.source_build}, ale build zařízení není zjištěný.")
        elif package.source_build not in {device.build_incremental,
                                          device.build_fingerprint}:
            blockers.append(f"Incremental OTA je pro zdrojový build "
                            f"{package.source_build}, zařízení má "
                            f"{device.build_incremental or device.build_fingerprint}. "
                            "Použij full OTA balíček.")
        else:
            checks.append("Zdrojový build incremental OTA odpovídá.")

    # Relock: jen projekty s vlastními AVB klíči a jen explicitně.
    project = (package.project or (recipe.meta.get("project", "") if recipe else "")).casefold()
    relock_in_recipe = bool(recipe) and any(s.action == "relock" for s in recipe.steps)
    if package.relock_requested or relock_in_recipe:
        if project not in RELOCK_PROJECTS:
            blockers.append(f"Relock není povolen pro projekt {project or 'neznámý'}; "
                            "jen GrapheneOS/CalyxOS s vlastními AVB klíči.")
        elif not relock_explicit and not (
                recipe and recipe.meta.get("relock_explicit") == "true"):
            blockers.append("Relock vyžaduje výslovné potvrzení operátora.")
        else:
            warnings.append("Relock smaže data a při nekompatibilním systému "
                            "může zařízení zablokovat; předem ověř boot a "
                            "povolené OEM unlocking.")

    if recipe is not None:
        blockers.extend(validate_recipe(recipe))

    return GateResult(tuple(blockers), tuple(warnings), tuple(checks))


# ---------------------------------------------------------------------------
# Povinná záloha před flashem
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class BackupItem:
    kind: str            # partition | user_data | app_list | props
    name: str
    method: str          # adb_root_dd_pull | device_data_backup | app_backup |
                         # adb_getprop | payload_extract | unavailable
    detail: str = ""
    required: bool = True
    partition: str = ""
    slot: str | None = None


@dataclass(frozen=True)
class BackupPlan:
    serial: str
    destination: str
    items: tuple[BackupItem, ...]

    @property
    def unavailable(self) -> tuple[BackupItem, ...]:
        return tuple(item for item in self.items if item.method == "unavailable")

    @property
    def requires_confirmation(self) -> bool:
        """True, když část zálohy nelze provést a operátor to musí potvrdit."""
        return bool(self.unavailable)


@dataclass(frozen=True)
class BackupItemResult:
    name: str
    status: str          # ok | unavailable | failed | skipped
    detail: str = ""
    path: str = ""
    size: int = 0
    sha256: str = ""
    required: bool = True


@dataclass(frozen=True)
class BackupResult:
    serial: str
    destination: str
    items: tuple[BackupItemResult, ...]
    manifest_path: str = ""

    @property
    def completed(self) -> bool:
        required = [item for item in self.items if item.required]
        return bool(required) and all(item.status == "ok" for item in required)

    @property
    def unavailable(self) -> tuple[BackupItemResult, ...]:
        return tuple(i for i in self.items if i.status in {"unavailable", "failed"})


def plan_pre_flash_backup(
    serial: str,
    destination: str | Path,
    *,
    partitions: Sequence[str] = BOOT_PARTITIONS,
    slot: str | None = "a",
    root_available: bool | None = None,
    payload_source: str | Path | None = None,
    include_user_data: bool = True,
    include_app_list: bool = True,
) -> BackupPlan:
    """Plán povinné zálohy před flashem.

    Boot oddíly lze z běžícího systému zálohovat jen s rootem (dd z
    /dev/block/by-name). Bez rootu je alternativou extrakce z payload.bin
    **přesného buildu** zařízení; když není ani ta, položka je ``unavailable``
    a plán vyžaduje výslovné potvrzení operátora.
    """
    if not _SERIAL_RE.fullmatch(serial or ""):
        raise RomFlashError("Neplatné sériové číslo zařízení.")
    items: list[BackupItem] = [
        BackupItem("props", "props", "adb_getprop",
                   "Snapshot getprop (build, slot, SPL) pro návrat/diagnostiku."),
    ]
    for partition in partitions:
        if _is_protected(partition):
            continue
        one_slot = slot if partition in SLOT_AWARE_PARTITIONS else None
        if root_available:
            method, detail = "adb_root_dd_pull", (
                "dd z /dev/block/by-name přes root + adb pull.")
        elif payload_source:
            method, detail = "payload_extract", (
                f"Extrakce z payload přesného buildu: {payload_source} "
                "(není to záloha zařízení, ale obnovitelný zdroj stejného buildu).")
        else:
            method, detail = "unavailable", (
                "Bez rootu nelze oddíl z běžícího systému přečíst a není "
                "k dispozici payload přesného buildu. Záloha tohoto oddílu "
                "nebude existovat.")
        items.append(BackupItem("partition", partition, method, detail,
                                partition=partition, slot=one_slot))
    if include_user_data:
        items.append(BackupItem(
            "user_data", "user_data", "device_data_backup",
            "Sdílená uživatelská data přes DeviceDataBackupManager "
            "(soukromá data aplikací bez rootu zálohovat nelze).",
            required=False))
    if include_app_list:
        items.append(BackupItem(
            "app_list", "app_list", "app_backup",
            "Seznam balíčků přes AppBackupManager.", required=False))
    return BackupPlan(serial, str(destination), tuple(items))


def backup_gate(
    recipe: FlashRecipe,
    backup: BackupResult | BackupPlan | None,
    *,
    no_backup_confirmed: bool = False,
) -> GateResult:
    """Brána: destruktivní recept bez zálohy/potvrzení se nespustí."""
    if not recipe.destructive:
        return GateResult(checks=("Recept není destruktivní; záloha není povinná.",))
    if isinstance(backup, BackupResult) and backup.completed:
        return GateResult(checks=("Záloha před flashem je hotová.",))
    if no_backup_confirmed:
        return GateResult(warnings=(
            "Operátor výslovně potvrdil flash bez úplné zálohy; návrat nemusí "
            "být možný.",))
    if backup is None:
        return GateResult(blockers=(
            "Destruktivní recept vyžaduje hotovou zálohu před flashem, nebo "
            "výslovné potvrzení operátora, že zálohu nemá.",))
    if isinstance(backup, BackupPlan):
        missing = ", ".join(item.name for item in backup.unavailable) or "všechny položky"
        return GateResult(blockers=(
            f"Záloha zatím není provedená (neproveditelné položky: {missing}). "
            "Proveď zálohu, nebo výslovně potvrď flash bez ní.",))
    missing = ", ".join(item.name for item in backup.unavailable) or "neznámé"
    return GateResult(blockers=(
        f"Záloha není úplná (chybí/selhalo: {missing}). Dokonči zálohu, nebo "
        "výslovně potvrď flash bez ní.",))


# --- Extrakce boot oddílů z payload.bin přesného buildu --------------------

@dataclass(frozen=True)
class ExtractedImage:
    partition: str
    path: str
    size: int
    sha256: str


@dataclass(frozen=True)
class BootExtractionResult:
    source: str
    output_dir: str
    images: tuple[ExtractedImage, ...]
    missing: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()

    @property
    def by_partition(self) -> dict[str, str]:
        return {image.partition: image.path for image in self.images}


def extract_boot_images(
    payload_source: str | Path,
    output_dir: str | Path,
    *,
    partitions: Sequence[str] = BOOT_PARTITIONS,
    dumper=None,
    overwrite: bool = False,
) -> BootExtractionResult:
    """Extrahuj boot/init_boot/vendor_boot/vbmeta… z payload.bin (jen čtení).

    ``payload_source`` musí být payload **přesného buildu** zařízení/receptu;
    shodu buildu ověřuje volající přes bezpečnostní brány. Chybějící oddíly
    se hlásí v ``missing``, nevymýšlejí se.
    """
    if dumper is None:
        from src.core.payload_dumper import PayloadDumper
        dumper = PayloadDumper()
    report = dumper.inspect(payload_source)
    available = {part.name: part for part in report.partitions}
    out = Path(output_dir).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    images: list[ExtractedImage] = []
    missing: list[str] = []
    warnings: list[str] = list(getattr(report, "warnings", []) or [])
    for partition in partitions:
        part = available.get(partition)
        if part is None:
            missing.append(partition)
            continue
        if not getattr(part, "extractable", True):
            missing.append(partition)
            warnings.append(f"Oddíl {partition} nelze z payloadu rekonstruovat: "
                            f"{getattr(part, 'reason', '') or 'nepodporované operace'}")
            continue
        path = Path(dumper.extract_partition(
            payload_source, partition, out, overwrite=overwrite))
        images.append(ExtractedImage(partition, str(path), path.stat().st_size,
                                     _sha256(path)))
    return BootExtractionResult(str(payload_source), str(out), tuple(images),
                                tuple(missing), tuple(warnings))


# ---------------------------------------------------------------------------
# Provádění příkazů (injektovatelný runner)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class CommandResult:
    returncode: int
    stdout: str = ""
    stderr: str = ""


#: Runner: argv (list, nikdy shell řetězec) + timeout → výsledek.
#: Může vrátit CommandResult, tuple(rc, stdout, stderr) nebo objekt
#: kompatibilní se subprocess.CompletedProcess.
Runner = Callable[[list[str], int], object]


def _default_runner(argv: list[str], timeout: int) -> CommandResult:
    proc = subprocess.run(
        argv, capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=timeout,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return CommandResult(proc.returncode, proc.stdout or "", proc.stderr or "")


def _normalize_result(raw: object) -> CommandResult:
    if isinstance(raw, CommandResult):
        return raw
    if isinstance(raw, tuple):
        rc = int(raw[0]) if raw else 0
        out = str(raw[1]) if len(raw) > 1 and raw[1] else ""
        err = str(raw[2]) if len(raw) > 2 and raw[2] else ""
        return CommandResult(rc, out, err)
    return CommandResult(int(getattr(raw, "returncode", 0) or 0),
                         getattr(raw, "stdout", "") or "",
                         getattr(raw, "stderr", "") or "")


def execute_backup(
    plan: BackupPlan,
    *,
    adb_path: str | Path,
    runner: Runner | None = None,
    data_backup_manager=None,
    app_backup_manager=None,
    payload_source: str | Path | None = None,
    payload_dumper=None,
    data_folders: Sequence[str] = ("DCIM", "Pictures", "Movies", "Music",
                                   "Download", "Documents"),
    timeout: int = 1800,
) -> BackupResult:
    """Proveď plán zálohy. Neproveditelné položky se hlásí, nefalšují."""
    run = runner or _default_runner
    adb = str(adb_path)
    destination = Path(plan.destination).expanduser()
    destination.mkdir(parents=True, exist_ok=True)
    results: list[BackupItemResult] = []

    payload_images: dict[str, str] = {}
    payload_partitions = [item.partition for item in plan.items
                          if item.method == "payload_extract"]
    if payload_partitions and payload_source:
        extracted = extract_boot_images(
            payload_source, destination / "payload-boot",
            partitions=payload_partitions, dumper=payload_dumper, overwrite=True)
        payload_images = extracted.by_partition

    for item in plan.items:
        try:
            if item.method == "unavailable":
                results.append(BackupItemResult(item.name, "unavailable",
                                                item.detail, required=item.required))
            elif item.method == "adb_getprop":
                res = _normalize_result(run(
                    [adb, "-s", plan.serial, "shell", "getprop"], 60))
                if res.returncode != 0:
                    raise RomFlashError(res.stderr.strip() or "getprop selhalo")
                target = destination / "getprop.txt"
                target.write_text(res.stdout, encoding="utf-8")
                results.append(BackupItemResult(
                    item.name, "ok", "Snapshot vlastností uložen.", str(target),
                    target.stat().st_size, _sha256(target), required=item.required))
            elif item.method == "adb_root_dd_pull":
                target_name = item.partition + (f"_{item.slot}" if item.slot else "")
                remote = f"/sdcard/ACID-FLASH-backup/{target_name}.img"
                dd = _normalize_result(run(
                    [adb, "-s", plan.serial, "shell", "su", "-c",
                     f"mkdir -p /sdcard/ACID-FLASH-backup && "
                     f"dd if=/dev/block/by-name/{target_name} of={remote} bs=4096"],
                    timeout))
                if dd.returncode != 0:
                    raise RomFlashError(
                        (dd.stdout + dd.stderr).strip()
                        or f"dd oddílu {target_name} selhalo (root?)")
                target = destination / f"{target_name}.img"
                pull = _normalize_result(run(
                    [adb, "-s", plan.serial, "pull", remote, str(target)], timeout))
                _normalize_result(run(
                    [adb, "-s", plan.serial, "shell", "rm", "-f", remote], 60))
                if pull.returncode != 0 or not target.is_file() \
                        or target.stat().st_size <= 0:
                    raise RomFlashError(
                        (pull.stdout + pull.stderr).strip()
                        or f"adb pull oddílu {target_name} selhalo")
                results.append(BackupItemResult(
                    item.name, "ok", f"Záloha oddílu {target_name}.", str(target),
                    target.stat().st_size, _sha256(target), required=item.required))
            elif item.method == "payload_extract":
                path = payload_images.get(item.partition)
                if not path:
                    results.append(BackupItemResult(
                        item.name, "unavailable",
                        "Oddíl v payloadu přesného buildu chybí nebo nejde "
                        "rekonstruovat.", required=item.required))
                else:
                    target = Path(path)
                    results.append(BackupItemResult(
                        item.name, "ok",
                        "Extrahováno z payloadu přesného buildu.", str(target),
                        target.stat().st_size, _sha256(target),
                        required=item.required))
            elif item.method == "device_data_backup":
                if data_backup_manager is None:
                    results.append(BackupItemResult(
                        item.name, "unavailable",
                        "DeviceDataBackupManager nebyl předán; sdílená data "
                        "nebyla zálohována.", required=item.required))
                else:
                    report = data_backup_manager.backup_shared_data(
                        plan.serial, destination, list(data_folders))
                    results.append(BackupItemResult(
                        item.name, "ok",
                        f"Sdílená data: {report.total_files} souborů.",
                        str(report.backup_root), int(report.total_bytes),
                        required=item.required))
            elif item.method == "app_backup":
                if app_backup_manager is None:
                    results.append(BackupItemResult(
                        item.name, "unavailable",
                        "AppBackupManager nebyl předán; seznam aplikací nebyl "
                        "zálohován.", required=item.required))
                else:
                    target = destination / "packages.csv"
                    packages = app_backup_manager.export_package_list(
                        plan.serial, target)
                    results.append(BackupItemResult(
                        item.name, "ok", f"Seznam {len(packages)} balíčků.",
                        str(target), target.stat().st_size, _sha256(target),
                        required=item.required))
            else:
                results.append(BackupItemResult(
                    item.name, "unavailable",
                    f"Neznámá metoda zálohy {item.method!r}.",
                    required=item.required))
        except Exception as exc:  # záloha nesmí tiše předstírat úspěch
            results.append(BackupItemResult(item.name, "failed", str(exc),
                                            required=item.required))

    manifest = {
        "format": "acid-flash-pre-flash-backup",
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "serial": plan.serial,
        "items": [asdict(item) for item in results],
    }
    manifest_path = destination / "pre-flash-backup.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                             encoding="utf-8")
    return BackupResult(plan.serial, str(destination), tuple(results),
                        str(manifest_path))


# ---------------------------------------------------------------------------
# Orchestrátor
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class PlannedStep:
    step: FlashStep
    commands: tuple[tuple[str, ...], ...] = ()


@dataclass(frozen=True)
class StepResult:
    index: int
    action: str
    description: str
    status: str          # completed | failed | skipped | cancelled | planned
    detail: str = ""
    commands: tuple[tuple[str, ...], ...] = ()


@dataclass(frozen=True)
class ExecutionReport:
    status: str          # completed | failed | cancelled | blocked | dry_run
    serial: str
    recipe_name: str
    steps: tuple[StepResult, ...] = ()
    blockers: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    journal: dict = field(default_factory=dict)
    journal_path: str = ""

    @property
    def success(self) -> bool:
        return self.status == "completed"


class RomFlashOrchestrator:
    """Vícekrokové provedení receptu s žurnálem a rušením mezi kroky."""

    def __init__(
        self,
        *,
        adb_path: str | Path = "adb",
        fastboot_path: str | Path = "fastboot",
        runner: Runner | None = None,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
        poll_interval: float = 2.0,
        manual_handler: Callable[[FlashStep], bool] | None = None,
        delegate_handler: Callable[[FlashStep], bool] | None = None,
    ) -> None:
        self.adb = str(adb_path)
        self.fastboot = str(fastboot_path)
        self._runner = runner or _default_runner
        self._sleep = sleep
        self._monotonic = monotonic
        self.poll_interval = poll_interval
        self.manual_handler = manual_handler
        self.delegate_handler = delegate_handler

    # --- plánování příkazů -------------------------------------------------

    def step_commands(self, step: FlashStep, serial: str) -> list[list[str]]:
        """Pevné argv příkazy kroku (prázdné pro manual/delegate/note)."""
        adb, fb = self.adb, self.fastboot
        action = step.action
        if action == "flash":
            return [[fb, "-s", serial, "flash", *step.args,
                     step.target_partition, step.image]]
        if action == "update":
            return [[fb, "-s", serial, *(["-w"] if step.wipe else []),
                     "update", step.image]]
        if action == "sideload":
            return [[adb, "-s", serial, "sideload", step.image]]
        if action == "reboot":
            target = step.reboot_to or "system"
            if step.mode in {"adb", "recovery"}:
                suffix = {"system": [], "bootloader": ["bootloader"],
                          "fastbootd": ["fastboot"], "recovery": ["recovery"],
                          "sideload": ["sideload"]}.get(target)
                if suffix is None:
                    raise RomFlashError(f"Neznámý cíl restartu: {target!r}")
                return [[adb, "-s", serial, "reboot", *suffix]]
            suffix = {"system": ["reboot"], "bootloader": ["reboot", "bootloader"],
                      "fastbootd": ["reboot-fastboot"],
                      "recovery": ["reboot", "recovery"],
                      "sideload": ["reboot", "recovery"]}.get(target)
            if suffix is None:
                raise RomFlashError(f"Neznámý cíl restartu: {target!r}")
            return [[fb, "-s", serial, *suffix]]
        if action == "wait_device":
            if step.mode in {"fastboot", "fastbootd"}:
                return [[fb, "devices"]]
            return [[adb, "-s", serial, "get-state"]]
        if action == "verify_boot":
            return [[adb, "-s", serial, "wait-for-device"],
                    [adb, "-s", serial, "shell", "getprop", "sys.boot_completed"]]
        if action == "wipe":
            return [[fb, "-s", serial, "-w"]]
        if action == "format_data":
            if step.mode == "recovery":
                return []  # ruční krok v recovery
            return [[fb, "-s", serial, "erase", "userdata"],
                    [fb, "-s", serial, "erase", "metadata"]]
        if action == "erase":
            return [[fb, "-s", serial, "erase", step.target_partition]]
        if action == "set_active":
            return [[fb, "-s", serial, f"--set-active={step.set_active}"]]
        if action == "relock":
            return [[fb, "-s", serial, "flashing", "lock"]]
        if action in {"delete_logical", "create_logical", "resize_logical"}:
            verb = {"delete_logical": "delete-logical-partition",
                    "create_logical": "create-logical-partition",
                    "resize_logical": "resize-logical-partition"}[action]
            argv = [fb, "-s", serial, verb, step.target_partition]
            if action != "delete_logical":
                size = step.meta.get("size", "")
                if not size.isdigit():
                    raise RomFlashError(f"{action} vyžaduje číselnou velikost v metadata['size'].")
                argv.append(size)
            return [argv]
        if action in {"manual", "delegate", "note"}:
            return []
        raise RomFlashError(f"Neznámá akce kroku: {action!r}")

    def plan(self, recipe: FlashRecipe, serial: str) -> tuple[PlannedStep, ...]:
        """Dry-run plán: kroky a jejich argv, bez provedení."""
        return tuple(
            PlannedStep(step, tuple(tuple(argv)
                                    for argv in self.step_commands(step, serial)))
            for step in recipe.steps)

    # --- provedení ----------------------------------------------------------

    def execute(
        self,
        recipe: FlashRecipe,
        *,
        serial: str,
        gates: GateResult | None = None,
        backup: BackupResult | BackupPlan | None = None,
        no_backup_confirmed: bool = False,
        confirmed: bool = False,
        dry_run: bool = False,
        journal_path: str | Path | None = None,
        cancel_event=None,
        should_cancel: Callable[[], bool] | None = None,
        initial_mode: str | None = None,
    ) -> ExecutionReport:
        journal: dict = {
            "format": "acid-flash-rom-flash-journal",
            "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "serial": serial,
            "recipe": recipe.name,
            "package_type": recipe.package_type,
            "dry_run": dry_run,
            "entries": [],
        }

        def finish(status: str, steps: list[StepResult],
                   blockers: tuple[str, ...] = (),
                   warnings: tuple[str, ...] = ()) -> ExecutionReport:
            journal["status"] = status
            journal["finished_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            journal["blockers"] = list(blockers)
            written = ""
            if journal_path:
                path = Path(journal_path).expanduser()
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(journal, ensure_ascii=False, indent=2),
                                encoding="utf-8")
                written = str(path)
            return ExecutionReport(status, serial, recipe.name, tuple(steps),
                                   blockers, warnings, journal, written)

        if dry_run:
            planned = self.plan(recipe, serial)
            steps = [StepResult(i, p.step.action, p.step.description, "planned",
                                commands=p.commands)
                     for i, p in enumerate(planned, start=1)]
            journal["entries"] = [
                {"index": s.index, "action": s.action, "status": s.status,
                 "commands": [list(c) for c in s.commands]} for s in steps]
            return finish("dry_run", steps,
                          warnings=tuple(validate_recipe(recipe)))

        blockers: list[str] = []
        if not _SERIAL_RE.fullmatch(serial or ""):
            blockers.append("Neplatné sériové číslo zařízení.")
        if not confirmed:
            blockers.append("Flash vyžaduje výslovné potvrzení operátorem.")
        if gates is not None:
            blockers.extend(gates.blockers)
        blockers.extend(validate_recipe(recipe))
        backup_result = backup_gate(recipe, backup,
                                    no_backup_confirmed=no_backup_confirmed)
        blockers.extend(backup_result.blockers)
        warnings = tuple((gates.warnings if gates else ()) + backup_result.warnings)
        if blockers:
            return finish("blocked", [], tuple(dict.fromkeys(blockers)), warnings)

        def cancelled() -> bool:
            if should_cancel is not None and should_cancel():
                return True
            return bool(cancel_event is not None
                        and getattr(cancel_event, "is_set", lambda: False)())

        results: list[StepResult] = []
        current_mode: str | None = initial_mode
        status = "completed"
        for index, step in enumerate(recipe.steps, start=1):
            if cancelled():
                status = "cancelled"
                results.append(StepResult(index, step.action, step.description,
                                          "cancelled", "Zrušeno operátorem."))
                for rest_index, rest in enumerate(recipe.steps[index:], start=index + 1):
                    results.append(StepResult(rest_index, rest.action,
                                              rest.description, "skipped",
                                              "Přeskočeno po zrušení."))
                break
            try:
                detail, commands, current_mode = self._execute_step(
                    step, serial, current_mode, cancelled, journal, index)
                results.append(StepResult(index, step.action, step.description,
                                          "completed", detail, commands))
            except _Cancelled:
                status = "cancelled"
                results.append(StepResult(index, step.action, step.description,
                                          "cancelled", "Zrušeno během čekání."))
                for rest_index, rest in enumerate(recipe.steps[index:], start=index + 1):
                    results.append(StepResult(rest_index, rest.action,
                                              rest.description, "skipped",
                                              "Přeskočeno po zrušení."))
                break
            except RomFlashError as exc:
                if step.optional:
                    results.append(StepResult(index, step.action, step.description,
                                              "skipped", f"Volitelný krok přeskočen: {exc}"))
                    continue
                status = "failed"
                results.append(StepResult(index, step.action, step.description,
                                          "failed", str(exc)))
                for rest_index, rest in enumerate(recipe.steps[index:], start=index + 1):
                    results.append(StepResult(rest_index, rest.action,
                                              rest.description, "skipped",
                                              "Přeskočeno, protože předchozí krok selhal."))
                break
        return finish(status, results, warnings=warnings)

    # --- interní provedení kroku -------------------------------------------

    def _run(self, argv: list[str], timeout: int, journal: dict,
             index: int) -> CommandResult:
        try:
            result = _normalize_result(self._runner(argv, timeout))
        except subprocess.TimeoutExpired as exc:
            journal["entries"].append({
                "index": index, "argv": argv, "returncode": None,
                "error": f"timeout {timeout} s"})
            raise RomFlashError(
                f"Příkaz {' '.join(argv[:4])}… překročil limit {timeout} s. "
                "Zařízení může být stále připojené; neodpojuj kabel, dokud "
                "není ověřen stav.") from exc
        except OSError as exc:
            raise RomFlashError(f"Příkaz nelze spustit ({argv[0]}): {exc}") from exc
        journal["entries"].append({
            "index": index, "argv": argv, "returncode": result.returncode,
            "stdout": result.stdout[-4000:], "stderr": result.stderr[-4000:]})
        return result

    def _switch_mode(self, target: str, serial: str, current_mode: str,
                     journal: dict, index: int) -> str:
        """Přepni režim zařízení a počkej na něj (syntetický krok v žurnálu)."""
        reboot_to = {"fastboot": "bootloader", "fastbootd": "fastbootd",
                     "recovery": "recovery", "adb": "system"}[target]
        source = current_mode if current_mode in {"adb", "recovery",
                                                  "fastboot", "fastbootd"} else "adb"
        step = FlashStep("reboot", f"Přepnutí režimu {current_mode} → {target}",
                         mode=source, reboot_to=reboot_to, timeout=60)
        for argv in self.step_commands(step, serial):
            result = self._run(argv, step.timeout, journal, index)
            if result.returncode != 0:
                raise RomFlashError(
                    f"Přepnutí do režimu {target} selhalo: "
                    f"{(result.stdout + result.stderr).strip()}")
        self._wait_for_mode(target, serial, 180, journal, index, lambda: False)
        return target

    def _wait_for_mode(self, mode: str, serial: str, timeout: int,
                       journal: dict, index: int,
                       cancelled: Callable[[], bool]) -> None:
        deadline = self._monotonic() + max(timeout, 0)
        argv = self.step_commands(
            FlashStep("wait_device", mode=mode), serial)[0]
        while True:
            if cancelled():
                raise _Cancelled()
            result = self._run(argv, 20, journal, index)
            if mode in {"fastboot", "fastbootd"}:
                found = any(line.split() and line.split()[0] == serial
                            for line in result.stdout.splitlines())
            elif mode == "recovery":
                found = result.returncode == 0 and result.stdout.strip() in {
                    "recovery", "sideload"}
            else:
                found = result.returncode == 0 and result.stdout.strip() == "device"
            if found:
                return
            if self._monotonic() >= deadline:
                raise RomFlashError(
                    f"Zařízení {serial} se v režimu {mode} neobjevilo do "
                    f"{timeout} s. Zkontroluj kabel, režim a ovladače.")
            self._sleep(self.poll_interval)

    def _verify_boot(self, step: FlashStep, serial: str, journal: dict,
                     index: int, cancelled: Callable[[], bool]) -> None:
        timeout = step.timeout or 600
        deadline = self._monotonic() + timeout
        self._run([self.adb, "-s", serial, "wait-for-device"],
                  min(timeout, 300), journal, index)
        while True:
            if cancelled():
                raise _Cancelled()
            result = self._run(
                [self.adb, "-s", serial, "shell", "getprop", "sys.boot_completed"],
                20, journal, index)
            if result.returncode == 0 and result.stdout.strip() == "1":
                return
            if self._monotonic() >= deadline:
                raise RomFlashError(
                    f"Systém nenastartoval do {timeout} s "
                    "(sys.boot_completed != 1). Zařízení může být v bootloopu; "
                    "další kroky se neprovádějí.")
            self._sleep(self.poll_interval)

    def _execute_step(self, step: FlashStep, serial: str,
                      current_mode: str | None,
                      cancelled: Callable[[], bool], journal: dict,
                      index: int) -> tuple[str, tuple[tuple[str, ...], ...], str | None]:
        # Automatické přepnutí režimu, pokud je známý a liší se od kroku.
        needs_mode = step.mode if step.action in {
            "flash", "update", "wipe", "format_data", "erase", "set_active",
            "relock", "delete_logical", "create_logical", "resize_logical",
            "sideload"} else None
        if step.action == "sideload":
            needs_mode = "recovery"
        if needs_mode and current_mode and current_mode != needs_mode \
                and needs_mode in {"fastboot", "fastbootd", "recovery"}:
            current_mode = self._switch_mode(needs_mode, serial, current_mode,
                                             journal, index)

        if step.action == "note":
            journal["entries"].append({"index": index, "action": "note",
                                       "description": step.description})
            return step.description, (), current_mode
        if step.action in {"manual", "delegate"} or (
                step.action == "format_data" and step.mode == "recovery"):
            handler = self.delegate_handler if step.action == "delegate" \
                else self.manual_handler
            if handler is None:
                kind = "delegovaný protokol" if step.action == "delegate" else "ruční krok"
                raise RomFlashError(
                    f"{kind.capitalize()} nelze provést automaticky: "
                    f"{step.description} (chybí handler; recept je v tomto "
                    "bodě jen plán).")
            if not handler(step):
                raise RomFlashError(f"Operátor/handler krok nepotvrdil: {step.description}")
            journal["entries"].append({"index": index, "action": step.action,
                                       "description": step.description,
                                       "confirmed_by_handler": True})
            return "Potvrzeno operátorem/handlerem.", (), current_mode
        if step.action == "wait_device":
            self._wait_for_mode(step.mode, serial, step.timeout or 180,
                                journal, index, cancelled)
            return f"Zařízení je v režimu {step.mode}.", (), step.mode
        if step.action == "verify_boot":
            self._verify_boot(step, serial, journal, index, cancelled)
            return "Systém nastartoval (boot_completed=1).", (), "adb"

        commands = self.step_commands(step, serial)
        for argv in commands:
            result = self._run(argv, step.timeout or 1800, journal, index)
            if result.returncode != 0:
                raise RomFlashError(
                    f"Krok selhal (kód {result.returncode}): "
                    f"{(result.stdout + result.stderr).strip() or ' '.join(argv)}")
        if step.action == "reboot":
            current_mode = None
        elif step.action == "sideload":
            current_mode = "recovery"
        elif step.mode in {"fastboot", "fastbootd"}:
            current_mode = step.mode
        return "OK", tuple(tuple(argv) for argv in commands), current_mode


class _Cancelled(Exception):
    """Interní signál zrušení během čekání."""
