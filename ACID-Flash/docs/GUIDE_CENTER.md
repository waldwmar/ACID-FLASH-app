# Jednotný průvodce záložkami

Každá z 67 záložek ACID FLASH má v hlavičce stránky tlačítka
**Návod CZ**, **Verze a odkazy** a **Automatizace**. Otevřou průvodce
s podzáložkami ve stejném stylu jako TWRP/Magisk/OrangeFox:

- **Návod CZ** – co záložka dělá, postup krok za krokem, pojmy a
  vysvětlivky, řešení problémů. Vše česky a offline.
- **Verze a odkazy** – přímé odkazy na oficiální zdroje (stažení nástrojů,
  dokumentace výrobců). Proprietární balíčky se nepřibalují.
- **Moduly a katalog** – co katalog záložky obsahuje.
- **Nastavení** – volby záložky.
- **Automatizace** – automatické akce záložky; destruktivní kroky
  vyžadují potvrzení a pojistky přímo v záložce.

Data jsou offline v `src/core/data/guide_catalog.json`, logika v
`src/core/guide_center.py`, UI v `src/ui/guide_pages.py`. Test
`tests/test_guide_center.py` ověřuje, že žádná záložka v navigaci
nemá chybějící nebo prázdný návod. Návod lze uložit jako textový soubor.
