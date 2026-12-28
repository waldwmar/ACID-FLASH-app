"""Firemní správa (MDM / Device Owner / pracovní profil) pro vlastní telefon.

Modul umí:
- jen čtením zjistit stav správy (Device Owner, Profile Owner, pracovní
  profil, uživatelé, Knox příznaky, zero-touch příznaky),
- vysvětlit rozdíl Device Owner vs. pracovní profil, zero-touch a Knox,
- na vlastním telefonu vytvořit pracovní profil přes ADB a nastavit
  Profile Ownera, případně Device Ownera přes ``dpm set-device-owner``,
- připravit řízený tovární reset před nastavením správy,
- odebrat pracovní profil, pokud to politika dovolí.

Žádné obcházení MDM/Knox zámků cizích zařízení: nastavení správy vyžaduje
odemčený, autorizovaný ADB přístup k vlastnímu telefonu a výslovná
potvrzení. Nastavení Device Ownera typicky vyžaduje čerstvý tovární reset
(telefon se vymaže) a žádné přihlášené účty.
"""
from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from typing import Callable

CONFIRM_DEVICE_OWNER = "DEVICE OWNER"
CONFIRM_FACTORY_RESET = "VYMAZAT"
CONFIRM_REMOVE_PROFILE = "ODEBRAT PROFIL"

_COMPONENT = re.compile(
    r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*)+/"
    r"\.?[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*)*$")
_SERIAL = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")


class EnterpriseError(RuntimeError):
    """Neplatný vstup nebo selhání ADB operace firemní správy."""


@dataclass(frozen=True)
class ManagedUser:
    user_id: int
    name: str
    flags: str = ""
    is_managed_profile: bool = False
    is_running: bool = False


@dataclass(frozen=True)
class ManagementStatus:
    serial: str
    device_owner: str = ""
    profile_owners: tuple[str, ...] = ()
    users: tuple[ManagedUser, ...] = ()
    accounts_present: bool | None = None
    knox: tuple[str, ...] = ()
    zero_touch: tuple[str, ...] = ()
    restrictions: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()

    @property
    def has_device_owner(self) -> bool:
        return bool(self.device_owner)

    @property
    def managed_profiles(self) -> tuple[ManagedUser, ...]:
        return tuple(u for u in self.users if u.is_managed_profile)

    def to_text(self) -> str:
        lines = [f"Zařízení: {self.serial}",
                 f"Device Owner: {self.device_owner or 'není nastaven'}",
                 "Profile Owner: " + (", ".join(self.profile_owners)
                                       or "není nastaven")]
        if self.users:
            lines.append("Uživatelé/profily:")
            for user in self.users:
                kind = "pracovní profil" if user.is_managed_profile else "uživatel"
                state = "běží" if user.is_running else "zastavený"
                lines.append(f"  • {user.user_id}: {user.name} ({kind}, {state})"
                             + (f" [{user.flags}]" if user.flags else ""))
        if self.accounts_present is not None:
            lines.append("Přihlášené účty: " +
                         ("ano (Device Owner nepůjde nastavit)" if self.accounts_present
                          else "žádné zjištěné"))
        if self.knox:
            lines.append("Knox: " + "; ".join(self.knox))
        if self.zero_touch:
            lines.append("Zero-touch: " + "; ".join(self.zero_touch))
        if self.restrictions:
            lines.append("Omezení (výběr): " + ", ".join(self.restrictions[:20]))
        lines.extend(f"Pozn.: {note}" for note in self.notes)
        return "\n".join(lines)


def validate_component(component: str) -> str:
    component = (component or "").strip()
    if not _COMPONENT.fullmatch(component):
        raise EnterpriseError(
            "Neplatná komponenta správcovské aplikace. Očekávám tvar "
            "balicek.aplikace/.TridaSpravce (např. "
            "com.example.dpc/.AdminReceiver).")
    return component


def parse_users(raw: str) -> tuple[ManagedUser, ...]:
    users = []
    for line in (raw or "").splitlines():
        match = re.search(r"UserInfo\{(\d+):([^:]*):([0-9a-fA-Fx]*)\}", line)
        if not match:
            continue
        flags = match.group(3)
        try:
            flag_value = int(flags, 16) if flags else 0
        except ValueError:
            flag_value = 0
        # UserInfo flags: FLAG_MANAGED_PROFILE = 0x20, FLAG_PRIMARY = 0x1
        managed = bool(flag_value & 0x20) or "managed" in line.lower()
        users.append(ManagedUser(
            user_id=int(match.group(1)), name=match.group(2) or "?",
            flags=flags, is_managed_profile=managed,
            is_running="running" in line.lower()))
    return tuple(users)


