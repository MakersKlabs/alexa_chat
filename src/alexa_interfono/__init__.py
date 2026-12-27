"""Interfono Alexa: usa un Amazon Echo come interfono da scrivania."""

import os

__version__ = "0.1.0"

# L'ID può essere cambiato (es. per test) senza toccare il codice.
APP_ID = os.environ.get("ALEXA_INTERFONO_APP_ID", "org.klabs.AlexaInterfono")
APP_NAME = "Interfono Alexa"
