#!/usr/bin/env bash
set -euo pipefail

cd frontend

echo "==> Installing frontend dependencies"
npm ci

echo "==> Building frontend"
npm run build