def parse_device_policy(raw: str) -> dict:
    text = raw or ""
    device_owner = ""
    match = re.search(r"Device Owner:\s*\n?\s*(?:ComponentInfo\{)?"
                      r"([A-Za-z0-9_.]+/[A-Za-z0-9_.$]+)", text)
    if match:
        device_owner = match.group(1)
    profile_owners = tuple(dict.fromkeys(re.findall(
        r"Profile Owner(?: \(User \d+\))?:\s*\n?\s*(?:ComponentInfo\{)?"
        r"([A-Za-z0-9_.]+/[A-Za-z0-9_.$]+)", text)))
    restrictions = tuple(dict.fromkeys(
        re.findall(r"\b(no_[a-z_]+|disallow_[a-z_]+)\b", text)))
    return {"device_owner": device_owner, "profile_owners": profile_owners,
            "restrictions": restrictions}


def parse_knox(props: dict[str, str]) -> tuple[str, ...]:
    notes = []
    warranty = props.get("ro.boot.warranty_bit") or props.get("ro.warranty_bit")
    if warranty not in (None, ""):
        notes.append("Knox warranty bit: " +
                     ("1 (Knox byl trvale porušen, např. custom firmware)"
                      if warranty.strip() == "1" else "0 (neporušen)"))
    if props.get("ro.config.knox"):
        notes.append(f"Knox verze: {props['ro.config.knox']}")
    if props.get("ro.boot.kgstate"):
        notes.append(f"Knox Guard stav: {props['ro.boot.kgstate']}")
    return tuple(notes)


def parse_zero_touch(props: dict[str, str], policy_raw: str = "") -> tuple[str, ...]:
    notes = []
    if "zero-touch" in (policy_raw or "").lower() or \
            "zero_touch" in (policy_raw or "").lower():
        notes.append("v device_policy je zmínka o zero-touch zápisu")
    for key in ("ro.boot.zt", "persist.sys.zt"):
        if props.get(key):
            notes.append(f"{key}={props[key]}")
    return tuple(notes)


GUIDE = """Firemní správa – co je co

Device Owner (celý telefon)
• Správcovská aplikace (DPC) ovládá celé zařízení: tichá instalace
  aplikací, pravidla, zámek, vzdálené smazání, omezení USB apod.
• Nastavit jde jen na čerstvě resetovaném telefonu bez účtů, nebo při
  prvním spuštění (QR/NFC/zero-touch). Po nastavení ho odebere jen
  správce; tovární reset bez odebrání narazí na FRP/Knox zámek.
• Vhodné pro firemní telefony, kiosky a vlastní testovací kusy, kde
  nevadí vymazání.

Pracovní profil (Profile Owner)
• Oddělený pracovní prostor vedle soukromého profilu. Správce ovládá
  jen pracovní aplikace a data, soukromá část zůstává nedotčená.
• Přidat jde i na používaný telefon bez vymazání (pokud to výrobce a
  politika dovolí), odebrat jde smazáním profilu.
• Tichá instalace funguje uvnitř pracovního profilu přes DPC.

Zero-touch enrollment
• Výrobce/operátor předregistruje IMEI; telefon se po prvním zapnutí
  sám zapíše do správy určené firmy. Bez registrace u prodejce to
  dodatečně zapnout nejde.

Samsung Knox
• Hardwarově ukotvená správa Samsungu (Knox Manage/Configure, Knox
  Mobile Enrollment). Warranty bit 1 znamená trvalé porušení Knoxu
  (custom firmware) – některé firemní funkce pak nepůjdou.

Tichá instalace aplikací
• S Device Ownerem/Profile Ownerem instaluje aplikace DPC bez potvrzení
  uživatele. ACID FLASH sama DPC není – připraví zařízení a přes ADB
  frontu instaluje po autorizaci; skutečnou tichou instalaci dělá
  správcovská aplikace/server firmy (Intune, Google Workspace apod.).

Důsledky a varování
• Nastavení Device Ownera = typicky tovární reset a vymazání telefonu.
• Před resetem odeber Google/Samsung/Xiaomi účty, jinak nastoupí FRP.
• Zálohuj data. Správu nastavuj jen na vlastním telefonu.
• Odebrání správy cizího zařízení (MDM/Knox zámek) aplikace neobchází.
"""


