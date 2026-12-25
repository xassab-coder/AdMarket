#!/usr/bin/env bash
set -euo pipefail
umask 077
cd -- "$(dirname -- "$0")"
[[ $# == 1 && -f "$1/data/admarket.db" ]] || { echo 'Укажите папку предыдущей установки с data/admarket.db' >&2; exit 1; }
[[ ! -e data/admarket.db && ! -e .env ]] || { echo 'Распакуйте новую версию в отдельную пустую папку.' >&2; exit 1; }
exec bash install.sh --from "$1"
