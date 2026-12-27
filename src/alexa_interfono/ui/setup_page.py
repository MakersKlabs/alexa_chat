"""Procedura guidata di accesso all'account Amazon e scelta dell'Echo."""

from __future__ import annotations

import logging
import shutil
import subprocess

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, Gtk  # noqa: E402

from ..config import MARKETPLACES  # noqa: E402

log = logging.getLogger(__name__)


def open_uri(widget: Gtk.Widget, uri: str) -> bool:
    """Apre un URL nel browser di sistema. Ritorna True se il lancio è riuscito."""
    if not uri:
        log.warning("Nessun URL da aprire")
        return False
    log.info("Apertura browser: %s", uri)

    # 1) Gio.AppInfo (sincrono: restituisce l'esito)
    try:
        if Gio.AppInfo.launch_default_for_uri(uri, None):
            return True
        log.warning("launch_default_for_uri ha restituito False")
    except Exception as ex:  # noqa: BLE001
        log.warning("launch_default_for_uri fallito: %s", ex)

    # 2) Gtk.UriLauncher (con callback esplicita: PyGObject non accetta None)
    try:
        launcher = Gtk.UriLauncher.new(uri)
        root = widget.get_root()
        parent = root if isinstance(root, Gtk.Window) else None

        def _done(_launcher=None, result=None) -> None:
            try:
                launcher.launch_finish(result)
            except Exception as ex:  # noqa: BLE001
                log.warning("UriLauncher: lancio non riuscito: %s", ex)

        if hasattr(launcher, "launch_finish"):
            launcher.launch(parent, None, _done, None)
        else:  # pragma: no cover - GTK < 4.10
            launcher.launch(parent, None, _done)
        return True
    except Exception as ex:  # noqa: BLE001
        log.warning("UriLauncher fallito: %s", ex)

    # 3) xdg-open come ultima risorsa
    binary = shutil.which("xdg-open")
    if binary:
        try:
            subprocess.Popen(
                [binary, uri],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
                start_new_session=True,
            )
            return True
        except OSError as ex:  # noqa: BLE001
            log.warning("xdg-open fallito: %s", ex)

    log.error("Impossibile aprire il browser per %s", uri)
    return False


