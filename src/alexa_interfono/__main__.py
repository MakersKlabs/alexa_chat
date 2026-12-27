"""Punto di ingresso: python -m alexa_interfono."""

from __future__ import annotations

import argparse
import logging
import sys

from . import __version__
from .alog import setup_logging
from .config import Config

log = logging.getLogger(__name__)


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="alexa-interfono",
        description="Interfono da scrivania per Amazon Echo",
    )
    parser.add_argument(
        "--background",
        action="store_true",
        help="parte senza mostrare la finestra (per l'avvio automatico)",
    )
    parser.add_argument(
        "--debug", action="store_true", help="log dettagliato (anche alexapy)"
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    args, _unknown = parser.parse_known_args(argv)
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    config = Config()
    setup_logging(config.dir, debug=args.debug)
    log.info("Avvio Interfono Alexa %s (config: %s)", __version__, config.dir)
    if config.migrate_secrets_to_keyring():
        log.info("Password/chiave 2FA spostate nel portachiavi di sistema")

    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import GLib

    GLib.set_prgname("alexa-interfono")
    GLib.set_application_name("Interfono Alexa")

    from .app import InterfonoApplication

    app = InterfonoApplication(config, background=args.background)
    # Gli argomenti sono già stati filtrati: GApplication non deve vederli.
    return int(app.run([sys.argv[0]]) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
