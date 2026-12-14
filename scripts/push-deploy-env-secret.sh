#!/usr/bin/env bash
# Upload to a target-specific repository secret; Environment creation needs admin rights.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TARGET_ENV="${1:-}"
ENV_FILE="${2:-${ROOT}/deploy/production.env}"
case "$TARGET_ENV" in
  aws-production) SECRET_NAME=DEPLOY_PRODUCTION_ENV ;;
  ncp-production) SECRET_NAME=NCP_DEPLOY_ENV_FILE ;;
  *) echo "Usage: $0 {aws-production|ncp-production} [env-file]" >&2; exit 1 ;;
esac

if [ ! -f "$ENV_FILE" ]; then
  echo "[ERROR] missing $ENV_FILE"
  echo "  cp deploy/production.env.example deploy/production.env"
  exit 1
fi

if ! command -v gh >/dev/null; then
  echo "[ERROR] GitHub CLI(gh) 필요"
  exit 1
fi

echo "Uploading environment file to ${TARGET_ENV}/${SECRET_NAME} ..."
gh secret set "$SECRET_NAME" --repo Afternote/Afternote-BE < "$ENV_FILE"
echo "done. No deployment was triggered."
