#!/usr/bin/env sh
# macOS / Linux: install and start. Open http://localhost:8000 afterwards.
set -e
cd "$(dirname "$0")/backend"
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install -q -r requirements-dev.txt
exec .venv/bin/uvicorn app.main:app --port 8000
