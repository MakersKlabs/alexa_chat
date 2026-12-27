"""Applicazione Adwaita: unisce runtime asincrono e finestra GTK."""

from __future__ import annotations

import logging

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib  # noqa: E402

from . import APP_ID  # noqa: E402
from .config import Config  # noqa: E402
from .runtime import Runtime  # noqa: E402
from .tray import TrayIcon  # noqa: E402
from .ui.style import install_css  # noqa: E402
from .ui.window import MainWindow  # noqa: E402

log = logging.getLogger(__name__)

STATE_LABELS = {
    "starting": "Avvio…",
    "connecting": "Connessione…",
    "proxy_waiting": "Login in corso",
    "login_required": "Accesso richiesto",
    "online": "Connesso",
    "offline": "Offline",
    "expired": "Sessione scaduta",
    "error": "Errore",
}


class InterfonoApplication(Adw.Application):
    def __init__(self, config: Config, background: bool = False) -> None:
        super().__init__(
            application_id=APP_ID,
            flags=Gio.ApplicationFlags.DEFAULT_FLAGS,
        )
        self.config = config
        self.background = background
        self.window: MainWindow | None = None
        self.runtime: Runtime | None = None
        self.tray: TrayIcon | None = None
        self.quitting = False

    # -- ciclo di vita -----------------------------------------------------
    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        install_css()
        self._build_app_actions()
        self.runtime = Runtime(self.config, self._dispatch)
        self.runtime.start()
        self.tray = TrayIcon(
            on_open=self._tray_open,
            on_reconnect=self._tray_reconnect,
            on_settings=self._tray_settings,
            on_quit=self.quit_application,
        )
        self.tray.start()
        self.tray.set_status("Avvio…")

    def do_activate(self) -> None:
        if self.window is None:
            self.window = MainWindow(self, background=self.background)
            self.window.connect("destroy", self._on_window_destroy)
            if self.background and self.config.has_credentials():
                # Avvio automatico: resta in background finché non serve la UI.
                log.info("Avvio in background: finestra non mostrata (icona nella barra)")
                return
        self.window.present()

    def do_shutdown(self) -> None:
        if self.tray is not None:
            try:
                self.tray.stop()
            except Exception:  # noqa: BLE001
                log.exception("Arresto icona di stato fallito")
        if self.runtime is not None:
            try:
                self.runtime.stop()
            except Exception:  # noqa: BLE001
                log.exception("Arresto runtime fallito")
        Adw.Application.do_shutdown(self)

    # -- azioni applicazione ----------------------------------------------
    def quit_application(self) -> None:
        """Uscita vera: la finestra in background non deve bloccare la chiusura."""
        log.info("Uscita richiesta")
        self.quitting = True
        self.quit()

    def _build_app_actions(self) -> None:
        quit_action = Gio.SimpleAction.new("quit", None)
        quit_action.connect("activate", lambda *_: self.quit_application())
        self.add_action(quit_action)
        self.set_accels_for_action("app.quit", ["<Control>q"])

    def _on_window_destroy(self, *_args) -> None:
        self.window = None

    # -- ponte runtime -> UI ----------------------------------------------
    def _dispatch(self, kind: str, payload: dict) -> None:
        """Chiamato dal thread asyncio del runtime."""
        GLib.idle_add(self._deliver, kind, payload)

    def _deliver(self, kind: str, payload: dict) -> bool:
        window = self.window
        if window is not None:
            window.on_event(kind, payload)
        try:
            self._update_tray(kind, payload)
        except Exception:  # noqa: BLE001
            log.exception("Aggiornamento icona di stato fallito")
        return False

    # -- icona di stato ----------------------------------------------------
    def _tray_status_text(self) -> str:
        device = self.config.get("device_name") or "Nessun Echo"
        state = self.runtime.state if self.runtime else "starting"
        return f"{device} · {STATE_LABELS.get(state, state)}"

    def _update_tray(self, kind: str, payload: dict) -> None:
        tray = self.tray
        if tray is None:
            return
        if kind == "state":
            state = payload.get("state", "")
            device = self.config.get("device_name") or "Nessun Echo"
            label = STATE_LABELS.get(state, state)
            tray.set_status(f"{device} · {label}")
            if state in ("login_required", "expired", "error"):
                if state == "login_required":
                    tray.set_attention(True, "Accesso ad Amazon richiesto")
                elif state == "expired":
                    tray.set_attention(True, "Sessione Amazon scaduta")
                else:
                    tray.set_attention(True, "Errore di connessione")
            else:
                tray.set_attention(False)
        elif kind == "devices":
            tray.set_status(self._tray_status_text())
        elif kind == "incoming":
            if payload.get("kind") == "call":
                tray.set_attention(True, "Chiamata dal piano di sopra")
            else:
                text = (payload.get("text") or "").strip()
                if text:
                    tray.set_attention(True, f"Messaggio: {text[:60]}")

    def clear_attention(self) -> None:
        """Toglie l'evidenziazione dell'icona (finestra aperta o chiamata gestita)."""
        if self.tray is not None:
            self.tray.set_attention(False)

    def _tray_open(self) -> None:
        self.clear_attention()
        self.activate()

    def _tray_settings(self) -> None:
        self.activate()
        if self.window is not None:
            self.window.open_settings()

    def _tray_reconnect(self) -> None:
        if self.runtime is not None:
            self.runtime.reconnect()
