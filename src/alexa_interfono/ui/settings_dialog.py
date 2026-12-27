"""Dialogo impostazioni (Adw.PreferencesDialog)."""

from __future__ import annotations

import logging
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, Gtk  # noqa: E402

from .. import audio, autostart  # noqa: E402

log = logging.getLogger(__name__)


class SettingsDialog(Adw.PreferencesDialog):
    def __init__(self, window) -> None:
        super().__init__()
        self.window = window
        self.runtime = window.runtime
        self.config = window.config
        self._loading = True
        self._devices: list[dict] = list(window.devices)

        self.set_title("Impostazioni")
        page = Adw.PreferencesPage()
        page.add(self._build_device_group())
        page.add(self._build_detection_group())
        page.add(self._build_system_group())
        page.add(self._build_account_group())
        self.add(page)
        self._loading = False

    # -- gruppi ------------------------------------------------------------
    def _build_device_group(self) -> Adw.PreferencesGroup:
        group = Adw.PreferencesGroup(
            title="Echo",
            description="L'Echo che parla con questa postazione.",
        )
        self.device_row = Adw.ComboRow(title="Echo del piano di sopra")
        self.device_row.set_model(Gtk.StringList.new(self._device_labels()))
        selected = self._selected_index()
        if selected >= 0:
            self.device_row.set_selected(selected)
        self.device_row.connect("notify::selected", self._on_device_changed)
        group.add(self.device_row)

        refresh = Adw.ActionRow(
            title="Aggiorna elenco Echo",
            subtitle="Rilegge i dispositivi dall'account Amazon",
        )
        refresh_button = Gtk.Button(label="Aggiorna")
        refresh_button.set_valign(Gtk.Align.CENTER)
        refresh_button.connect("clicked", self._on_refresh_devices)
        refresh.add_suffix(refresh_button)
        group.add(refresh)
        return group

    def _build_detection_group(self) -> Adw.PreferencesGroup:
        group = Adw.PreferencesGroup(
            title="Messaggi in arrivo",
            description=(
                "Interfono Alexa legge i comandi vocali dati all'Echo del piano di sopra."
            ),
        )
        self.messages_switch = Adw.SwitchRow(title="Messaggi annunciati")
        self.messages_switch.set_subtitle(
            "«Alexa, annuncia …» viene mostrato e letto su questo computer"
        )
        self.messages_switch.set_active(bool(self.config["detect_messages"]))
        self.messages_switch.connect("notify::active", self._on_messages_toggled)
        group.add(self.messages_switch)

        self.prefixes_row = Adw.EntryRow(title="Parole che annunciano un messaggio")
        self.prefixes_row.set_text(", ".join(self.config["announce_prefixes"]))
        self.prefixes_row.set_show_apply_button(True)
        self.prefixes_row.connect("apply", self._on_prefixes_applied)
        group.add(self.prefixes_row)

        self.calls_switch = Adw.SwitchRow(title="Chiamate")
        self.calls_switch.set_subtitle(
            "Fa squillare il computer quando dall'Echo arriva una frase di chiamata"
        )
        self.calls_switch.set_active(bool(self.config["detect_calls"]))
        self.calls_switch.connect("notify::active", self._on_calls_toggled)
        group.add(self.calls_switch)

        self.triggers_row = Adw.EntryRow(title="Frasi di chiamata")
        self.triggers_row.set_text(", ".join(self.config["call_triggers"]))
        self.triggers_row.set_show_apply_button(True)
        self.triggers_row.connect("apply", self._on_triggers_applied)
        group.add(self.triggers_row)

        self.tts_switch = Adw.SwitchRow(title="Leggi ad alta voce i messaggi in arrivo")
        self.tts_switch.set_subtitle("Voce locale: Piper se disponibile, altrimenti speech-dispatcher")
        self.tts_switch.set_active(bool(self.config["local_tts"]))
        self.tts_switch.connect("notify::active", self._on_tts_toggled)
        group.add(self.tts_switch)

        self.voice_row = Adw.ActionRow(title="Voce locale")
        self.voice_row.set_subtitle(self._voice_description())
        choose_button = Gtk.Button(label="Scegli…")
        choose_button.set_valign(Gtk.Align.CENTER)
        choose_button.set_tooltip_text("Scegli un modello voce Piper (.onnx)")
        choose_button.connect("clicked", self._on_choose_voice)
        self.voice_row.add_suffix(choose_button)
        group.add(self.voice_row)

        self.interval_row = Adw.SpinRow.new_with_range(2, 30, 1)
        self.interval_row.set_title("Intervallo di controllo (secondi)")
        self.interval_row.set_subtitle("Quanto spesso leggere lo storico di Alexa")
        self.interval_row.set_value(float(self.config["poll_interval"]))
        self.interval_row.connect("notify::value", self._on_interval_changed)
        group.add(self.interval_row)
        return group

    def _build_system_group(self) -> Adw.PreferencesGroup:
        group = Adw.PreferencesGroup(title="Sistema")

        self.background_switch = Adw.SwitchRow(title="Resta in ascolto chiudendo la finestra")
        self.background_switch.set_subtitle(
            "L'app continua a ricevere messaggi in background"
        )
        self.background_switch.set_active(bool(self.config["stay_in_background"]))
        self.background_switch.connect("notify::active", self._on_background_toggled)
        group.add(self.background_switch)

        self.autostart_switch = Adw.SwitchRow(title="Avvia all'accesso")
        self.autostart_switch.set_subtitle(
            "Apre l'app in background all'avvio della sessione grafica"
        )
        self.autostart_switch.set_active(
            bool(self.config["autostart"]) or autostart.autostart_enabled()
        )
        self.autostart_switch.connect("notify::active", self._on_autostart_toggled)
        group.add(self.autostart_switch)
        return group

    def _build_account_group(self) -> Adw.PreferencesGroup:
        group = Adw.PreferencesGroup(title="Account Amazon")
        row = Adw.ActionRow(
            title=self.config.get("email") or "Nessun account",
            subtitle=f"Negozio: {self.config.get('url', 'amazon.it')}",
        )
        logout_button = Gtk.Button(label="Disconnetti")
        logout_button.add_css_class("destructive-action")
        logout_button.set_valign(Gtk.Align.CENTER)
        logout_button.connect("clicked", self._on_logout)
        row.add_suffix(logout_button)
        group.add(row)
        return group

    # -- voce locale -------------------------------------------------------
    def _voice_description(self) -> str:
        piper_bin = audio.find_piper_bin()
        if not piper_bin:
            return "Piper non installato: uso speech-dispatcher (espeak-ng)"
        voice = audio.find_voice("it", self.config.get("tts_model") or None)
        if voice is None:
            return "Piper installato ma nessuna voce italiana trovata"
        source = "scelta" if self.config.get("tts_model") else "automatica"
        return f"Piper · {voice.name} ({source})"

    def _on_choose_voice(self, _button) -> None:
        dialog = Gtk.FileDialog(title="Scegli una voce Piper (.onnx)", modal=True)
        file_filter = Gtk.FileFilter()
        file_filter.set_name("Modelli voce Piper (*.onnx)")
        file_filter.add_pattern("*.onnx")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(file_filter)
        dialog.set_filters(filters)
        dialog.set_default_filter(file_filter)
        dialog.open(self.window, None, self._on_voice_chosen)

    def _on_voice_chosen(self, dialog, result) -> None:
        try:
            gfile = dialog.open_finish(result)
        except Exception:  # noqa: BLE001
            return
        path = gfile.get_path() if gfile else None
        if not path:
            return
        self.config.update(tts_model=path)
        self.voice_row.set_subtitle(self._voice_description())
        self.window.toast(f"Voce impostata: {Path(path).name}")

    # -- helper ------------------------------------------------------------
    def _device_labels(self) -> list[str]:
        labels = [d["label"] for d in self._devices]
        return labels or ["Nessun Echo trovato"]

    def _selected_index(self) -> int:
        serial = self.config.get("device_serial", "")
        for index, dev in enumerate(self._devices):
            if dev["serial"] == serial:
                return index
        return 0 if self._devices else -1

    # -- callback ----------------------------------------------------------
    def _on_device_changed(self, row, _pspec) -> None:
        if self._loading:
            return
        index = row.get_selected()
        if 0 <= index < len(self._devices):
            self.runtime.select_device(self._devices[index]["serial"])

    def _on_refresh_devices(self, _button) -> None:
        self.runtime.refresh_devices()

    def on_devices(self, devices: list[dict]) -> None:
        self._devices = list(devices)
        self._loading = True
        self.device_row.set_model(Gtk.StringList.new(self._device_labels()))
        selected = self._selected_index()
        if selected >= 0:
            self.device_row.set_selected(selected)
        self._loading = False

    def _on_messages_toggled(self, row, _pspec) -> None:
        if self._loading:
            return
        self.config.update(detect_messages=bool(row.get_active()))

    def _on_calls_toggled(self, row, _pspec) -> None:
        if self._loading:
            return
        self.config.update(detect_calls=bool(row.get_active()))

    def _on_prefixes_applied(self, row) -> None:
        values = [v.strip() for v in row.get_text().split(",") if v.strip()]
        if not values:
            values = ["annuncia"]
        self.config.update(announce_prefixes=values)
        row.set_text(", ".join(values))

    def _on_triggers_applied(self, row) -> None:
        values = [v.strip() for v in row.get_text().split(",") if v.strip()]
        self.config.update(call_triggers=values)
        row.set_text(", ".join(values))

    def _on_tts_toggled(self, row, _pspec) -> None:
        if self._loading:
            return
        self.config.update(local_tts=bool(row.get_active()))

    def _on_interval_changed(self, row, _pspec) -> None:
        if self._loading:
            return
        self.config.update(poll_interval=float(row.get_value()))

    def _on_background_toggled(self, row, _pspec) -> None:
        if self._loading:
            return
        self.config.update(stay_in_background=bool(row.get_active()))

    def _on_autostart_toggled(self, row, _pspec) -> None:
        if self._loading:
            return
        enabled = bool(row.get_active())
        ok = autostart.set_autostart(enabled)
        if not ok:
            self.window.toast("Impossibile modificare l'avvio automatico")
            return
        self.config.update(autostart=enabled)
        self.window.toast(
            "Avvio automatico attivato" if enabled else "Avvio automatico disattivato"
        )

    def _on_logout(self, _button) -> None:
        self.close()
        self.window.logout()
