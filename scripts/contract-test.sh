#!/usr/bin/env bash
# OpenAPI contract test (Schemathesis) — JWT 로그인 후 GET 검증.
# Usage:
#   BASE_URL=https://afternote.kro.kr \
#   CONTRACT_TEST_EMAIL=... \
#   CONTRACT_TEST_PASSWORD=... \
#   ./scripts/contract-test.sh
set -euo pipefail

BASE_URL="${BASE_URL:-}"
CONTRACT_TEST_EMAIL="${CONTRACT_TEST_EMAIL:-}"
CONTRACT_TEST_PASSWORD="${CONTRACT_TEST_PASSWORD:-}"

if [ -z "$BASE_URL" ]; then
  echo "[ERROR] BASE_URL is required"
  exit 1
fi
if [ -z "$CONTRACT_TEST_EMAIL" ] || [ -z "$CONTRACT_TEST_PASSWORD" ]; then
  echo "[ERROR] CONTRACT_TEST_EMAIL and CONTRACT_TEST_PASSWORD are required"
  exit 1
fi
BASE_URL="${BASE_URL%/}"

# prod 안전: GET만, 5xx만 실패 처리.
# receiver-auth: 특수 헤더(X-Auth-Code) + 잘못된 path id 500
# admin: 관리자 전용
# mind-record: Gemini 외부 호출/쿼터로 timeout·불안정
EXCLUDE_PATH_REGEX="${CONTRACT_EXCLUDE_PATH_REGEX:-/api/v1/admin|/api/v1/receiver-auth|/api/v1/mind-record}"
MAX_EXAMPLES="${CONTRACT_MAX_EXAMPLES:-5}"

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
VENV_DIR="${CONTRACT_VENV_DIR:-${ROOT_DIR}/.contract-venv}"

echo "Contract test target: ${BASE_URL}"
echo "Exclude path regex: ${EXCLUDE_PATH_REGEX}"

if [[ ${CONTRACT_USE_INSTALLED_VENV:-false} != true ]]; then
  python3 -m venv "${VENV_DIR}"
fi
# shellcheck disable=SC1091
source "${VENV_DIR}/bin/activate"
if [[ ${CONTRACT_USE_INSTALLED_VENV:-false} != true ]]; then
  python -m pip install --upgrade pip
  python -m pip install -r "${ROOT_DIR}/scripts/contract-requirements.txt"
fi

# Keep credentials and response bodies out of argv, shared /tmp and public CI logs.
ACCESS_TOKEN="$(python "${ROOT_DIR}/scripts/contract-login.py")"
if [[ ${GITHUB_ACTIONS:-false} == true ]]; then
  printf '::add-mask::%s\n' "$ACCESS_TOKEN"
fi

echo "Login OK (JWT acquired)"

schemathesis run "${BASE_URL}/v3/api-docs" \
  --base-url "${BASE_URL}" \
  --include-method GET \
  --checks not_a_server_error \
  --sanitize-output true \
  --hypothesis-max-examples "${MAX_EXAMPLES}" \
  --request-timeout 15000 \
  --exclude-path-regex "${EXCLUDE_PATH_REGEX}" \
  -H "Authorization: Bearer ${ACCESS_TOKEN}"

echo "Contract test OK"
