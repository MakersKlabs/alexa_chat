"""Smoke test della GUI: costruisce la finestra, inietta eventi finti e salva uno screenshot.

Uso:  PYTHONPATH=src .venv/bin/python tests/ui_smoke.py [--setup] [--out /tmp/ui.png]
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

# ID applicazione separato: non interferisce con l'app installata in esecuzione.
os.environ["ALEXA_INTERFONO_APP_ID"] = "org.klabs.AlexaInterfono.Smoke"

# Sempre su configurazione temporanea: mai toccare ~/.config/alexa-interfono
os.environ["ALEXA_INTERFONO_CONFIG_DIR"] = tempfile.mkdtemp(prefix="interfono-smoke-")

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
gi.require_version("Gsk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

from alexa_interfono import audio  # noqa: E402
from alexa_interfono.app import InterfonoApplication  # noqa: E402
from alexa_interfono.config import Config  # noqa: E402

OUT = "/tmp/ui_smoke.png"
if "--out" in sys.argv:
    OUT = sys.argv[sys.argv.index("--out") + 1]

# Niente suoni durante il test
audio.ring = lambda *a, **k: None
audio.play_file = lambda *a, **k: False
audio.speak = lambda *a, **k: False

config = Config()
config.update(
    email="tizio@example.com",
    device_serial="SERIAL1",
    device_name="Echo Dot",
    local_tts=True,
    stay_in_background=True,
)
app = InterfonoApplication(config, background=False)
failures: list[str] = []


def shoot(widget, path: str) -> None:
    try:
        native = widget.get_native()
        renderer = native.get_renderer()
        paintable = Gtk.WidgetPaintable.new(widget)
        width, height = widget.get_width(), widget.get_height()
        snapshot = Gtk.Snapshot.new()
        paintable.snapshot(snapshot, width, height)
        node = snapshot.to_node()
        texture = renderer.render_texture(node, None)
        texture.save_to_png(path)
        print(f"screenshot salvato: {path} ({width}x{height})")
    except Exception as ex:  # noqa: BLE001
        failures.append(f"screenshot: {ex}")
        print("screenshot fallito:", ex)


def step_inject() -> bool:
    try:
        w = app.window
        assert w is not None
        w.on_event(
            "devices",
            {
                "devices": [
                    {
                        "serial": "SERIAL1",
                        "name": "Echo Dot",
                        "label": "Echo Dot",
                        "family": "ECHO",
                        "online": True,
                        "selected": True,
                    }
                ]
            },
        )
        w.on_event("state", {"state": "online", "detail": ""})
        w.on_event(
            "incoming",
            {
                "kind": "message",
                "text": "Vieni giù a cena",
                "raw_summary": "annuncia vieni giù a cena",
                "ts_ms": 1_700_000_000_000,
                "serial": "SERIAL1",
            },
        )
        w.on_event(
            "incoming",
            {
                "kind": "call",
                "text": "",
                "raw_summary": "interfono",
                "ts_ms": 1_700_000_060_000,
                "serial": "SERIAL1",
            },
        )
        w.on_event("sent", {"ok": True, "text": "Cena pronta", "error": ""})
        w.on_event("sent", {"ok": False, "text": "Non parte", "error": "rete"})
        print("pagina visibile:", w.stack.get_visible_child_name())
        if w.stack.get_visible_child_name() != "main":
            failures.append("la pagina main non è visibile")
        if not w.call_banner.get_revealed():
            failures.append("il banner chiamata non è visibile")
        w._dismiss_call()
        return False
    except Exception as ex:  # noqa: BLE001
        failures.append(f"inject: {ex}")
        print("inject fallito:", ex)
        return False


def step_shot() -> bool:
    w = app.window
    if w is not None:
        shoot(w, OUT)
    return False


def step_close() -> bool:
    """Simula la X: la finestra deve nascondersi e l'app restare viva (icona in barra)."""
    try:
        w = app.window
        if w is None:
            failures.append("finestra assente")
            return False
        w.close()
        if w.get_visible():
            failures.append("la finestra non si è nascosta con la X")
        app.activate()
        if not w.get_visible():
            failures.append("la finestra non riappare dopo activate (icona)")
        print("chiusura X -> nascosta; activate -> riaperta")
    except Exception as ex:  # noqa: BLE001
        failures.append(f"close: {ex}")
    return False


def step_quit() -> bool:
    app.quitting = True
    app.quit()
    return False


def on_activate(_app) -> None:
    GLib.timeout_add(1200, step_inject)
    GLib.timeout_add(2200, step_shot)
    GLib.timeout_add(2700, step_close)
    GLib.timeout_add(3500, step_quit)


if "--browser" in sys.argv:
    # Verifica il flusso: login diretto fallito -> proxy -> URL -> browser -> dispositivi
    import alexa_interfono.ui.setup_page as setup_mod

    opened: list[str] = []
    proxy_calls: list[dict] = []
    setup_mod.open_uri = lambda widget, uri: (opened.append(uri), True)[1]

    def step_browser_shot() -> bool:
        if app.window is not None:
            shoot(app.window, OUT)
        return False

    def step_browser() -> bool:
        try:
            w = app.window
            sp = w.setup_page
            w.stack.set_visible_child_name("setup")
            sp.reset()
            app.runtime.login_with_credentials = lambda **kw: None
            app.runtime.start_proxy_login = lambda **kw: proxy_calls.append(kw)
            sp.email_entry.set_text("tizio@example.com")
            sp.password_entry.set_text("segreta")
            sp._on_login_clicked()
            w.on_event("login_result", {"ok": False, "error": "verifica", "need_browser": True})
            if sp.get_visible_child_name() != "browser" or not proxy_calls:
                failures.append(f"proxy non avviato: page={sp.get_visible_child_name()} calls={proxy_calls}")
            w.on_event("proxy_url", {"url": "http://127.0.0.1:43210"})
            if opened != ["http://127.0.0.1:43210"]:
                failures.append(f"browser non aperto: {opened}")
            if sp.proxy_label.get_text() != "http://127.0.0.1:43210":
                failures.append("url non mostrato")
            GLib.timeout_add(500, step_browser_shot)
            # login completato -> scelta Echo -> main
            w.on_event("devices", {"devices": [{"serial": "S1", "name": "Echo Dot", "label": "Echo Dot", "online": True, "selected": False}]})
            w.on_event("login_result", {"ok": True, "error": ""})
            if sp.get_visible_child_name() != "device":
                failures.append(f"pagina device non mostrata: {sp.get_visible_child_name()}")
            sp._on_device_confirm()
            if w.stack.get_visible_child_name() != "main":
                failures.append("non è passato alla pagina main")
            print("flusso browser:", failures if failures else "OK")
        except Exception as ex:  # noqa: BLE001
            failures.append(f"browser: {ex}")
            print("browser fallito:", ex)
        return False

    app.connect("activate", lambda _a: (GLib.timeout_add(1000, step_browser), GLib.timeout_add(2600, step_quit)))
elif "--setup" in sys.argv:
    def step_setup() -> bool:
        w = app.window
        if w is not None:
            w.setup_page.reset()
            w.stack.set_visible_child_name("setup")
            shoot(w, OUT)
            if w.stack.get_visible_child_name() != "setup":
                failures.append("la pagina setup non è visibile")
        return False

    app.connect("activate", lambda _a: (GLib.timeout_add(1200, step_setup), GLib.timeout_add(2000, step_quit)))
else:
    app.connect("activate", on_activate)

code = app.run([sys.argv[0]])
if failures:
    print("FALLITO:", "; ".join(failures))
    raise SystemExit(1)
print("SMOKE OK")
