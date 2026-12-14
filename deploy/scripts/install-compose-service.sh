#!/usr/bin/env bash
set -euo pipefail
DEPLOY_ROOT=${DEPLOY_ROOT:-$HOME/deploy}
user=$(id -un)
[[ $DEPLOY_ROOT =~ ^/[a-zA-Z0-9_./-]+$ && $user =~ ^[a-zA-Z0-9_-]+$ ]]
docker_path=$(command -v docker)
unit=$(mktemp)
trap 'rm -f "$unit"' EXIT
cat > "$unit" <<UNIT
[Unit]
Description=AfterNote Docker Compose
Requires=docker.service
After=docker.service network-online.target
Wants=network-online.target

[Service]
Type=oneshot
RemainAfterExit=yes
User=$user
WorkingDirectory=$DEPLOY_ROOT
ExecStartPre=/usr/bin/python3 $DEPLOY_ROOT/scripts/wait-for-mysql.py --env-file $DEPLOY_ROOT/.env --timeout 180
ExecStart=$docker_path compose up -d --remove-orphans
ExecStop=$docker_path compose stop --timeout 45
TimeoutStartSec=420
TimeoutStopSec=120
Restart=on-failure
RestartSec=15

[Install]
WantedBy=multi-user.target
UNIT
sudo install -m 0644 "$unit" /etc/systemd/system/afternote-compose.service
sudo systemctl daemon-reload
sudo systemctl enable afternote-compose.service
sudo systemctl start afternote-compose.service