class SetupPage(Gtk.Stack):
    def __init__(self, runtime, on_done) -> None:
        super().__init__()
        self.runtime = runtime
        self.on_done = on_done
        self._devices: list[dict] = []
        self._proxy_url = ""
        self._creds: dict | None = None
        self._busy = False
        self.set_transition_type(Gtk.StackTransitionType.CROSSFADE)

        self.add_named(self._build_creds(), "creds")
        self.add_named(self._build_browser(), "browser")
        self.add_named(self._build_device(), "device")
        self.set_visible_child_name("creds")
        self._prefill_from_config()

    # -- costruzione pagine ------------------------------------------------
    def _build_creds(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        box.set_margin_top(28)
        box.set_margin_bottom(28)
        box.set_margin_start(24)
        box.set_margin_end(24)

        title = Gtk.Label(label="Collega il tuo account Amazon", xalign=0)
        title.add_css_class("setup-title")
        title.set_wrap(True)
        box.append(title)

        intro = Gtk.Label(
            label=(
                "Interfono Alexa usa le API dell'app Alexa (non ufficiali) per far "
                "parlare l'Echo e leggere i comandi vocali rivolti all'Echo. "
                "Email, password e cookie restano su questo computer."
            ),
            xalign=0,
            wrap=True,
            max_width_chars=60,
        )
        intro.add_css_class("setup-subtitle")
        box.append(intro)

        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        card.add_css_class("card")
        card.set_margin_top(6)

        self.email_entry = Gtk.Entry()
        self.email_entry.set_placeholder_text("Email Amazon")
        self.email_entry.set_input_purpose(Gtk.InputPurpose.EMAIL)
        card.append(self._field("Email", self.email_entry))

        self.password_entry = Gtk.PasswordEntry()
        self.password_entry.set_show_peek_icon(True)
        card.append(self._field("Password", self.password_entry))

        market_labels = [label for _, label in MARKETPLACES]
        self.market_dropdown = Gtk.DropDown.new_from_strings(market_labels)
        self.market_dropdown.set_halign(Gtk.Align.START)
        card.append(self._field("Negozio Amazon", self.market_dropdown))

        self.otp_entry = Gtk.Entry()
        self.otp_entry.set_placeholder_text("Chiave 2FA app (opzionale)")
        card.append(self._field("Codice 2FA automatico", self.otp_entry))

        self.remember_switch = Gtk.Switch()
        self.remember_switch.set_halign(Gtk.Align.START)
        self.remember_switch.set_tooltip_text(
            "Salva la password in chiaro in ~/.config/alexa-interfono/config.json"
        )
        card.append(self._field("Ricorda la password", self.remember_switch))

        box.append(card)

        self.creds_spinner = Gtk.Spinner()
        self.creds_spinner.set_visible(False)
        self.creds_status = Gtk.Label(label="", xalign=0, wrap=True)
        self.creds_status.add_css_class("error")
        self.creds_status.set_visible(False)

        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self.login_button = Gtk.Button(label="Accedi")
        self.login_button.add_css_class("suggested-action")
        self.login_button.add_css_class("pill")
        self.login_button.connect("clicked", self._on_login_clicked)
        self.email_entry.connect("activate", lambda *_: self._on_login_clicked())
        self.password_entry.connect("activate", lambda *_: self._on_login_clicked())
        actions.append(self.login_button)
        actions.append(self.creds_spinner)
        box.append(actions)
        box.append(self.creds_status)

        hint = Gtk.Label(
            label=(
                "Se Amazon chiede una verifica (2FA, CAPTCHA), si aprirà il browser "
                "per completare l'accesso in sicurezza."
            ),
            xalign=0,
            wrap=True,
            max_width_chars=60,
        )
        hint.add_css_class("setup-subtitle")
        box.append(hint)

        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        clamp = Adw.Clamp(maximum_size=560, tightening_threshold=480)
        clamp.set_child(box)
        scroller.set_child(clamp)
        return scroller

    def _field(self, label_text: str, widget: Gtk.Widget) -> Gtk.Widget:
        row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        label = Gtk.Label(label=label_text, xalign=0)
        label.add_css_class("caption")
        label.add_css_class("dim-label")
        row.append(label)
        widget.set_hexpand(True)
        row.append(widget)
        return row

    def _build_browser(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        box.set_margin_top(28)
        box.set_margin_bottom(28)
        box.set_margin_start(24)
        box.set_margin_end(24)

        title = Gtk.Label(label="Completa l'accesso nel browser", xalign=0)
        title.add_css_class("setup-title")
        title.set_wrap(True)
        box.append(title)

        desc = Gtk.Label(
            label=(
                "Amazon richiede una verifica aggiuntiva. Abbiamo aperto il browser: "
                "accedi con il tuo account e conferma il codice 2FA. La finestra si "
                "chiuderà da sola al termine. Se il browser non si è aperto, usa il "
                "pulsante qui sotto."
            ),
            xalign=0,
            wrap=True,
            max_width_chars=60,
        )
        desc.add_css_class("setup-subtitle")
        box.append(desc)

        self.proxy_label = Gtk.Label(label="", xalign=0, selectable=True, wrap=True)
        self.proxy_label.add_css_class("mono")
        box.append(self.proxy_label)

        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self.browser_button = Gtk.Button(label="Apri di nuovo il browser")
        self.browser_button.add_css_class("suggested-action")
        self.browser_button.add_css_class("pill")
        self.browser_button.connect("clicked", self._on_open_browser)
        actions.append(self.browser_button)
        self.browser_spinner = Gtk.Spinner()
        self.browser_spinner.start()
        actions.append(self.browser_spinner)
        box.append(actions)

        self.browser_status = Gtk.Label(label="", xalign=0, wrap=True)
        self.browser_status.add_css_class("error")
        self.browser_status.set_visible(False)
        box.append(self.browser_status)

        cancel = Gtk.Button(label="Annulla")
        cancel.set_halign(Gtk.Align.START)
        cancel.connect("clicked", self._on_cancel)
        box.append(cancel)

        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        clamp = Adw.Clamp(maximum_size=560, tightening_threshold=480)
        clamp.set_child(box)
        scroller.set_child(clamp)
        return scroller

    def _build_device(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        box.set_margin_top(28)
        box.set_margin_bottom(28)
        box.set_margin_start(24)
        box.set_margin_end(24)

        title = Gtk.Label(label="Quale Echo si trova al piano di sopra?", xalign=0)
        title.add_css_class("setup-title")
        title.set_wrap(True)
        box.append(title)

        desc = Gtk.Label(
            label=(
                "I messaggi scritti qui verranno pronunciati da questo Echo. "
                "L'app ascolterà i comandi vocali rivolti a questo Echo per mostrarti "
                "messaggi e chiamate."
            ),
            xalign=0,
            wrap=True,
            max_width_chars=60,
        )
        desc.add_css_class("setup-subtitle")
        box.append(desc)

        self.device_dropdown = Gtk.DropDown.new_from_strings(["—"])
        box.append(self._field("Echo", self.device_dropdown))

        self.device_status = Gtk.Label(label="", xalign=0, wrap=True)
        self.device_status.add_css_class("error")
        self.device_status.set_visible(False)
        box.append(self.device_status)

        self.device_button = Gtk.Button(label="Inizia a usare l'interfono")
        self.device_button.add_css_class("suggested-action")
        self.device_button.add_css_class("pill")
        self.device_button.set_halign(Gtk.Align.START)
        self.device_button.connect("clicked", self._on_device_confirm)
        box.append(self.device_button)

        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        clamp = Adw.Clamp(maximum_size=560, tightening_threshold=480)
        clamp.set_child(box)
        scroller.set_child(clamp)
        return scroller

    def _prefill_from_config(self) -> None:
        cfg = self.runtime.config
        email = cfg.get("email") or ""
        if email:
            self.email_entry.set_text(str(email))
        _password, otp = cfg.effective_secrets()
        if otp:
            self.otp_entry.set_text(str(otp))
        self.remember_switch.set_active(bool(cfg.get("remember_password")))
        url = str(cfg.get("url") or "amazon.it")
        for index, (market_url, _label) in enumerate(MARKETPLACES):
            if market_url == url:
                self.market_dropdown.set_selected(index)
                break

    # -- azioni ------------------------------------------------------------
    def _selected_market_url(self) -> str:
        index = self.market_dropdown.get_selected()
        if index == Gtk.INVALID_LIST_POSITION or index >= len(MARKETPLACES):
            return MARKETPLACES[0][0]
        return MARKETPLACES[index][0]

    def _on_login_clicked(self, *_args) -> None:
        if self._busy:
            return
        email = self.email_entry.get_text().strip()
        password = self.password_entry.get_text()
        if not email:
            self._set_creds_error("Inserisci l'email dell'account Amazon.")
            return
        self._set_creds_error("")
        self._set_busy(True, "Accesso in corso…")
        self._creds = {
            "email": email,
            "password": password,
            "url": self._selected_market_url(),
            "otp_secret": self.otp_entry.get_text().strip(),
            "remember": self.remember_switch.get_active(),
        }
        self.runtime.login_with_credentials(**self._creds)

    def _set_busy(self, busy: bool, message: str = "") -> None:
        self._busy = busy
        self.login_button.set_sensitive(not busy)
        self.email_entry.set_sensitive(not busy)
        self.password_entry.set_sensitive(not busy)
        self.market_dropdown.set_sensitive(not busy)
        self.otp_entry.set_sensitive(not busy)
        self.remember_switch.set_sensitive(not busy)
        self.creds_spinner.set_visible(busy)
        if busy:
            self.creds_spinner.start()
        else:
            self.creds_spinner.stop()
        if message:
            self._set_creds_error(message, error=False)

    def _set_creds_error(self, message: str, error: bool = True) -> None:
        self.creds_status.set_text(message)
        self.creds_status.set_visible(bool(message))
        if error:
            self.creds_status.add_css_class("error")
        else:
            self.creds_status.remove_css_class("error")

    def _start_proxy(self) -> None:
        """Avvia il proxy locale di login e mostra il passo «browser»."""
        if not self._creds:
            self._set_creds_error("Inserisci prima email e password.")
            return
        self._proxy_url = ""
        self._set_browser_error("")
        self.browser_spinner.start()
        self.browser_button.set_sensitive(True)
        self.proxy_label.set_text("Avvio dell'accesso sicuro…")
        self.set_visible_child_name("browser")
        self.runtime.start_proxy_login(**self._creds)

    def _set_browser_error(self, message: str) -> None:
        self.browser_status.set_text(message)
        self.browser_status.set_visible(bool(message))

    def _on_open_browser(self, *_args) -> None:
        if not self._proxy_url:
            # Proxy non ancora avviato (o fallito): riprova da capo.
            self._start_proxy()
            return
        if not open_uri(self, self._proxy_url):
            self._set_browser_error(
                "Impossibile aprire il browser automaticamente. Copia l'indirizzo "
                "qui sopra e aprilo a mano."
            )

    def _on_cancel(self, *_args) -> None:
        self.runtime.cancel_proxy_login()
        self._proxy_url = ""
        self._set_busy(False)
        self.browser_spinner.stop()
        self.set_visible_child_name("creds")

    def _on_device_confirm(self, *_args) -> None:
        index = self.device_dropdown.get_selected()
        if index == Gtk.INVALID_LIST_POSITION or index >= len(self._devices):
            return
        serial = self._devices[index]["serial"]
        self.runtime.select_device(serial)
        self.on_done(serial)

    # -- eventi dal runtime ------------------------------------------------
    def on_login_result(self, payload: dict) -> None:
        ok = bool(payload.get("ok"))
        if ok:
            self._set_busy(False)
            self._set_creds_error("")
            if self._devices:
                self.set_visible_child_name("device")
            return
        error = payload.get("error", "Accesso non riuscito.")
        self._set_busy(False)
        if payload.get("need_browser"):
            self._set_creds_error("")
            self._start_proxy()
            return
        # Errore (anche del proxy): torna al form con il messaggio
        self.browser_spinner.stop()
        self._set_browser_error("")
        self.set_visible_child_name("creds")
        self._set_creds_error(error)

    def show_browser_step(self) -> None:
        self._set_creds_error("")
        self._set_browser_error("")
        self.browser_spinner.start()
        self.browser_button.set_sensitive(True)
        self.set_visible_child_name("browser")

    def on_proxy_url(self, url: str) -> None:
        self._proxy_url = url
        self.proxy_label.set_text(url)
        self.show_browser_step()
        if not open_uri(self, url):
            self._set_browser_error(
                "Impossibile aprire il browser automaticamente. Copia l'indirizzo "
                "qui sopra e aprilo a mano."
            )

    def on_devices(self, devices: list[dict]) -> None:
        self._devices = list(devices)
        labels = [d["label"] for d in devices] or ["Nessun Echo trovato"]
        self.device_dropdown.set_model(Gtk.StringList.new(labels))
        self.device_dropdown.set_selected(0)
        if devices:
            self.device_status.set_visible(False)
        else:
            self.device_status.set_text(
                "Nessun Echo trovato nell'account: aggiungi l'Echo all'account Amazon "
                "e riprova."
            )
            self.device_status.set_visible(True)

    def show_device_step(self) -> None:
        self.set_visible_child_name("device")

    def reset(self) -> None:
        self._busy = False
        self._proxy_url = ""
        self.browser_spinner.stop()
        self._set_browser_error("")
        self._set_busy(False)
        self._set_creds_error("")
        self.browser_status.set_visible(False)
        self.proxy_label.set_text("")
        if self._devices:
            self.set_visible_child_name("device")
        else:
            self.set_visible_child_name("creds")
