"""Where the application's own files are, both in the source tree and in the packaged program."""

from __future__ import annotations

import sys
from pathlib import Path

FROZEN = bool(getattr(sys, "frozen", False))
_PACKAGE = Path(__file__).resolve().parent

if FROZEN:
    APP_ROOT = Path(sys.executable).resolve().parent
    FRONTEND = Path(sys._MEIPASS) / "frontend"
else:
    APP_ROOT = _PACKAGE.parents[1]
    FRONTEND = APP_ROOT / "frontend" / "dist"
ICON = _PACKAGE / "icon.ico"


def module_command(module: str) -> list[str]:
    """Start a module of this package as a program of its own. The packaged program has no interpreter."""
    if FROZEN:
        return [sys.executable, "--module", module]
    return [sys.executable, "-I", "-m", f"codelens.{module}"]
