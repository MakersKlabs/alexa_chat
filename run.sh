#!/usr/bin/env bash
# Avvio di sviluppo dal repository.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
export PYTHONPATH="$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
if [ ! -x .venv/bin/python ]; then
    echo "Manca .venv: esegui una volta" >&2
    echo "  python3 -m venv --system-site-packages .venv && .venv/bin/pip install alexapy" >&2
    exit 1
fi
exec .venv/bin/python -m alexa_interfono "$@"
