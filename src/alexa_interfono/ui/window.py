"""Finestra principale dell'interfono."""

from __future__ import annotations

import logging
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

from .. import APP_NAME, __version__, audio  # noqa: E402
from . import notify  # noqa: E402
from .settings_dialog import SettingsDialog  # noqa: E402
from .setup_page import SetupPage  # noqa: E402

log = logging.getLogger(__name__)

QUICK_PHRASES = [
    "Vieni giù un attimo",
    "Cena pronta",
    "Sono qui sotto",
    "Ho bisogno di te",
]

STATE_INFO = {
    "starting": ("Avvio…", "status-dot-idle"),
    "connecting": ("Connessione…", "status-dot-idle"),
    "proxy_waiting": ("In attesa del login nel browser", "status-dot-idle"),
    "login_required": ("Accesso richiesto", "status-dot-error"),
    "online": ("Connesso", "status-dot-online"),
    "offline": ("Offline", "status-dot-offline"),
    "expired": ("Sessione scaduta", "status-dot-error"),
    "error": ("Errore", "status-dot-error"),
}


class MainWindow(Adw.ApplicationWindow):
    def __init__(self, app, background: bool = False) -> None:
        super().__init__(application=app)
        self.app = app
        self.config = app.config
        self.runtime = app.runtime
        self.devices: list[dict] = []
        self.state = "starting"
        self._awaiting_device = False
        self._pending: list[str] = []
        self._volume_lock = False
        self._volume_timeout = 0
        self._settings_dialog: SettingsDialog | None = None
        self._banner_mode = ""
        self._background_start = background

        self.set_title(APP_NAME)
        self.set_default_size(540, 740)
        self.set_size_request(420, 520)
        self.set_icon_name("org.klabs.AlexaInterfono")

        self._build_actions()
        self._build_ui()
        self._initial_page()
        self.connect("close-request", self._on_close_request)
        self.connect("notify::visible", self._on_visible_changed)
        self._update_header()

    # -- azioni ------------------------------------------------------------
    def _add_action(self, name: str, callback) -> None:
        action = Gio.SimpleAction.new(name, None)
        action.connect("activate", lambda *_: callback())
        self.add_action(action)

    def _build_actions(self) -> None:
        self._add_action("settings", self._open_settings)
        self._add_action("reconnect", self._reconnect)
        self._add_action("logout", self.logout)
        self._add_action("about", self._show_about)
        self._add_action("dismiss-call", self._dismiss_call)

    # -- costruzione UI ----------------------------------------------------
    def _build_ui(self) -> None:
        toolbar = Adw.ToolbarView()

        header = Adw.HeaderBar()
        title_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.state_dot = Gtk.Label(label="●")
        self.state_dot.add_css_class("status-dot-idle")
        self.title_widget = Adw.WindowTitle(title=APP_NAME, subtitle="Avvio…")
        title_box.append(self.state_dot)
        title_box.append(self.title_widget)
        header.set_title_widget(title_box)

        menu = Gio.Menu()
        section = Gio.Menu()
        section.append("Impostazioni", "win.settings")
        section.append("Riconnetti", "win.reconnect")
        section.append("Disconnetti account", "win.logout")
        menu.append_section(None, section)
        section2 = Gio.Menu()
        section2.append("Informazioni", "win.about")
        section2.append("Esci", "app.quit")
        menu.append_section(None, section2)
        menu_button = Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu)
        menu_button.set_primary(True)
        menu_button.set_tooltip_text("Menu")
        header.pack_end(menu_button)
        toolbar.add_top_bar(header)

        self.toast_overlay = Adw.ToastOverlay()
        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.add_named(self._build_loading_page(), "loading")
        self.setup_page = SetupPage(self.runtime, self._on_setup_done)
        self.stack.add_named(self.setup_page, "setup")
        self.stack.add_named(self._build_main_page(), "main")
        self.toast_overlay.set_child(self.stack)

        toolbar.set_content(self.toast_overlay)
        self.set_content(toolbar)

    def _build_loading_page(self) -> Gtk.Widget:
        page = Adw.StatusPage(
            title=APP_NAME,
            description="Connessione all'account Amazon…",
            icon_name="org.klabs.AlexaInterfono",
        )
        spinner = Gtk.Spinner()
        spinner.set_size_request(32, 32)
        spinner.start()
        page.set_child(spinner)
        return page

    def _build_main_page(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)

        self.call_banner = Adw.Banner(
            title="Ti stanno chiamando dal piano di sopra",
            button_label="Ricevuto",
        )
        self.call_banner.connect("button-clicked", lambda *_: self._dismiss_call())
        self.call_banner.set_revealed(False)
        box.append(self.call_banner)

        self.alert_banner = Adw.Banner(title="", button_label="Riprova")
        self.alert_banner.connect("button-clicked", self._on_banner_button)
        self.alert_banner.set_revealed(False)
        box.append(self.alert_banner)

        self.history_box = Gtk.ListBox()
        self.history_box.set_selection_mode(Gtk.SelectionMode.NONE)
        self.history_box.set_valign(Gtk.Align.END)
        self.history_box.set_margin_top(12)
        self.history_box.set_margin_bottom(12)
        self.empty_label = Gtk.Label(
            label=(
                "Nessun messaggio.\n\nScrivi qui sotto cosa deve dire l'Echo, "
                "oppure dal piano di sopra di' «Alexa, annuncia …» "
                "o «Alexa, interfono»."
            ),
            wrap=True,
            justify=Gtk.Justification.CENTER,
            max_width_chars=44,
        )
        self.empty_label.add_css_class("dim-label")
        self.empty_label.set_margin_top(24)
        self.history_box.append(self.empty_label)

        self.history_scroller = Gtk.ScrolledWindow()
        self.history_scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.history_scroller.set_vexpand(True)
        self.history_scroller.set_child(self.history_box)
        box.append(self.history_scroller)

        composer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        composer.set_margin_top(10)
        composer.set_margin_bottom(14)
        composer.set_margin_start(14)
        composer.set_margin_end(14)

        phrases = Gtk.FlowBox()
        phrases.set_selection_mode(Gtk.SelectionMode.NONE)
        phrases.set_column_spacing(8)
        phrases.set_row_spacing(8)
        phrases.set_max_children_per_line(3)
        phrases.set_homogeneous(False)
        for phrase in QUICK_PHRASES:
            button = Gtk.Button(label=phrase)
            button.add_css_class("pill")
            button.add_css_class("quick-phrase")
            button.set_tooltip_text(f"Annuncia: «{phrase}»")
            button.connect("clicked", lambda _b, text=phrase: self._send(text))
            phrases.append(button)
        composer.append(phrases)

        send_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.message_entry = Gtk.Entry()
        self.message_entry.set_placeholder_text("Scrivi cosa deve dire l'Echo…")
        self.message_entry.set_hexpand(True)
        self.message_entry.add_css_class("composer-entry")
        self.message_entry.connect("activate", lambda *_: self._on_send_clicked())
        send_row.append(self.message_entry)

        self.send_button = Gtk.Button(label="Annuncia")
        self.send_button.add_css_class("suggested-action")
        self.send_button.add_css_class("pill")
        self.send_button.set_valign(Gtk.Align.CENTER)
        self.send_button.connect("clicked", lambda *_: self._on_send_clicked())
        send_row.append(self.send_button)
        composer.append(send_row)

        volume_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        volume_icon = Gtk.Image.new_from_icon_name("audio-volume-high-symbolic")
        volume_row.append(volume_icon)
        self.volume_scale = Gtk.Scale.new_with_range(
            Gtk.Orientation.HORIZONTAL, 0, 100, 5
        )
        self.volume_scale.set_draw_value(False)
        self.volume_scale.set_hexpand(True)
        self.volume_scale.set_tooltip_text("Volume dell'Echo")
        self.volume_scale.set_value(float(self.config["volume"]) * 100)
        self.volume_scale.connect("value-changed", self._on_volume_changed)
        volume_row.append(self.volume_scale)
        composer.append(volume_row)

        box.append(composer)
        return box

    # -- stato iniziale ----------------------------------------------------
    def _initial_page(self) -> None:
        if self.config.has_credentials():
            self.stack.set_visible_child_name("loading")
        else:
            self.setup_page.reset()
            self.stack.set_visible_child_name("setup")

    def _update_header(self) -> None:
        device_name = self.config.get("device_name") or "Nessun Echo selezionato"
        label, css = STATE_INFO.get(self.state, (self.state, "status-dot-idle"))
        self.title_widget.set_subtitle(f"{device_name} · {label}")
        self.state_dot.set_css_classes(["status-dot", css])
        self.set_title(f"{APP_NAME} — {device_name}")

    # -- eventi dal runtime ------------------------------------------------
    def on_event(self, kind: str, payload: dict) -> bool:
        try:
            if kind == "state":
                self._on_state(payload)
            elif kind == "devices":
                self._on_devices(payload.get("devices", []))
            elif kind == "incoming":
                self._on_incoming(payload)
            elif kind == "sent":
                self._on_sent(payload)
            elif kind == "login_result":
                self._on_login_result(payload)
            elif kind == "proxy_url":
                self.setup_page.on_proxy_url(payload.get("url", ""))
            elif kind == "toast":
                self.toast(payload.get("text", ""))
        except Exception:  # noqa: BLE001
            log.exception("Gestione evento %s fallita", kind)
        return False

    def _on_state(self, payload: dict) -> None:
        state = payload.get("state", "")
        detail = payload.get("detail", "")
        self.state = state
        page = self.stack.get_visible_child_name()

        if state == "login_required":
            self._show_alert(
                detail or "Accedi con il tuo account Amazon per usare l'interfono.",
                "Accedi",
                "login",
            )
            if page != "setup":
                self.setup_page.reset()
                self.stack.set_visible_child_name("setup")
            if self._background_start:
                self._background_start = False
                self.present()
        elif state == "expired":
            self._show_alert(
                "Sessione Amazon scaduta: rifai l'accesso.", "Accedi", "login"
            )
        elif state == "offline":
            self._show_alert("Nessuna connessione ad Amazon. Riprovo…", "Riprova", "retry")
        elif state == "error":
            self._show_alert(detail or "Errore di connessione.", "Riprova", "retry")
        elif state == "online":
            self._hide_alert()
            if page in ("loading",):
                self._enter_main()
            if (
                not self._awaiting_device
                and page == "setup"
                and self.config.get("device_serial")
                and self.devices
            ):
                self._enter_main()
        elif state in ("connecting", "proxy_waiting", "starting"):
            self._hide_alert()
        self._update_header()

    def _show_alert(self, title: str, button: str, mode: str) -> None:
        self._banner_mode = mode
        self.alert_banner.set_title(title)
        self.alert_banner.set_button_label(button)
        self.alert_banner.set_revealed(True)

    def _hide_alert(self) -> None:
        self._banner_mode = ""
        self.alert_banner.set_revealed(False)

    def _on_banner_button(self, *_args) -> None:
        if self._banner_mode == "login":
            self.setup_page.reset()
            self.stack.set_visible_child_name("setup")
            self._hide_alert()
        elif self._banner_mode == "retry":
            self.runtime.reconnect()

    def _on_devices(self, devices: list[dict]) -> None:
        self.devices = list(devices)
        self.setup_page.on_devices(self.devices)
        if self._settings_dialog is not None:
            try:
                self._settings_dialog.on_devices(self.devices)
            except Exception:  # noqa: BLE001
                log.debug("Aggiornamento dialog impostazioni fallito", exc_info=True)
        if self._awaiting_device and self.devices:
            self.setup_page.show_device_step()
        self._update_header()

    def _on_login_result(self, payload: dict) -> None:
        ok = bool(payload.get("ok"))
        self._awaiting_device = ok
        self.setup_page.on_login_result(payload)
        if ok:
            if self.devices:
                self.setup_page.on_devices(self.devices)
                self.setup_page.show_device_step()
        else:
            error = payload.get("error", "")
            if not payload.get("need_browser"):
                self.toast(error or "Accesso non riuscito")

    def _on_setup_done(self, serial: str) -> None:
        self._awaiting_device = False
        name = next((d["name"] for d in self.devices if d["serial"] == serial), "")
        self._enter_main()
        if name:
            self.toast(f"Echo selezionato: {name}")

    def _enter_main(self) -> None:
        self.stack.set_visible_child_name("main")
        self._volume_lock = True
        self.volume_scale.set_value(float(self.config["volume"]) * 100)
        self._volume_lock = False
        self._update_header()

    # -- messaggi ----------------------------------------------------------
    def _on_send_clicked(self) -> None:
        text = self.message_entry.get_text().strip()
        if not text:
            return
        self.message_entry.set_text("")
        self._send(text)

    def _send(self, text: str) -> None:
        text = (text or "").strip()
        if not text:
            return
        if self.state != "online":
            self.toast("Non connesso: impossibile inviare")
            return
        self._pending.append(text)
        self.runtime.send_message(text)

    def _on_sent(self, payload: dict) -> None:
        text = payload.get("text", "")
        ok = bool(payload.get("ok"))
        if text in self._pending:
            self._pending.remove(text)
        if ok:
            self._add_history("out", text, int(time.time() * 1000))
            self.toast("Annuncio inviato all'Echo")
            return
        error = payload.get("error") or "invio non riuscito"
        self.toast(f"Invio fallito: {error}")
        if not self.message_entry.get_text().strip():
            self.message_entry.set_text(text)

    def _on_incoming(self, payload: dict) -> None:
        kind = payload.get("kind", "message")
        text = payload.get("text", "")
        ts_ms = int(payload.get("ts_ms") or time.time() * 1000)
        device_name = self.config.get("device_name") or "Echo"
        cache_dir = self.config.dir / "cache"
        window_visible = self.get_visible() and self.is_active()

        if kind == "call":
            self._add_history("call", "Ti stanno chiamando dal piano di sopra", ts_ms)
            self.call_banner.set_revealed(True)
            audio.ring(cache_dir)
            if not window_visible:
                notify.send(
                    self.app,
                    "Chiamata dal piano di sopra",
                    f"Ti stanno chiamando dall'Echo «{device_name}».",
                    urgent=True,
                    key="call",
                )
            self.toast("Chiamata dal piano di sopra")
            return

        if not text:
            return
        self._add_history("in", text, ts_ms)
        audio.play_file(audio.ensure_chime(cache_dir))
        if self.config["local_tts"]:
            audio.speak(
                text,
                model=self.config.get("tts_model") or None,
                cache_dir=cache_dir,
            )
        if not window_visible:
            notify.send(
                self.app,
                f"Messaggio dal piano di sopra ({device_name})",
                text,
                urgent=True,
                key="incoming",
            )
        self.toast(f"Piano di sopra: {text}")

    def _dismiss_call(self) -> None:
        self.call_banner.set_revealed(False)
        clear = getattr(self.app, "clear_attention", None)
        if callable(clear):
            clear()

    # -- storico -----------------------------------------------------------
    def _add_history(self, direction: str, text: str, ts_ms: int) -> None:
        if self.empty_label is not None:
            self.empty_label.set_visible(False)
        stamp = time.strftime("%H:%M", time.localtime(ts_ms / 1000))
        if direction == "out":
            meta_text, align = f"Tu · {stamp}", Gtk.Align.END
        elif direction == "call":
            meta_text, align = f"Chiamata · {stamp}", Gtk.Align.START
        else:
            meta_text, align = f"Piano di sopra · {stamp}", Gtk.Align.START

        row = Gtk.ListBoxRow()
        row.set_activatable(False)
        row.set_selectable(False)
        row.add_css_class("history-row")

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        outer.set_halign(align)
        outer.set_margin_top(3)
        outer.set_margin_bottom(3)

        meta = Gtk.Label(label=meta_text, xalign=0 if align == Gtk.Align.START else 1)
        meta.add_css_class("meta")
        outer.append(meta)

        bubble = Gtk.Label(
            label=text,
            wrap=True,
            wrap_mode=2,  # Pango.WrapMode.WORD_CHAR
            max_width_chars=42,
            xalign=0,
            selectable=True,
        )
        bubble.add_css_class("bubble")
        bubble.add_css_class(direction)
        outer.append(bubble)

        row.set_child(outer)
        self.history_box.append(row)
        adj = self.history_scroller.get_vadjustment()
        GLib.idle_add(lambda: (adj.set_value(adj.get_upper()), False)[1])

    # -- volume ------------------------------------------------------------
    def _on_volume_changed(self, scale) -> None:
        if self._volume_lock:
            return
        value = scale.get_value() / 100.0
        self.config["volume"] = value
        if self._volume_timeout:
            GLib.source_remove(self._volume_timeout)
        self._volume_timeout = GLib.timeout_add(500, self._flush_volume)

    def _flush_volume(self) -> bool:
        self._volume_timeout = 0
        self.config.save()
        if self.state == "online":
            self.runtime.set_volume(float(self.config["volume"]))
        return False

    # -- menu --------------------------------------------------------------
    def open_settings(self) -> None:
        self._open_settings()

    def _open_settings(self) -> None:
        if self._settings_dialog is not None:
            try:
                self._settings_dialog.present()
                return
            except Exception:  # noqa: BLE001
                self._settings_dialog = None
        dialog = SettingsDialog(self)
        dialog.connect("closed", self._on_settings_closed)
        self._settings_dialog = dialog
        dialog.present()

    def _on_settings_closed(self, *_args) -> None:
        self._settings_dialog = None
        self.setup_page.on_devices(self.devices)

    def _reconnect(self) -> None:
        self.toast("Riconnessione…")
        self.runtime.reconnect()

    def logout(self) -> None:
        self.runtime.logout()
        self.toast("Account disconnesso")

    def _show_about(self) -> None:
        about = Adw.AboutDialog(
            application_name=APP_NAME,
            application_icon="org.klabs.AlexaInterfono",
            version=__version__,
            developer_name="klabs",
            comments=(
                "Interfono da scrivania per Amazon Echo: invia annunci vocali "
                "all'Echo e rileva messaggi e chiamate dal piano di sopra.\n\n"
                "Usa API non ufficiali di Alexa: può smettere di funzionare "
                "senza preavviso."
            ),
        )
        about.present(self)

    # -- chiusura ----------------------------------------------------------
    def _on_visible_changed(self, *_args) -> None:
        visible = bool(self.get_visible())
        self.runtime.set_foreground(visible)
        if visible:
            clear = getattr(self.app, "clear_attention", None)
            if callable(clear):
                clear()

    def _on_close_request(self, *_args) -> bool:
        quitting = bool(getattr(self.app, "quitting", False))
        if self.config["stay_in_background"] and not quitting:
            self.set_visible(False)
            return True
        return False

    def toast(self, text: str) -> None:
        if not text:
            return
        toast = Adw.Toast.new(text)
        toast.set_timeout(3)
        self.toast_overlay.add_toast(toast)
