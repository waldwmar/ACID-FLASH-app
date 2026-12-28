"""ACID FLASH desktop entry point."""
from __future__ import annotations

import logging
import sys

from src import __version__
from src.core.app_logging import configure_logging

HELP = f"""ACID FLASH {__version__} – servisní nástroj pro telefony

Použití:
  ACID-Flash.exe              spustí grafické rozhraní
  ACID-Flash.exe --help       tato nápověda
  ACID-Flash.exe --version    verze
  ACID-Flash.exe --selftest   ověří importy a přibalená data (CI smoke test)
  ACID-Flash.exe --cli <nástroj> [json]   read-only CLI s JSON výstupem
  ACID-Flash.exe --mcp        read-only MCP server přes stdio
"""


def selftest() -> int:
    """Ověří, že frozen build obsahuje závislosti a offline katalogy."""
    import importlib
    problems = []
    for module in ("PIL", "keyring", "serial", "usb", "segno",
                   "cryptography", "py7zr", "pyzipper",
                   "src.core.workflow_center",
                   "src.core.diagnostics_backup",
                   "src.core.automation_community",
                   "src.core.mcp_server",
                   "src.core.retro_catalog", "src.core.boot_animation"):
        try:
            importlib.import_module(module)
        except Exception as exc:  # noqa: BLE001
            problems.append(f"{module}: {exc}")
    try:
        from src.core import retro_catalog
        models = retro_catalog.RetroCatalog().models()
        if len(models) < 100:
            problems.append(f"retro katalog má jen {len(models)} modelů")
    except Exception as exc:  # noqa: BLE001
        problems.append(f"retro katalog: {exc}")
    if problems:
        print("SELFTEST FAIL")
        for problem in problems:
            print("-", problem)
        return 1
    print(f"SELFTEST OK (ACID FLASH {__version__})")
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in {"-h", "--help"}:
        print(HELP)
        return 0
    if argv and argv[0] in {"-V", "--version"}:
        print(__version__)
        return 0
    if argv and argv[0] == "--selftest":
        return selftest()
    if argv and argv[0] == "--cli":
        from src.core.mcp_server import cli
        return cli(argv[1:])
    if argv and argv[0] == "--mcp":
        from src.core.mcp_server import serve
        return serve()
    logger, log_path = configure_logging()
    logger.info("Starting ACID FLASH")
    try:
        from src.ui.app import run
        run()
    except Exception:
        logger.exception("Fatal application error")
        try:
            import tkinter.messagebox as messagebox
            messagebox.showerror(
                "ACID FLASH",
                f"Aplikaci se nepodařilo spustit. Podrobnosti jsou v logu:\n{log_path}",
            )
        except Exception:
            pass
        return 1
    logger.info("ACID FLASH closed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
