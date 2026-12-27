#!/usr/bin/env bash
# Installa Interfono Alexa per l'utente corrente in ~/.local (integrazione desktop).
set -euo pipefail

SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PREFIX="${PREFIX:-$HOME/.local}"
APP_ID="org.klabs.AlexaInterfono"
APP_DIR="$PREFIX/share/alexa-interfono"
BIN="$PREFIX/bin/alexa-interfono"
APPS_DIR="$PREFIX/share/applications"
ICONS_DIR="$PREFIX/share/icons/hicolor"

say() { printf '  %s\n' "$*"; }

printf 'Installazione di Interfono Alexa in %s\n' "$PREFIX"

# 1. File dell'app
mkdir -p "$APP_DIR"
rm -rf "$APP_DIR/src"
mkdir -p "$APP_DIR/src"
cp -r "$SRC_DIR/src/alexa_interfono" "$APP_DIR/src/alexa_interfono"
find "$APP_DIR/src" -name '__pycache__' -type d -prune -exec rm -rf {} +
say "Codice copiato in $APP_DIR/src"

# 2. Ambiente Python (venv con PyGObject di sistema)
if [ ! -x "$APP_DIR/.venv/bin/python" ]; then
    say "Creo l'ambiente Python in $APP_DIR/.venv…"
    python3 -m venv --system-site-packages "$APP_DIR/.venv"
fi
if ! "$APP_DIR/.venv/bin/python" -c "import alexapy" >/dev/null 2>&1; then
    say "Installo alexapy…"
    "$APP_DIR/.venv/bin/pip" install --quiet --disable-pip-version-check alexapy
fi
"$APP_DIR/.venv/bin/python" -c "import gi, alexapy" || {
    echo "ERRORE: manca PyGObject (pacchetto python3-gi) o alexapy." >&2
    exit 1
}
say "Ambiente Python pronto"

# Voce neurale locale (Piper) + voce italiana, se mancano
if ! command -v piper >/dev/null 2>&1 && [ ! -x "$HOME/.local/bin/piper" ] \
   && ! "$APP_DIR/.venv/bin/python" -c "import piper" >/dev/null 2>&1 \
   && ! "$APP_DIR/.venv/bin/python" -c "import piper_tts" >/dev/null 2>&1; then
    say "Installo Piper (voce neurale locale, opzionale)…"
    "$APP_DIR/.venv/bin/pip" install --quiet --disable-pip-version-check piper-tts \
        || say "Piper non installato: resterà speech-dispatcher"
fi
VOICE_DIR="$APP_DIR/voices"
if [ ! -f "$VOICE_DIR/it_IT-serena-medium.onnx" ] \
   && ! ls "$HOME/models"/it_*.onnx >/dev/null 2>&1 \
   && ! ls "$HOME"/.config/alexa-interfono/voices/it_*.onnx >/dev/null 2>&1; then
    mkdir -p "$VOICE_DIR"
    say "Scarico la voce italiana Piper (serena medium, ~64 MB)…"
    base="https://huggingface.co/rhasspy/piper-voices/resolve/main/it/it_IT/serena/medium/it_IT-serena-medium"
    if curl -fsSL --max-time 300 "$base.onnx" -o "$VOICE_DIR/it_IT-serena-medium.onnx" \
       && curl -fsSL --max-time 60 "$base.onnx.json" -o "$VOICE_DIR/it_IT-serena-medium.onnx.json"; then
        say "Voce italiana installata in $VOICE_DIR"
    else
        rm -f "$VOICE_DIR"/it_IT-serena-medium.onnx*
        say "Download voce non riuscito: l'app userà speech-dispatcher"
    fi
fi

# 3. Launcher
mkdir -p "$PREFIX/bin"
cat > "$BIN" <<EOF
#!/usr/bin/env bash
export PYTHONPATH="$APP_DIR/src\${PYTHONPATH:+:\$PYTHONPATH}"
exec "$APP_DIR/.venv/bin/python" -m alexa_interfono "\$@"
EOF
chmod +x "$BIN"
say "Launcher: $BIN"

# 4. Voce di menu
mkdir -p "$APPS_DIR"
sed "s|@EXEC@|$BIN|g" "$SRC_DIR/data/$APP_ID.desktop" > "$APPS_DIR/$APP_ID.desktop"
say "Voce di menu: $APPS_DIR/$APP_ID.desktop"

# 5. Icone
mkdir -p "$ICONS_DIR/scalable/apps" "$ICONS_DIR/symbolic/apps"
install -m 644 "$SRC_DIR/data/icons/$APP_ID.svg" "$ICONS_DIR/scalable/apps/$APP_ID.svg"
install -m 644 "$SRC_DIR/data/icons/$APP_ID-symbolic.svg" "$ICONS_DIR/symbolic/apps/$APP_ID-symbolic.svg"
say "Icone installate in $ICONS_DIR"

# 6. Cache desktop/icone
command -v update-desktop-database >/dev/null 2>&1 && \
    update-desktop-database "$APPS_DIR" >/dev/null 2>&1 || true
command -v gtk4-update-icon-cache >/dev/null 2>&1 && \
    gtk4-update-icon-cache -f -t "$ICONS_DIR" >/dev/null 2>&1 || true
command -v gtk-update-icon-cache >/dev/null 2>&1 && \
    gtk-update-icon-cache -f -t "$ICONS_DIR" >/dev/null 2>&1 || true

cat <<EOF

Fatto. Cerca "Interfono Alexa" in Attività, oppure lancia:
  $BIN
EOF
