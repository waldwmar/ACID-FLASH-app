# ACID FLASH v0.69.0

Opravy po testu na reálném Windows.

## Opravy rozhraní
- **Vrácena tlačítka Návod CZ / Verze a odkazy / Automatizace** na všech záložkách (guide center odstraněn).
- **Posuvníky**: široké a výrazné v barvě sekce – v navigaci modulů, v obsahu stránky svisle i vodorovně, ve stromech a textech; ovládání tažením i kolečkem myši kdekoli v obsahu (Shift+kolečko vodorovně).
- **Záložky uvnitř stránek**: celé názvy, jasně odlišená aktivní záložka, zalomení do více řad místo ořezávání.
- **Střídání barev odstraněno** – barvy sekcí jsou pevné.
- **Barevné schéma podle návrhu**: Domů fialová, Vzdálené operace žlutá, Android modrá, Firmware & Boot růžová/magenta, Apple červená, Nástroje a Retro zelená, Workflow fialová; černé karty s barevným záhlavím a okrajem, navigace s barevnými pruhy sekcí.
- **Průhlednější rozhraní a zelený Matrix rain**: téměř černé skleněné panely, původní zelený déšť prosvítá kolem panelů i v mezerách, text zůstává čitelný.
- **JetBrains Mono vráceno**: opravena registrace písma na Windows, takže se skutečně používá všude.
- **Velké tlačítko OBNOVIT** vpravo v hlavičce.

## Připojení telefonu
- **Oprava opakovaného popupu povolení ladění USB a odpojování telefonu**: příčinou bylo střídání více adb binárek, kdy každá jiná verze zabíjela adb server a nový server znovu žádal autorizaci. Nyní jedna kanonická adb binárka pro celou aplikaci včetně scrcpy, stabilní klíč, žádné kill-server v běžném obnovení, čekání na autorizaci s českým návodem, automatické opakování a grace perioda, kdy zařízení při krátkém výpadku ze seznamu nezmizí.

## Stažení a aktualizace
- **Po instalaci aplikace sama nabídne stažení všech dodatečných souborů a databází** (externí nástroje, ffmpeg, databáze a katalogy, ovladače, Android cmdline-tools) z oficiálních zdrojů s ověřením SHA-256; v Nastavení tlačítko pro dodatečnou kontrolu a stažení všeho.
- **Automatická aktualizace aplikace**: z kterékoli nainstalované verze kontrola nejnovějšího GitHub Release, nabídka, stažení instalátoru, ověření SHA-256 podle SHA256SUMS.txt a spuštění instalátoru po potvrzení (nastavitelné v Nastavení).
- **Nová záložka Ke stažení**: 200 položek, které se nestahují automaticky nebo se musí stáhnout manuálně (ovladače, databáze, nástroje, ROM a recovery, GApps a služby, retro, ostatní) s přímými oficiálními odkazy. U každé položky aplikace určí cílovou složku, dá přesný český návod kam soubor nainstalovat/zkopírovat, umí soubor stáhnout rovnou do aplikace nebo importovat ručně stažený soubor na správné místo a otevřít cílovou složku.

## Poznámky
- Binárky nejsou podepsané, Windows SmartScreen může varovat. Ověřte SHA256SUMS.txt.
- Opravy vycházejí z testu na Windows; část funkcí zatím není ověřená na fyzickém zařízení. Testy a Windows CI procházejí.
