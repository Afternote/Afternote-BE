#!/usr/bin/env bash
set -euo pipefail
umask 077
SYNC_ROOT=${1:?Usage: deploy.sh sync-root}
DEPLOY_ROOT=${DEPLOY_ROOT:-$HOME/deploy}
trap 'rm -f "${SYNC_ROOT}/production.env"' EXIT
docker compose version >/dev/null
test -f "${SYNC_ROOT}/production.env"
target=$(sed -n 's/^DEPLOY_ENVIRONMENT_ID=//p' "${SYNC_ROOT}/production.env")
case "$target" in aws-production|ncp-production) ;; *) exit 1 ;; esac
mkdir -p "$DEPLOY_ROOT"
cd "$DEPLOY_ROOT"
if [[ -f .deployment-environment && $(cat .deployment-environment) != "$target" ]]; then
  echo "[ERROR] Host belongs to a different deployment environment" >&2
  exit 1
fi
backup=".deploy-backups/$(date -u +%Y%m%dT%H%M%SZ)-$$"
mkdir -p "$backup" nginx scripts systemd
for file in .env docker-compose.yml nginx/nginx.conf; do
  if [[ -f "$file" ]]; then
    mkdir -p "$backup/$(dirname "$file")"
    cp -p "$file" "$backup/$file"
  fi
done
cp "${SYNC_ROOT}/production.env" .env
chmod 600 .env
cp "${SYNC_ROOT}/docker-compose.yml" docker-compose.yml
cp "${SYNC_ROOT}/nginx/nginx.conf" nginx/nginx.conf
cp -a "${SYNC_ROOT}/scripts/." scripts/
cp -a "${SYNC_ROOT}/systemd/." systemd/
chmod +x scripts/*.sh
printf '%s\n' "$target" > .deployment-environment
export DEPLOY_ROOT
export TLS_DOMAIN=${TLS_DOMAIN:-afternote.kro.kr}
if [[ -n ${CERTBOT_EMAIL:-} ]]; then
  printf '%s\n' "$CERTBOT_EMAIL" > .certbot-email
fi
./scripts/bootstrap-certs.sh
docker compose config --quiet
docker compose pull
python3 scripts/wait-for-mysql.py --env-file .env --timeout 180
docker compose up -d --remove-orphans
docker compose exec -T nginx nginx -t
if [[ -n ${CERTBOT_EMAIL:-} && ${TLS_RENEW_ENABLED:-false} == true ]]; then
  ./scripts/renew-certs.sh
  ./scripts/install-cert-renew-timer.sh
elif systemctl cat afternote-cert-renew.timer >/dev/null 2>&1; then
  sudo systemctl disable --now afternote-cert-renew.timer
fi
./scripts/install-compose-service.sh
docker compose exec -T nginx nginx -s reload
echo "Deploy completed; previous config under ${backup}. Verify smoke checks before enabling traffic."
