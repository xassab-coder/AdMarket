#!/usr/bin/env bash
set -euo pipefail
umask 077
cd -- "$(dirname -- "$0")"
[[ -x .venv/bin/python && -f .env ]] || { echo 'Сначала выполните bash install.sh' >&2; exit 1; }
[[ "$PWD" =~ ^/[a-zA-Z0-9._/-]+$ ]] || { echo 'Для службы выберите путь без пробелов и специальных символов.' >&2; exit 1; }
command -v systemctl >/dev/null || { echo 'Нужен systemd.' >&2; exit 1; }
unit="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/admarket.service"
mkdir -p "$(dirname "$unit")"
if [[ -e "$unit" ]]; then echo "Служба уже существует. Файл сохранён без изменений."; exit 1; fi
cat > "$unit" <<UNIT
[Unit]
Description=AdMarket

[Service]
Type=simple
WorkingDirectory=$PWD
ExecStart=$PWD/.venv/bin/python -m app.bot
Restart=on-failure
RestartSec=15
UMask=0077
NoNewPrivileges=yes

[Install]
WantedBy=default.target
UNIT
systemctl --user daemon-reload
systemctl --user enable --now admarket.service
