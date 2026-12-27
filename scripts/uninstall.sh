#!/usr/bin/env bash
# Rimuove Interfono Alexa installato dall'utente corrente.
set -euo pipefail

PREFIX="${PREFIX:-$HOME/.local}"
APP_ID="org.klabs.AlexaInterfono"
APP_DIR="$PREFIX/share/alexa-interfono"
BIN="$PREFIX/bin/alexa-interfono"
DESKTOP="$PREFIX/share/applications/$APP_ID.desktop"
ICONS_DIR="$PREFIX/share/icons/hicolor"

rm -rf "$APP_DIR"
rm -f "$BIN" "$DESKTOP"
rm -f "$ICONS_DIR/scalable/apps/$APP_ID.svg" "$ICONS_DIR/symbolic/apps/$APP_ID-symbolic.svg"
rm -f "$HOME/.config/autostart/alexa-interfono.desktop"

command -v update-desktop-database >/dev/null 2>&1 && \
    update-desktop-database "$PREFIX/share/applications" >/dev/null 2>&1 || true
command -v gtk4-update-icon-cache >/dev/null 2>&1 && \
    gtk4-update-icon-cache -f -t "$ICONS_DIR" >/dev/null 2>&1 || true

echo "Interfono Alexa rimosso."
echo "I dati (account, cookie, cronologia) restano in ~/.config/alexa-interfono/"
echo "Per eliminarli:  rm -rf ~/.config/alexa-interfono"
