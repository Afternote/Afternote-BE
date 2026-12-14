#!/usr/bin/env bash
# App-only: creates an SSH relay key, installs agent/software. No AWS registration.
set -euo pipefail
umask 077
SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
[[ $EUID -eq 0 && $(cat /etc/afternote/role) == app ]]
apt-get update
apt-get install -y python3-boto3 openssh-client snapd
install -d -m 0755 -o root -g root /etc/afternote
install -d -m 0700 -o root -g root /var/lib/afternote-ssm
if [[ ! -e /etc/afternote/unlock-ssh-key ]]; then
  ssh-keygen -q -t ed25519 -N '' -C afternote-db-unlock -f /etc/afternote/unlock-ssh-key
fi
install -m 0755 -o root -g root "$SCRIPT_DIR/unlock-relay.py" /usr/local/sbin/afternote-unlock-relay
install -m 0755 -o root -g root "$SCRIPT_DIR/register-unlock-relay.py" /usr/local/sbin/afternote-register-relay
if [[ ! -e /etc/afternote/unlock-relay.json ]]; then
  printf '%s\n' '{"db_host":"10.60.2.10","parameter":"/afternote/ncp/mysql/luks-key"}' > /etc/afternote/unlock-relay.json
fi
printf '[default]\nregion = ap-northeast-2\n' > /etc/afternote/ssm-aws-config
if ! snap list amazon-ssm-agent >/dev/null 2>&1; then
  snap install amazon-ssm-agent --classic
fi
unit=snap.amazon-ssm-agent.amazon-ssm-agent.service
install -d -m 0755 "/etc/systemd/system/$unit.d"
cat > "/etc/systemd/system/$unit.d/afternote.conf" <<'UNIT'
[Service]
Environment=AWS_SHARED_CREDENTIALS_FILE=/var/lib/afternote-ssm/credentials
Environment=AWS_CONFIG_FILE=/etc/afternote/ssm-aws-config
LimitCORE=0
UNIT
systemctl daemon-reload
systemctl restart "$unit"
printf 'Relay prepared. Register SSM once and pin the DB host key before enabling schedules.\n'
