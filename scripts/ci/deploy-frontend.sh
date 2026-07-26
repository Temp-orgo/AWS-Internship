#!/usr/bin/env bash
# Builds the Vite frontend and publishes it to S3, with optional CloudFront invalidation.
#
# Required:
#   FRONTEND_BUCKET, VITE_API_BASE_URL, VITE_CHAT_API_BASE_URL
# Optional:
#   CLOUDFRONT_DISTRIBUTION_ID
set -euo pipefail

require_env() {
  local name="$1"
  if [[ -z "${!name:-}" ]]; then
    echo "Missing required environment variable: $name" >&2
    exit 1
  fi
}

for name in \
  FRONTEND_BUCKET \
  VITE_API_BASE_URL \
  VITE_CHAT_API_BASE_URL; do
  require_env "$name"
done

pushd frontend >/dev/null

echo "==> Installing frontend dependencies"
npm ci

echo "==> Building frontend"
npm run build

echo "==> Publishing frontend to s3://${FRONTEND_BUCKET}"

# Upload all files with revalidation enabled. This is safe for index.html and
# other entry-point files that must pick up a new release immediately.
aws s3 sync dist "s3://${FRONTEND_BUCKET}" \
  --delete \
  --cache-control "no-cache, no-store, must-revalidate"

# Vite content-hashes files in dist/assets, so those objects can be cached long-term.
if [[ -d dist/assets ]]; then
  aws s3 sync dist/assets "s3://${FRONTEND_BUCKET}/assets" \
    --cache-control "public, max-age=31536000, immutable"
fi

popd >/dev/null

if [[ -n "${CLOUDFRONT_DISTRIBUTION_ID:-}" ]]; then
  echo "==> Invalidating CloudFront distribution ${CLOUDFRONT_DISTRIBUTION_ID}"
  aws cloudfront create-invalidation \
    --distribution-id "$CLOUDFRONT_DISTRIBUTION_ID" \
    --paths "/*" \
    --query 'Invalidation.{Id:Id,Status:Status}' \
    --output table
else
  echo "==> CLOUDFRONT_DISTRIBUTION_ID is empty; CloudFront invalidation skipped"
fi
