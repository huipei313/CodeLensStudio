"""Options shared by every helper process the service starts."""

from __future__ import annotations

import os
import subprocess
import sys

_SECRETS = ("CODELENS_AI_API_KEY", "CODELENS_ACCESS_TOKEN")

# The desktop shortcut runs without a console, so each console tool would flash a window of its own.
HIDDEN = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


def clean_env(**extra: str) -> dict[str, str]:
    """The current environment without credentials."""
    return {**{k: v for k, v in os.environ.items() if k not in _SECRETS}, **extra}
