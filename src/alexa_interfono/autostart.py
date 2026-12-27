"""Integrazione con l'avvio automatico della sessione (XDG autostart)."""

from __future__ import annotations

import os
import shlex
import shutil
import sys
from pathlib import Path

from . import APP_ID, APP_NAME

AUTOSTART_DIR = Path.home() / ".config" / "autostart"
AUTOSTART_FILE = AUTOSTART_DIR / "alexa-interfono.desktop"

DESKTOP_TEMPLATE = """[Desktop Entry]
Type=Application
Name={name}
Comment=Interfono con Amazon Echo
Exec={exec_cmd}
Icon={app_id}
Terminal=false
X-GNOME-Autostart-enabled=true
"""


def launcher_command() -> str:
    """Comando assoluto per rilanciare l'app (usato da .desktop e autostart)."""
    candidates = [
        Path.home() / ".local" / "bin" / "alexa-interfono",
        Path("/usr/local/bin/alexa-interfono"),
        Path("/usr/bin/alexa-interfono"),
    ]
    for candidate in candidates:
        if candidate.exists() and os.access(candidate, os.X_OK):
            return str(candidate)
    found = shutil.which("alexa-interfono")
    if found:
        return found
    return f"{shlex.quote(sys.executable)} -m alexa_interfono"


def set_autostart(enabled: bool) -> bool:
    """Crea o rimuove il file di autostart. Ritorna True se riuscito."""
    try:
        if enabled:
            AUTOSTART_DIR.mkdir(parents=True, exist_ok=True)
            cmd = f"{launcher_command()} --background"
            AUTOSTART_FILE.write_text(
                DESKTOP_TEMPLATE.format(name=APP_NAME, exec_cmd=cmd, app_id=APP_ID),
                encoding="utf-8",
            )
        elif AUTOSTART_FILE.exists():
            AUTOSTART_FILE.unlink()
        return True
    except OSError:
        return False


def autostart_enabled() -> bool:
    return AUTOSTART_FILE.exists()
