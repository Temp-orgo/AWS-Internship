#!/usr/bin/env bash
set -euo pipefail

# Note: The chat-service directory doesn't exist, but we still use this job
# to check the frontend so we don't have to remove jobs from the CI template.
cd frontend

echo "==> Installing frontend dependencies"
npm ci

echo "==> Building frontend"
npm run build
