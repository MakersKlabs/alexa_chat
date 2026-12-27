"""Notifiche desktop con fallback a notify-send."""

from __future__ import annotations

import shutil
import subprocess

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio  # noqa: E402

from .. import APP_ID  # noqa: E402

_desktop_notifications: bool | None = None


def _gnotification_available() -> bool:
    global _desktop_notifications
    if _desktop_notifications is None:
        try:
            _desktop_notifications = (
                Gio.DesktopAppInfo.new(f"{APP_ID}.desktop") is not None
            )
        except Exception:  # noqa: BLE001
            _desktop_notifications = False
    return _desktop_notifications


def send(app, title: str, body: str = "", urgent: bool = False, key: str = "incoming") -> bool:
    """Mostra una notifica. Funziona anche senza .desktop installato."""
    if _gnotification_available() and app is not None:
        try:
            notification = Gio.Notification.new(title)
            notification.set_body(body)
            if urgent:
                notification.set_priority(Gio.NotificationPriority.HIGH)
            app.send_notification(key, notification)
            return True
        except Exception:  # noqa: BLE001
            pass
    binary = shutil.which("notify-send")
    if not binary:
        return False
    cmd = [binary, "--app-name=Interfono Alexa"]
    if urgent:
        cmd.append("--urgency=critical")
    cmd.extend([title, body])
    try:
        subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
        )
        return True
    except OSError:
        return False
