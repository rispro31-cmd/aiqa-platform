#!/usr/bin/env bash
# Start AIQA on this computer (Mac / Linux / WSL). Opens at http://localhost:8000
set -e
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  python3 -m venv .venv
  ./.venv/bin/pip install -q --upgrade pip
  ./.venv/bin/pip install -q -r requirements.txt
fi
echo "Starting AIQA at http://localhost:8000  (Ctrl+C to stop)"
( sleep 2; command -v open >/dev/null && open http://localhost:8000 || command -v xdg-open >/dev/null && xdg-open http://localhost:8000 ) >/dev/null 2>&1 &
exec ./.venv/bin/python -m qa_platform.web --port 8000
