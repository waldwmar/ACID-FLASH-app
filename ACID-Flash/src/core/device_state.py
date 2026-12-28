"""Stabilní sledování stavu ADB zařízení (oprava opakovaných popupů).

Příčina problému na Windows: aplikace střídala více adb binárek
(přibalená, spravovaná Platform Tools, SDK) a scrcpy si spouštělo
vlastní adb. Každá jiná verze adb klienta zabije běžící server
(„adb server version doesn't match this client; killing…"), nový
server znovu žádá RSA autorizaci, telefon opakovaně ukazuje popup
povolení ladění USB a zařízení mezitím padá do unauthorized/offline,
takže ze seznamu zmizelo. K tomu se klíč serveru hledal podle
prostředí (HOME/ANDROID_SDK_HOME), které se podle způsobu spuštění
mohlo lišit – jiný klíč = nový popup.

Oprava: jedna kanonická adb binárka pro celou aplikaci, stabilní
prostředí klíče, žádné kill-server v běžném obnovení, debounce
obnovování, čekání na autorizaci s návodem a krátká grace perioda,
kdy zařízení ze seznamu nezmizí při krátkém výpadku.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

READY_STATES = {"device", "connected", "sideload", "recovery"}
WAITING_STATES = {"unauthorized", "offline", "authorizing", "connecting"}
GRACE_SECONDS = 12.0
RETRY_SECONDS = 3.0
DEBOUNCE_SECONDS = 0.8


def adb_environment(base: dict | None = None) -> dict:
    """Stabilní prostředí pro adb: klíč vždy v %USERPROFILE%\\.android."""
    env = dict(os.environ if base is None else base)
    home = env.get("USERPROFILE") or env.get("HOME") or os.path.expanduser("~")
    env.setdefault("HOME", home)
    env.setdefault("ANDROID_SDK_HOME", home)
    # Jedna sdílená instance serveru pro všechny klienty aplikace.
    env.setdefault("ANDROID_ADB_SERVER_PORT", "5037")
    return env


def classify(state: str) -> str:
    """ready / waiting / other podle stavu z `adb devices`."""
    value = (state or "").strip().casefold()
    if value in READY_STATES:
        return "ready"
    if value in WAITING_STATES:
        return "waiting"
    return "other"


def status_hint(devices) -> str:
    """Český návod podle stavu zařízení (prázdný = vše připravené)."""
    states = {classify(getattr(d, "state", "")) for d in devices}
    raw = {(getattr(d, "state", "") or "").casefold() for d in devices}
    if "unauthorized" in raw:
        return ("Čeká se na povolení na telefonu: odemkni telefon a potvrď "
                "„Povolit ladění USB?“ – zaškrtni „Vždy povolit z tohoto "
                "počítače“, jinak se popup bude opakovat.")
    if "offline" in raw:
        return ("Zařízení je offline: nech kabel připojený, aplikace se "
                "sama znovu připojí. Zkontroluj, že je telefon odemčený.")
    if "waiting" in states:
        return "Čeká se na připojení zařízení…"
    return ""


@dataclass
class ScanMerger:
    """Grace perioda: krátký výpadek zařízení ze seznamu nesmaže."""

    grace: float = GRACE_SECONDS
    _last_seen: dict = None
    _last_devices: list = None

    def __post_init__(self):
        self._last_seen = {}
        self._last_devices = []

    def merge(self, devices, now: float):
        devices = list(devices)
        present = {d.serial for d in devices}
        for device in devices:
            self._last_seen[device.serial] = now
        merged = list(devices)
        for old in self._last_devices:
            if old.serial in present:
                continue
            if now - self._last_seen.get(old.serial, 0) <= self.grace:
                # Krátký výpadek (restart serveru, přepnutí režimu):
                # zařízení nech v seznamu jako offline a čekej dál.
                from src.core.device_service import Device
                merged.append(Device(old.serial, old.mode, "offline",
                                     old.details))
        self._last_devices = merged
        # Úklid starých záznamů.
        self._last_seen = {s: t for s, t in self._last_seen.items()
                           if now - t <= self.grace * 4}
        return merged

    def needs_retry(self, devices) -> bool:
        return any(classify(d.state) == "waiting" for d in devices)
