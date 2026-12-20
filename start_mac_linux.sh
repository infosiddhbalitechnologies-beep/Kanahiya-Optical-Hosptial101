#!/usr/bin/env bash
# Kanhaiya Eye Care & Optical website - start script for Mac and Linux
cd "$(dirname "$0")" || exit 1
PY=python3
command -v python3 >/dev/null 2>&1 || PY=python
command -v "$PY" >/dev/null 2>&1 || { echo "Python 3 is not installed. Install it from https://www.python.org/downloads/"; exit 1; }
if [ ! -x .venv/bin/python ]; then
  echo "First run: setting things up. Please wait a minute..."
  "$PY" -m venv .venv || { echo "Could not set up. On Ubuntu try: sudo apt install python3-venv"; exit 1; }
fi
if ! .venv/bin/python -c "import flask" >/dev/null 2>&1; then
  echo "Installing what the website needs (needs internet, first time only)..."
  .venv/bin/python -m pip install -r requirements.txt || { echo "Install failed. Check your internet and try again."; exit 1; }
fi
exec .venv/bin/python app.py
