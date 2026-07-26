#!/usr/bin/env bash
set -euo pipefail

diagnostics_dir="${RUNNER_TEMP:-/tmp}/compose-diagnostics"

collect_diagnostics() {
  local exit_code="$1"

  if [[ "$exit_code" -eq 0 ]]; then
    return
  fi

  mkdir -p "$diagnostics_dir"
  docker compose ps > "$diagnostics_dir/compose-ps.txt" 2>&1 || true
  docker compose logs --no-color --timestamps > "$diagnostics_dir/compose-logs.txt" 2>&1 || true
}

cleanup() {
  local exit_code="$?"

  collect_diagnostics "$exit_code"
  echo "==> Stopping Compose stack"
  docker compose down -v --remove-orphans || true
  exit "$exit_code"
}
trap cleanup EXIT

echo "==> Building and starting Compose stack"
docker compose up -d --build

echo "==> Waiting for service health"
python scripts/ci/wait_for_http.py \
  --timeout 180 \
  --interval 5 \
  http://127.0.0.1:8001/health/live \
  http://127.0.0.1:8001/health/ready \
  http://127.0.0.1:3000/health/live \
  http://127.0.0.1:3000/health/ready
