#!/usr/bin/env bash
set -euo pipefail

cd chat-service

echo "==> Installing chat-service dependencies"
npm ci

echo "==> Checking chat syntax"
npm run check

echo "==> Linting chat service"
npm run lint

echo "==> Checking chat formatting"
npm run format:check

echo "==> Testing chat service"
npm run test:ci
