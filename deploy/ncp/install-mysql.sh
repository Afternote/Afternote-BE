#!/usr/bin/env bash
# NCP DB 호스트 전용. 실제 서버 생성 뒤 임시 NAT가 있는 유지보수 시간에 실행한다.
set -euo pipefail
umask 077
APP_PASSWORD_FILE=${1:?Usage: sudo bash install-mysql.sh app-password-file [private-ip] [deploy-user]}
MYSQL_BIND_IP=${2:-10.60.2.10}
DEPLOY_USER=${3:-deploy}
MYSQL_DATABASE=${MYSQL_DATABASE:-afternote}
MYSQL_USER=${MYSQL_USER:-afternote}
SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
[[ $EUID -eq 0 && -f "$APP_PASSWORD_FILE" ]]
[[ $DEPLOY_USER =~ ^[a-z][a-z0-9_-]{0,15}$ && $DEPLOY_USER != root ]]
[[ $MYSQL_DATABASE =~ ^[a-zA-Z][a-zA-Z0-9_]{0,63}$ && $MYSQL_USER =~ ^[a-zA-Z][a-zA-Z0-9_]{0,31}$ && $MYSQL_USER != root ]]
python3 - "$MYSQL_BIND_IP" "$APP_PASSWORD_FILE" <<'PY'
import ipaddress,sys
from pathlib import Path
ip=ipaddress.IPv4Address(sys.argv[1])
assert ip.is_private and not ip.is_loopback and not ip.is_unspecified
p=Path(sys.argv[2])
assert p.stat().st_mode & 0o077 == 0, 'Password file must be private'
value=p.read_text().rstrip('\n')
assert value and '\n' not in value and '\r' not in value
PY
ip -4 addr show | grep -Fq "inet $MYSQL_BIND_IP/"
bash "$SCRIPT_DIR/install-docker.sh" db "$DEPLOY_USER"
image=$(cat "$SCRIPT_DIR/mysql-image.txt")
[[ $image =~ ^mysql@sha256:[0-9a-f]{64}$ ]]
docker pull "$image"
docker run --rm --pull never --network none --entrypoint mysqld "$image" --version | grep -q '8\.4\.'
# Compose file secrets are bind mounts: uid/gid/mode overrides are not applied.
# The entrypoint drops to mysql before reading them, so host ownership must match.
MYSQL_UID=$(docker run --rm --pull never --network none --entrypoint id "$image" -u mysql)
MYSQL_GID=$(docker run --rm --pull never --network none --entrypoint id "$image" -g mysql)
[[ $MYSQL_UID =~ ^[0-9]+$ && $MYSQL_GID =~ ^[0-9]+$ ]]
# Never initialize MySQL on the plaintext root if the LUKS mount is absent.
[[ $DEPLOY_USER == deploy ]]
/usr/local/sbin/afternote-db-volume check
DB_ROOT="/home/$DEPLOY_USER/mysql"
install -d -m 0700 -o "$DEPLOY_USER" -g "$DEPLOY_USER" "$DB_ROOT" "$DB_ROOT/secrets"
install -d -m 0750 "$DB_ROOT/data"
install -d -m 1777 "$DB_ROOT/tmp"
if [[ -d "$DB_ROOT/data/mysql" && ( ! -f "$DB_ROOT/secrets/root-password" || ! -f "$DB_ROOT/secrets/app-password" ) ]]; then
  echo 'Existing MySQL data has missing credentials. Refusing to generate replacements.' >&2
  exit 1
fi
if [[ -f "$DB_ROOT/secrets/app-password" ]]; then
  cmp -s "$APP_PASSWORD_FILE" "$DB_ROOT/secrets/app-password" || { echo 'Password rotation is a separate operation.' >&2; exit 1; }
else
  install -m 0600 -o "$DEPLOY_USER" -g "$DEPLOY_USER" "$APP_PASSWORD_FILE" "$DB_ROOT/secrets/app-password"
fi
if [[ ! -f "$DB_ROOT/secrets/root-password" ]]; then
  python3 -c 'import secrets; print(secrets.token_hex(32))' > "$DB_ROOT/secrets/root-password"
  chown "$DEPLOY_USER:$DEPLOY_USER" "$DB_ROOT/secrets/root-password"
fi
chmod 0600 "$DB_ROOT/secrets/root-password" "$DB_ROOT/secrets/app-password"
chown "$MYSQL_UID:$MYSQL_GID" "$DB_ROOT/secrets/root-password" "$DB_ROOT/secrets/app-password"
for name in compose.yml my.cnf; do
  if [[ -f "$DB_ROOT/$name" ]]; then
    cmp -s "$SCRIPT_DIR/../mysql/$name" "$DB_ROOT/$name" || { echo 'Existing DB configuration differs; review maintenance before changing it.' >&2; exit 1; }
  else
    install -m 0644 -o "$DEPLOY_USER" -g "$DEPLOY_USER" "$SCRIPT_DIR/../mysql/$name" "$DB_ROOT/$name"
  fi
done
env_file=$(mktemp)
unit=$(mktemp)
trap 'rm -f "$env_file" "$unit"' EXIT
cat > "$env_file" <<ENV
MYSQL_IMAGE=$image
MYSQL_BIND_IP=$MYSQL_BIND_IP
MYSQL_DATABASE=$MYSQL_DATABASE
MYSQL_USER=$MYSQL_USER
ENV
if [[ -f "$DB_ROOT/.env" ]]; then
  cmp -s "$env_file" "$DB_ROOT/.env" || { echo 'Existing DB environment differs; refusing implicit changes.' >&2; exit 1; }
else
  install -m 0600 -o "$DEPLOY_USER" -g "$DEPLOY_USER" "$env_file" "$DB_ROOT/.env"
fi
cat > "$unit" <<UNIT
[Unit]
Description=AfterNote MySQL 8.4
Requires=docker.service
After=docker.service network-online.target
Wants=network-online.target

[Service]
Type=simple
User=$DEPLOY_USER
PermissionsStartOnly=true
WorkingDirectory=$DB_ROOT
ExecStartPre=+/usr/local/sbin/afternote-db-volume check
ExecStart=/usr/bin/docker compose up --pull never --abort-on-container-exit
ExecStop=/usr/bin/docker compose stop --timeout 90
TimeoutStartSec=240
TimeoutStopSec=150
Restart=always
LimitCORE=0
RestartSec=15

[Install]
WantedBy=multi-user.target
UNIT
install -m 0644 "$unit" /etc/systemd/system/afternote-mysql.service
systemctl daemon-reload
systemctl enable --now afternote-mysql.service
echo 'MySQL installed on the private address. Secrets were not printed. Verify backup/restore before traffic.'
