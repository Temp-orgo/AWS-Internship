#!/usr/bin/env bash
set -euo pipefail

cleanup() {
  echo "==> Stopping Compose stack"
  docker compose down -v --remove-orphans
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
