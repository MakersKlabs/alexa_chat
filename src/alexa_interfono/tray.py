"""Icona nella barra superiore di Ubuntu (StatusNotifierItem + com.canonical.dbusmenu).

Implementazione in puro Gio/D-Bus: GNOME Shell su Ubuntu mostra gli indicatori
SNI nella barra in alto tramite l'estensione di sistema `ubuntu-appindicators`.
Nessuna dipendenza da GTK3 o da libayatana-appindicator.
"""

from __future__ import annotations

import contextlib
import logging
import os

import gi

gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

log = logging.getLogger(__name__)

SNI_IFACE = "org.kde.StatusNotifierItem"
MENU_IFACE = "com.canonical.dbusmenu"
WATCHER_BUS = "org.kde.StatusNotifierWatcher"
WATCHER_PATH = "/StatusNotifierWatcher"
ITEM_PATH = "/StatusNotifierItem"
MENU_PATH = "/MenuBar"

ICON_NAME = "org.klabs.AlexaInterfono-symbolic"
APP_TITLE = "Interfono Alexa"

# ID delle voci di menu
ID_OPEN = 1
ID_STATUS = 2
ID_SEP1 = 3
ID_RECONNECT = 4
ID_SETTINGS = 5
ID_SEP2 = 6
ID_QUIT = 7

SNI_XML = """
<node>
  <interface name="__IFACE__">
    <property name="Category" type="s" access="read"/>
    <property name="Id" type="s" access="read"/>
    <property name="Title" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="WindowId" type="i" access="read"/>
    <property name="IconThemePath" type="s" access="read"/>
    <property name="IconName" type="s" access="read"/>
    <property name="IconPixmap" type="a(iiay)" access="read"/>
    <property name="OverlayIconName" type="s" access="read"/>
    <property name="OverlayIconPixmap" type="a(iiay)" access="read"/>
    <property name="AttentionIconName" type="s" access="read"/>
    <property name="AttentionIconPixmap" type="a(iiay)" access="read"/>
    <property name="AttentionMovieName" type="s" access="read"/>
    <property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
    <property name="ItemIsMenu" type="b" access="read"/>
    <property name="Menu" type="o" access="read"/>
    <method name="ContextMenu">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="Activate">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="SecondaryActivate">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="Scroll">
      <arg name="delta" type="i" direction="in"/>
      <arg name="orientation" type="s" direction="in"/>
    </method>
    <signal name="NewTitle"/>
    <signal name="NewIcon"/>
    <signal name="NewAttentionIcon"/>
    <signal name="NewOverlayIcon"/>
    <signal name="NewToolTip"/>
    <signal name="NewStatus">
      <arg name="status" type="s"/>
    </signal>
  </interface>
</node>
""".replace("__IFACE__", SNI_IFACE)

MENU_XML = """
<node>
  <interface name="__IFACE__">
    <property name="Version" type="u" access="read"/>
    <property name="TextDirection" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="IconThemePath" type="as" access="read"/>
    <method name="GetLayout">
      <arg name="parentId" type="i" direction="in"/>
      <arg name="recursionDepth" type="i" direction="in"/>
      <arg name="propertyNames" type="as" direction="in"/>
      <arg name="revision" type="u" direction="out"/>
      <arg name="layout" type="(ia{sv}av)" direction="out"/>
    </method>
    <method name="GetGroupProperties">
      <arg name="ids" type="ai" direction="in"/>
      <arg name="propertyNames" type="as" direction="in"/>
      <arg name="properties" type="a(ia{sv})" direction="out"/>
    </method>
    <method name="GetProperty">
      <arg name="id" type="i" direction="in"/>
      <arg name="name" type="s" direction="in"/>
      <arg name="value" type="v" direction="out"/>
    </method>
    <method name="Event">
      <arg name="id" type="i" direction="in"/>
      <arg name="eventId" type="s" direction="in"/>
      <arg name="data" type="v" direction="in"/>
      <arg name="timestamp" type="u" direction="in"/>
    </method>
    <method name="EventGroup">
      <arg name="events" type="a(isvu)" direction="in"/>
      <arg name="idErrors" type="ai" direction="out"/>
    </method>
    <method name="AboutToShow">
      <arg name="id" type="i" direction="in"/>
      <arg name="needUpdate" type="b" direction="out"/>
    </method>
    <method name="AboutToShowGroup">
      <arg name="ids" type="ai" direction="in"/>
      <arg name="updatesNeeded" type="ai" direction="out"/>
      <arg name="idErrors" type="ai" direction="out"/>
    </method>
    <signal name="ItemsPropertiesUpdated">
      <arg name="updatedProps" type="a(ia{sv})"/>
      <arg name="removedProps" type="a(ias)"/>
    </signal>
    <signal name="LayoutUpdated">
      <arg name="revision" type="u"/>
      <arg name="parent" type="i"/>
    </signal>
    <signal name="ItemActivationRequested">
      <arg name="id" type="i"/>
      <arg name="timestamp" type="u"/>
    </signal>
  </interface>
</node>
""".replace("__IFACE__", MENU_IFACE)


