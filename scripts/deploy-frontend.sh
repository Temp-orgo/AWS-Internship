#!/usr/bin/env bash
# Builds the frontend and publishes to S3, with optional CloudFront invalidation.
#
# Required env vars: FRONTEND_BUCKET
# Optional env vars: CLOUDFRONT_DISTRIBUTION_ID
set -euo pipefail

cd frontend

echo "==> Installing frontend dependencies"
npm ci

echo "==> Building frontend"
npm run build

echo "==> Publishing to S3"
aws s3 sync dist "s3://${FRONTEND_BUCKET:?}" --delete

if [ -n "${CLOUDFRONT_DISTRIBUTION_ID:-}" ]; then
  echo "==> Invalidating CloudFront distribution ${CLOUDFRONT_DISTRIBUTION_ID}"
  aws cloudfront create-invalidation \
    --distribution-id "${CLOUDFRONT_DISTRIBUTION_ID}" \
    --paths "/*"
fi
