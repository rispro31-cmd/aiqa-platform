#!/usr/bin/env bash
# Start AIQA in public mode and print a temporary https link anyone can open
# (works while this computer stays on and this window stays open).
# Needs cloudflared:  Mac: brew install cloudflared   Linux/WSL: see https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/
set -e
cd "$(dirname "$0")"
command -v cloudflared >/dev/null || { echo "Install cloudflared first (see comment at the top of this file)."; exit 1; }
if [ ! -d .venv ]; then
  python3 -m venv .venv && ./.venv/bin/pip install -q -r requirements.txt
fi
AIQA_PUBLIC=1 ./.venv/bin/python -m qa_platform.web --port 8000 &
SERVER=$!
trap 'kill $SERVER 2>/dev/null' EXIT
sleep 2
echo "Creating a public link. Look for the https://....trycloudflare.com address below and share it."
cloudflared tunnel --url http://localhost:8000
