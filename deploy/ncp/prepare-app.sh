#!/usr/bin/env bash
# NCP 앱 호스트의 Docker와 DB readiness client만 준비한다. 앱/Redis는 시작하지 않는다.
set -euo pipefail
umask 077
DEPLOY_USER=${1:-deploy}
SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
DEPLOY_ROOT="/home/$DEPLOY_USER/deploy"
bash "$SCRIPT_DIR/install-docker.sh" app "$DEPLOY_USER"
image=$(cat "$SCRIPT_DIR/mysql-image.txt")
[[ $image =~ ^mysql@sha256:[0-9a-f]{64}$ ]]
docker pull "$image"
install -d -m 0700 -o "$DEPLOY_USER" -g "$DEPLOY_USER" "$DEPLOY_ROOT/scripts"
install -m 0755 -o "$DEPLOY_USER" -g "$DEPLOY_USER" "$SCRIPT_DIR/../scripts/wait-for-mysql.py" "$DEPLOY_ROOT/scripts/wait-for-mysql.py"
printf '%s\n' "$image" > "$DEPLOY_ROOT/.mysql-client-image"
chown "$DEPLOY_USER:$DEPLOY_USER" "$DEPLOY_ROOT/.mysql-client-image"
echo 'NCP app host prepared. No production environment or application was started.'
