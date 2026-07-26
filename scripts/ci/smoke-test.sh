#!/usr/bin/env bash
set -Eeuo pipefail

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
repo_root="$(cd -- "${script_dir}/../.." && pwd)"
cd "${repo_root}"

diagnostics_root="${RUNNER_TEMP:-${repo_root}/.tmp}"
diagnostics_dir="${diagnostics_root}/compose-diagnostics"
compose_env="${diagnostics_dir}/smoke.env"

rm -rf "${diagnostics_dir}"
mkdir -p "${diagnostics_dir}"

# Giữ các biến cần thiết trong .env nếu file tồn tại,
# đồng thời loại bỏ UTF-8 BOM ở đầu file.
if [[ -f ".env" ]]; then
  sed $'1s/^\xEF\xBB\xBF//' ".env" >"${compose_env}"
else
  : >"${compose_env}"
fi

# Các giá trị cuối file sẽ ghi đè giá trị cũ trong .env.
cat >>"${compose_env}" <<'EOF'

ENVIRONMENT=test
APP_ENV=test
APP_DEBUG=false

POSTGRES_DB=internship_tracker
POSTGRES_USER=postgres
POSTGRES_PASSWORD=postgres
POSTGRES_PORT=5432

DATABASE_URL=postgresql+psycopg2://postgres:postgres@db:5432/internship_tracker
SECRET_KEY=smoke-test-secret-key-at-least-32-characters

STORAGE_BACKEND=local
LOCAL_UPLOAD_DIR=/tmp/internship-uploads

BACKEND_PORT=8001
REDIS_URL=redis://redis:6379/0
EOF

# Biến environment của GitHub Actions có độ ưu tiên cao hơn --env-file.
# Vì vậy cần bỏ chúng khỏi shell trước khi gọi Docker Compose.
compose() {
  env \
    -u DATABASE_URL \
    -u SECRET_KEY \
    -u STORAGE_BACKEND \
    -u LOCAL_UPLOAD_DIR \
    -u REDIS_URL \
    docker compose \
      --env-file "${compose_env}" \
      "$@"
}

# Khi chạy bằng act, localhost là container runner của act,
# không phải Docker host.
if [[ -z "${SMOKE_HOST:-}" ]]; then
  if [[ "${ACT:-false}" == "true" ]]; then
    SMOKE_HOST="host.docker.internal"
  else
    SMOKE_HOST="127.0.0.1"
  fi
fi

save_diagnostics() {
  local exit_code="$1"

  set +e

  echo "==> Saving Compose diagnostics"

  compose config \
    >"${diagnostics_dir}/compose-config.yml" \
    2>"${diagnostics_dir}/compose-config-error.txt"

  compose ps -a \
    >"${diagnostics_dir}/compose-ps.txt" \
    2>&1

  compose logs \
    --no-color \
    --timestamps \
    >"${diagnostics_dir}/compose-logs.txt" \
    2>&1

  for service in \
    db \
    redis \
    dynamodb-local \
    backend \
    processing-worker \
    chat-service \
    frontend; do
    compose logs \
      --no-color \
      --timestamps \
      "${service}" \
      >"${diagnostics_dir}/${service}.log" \
      2>&1 || true
  done

  echo "Diagnostics saved to:"
  echo "  ${diagnostics_dir}"

  echo "==> Stopping Compose stack"
  compose down --volumes --remove-orphans || true

  set -e
  return "${exit_code}"
}

cleanup() {
  local exit_code="$?"

  trap - EXIT
  save_diagnostics "${exit_code}"
  exit "${exit_code}"
}

trap cleanup EXIT

service_is_running() {
  local service="$1"

  compose ps \
    --status running \
    --services |
    grep -Fxq "${service}"
}

wait_for_url() {
  local service="$1"
  local url="$2"
  local attempts="${3:-60}"
  local sleep_seconds="${4:-3}"

  local response_name
  local response_file
  local http_code
  local response_body

  response_name="$(printf '%s' "${service}-${url}" | tr '/:?' '____')"
  response_file="${diagnostics_dir}/${response_name}.response"

  for attempt in $(seq 1 "${attempts}"); do
    if ! service_is_running "${service}"; then
      echo "${service} stopped before becoming healthy." >&2
      compose ps -a >&2 || true
      compose logs --no-color --tail 200 "${service}" >&2 || true
      return 1
    fi

    http_code="$(
      curl \
        --silent \
        --show-error \
        --output "${response_file}" \
        --write-out '%{http_code}' \
        --connect-timeout 2 \
        --max-time 5 \
        "${url}" 2>/dev/null || true
    )"

    if [[ "${http_code}" =~ ^2[0-9][0-9]$ ]]; then
      echo "Healthy: ${url} (${http_code})"
      return 0
    fi

    response_body="$(cat "${response_file}" 2>/dev/null || true)"

    echo \
      "${url} not ready on attempt ${attempt}/${attempts}; HTTP=${http_code:-none}; body=${response_body:-<empty>}"

    sleep "${sleep_seconds}"
  done

  echo "Timed out waiting for ${url}" >&2
  compose logs --no-color --tail 200 "${service}" >&2 || true
  return 1
}

echo "==> Cleaning old Compose resources"
compose down --volumes --remove-orphans || true

echo "==> Building and starting Compose stack"
compose up --build --detach

echo "==> Current container status"
compose ps -a

echo "==> Waiting for backend"
wait_for_url \
  "backend" \
  "http://${SMOKE_HOST}:8001/health/live"

wait_for_url \
  "backend" \
  "http://${SMOKE_HOST}:8001/health/ready"

echo "==> Waiting for chat service"
wait_for_url \
  "chat-service" \
  "http://${SMOKE_HOST}:3000/health/live"

wait_for_url \
  "chat-service" \
  "http://${SMOKE_HOST}:3000/health/ready"

echo "==> Compose smoke test passed"
