#!/usr/bin/env bash
set -euo pipefail
umask 077
cd -- "$(dirname -- "$0")"
if [[ -n "${TERMUX_VERSION:-}" || "${PREFIX:-}" == */com.termux/* ]]; then
    case "$PWD/" in
        /sdcard/*|/storage/*) echo 'Распакуйте проект в домашней папке Termux.' >&2; exit 1 ;;
    esac
    pkg install -y python python-pip clang rust make pkg-config libffi openssl binutils
    command -v node >/dev/null || pkg install -y nodejs-lts
    command -v npm >/dev/null || pkg install -y npm
    export CARGO_REGISTRIES_CRATES_IO_PROTOCOL=sparse CARGO_BUILD_JOBS=2
    export CFLAGS="-Wno-incompatible-function-pointer-types ${CFLAGS:-}"
    export AIOHTTP_NO_EXTENSIONS=1 YARL_NO_EXTENSIONS=1 MULTIDICT_NO_EXTENSIONS=1 FROZENLIST_NO_EXTENSIONS=1
fi
if ! command -v python3 >/dev/null; then
    echo 'Установите Python 3.11–3.15 с venv.' >&2
    exit 1
fi
python3 -c 'import sys; (3,11)<=sys.version_info[:2]<(3,16) or sys.exit("Нужен Python 3.11–3.15.")'
if [[ ! -x .venv/bin/python ]]; then
    python3 -m venv .venv
fi
.venv/bin/python -m pip install --disable-pip-version-check -r requirements.txt
.venv/bin/python -m pip check
if ! command -v npm >/dev/null || ! node -e 'if (+process.versions.node.split(".")[0]<22)process.exit(1)'; then
    echo 'Установите Node.js 22.12+ и npm.' >&2
    exit 1
fi
npm --prefix signer ci --omit=dev --ignore-scripts --no-audit --no-fund
node signer/check.mjs
node tests/sdk.mjs
[[ -s web/dist/index.html ]] || { echo 'Не найдена сборка Mini App.' >&2; exit 1; }
.venv/bin/python -m unittest discover
if [[ "${1:-}" == --check ]]; then exit 0; fi
.venv/bin/python -m app.setup "$@"
echo 'Установка завершена. Для запуска выполните bash run.sh'
