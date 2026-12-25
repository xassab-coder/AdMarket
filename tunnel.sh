#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
command -v cloudflared >/dev/null || { echo 'Установите cloudflared через pkg install cloudflared'; exit 1; }
port=8765
if [[ -x .venv/bin/python ]]; then
    port=$(.venv/bin/python -c 'from dotenv import dotenv_values; print(int(({**dotenv_values(".env",interpolate=False),**dotenv_values("data/runtime.env",interpolate=False)}).get("PORT") or 8765))')
fi
exec cloudflared tunnel --url "http://127.0.0.1:$port"
