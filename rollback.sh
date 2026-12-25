#!/usr/bin/env bash
set -euo pipefail
umask 077
cd -- "$(dirname -- "$0")"
[[ $# == 1 && -f "$1" ]] || { echo 'Использование: bash rollback.sh data/backups/manual-ДАТА.db'; exit 1; }
exec .venv/bin/python -m app.maintenance --restore "$1"
