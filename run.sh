#!/bin/sh
set -eu

PROJECT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
VENV_DIR="$PROJECT_DIR/.venv"

if [ ! -x "$VENV_DIR/bin/python" ]; then
  echo "Creating MovieBarber environment…"
  python3 -m venv "$VENV_DIR"
fi

if ! "$VENV_DIR/bin/python" -c "import flask, yt_dlp, faster_whisper, PIL" >/dev/null 2>&1; then
  echo "Installing Python dependencies…"
  "$VENV_DIR/bin/python" -m pip install -r "$PROJECT_DIR/requirements.txt"
fi

echo "MovieBarber is running at http://127.0.0.1:5050"
exec "$VENV_DIR/bin/python" "$PROJECT_DIR/app.py"
