#!/usr/bin/env bash
# Build the Vite frontend, upload it to a private S3 bucket, and invalidate CloudFront.
set -euo pipefail

require_env() {
  local name="$1"
  if [[ -z "${!name:-}" ]]; then
    echo "Missing required environment variable: $name" >&2
    exit 1
  fi
}

detect_build_dir() {
  if [[ -n "${FRONTEND_BUILD_DIR:-}" ]]; then
    printf '%s\n' "$FRONTEND_BUILD_DIR"
    return
  fi

  for candidate in frontend/dist frontend/build; do
    if [[ -d "$candidate" && -f "$candidate/index.html" ]]; then
      printf '%s\n' "$candidate"
      return
    fi
  done

  echo "Unable to find Vite build output. Expected frontend/dist or frontend/build with index.html." >&2
  exit 1
}

for name in FRONTEND_BUCKET CLOUDFRONT_DISTRIBUTION_ID; do
  require_env "$name"
done

if [[ "${FRONTEND_DEPLOY_ENABLED:-false}" != "true" ]]; then
  echo "FRONTEND_DEPLOY_ENABLED must be true for frontend deployment." >&2
  exit 1
fi

export VITE_API_BASE_URL="${VITE_API_BASE_URL:-/api}"
export VITE_CHAT_API_BASE_URL="${VITE_CHAT_API_BASE_URL-}"

echo "==> Ensuring frontend bucket stays private"
aws s3api put-public-access-block \
  --bucket "$FRONTEND_BUCKET" \
  --public-access-block-configuration \
    BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true

aws s3api delete-bucket-website --bucket "$FRONTEND_BUCKET" >/dev/null 2>&1 || true

echo "==> Installing frontend dependencies"
npm ci --prefix frontend

echo "==> Building frontend"
npm run build --prefix frontend

build_dir="$(detect_build_dir)"
echo "==> Publishing ${build_dir} to s3://${FRONTEND_BUCKET}"

aws s3 sync "$build_dir" "s3://${FRONTEND_BUCKET}" \
  --delete \
  --exclude "index.html" \
  --cache-control "public,max-age=31536000,immutable"

aws s3 cp "${build_dir}/index.html" "s3://${FRONTEND_BUCKET}/index.html" \
  --cache-control "no-cache" \
  --content-type "text/html"

echo "==> Invalidating CloudFront distribution ${CLOUDFRONT_DISTRIBUTION_ID}"
aws cloudfront create-invalidation \
  --distribution-id "$CLOUDFRONT_DISTRIBUTION_ID" \
  --paths "/*" \
  --query 'Invalidation.{Id:Id,Status:Status}' \
  --output table

if [[ -n "${CLOUDFRONT_DOMAIN:-}" && -n "${GITHUB_STEP_SUMMARY:-}" ]]; then
  {
    echo
    echo "Frontend URL: https://${CLOUDFRONT_DOMAIN}"
  } >> "$GITHUB_STEP_SUMMARY"
fi
