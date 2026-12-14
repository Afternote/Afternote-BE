#!/usr/bin/env bash
# 미래 NCP Ubuntu 24.04 호스트에서 명시적으로 실행하는 설치 도구. Terraform이 자동 실행하지 않는다.
set -euo pipefail
umask 077
ROLE=${1:?Usage: sudo bash install-docker.sh app|db [deploy-user]}
DEPLOY_USER=${2:-deploy}
case "$ROLE" in app|db) ;; *) exit 1 ;; esac
[[ $EUID -eq 0 && $DEPLOY_USER =~ ^[a-z][a-z0-9_-]{0,15}$ && $DEPLOY_USER != root ]]
# shellcheck disable=SC1091
source /etc/os-release
[[ $ID == ubuntu && $VERSION_ID == 24.04 ]]
id "$DEPLOY_USER" >/dev/null
if [[ -f /etc/afternote/role && $(cat /etc/afternote/role) != "$ROLE" ]]; then
  echo 'Host role differs; refusing to modify this host.' >&2
  exit 1
fi
if ! command -v docker >/dev/null || ! docker compose version >/dev/null 2>&1; then
  # 기존 다른 Docker 배포를 임의 삭제/교체하지 않는다.
  if command -v docker >/dev/null; then
    echo 'Docker exists without Compose; inspect its package source before continuing.' >&2
    exit 1
  fi
  apt-get update
  apt-get install -y ca-certificates curl python3
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  arch=$(dpkg --print-architecture)
  cat > /etc/apt/sources.list.d/docker.sources <<REPO
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: noble
Components: stable
Architectures: $arch
Signed-By: /etc/apt/keyrings/docker.asc
REPO
  apt-get update
  apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi
systemctl enable --now docker
usermod -aG docker "$DEPLOY_USER"
install -d -m 0755 /etc/afternote
printf '%s\n' "$ROLE" > /etc/afternote/role
chmod 0644 /etc/afternote/role
docker compose version
echo 'Docker/Compose ready. Reconnect SSH to refresh docker group membership.'
