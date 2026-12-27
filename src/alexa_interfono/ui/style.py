"""CSS dell'app."""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gtk  # noqa: E402

CSS = """
.history-row {
    padding: 4px 12px;
}
.bubble {
    padding: 9px 14px;
    border-radius: 16px;
    font-size: 1.05em;
}
.bubble.out {
    background-color: alpha(@accent_bg_color, 0.92);
    color: @accent_fg_color;
    border-bottom-right-radius: 4px;
}
.bubble.in {
    background-color: @window_fg_color;
    color: @window_bg_color;
    border-bottom-left-radius: 4px;
}
.bubble.call {
    background-color: alpha(@warning_bg_color, 0.95);
    color: @warning_fg_color;
    border-bottom-left-radius: 4px;
}
.meta {
    font-size: 0.78em;
    opacity: 0.6;
    margin-bottom: 2px;
}
.quick-phrase {
    padding: 4px 12px;
    min-height: 0;
    font-weight: normal;
}
.composer-entry {
    border-radius: 999px;
    padding-left: 16px;
    padding-right: 16px;
    min-height: 44px;
}
.status-dot-online {
    color: @success_color;
}
.status-dot-offline {
    color: @warning_color;
}
.status-dot-error {
    color: @error_color;
}
.status-dot-idle {
    color: alpha(@window_fg_color, 0.4);
}
.setup-title {
    font-size: 1.6em;
    font-weight: 800;
}
.setup-subtitle {
    opacity: 0.75;
}
.mono {
    font-family: monospace;
    font-size: 0.9em;
}
"""


def install_css() -> None:
    provider = Gtk.CssProvider()
    if hasattr(provider, "load_from_string"):
        provider.load_from_string(CSS)
    else:  # pragma: no cover - fallback per GTK più vecchie
        provider.load_from_data(CSS.encode("utf-8"))
    display = Gdk.Display.get_default()
    if display is not None:
        Gtk.StyleContext.add_provider_for_display(
            display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
