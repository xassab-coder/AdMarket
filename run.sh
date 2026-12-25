#!/usr/bin/env bash
set -euo pipefail
umask 077
cd -- "$(dirname -- "$0")"
if [[ ! -x .venv/bin/python || ! -d signer/node_modules/@ton/ton ]] || ! .venv/bin/python -c 'import fastapi, uvicorn' 2>/dev/null; then
    case "${1:-}" in
        --test) exec bash install.sh --check ;;
        --setup) exec bash install.sh --setup ;;
        *) bash install.sh ;;
    esac
fi
case "${1:-}" in
    --setup) exec .venv/bin/python -m app.setup --setup ;;
    --backup) exec .venv/bin/python -m app.database ;;
    --test) node signer/check.mjs; node tests/sdk.mjs; exec .venv/bin/python -m unittest discover -v ;;
    '') ;;
    *) echo 'Доступны --setup, --backup, --test или запуск без параметров.' >&2; exit 1 ;;
esac
if [[ ! -f .env && ( -z "${BOT_TOKEN:-}" || -z "${ADMIN_IDS:-}" ) ]]; then
    .venv/bin/python -m app.setup
fi
exec .venv/bin/python -m app.bot
