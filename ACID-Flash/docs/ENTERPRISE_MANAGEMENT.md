# Firemní správa (MDM / Device Owner / pracovní profil)

Stránka **Firemní správa** v navigaci ANDROID. Určeno pro vlastní
telefony; aplikace neobchází MDM/Knox zámky cizích zařízení.

## Detekce (jen čtení)
- Device Owner a Profile Owner z `dumpsys device_policy`
- uživatelé a pracovní profily z `pm list users`
- přihlášené účty (překážka pro Device Ownera)
- Samsung Knox (warranty bit, verze, Knox Guard stav)
- zero-touch příznaky a výběr omezení (restrictions)

## Pracovní profil
Vytvoření přes `pm create-user --profileOf 0 --managed` a nastavení
Profile Ownera přes `dpm set-profile-owner` pro zvolenou správcovskou
aplikaci (DPC musí být nainstalovaná). Soukromý profil zůstává
zachován, vymazání telefonu není potřeba. Odebrání profilu maže jen
profil a jeho data, vyžaduje opsat `ODEBRAT PROFIL`.

## Device Owner
Nastavení přes `dpm set-device-owner` pro zvolenou DPC komponentu.
Předpoklady: žádné účty, žádní další uživatelé, typicky čerstvý
tovární reset. Vyžaduje opsat `DEVICE OWNER`. Po nastavení odebere
správu jen správce.

## Řízený tovární reset
Plán s varováními (záloha, odebrat účty kvůli FRP). Samotný reset
vyžaduje opsat `VYMAZAT` a potvrzenou zálohu; aplikace restartuje do
recovery a wipe potvrdí uživatel na zařízení. Při aktivním Device
Ownerovi nebo přihlášených účtech aplikace reset odmítne.

## Tichá instalace
S Device Ownerem/Profile Ownerem instaluje aplikace DPC/server firmy
bez potvrzení. ACID FLASH sama DPC není; přes ADB frontu v APK
Manageru instaluje po autorizaci počítače, do pracovního profilu
volbou cílového uživatele.

Bez fyzického zařízení zatím neověřeno; chování se liší podle výrobce
a verze Androidu.