def _v_string(value: str) -> GLib.Variant:
    return GLib.Variant("s", value)


def _v_bool(value: bool) -> GLib.Variant:
    return GLib.Variant("b", value)


class TrayIcon:
    """Icona SNI nella barra di sistema con menu contestuale (dbusmenu)."""

    def __init__(
        self,
        on_open,
        on_reconnect,
        on_settings,
        on_quit,
        icon_name: str = ICON_NAME,
    ) -> None:
        self._on_open = on_open
        self._on_reconnect = on_reconnect
        self._on_settings = on_settings
        self._on_quit = on_quit
        self._icon_name = icon_name
        self._bus_name = f"org.kde.StatusNotifierItem-{os.getpid()}-1"
        self._sni_info = Gio.DBusNodeInfo.new_for_xml(SNI_XML).interfaces[0]
        self._menu_info = Gio.DBusNodeInfo.new_for_xml(MENU_XML).interfaces[0]
        self._connection: Gio.DBusConnection | None = None
        self._owner_id: int | None = None
        self._reg_ids: list[int] = []
        self._status_text = "Avvio…"
        self._attention = False
        self._attention_text = ""
        self._revision = 1

    # -- ciclo di vita -----------------------------------------------------
    def start(self) -> None:
        if self._owner_id is not None:
            return
        self._owner_id = Gio.bus_own_name(
            Gio.BusType.SESSION,
            self._bus_name,
            Gio.BusNameOwnerFlags.NONE,
            self._on_bus_acquired,
            self._on_name_acquired,
            self._on_name_lost,
        )
        log.info("Richiesta icona di stato: %s", self._bus_name)

    def stop(self) -> None:
        connection, self._connection = self._connection, None
        if connection is not None:
            for reg_id in self._reg_ids:
                with contextlib.suppress(GLib.Error, TypeError):
                    connection.unregister_object(reg_id)
        self._reg_ids = []
        if self._owner_id is not None:
            Gio.bus_unown_name(self._owner_id)
            self._owner_id = None

    def _on_bus_acquired(self, connection: Gio.DBusConnection, _name: str) -> None:
        self._connection = connection
        self._reg_ids = [
            connection.register_object(
                ITEM_PATH, self._sni_info, self._on_sni_call, self._on_get_property, None
            ),
            connection.register_object(
                MENU_PATH, self._menu_info, self._on_menu_call, self._on_get_property, None
            ),
        ]
        log.debug("Oggetti D-Bus dell'icona registrati")

    def _on_name_acquired(self, connection: Gio.DBusConnection, name: str) -> None:
        log.info("Nome D-Bus dell'icona acquisito: %s", name)
        connection.call(
            WATCHER_BUS,
            WATCHER_PATH,
            WATCHER_BUS,
            "RegisterStatusNotifierItem",
            GLib.Variant("(s)", (name,)),
            None,
            Gio.DBusCallFlags.NONE,
            5000,
            None,
            self._on_registered,
        )

    def _on_registered(self, connection: Gio.DBusConnection, result: Gio.AsyncResult) -> None:
        try:
            connection.call_finish(result)
            log.info("Icona aggiunta alla barra di sistema")
        except GLib.Error as ex:
            log.warning(
                "Watcher SNI non disponibile (icona non mostrata): %s", ex.message
            )

    def _on_name_lost(self, _connection, name: str) -> None:
        log.warning("Nome D-Bus dell'icona perso o non ottenuto: %s", name)

    # -- stato -------------------------------------------------------------
    def set_status(self, text: str) -> None:
        """Testo di stato persistente (es. «Echo Dot di Mattia · Connesso»)."""
        text = text or APP_TITLE
        if text == self._status_text:
            return
        self._status_text = text
        self._refresh(("ToolTip", "Status"))

    def set_attention(self, active: bool, text: str = "") -> None:
        """Evidenzia l'icona (chiamata/messaggio in arrivo)."""
        active = bool(active)
        if active and text:
            self._attention_text = text
        if active == self._attention and not (active and text):
            return
        self._attention = active
        if not active:
            self._attention_text = ""
        self._refresh(("Status", "ToolTip", "AttentionIconName"))
        self._bump_menu()

    def displayed_text(self) -> str:
        if self._attention and self._attention_text:
            return self._attention_text
        return self._status_text

    def _refresh(self, properties: tuple[str, ...]) -> None:
        connection = self._connection
        if connection is None:
            return
        changed = {}
        for name in properties:
            variant = self._sni_prop(name)
            if variant is not None:
                changed[name] = variant
        if not changed:
            return
        try:
            connection.emit_signal(
                None,
                ITEM_PATH,
                "org.freedesktop.DBus.Properties",
                "PropertiesChanged",
                GLib.Variant(
                    "(sa{sv}as)", (SNI_IFACE, changed, [])
                ),
            )
            if "Status" in changed:
                connection.emit_signal(
                    None,
                    ITEM_PATH,
                    SNI_IFACE,
                    "NewStatus",
                    GLib.Variant("(s)", (self._sni_prop("Status").unpack(),)),
                )
            if "ToolTip" in changed:
                connection.emit_signal(None, ITEM_PATH, SNI_IFACE, "NewToolTip", None)
            if "AttentionIconName" in changed:
                connection.emit_signal(
                    None, ITEM_PATH, SNI_IFACE, "NewAttentionIcon", None
                )
        except GLib.Error:
            log.debug("Invio aggiornamento icona fallito", exc_info=True)

    def _bump_menu(self) -> None:
        self._revision += 1
        connection = self._connection
        if connection is None:
            return
        try:
            connection.emit_signal(
                None,
                MENU_PATH,
                MENU_IFACE,
                "LayoutUpdated",
                GLib.Variant("(ui)", (self._revision, 0)),
            )
        except GLib.Error:
            log.debug("Invio LayoutUpdated fallito", exc_info=True)

    # -- proprietà SNI -----------------------------------------------------
    def _sni_prop(self, name: str) -> GLib.Variant | None:
        attention = self._attention
        status = "NeedsAttention" if attention else "Active"
        displayed = self.displayed_text()
        if name == "Category":
            return _v_string("Communications")
        if name == "Id":
            return _v_string("alexa-interfono")
        if name == "Title":
            return _v_string(APP_TITLE)
        if name == "Status":
            return _v_string(status)
        if name == "WindowId":
            return GLib.Variant("i", 0)
        if name == "IconThemePath":
            return _v_string("")
        if name == "IconName":
            return _v_string(self._icon_name)
        if name == "IconPixmap":
            return GLib.Variant("a(iiay)", [])
        if name == "OverlayIconName":
            return _v_string("")
        if name == "OverlayIconPixmap":
            return GLib.Variant("a(iiay)", [])
        if name == "AttentionIconName":
            return _v_string(self._icon_name if attention else "")
        if name == "AttentionIconPixmap":
            return GLib.Variant("a(iiay)", [])
        if name == "AttentionMovieName":
            return _v_string("")
        if name == "ToolTip":
            return GLib.Variant(
                "(sa(iiay)ss)", (self._icon_name, [], APP_TITLE, displayed)
            )
        if name == "ItemIsMenu":
            return _v_bool(False)
        if name == "Menu":
            return GLib.Variant("o", MENU_PATH)
        return None

    def _menu_prop(self, name: str) -> GLib.Variant | None:
        if name == "Version":
            return GLib.Variant("u", 3)
        if name == "TextDirection":
            return _v_string("ltr")
        if name == "Status":
            return _v_string("normal")
        if name == "IconThemePath":
            return GLib.Variant("as", [])
        return None

    def _on_get_property(self, _conn, _sender, path, interface, name, _error=None):
        if interface == SNI_IFACE or path == ITEM_PATH:
            return self._sni_prop(name)
        if interface == MENU_IFACE or path == MENU_PATH:
            return self._menu_prop(name)
        return None

    # -- chiamate SNI ------------------------------------------------------
    def _on_sni_call(
        self, _conn, _sender, _path, _iface, method, parameters, invocation
    ) -> None:
        if method in ("Activate", "SecondaryActivate"):
            log.info("Icona cliccata: apro la finestra")
            try:
                self._on_open()
            except Exception:  # noqa: BLE001
                log.exception("Apertura finestra da icona fallita")
            invocation.return_value(None)
            return
        # ContextMenu/Scroll: GNOME apre il menu dbusmenu da sé, nulla da fare.
        invocation.return_value(None)

    # -- menu dbusmenu -----------------------------------------------------
    def _item_props(self, item_id: int) -> dict[str, GLib.Variant] | None:
        status_text = self.displayed_text()

        def standard(label: str, enabled: bool = True) -> dict[str, GLib.Variant]:
            return {
                "label": _v_string(label),
                "enabled": _v_bool(enabled),
                "visible": _v_bool(True),
                "type": _v_string("standard"),
            }

        separator = {"type": _v_string("separator"), "visible": _v_bool(True)}
        items: dict[int, dict[str, GLib.Variant]] = {
            0: {"children-display": _v_string("submenu")},
            ID_OPEN: standard("Apri Interfono"),
            ID_STATUS: standard(status_text, enabled=False),
            ID_SEP1: separator,
            ID_RECONNECT: standard("Riconnetti"),
            ID_SETTINGS: standard("Impostazioni"),
            ID_SEP2: separator,
            ID_QUIT: standard("Esci"),
        }
        return items.get(item_id)

    def _menu_layout(self) -> list[int]:
        return [ID_OPEN, ID_STATUS, ID_SEP1, ID_RECONNECT, ID_SETTINGS, ID_SEP2, ID_QUIT]

    @staticmethod
    def _layout_variant(item_id: int, props: dict[str, GLib.Variant], children: list[GLib.Variant]) -> GLib.Variant:
        return GLib.Variant("(ia{sv}av)", (item_id, props, children))

    def _build_layout(self, parent_id: int, depth: int) -> GLib.Variant | None:
        props = self._item_props(parent_id)
        if props is None:
            return None
        children: list[GLib.Variant] = []
        # Menu a un solo livello: i figli della radice sono le voci, senza nipoti.
        if depth != 0 and parent_id == 0:
            for child_id in self._menu_layout():
                child_props = self._item_props(child_id)
                if child_props is not None:
                    children.append(self._layout_variant(child_id, child_props, []))
        return self._layout_variant(parent_id, props, children)

    def _on_menu_call(
        self, _conn, _sender, _path, _iface, method, parameters, invocation
    ) -> None:
        try:
            args = parameters.unpack()
        except Exception:  # noqa: BLE001
            args = ()
        if method == "GetLayout":
            parent_id = int(args[0]) if args else 0
            depth = int(args[1]) if len(args) > 1 else -1
            layout = self._build_layout(parent_id, depth)
            if layout is None:
                layout = self._layout_variant(0, self._item_props(0) or {}, [])
            invocation.return_value(
                GLib.Variant.new_tuple(
                    GLib.Variant("u", self._revision), layout
                )
            )
            return
        if method == "GetGroupProperties":
            ids = list(args[0]) if args and args[0] else []
            if not ids:
                ids = [0, *self._menu_layout()]
            props = []
            for item_id in ids:
                item_props = self._item_props(int(item_id))
                if item_props is not None:
                    props.append((int(item_id), item_props))
            invocation.return_value(
                GLib.Variant.new_tuple(
                    GLib.Variant("a(ia{sv})", props)
                )
            )
            return
        if method == "GetProperty":
            item_id = int(args[0]) if args else 0
            name = str(args[1]) if len(args) > 1 else ""
            item_props = self._item_props(item_id) or {}
            value = item_props.get(name, _v_string(""))
            invocation.return_value(
                GLib.Variant.new_tuple(GLib.Variant("v", value))
            )
            return
        if method == "Event":
            item_id = int(args[0]) if args else 0
            event_id = str(args[1]) if len(args) > 1 else ""
            if event_id == "clicked":
                self._handle_click(item_id)
            invocation.return_value(None)
            return
        if method == "EventGroup":
            events = args[0] if args else []
            for event in events or []:
                try:
                    item_id, event_id = int(event[0]), str(event[1])
                except (TypeError, ValueError, IndexError):
                    continue
                if event_id == "clicked":
                    self._handle_click(item_id)
            invocation.return_value(GLib.Variant.new_tuple(GLib.Variant("ai", [])))
            return
        if method == "AboutToShow":
            invocation.return_value(GLib.Variant("(b)", (False,)))
            return
        if method == "AboutToShowGroup":
            invocation.return_value(GLib.Variant("(aiai)", ([], [])))
            return
        invocation.return_value(None)

    def _handle_click(self, item_id: int) -> None:
        log.info("Voce di menu dell'icona cliccata: %s", item_id)
        try:
            if item_id == ID_OPEN:
                self._on_open()
            elif item_id == ID_RECONNECT:
                self._on_reconnect()
            elif item_id == ID_SETTINGS:
                self._on_settings()
            elif item_id == ID_QUIT:
                self._on_quit()
        except Exception:  # noqa: BLE001
            log.exception("Azione da menu icona fallita")
