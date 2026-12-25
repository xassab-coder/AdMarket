#!/usr/bin/env bash
set -euo pipefail
umask 077
cd -- "$(dirname -- "$0")"
[[ -x .venv/bin/python ]] || { echo 'Не найдена установленная база.' >&2; exit 1; }
exec .venv/bin/python -m app.database