@dataclass
class EnterpriseManagement:
    adb_path: str
    runner: Callable[..., object] | None = None
    _run_count: int = field(default=0, repr=False)

    def _adb(self, serial: str, args: list[str], timeout: int = 30) -> str:
        if not _SERIAL.fullmatch(serial or ""):
            raise EnterpriseError("Neplatné sériové číslo zařízení.")
        runner = self.runner or subprocess.run
        try:
            proc = runner([self.adb_path, "-s", serial, *args],
                          capture_output=True, text=True, errors="replace",
                          timeout=timeout, check=False,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise EnterpriseError(f"ADB příkaz selhal: {exc}") from exc
        out = (getattr(proc, "stdout", "") or "") + \
            (getattr(proc, "stderr", "") or "")
        if getattr(proc, "returncode", 0):
            raise EnterpriseError(out.strip() or "ADB příkaz selhal.")
        return out

    def _shell(self, serial: str, args: list[str], timeout: int = 30) -> str:
        return self._adb(serial, ["shell", *args], timeout=timeout)

    # ------------------------------------------------------------ detekce
    def status(self, serial: str) -> ManagementStatus:
        policy_raw = self._shell(serial, ["dumpsys", "device_policy"], timeout=20)
        policy = parse_device_policy(policy_raw)
        users = parse_users(self._shell(serial, ["pm", "list", "users"]))
        props = {}
        for key in ("ro.boot.warranty_bit", "ro.warranty_bit",
                    "ro.config.knox", "ro.boot.kgstate"):
            try:
                value = self._shell(serial, ["getprop", key]).strip()
            except EnterpriseError:
                value = ""
            if value:
                props[key] = value
        accounts_present: bool | None = None
        try:
            accounts = self._shell(serial, ["dumpsys", "account"], timeout=20)
            accounts_present = bool(re.search(r"Account \{name=", accounts))
        except EnterpriseError:
            accounts_present = None
        notes = []
        if policy["device_owner"]:
            notes.append("Telefon je pod správou Device Ownera; odebrání "
                         "může jen správce.")
        if any(u.is_managed_profile for u in users):
            notes.append("Pracovní profil existuje; soukromý profil tím "
                         "není dotčen.")
        return ManagementStatus(
            serial=serial, device_owner=policy["device_owner"],
            profile_owners=policy["profile_owners"], users=users,
            accounts_present=accounts_present, knox=parse_knox(props),
            zero_touch=parse_zero_touch(props, policy_raw),
            restrictions=policy["restrictions"], notes=tuple(notes))

    # ------------------------------------------------------- pracovní profil
    def create_work_profile(self, serial: str, component: str,
                            name: str = "Pracovní profil",
                            confirm: bool = False) -> str:
        """Vytvoří pracovní profil a nastaví Profile Ownera (bez vymazání)."""
        component = validate_component(component)
        if not confirm:
            raise EnterpriseError("Vytvoření pracovního profilu vyžaduje "
                                  "výslovné potvrzení.")
        status = self.status(serial)
        if status.managed_profiles:
            raise EnterpriseError(
                "Pracovní profil už existuje (id "
                f"{status.managed_profiles[0].user_id}). Nejdřív ho odeber, "
                "pokud chceš jiný.")
        out = self._shell(serial, ["pm", "create-user", "--profileOf", "0",
                                   "--managed", name])
        match = re.search(r"Success: created user id (\d+)", out)
        if not match:
            raise EnterpriseError(
                "Vytvoření profilu se nezdařilo: " + (out.strip() or
                "zařízení to možná nedovoluje (výrobce/politika)."))
        user_id = match.group(1)
        try:
            self._shell(serial, ["dpm", "set-profile-owner", "--user", user_id,
                                 component])
            self._shell(serial, ["am", "start-user", user_id])
        except EnterpriseError as exc:
            raise EnterpriseError(
                f"Profil {user_id} vytvořen, ale nastavení Profile Ownera "
                f"selhalo: {exc} Zkontroluj, že je správcovská aplikace "
                "nainstalovaná a komponenta správná; profil lze odebrat.") from exc
        return (f"Pracovní profil vytvořen (id {user_id}), Profile Owner: "
                f"{component}. Soukromý profil zůstal zachován.")

    def remove_work_profile(self, serial: str, user_id: int,
                            typed_confirmation: str) -> str:
        if typed_confirmation.strip() != CONFIRM_REMOVE_PROFILE:
            raise EnterpriseError(
                f"Odebrání profilu vyžaduje opsat: {CONFIRM_REMOVE_PROFILE}")
        if user_id == 0:
            raise EnterpriseError("Hlavního uživatele (0) odebrat nelze.")
        status = self.status(serial)
        target = next((u for u in status.users if u.user_id == user_id), None)
        if target is None:
            raise EnterpriseError(f"Uživatel/profil {user_id} neexistuje.")
        if not target.is_managed_profile:
            raise EnterpriseError(
                f"Uživatel {user_id} není pracovní profil; aplikace odebírá "
                "jen pracovní profily.")
        out = self._shell(serial, ["pm", "remove-user", str(user_id)])
        if "Success" not in out and "removed" not in out.lower():
            raise EnterpriseError("Odebrání profilu se nezdařilo: " +
                                  (out.strip() or "politika to možná nedovoluje."))
        return f"Pracovní profil {user_id} odebrán včetně jeho dat."

    # ---------------------------------------------------------- Device Owner
    def device_owner_prerequisites(self, serial: str) -> tuple[str, ...]:
        status = self.status(serial)
        problems = []
        if status.has_device_owner:
            problems.append(f"Device Owner už je nastaven "
                            f"({status.device_owner}); další nastavit nejde "
                            "a odebrat ho může jen správce.")
        if status.accounts_present:
            problems.append("V telefonu jsou přihlášené účty. Device Owner "
                            "jde nastavit jen bez účtů – odeber je, nebo "
                            "telefon továrně resetuj (vymaže se).")
        if len(status.users) > 1:
            problems.append("Existují další uživatelé/profily. Pro Device "
                            "Ownera je typicky potřeba čerstvý reset.")
        return tuple(problems)

    def set_device_owner(self, serial: str, component: str,
                         typed_confirmation: str) -> str:
        component = validate_component(component)
        if typed_confirmation.strip() != CONFIRM_DEVICE_OWNER:
            raise EnterpriseError(
                f"Nastavení Device Ownera vyžaduje opsat: "
                f"{CONFIRM_DEVICE_OWNER}")
        problems = self.device_owner_prerequisites(serial)
        if problems:
            raise EnterpriseError("Předpoklady nejsou splněné:\n• " +
                                  "\n• ".join(problems))
        out = self._shell(serial, ["dpm", "set-device-owner", component],
                          timeout=60)
        if "Success" not in out and "active admin" not in out.lower():
            raise EnterpriseError(
                "Nastavení Device Ownera se nezdařilo: " + (out.strip() or
                "zkontroluj nainstalovanou DPC aplikaci a čerstvý reset."))
        return (f"Device Owner nastaven: {component}. Telefon je teď pod "
                "správou této aplikace; odebrání může jen správce.")

    # -------------------------------------------------------- tovární reset
    def factory_reset_plan(self, serial: str) -> str:
        status = self.status(serial)
        lines = [
            "Řízený tovární reset před nastavením správy",
            "• Zálohuj data – reset telefon kompletně vymaže.",
            "• Před resetem odeber Google/Samsung/Xiaomi účty a vypni "
            "zámek obrazovky, jinak po resetu nastoupí FRP a bez původního "
            "účtu telefon nepůjde aktivovat.",
            "• Po resetu přeskoč přihlášení účtů, zapni ladění USB, "
            "autorizuj počítač a teprve pak nastav Device Ownera.",
        ]
        if status.has_device_owner:
            lines.append("• POZOR: Device Owner je aktivní. Reset správu "
                         "neodebere; nejdřív ji musí zrušit správce.")
        if status.accounts_present:
            lines.append("• V telefonu jsou účty – odeber je před resetem.")
        return "\n".join(lines)

    def factory_reset(self, serial: str, typed_confirmation: str,
                      backup_done: bool = False) -> str:
        if typed_confirmation.strip() != CONFIRM_FACTORY_RESET:
            raise EnterpriseError(
                f"Tovární reset vyžaduje opsat: {CONFIRM_FACTORY_RESET}")
        if not backup_done:
            raise EnterpriseError("Potvrď zálohu dat před resetem.")
        status = self.status(serial)
        if status.has_device_owner:
            raise EnterpriseError(
                "Device Owner je aktivní; reset správu neodebere a telefon "
                "může zůstat zamčený správcem. Nejdřív zruš správu u "
                "správce.")
        if status.accounts_present:
            raise EnterpriseError(
                "V telefonu jsou přihlášené účty. Odeber je před resetem, "
                "jinak nastoupí FRP zámek.")
        # Restart do recovery; samotné wipe potvrdí uživatel v recovery,
        # aplikace záměrně nemaže data bez kroku na zařízení.
        self._adb(serial, ["reboot", "recovery"], timeout=30)
        return ("Telefon restartován do recovery. Tam zvol Wipe data / "
                "factory reset a potvrď. Po resetu přeskoč účty, zapni "
                "ladění USB a nastav Device Ownera.")

    # ------------------------------------------------------------ politiky
    def silent_install_note(self, serial: str) -> str:
        status = self.status(serial)
        if status.has_device_owner:
            return ("Device Owner je aktivní: tichou instalaci bez potvrzení "
                    "dělá správcovská aplikace/server. ACID FLASH může "
                    "instalovat přes ADB frontu v APK Manageru po "
                    "autorizaci počítače.")
        if status.managed_profiles:
            return ("Pracovní profil existuje: tichá instalace uvnitř "
                    "profilu je věc Profile Ownera (DPC). Přes ADB lze "
                    "instalovat do profilu volbou uživatele v APK frontě.")
        return ("Žádná správa není nastavená. Tichá instalace bez potvrzení "
                "vyžaduje Device Ownera/Profile Ownera, nebo autorizované "
                "ADB (APK Manager).")
