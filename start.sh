#!/usr/bin/env bash
# BOSS Beurs Borrel - start (macOS / Linux)
set -e
cd "$(dirname "$0")"
[ -d .venv ] || python3 -m venv .venv
. .venv/bin/activate
pip install -q -r requirements.txt
if [ ! -f config.yaml ]; then
  cp config.example.yaml config.yaml
  echo "Created config.yaml - edit it, then run ./start.sh again."
  exit 0
fi
exec python run.py
