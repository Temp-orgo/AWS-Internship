#!/usr/bin/env bash
# Build backend/chat images, push them to ECR, and optionally deploy to EKS.
set -euo pipefail

require_env() {
  local name="$1"
  if [[ -z "${!name:-}" ]]; then
    echo "Missing required environment variable: $name" >&2
    exit 1
  fi
}

for name in \
  ECR_REGISTRY \
  ECR_REPOSITORY_BACKEND \
  ECR_REPOSITORY_CHAT \
  GITHUB_SHA \
  AWS_REGION; do
  require_env "$name"
done

DEPLOY_EKS="${DEPLOY_EKS:-false}"

build_script="${BUILD_IMAGE_SCRIPT:-}"
if [[ -z "$build_script" ]]; then
  for candidate in \
    scripts/ci/build-and-push-image.sh \
    scripts/build-and-push-image.sh \
    build-and-push-image.sh; do
    if [[ -f "$candidate" ]]; then
      build_script="$candidate"
      break
    fi
  done
fi

if [[ -z "$build_script" || ! -f "$build_script" ]]; then
  echo "Cannot find build-and-push-image.sh" >&2
  exit 1
fi

echo "==> Using image build helper: $build_script"

echo "==> Building and pushing backend image"
bash "$build_script" \
  "$ECR_REGISTRY" \
  "$ECR_REPOSITORY_BACKEND" \
  ./backend \
  BACKEND_IMAGE

echo "==> Building and pushing chat image"
bash "$build_script" \
  "$ECR_REGISTRY" \
  "$ECR_REPOSITORY_CHAT" \
  ./chat-service \
  CHAT_IMAGE

export BACKEND_IMAGE="${ECR_REGISTRY}/${ECR_REPOSITORY_BACKEND}:${GITHUB_SHA}"
export CHAT_IMAGE="${ECR_REGISTRY}/${ECR_REPOSITORY_CHAT}:${GITHUB_SHA}"

if [[ -n "${GITHUB_ENV:-}" ]]; then
  {
    echo "BACKEND_IMAGE=$BACKEND_IMAGE"
    echo "CHAT_IMAGE=$CHAT_IMAGE"
  } >> "$GITHUB_ENV"
fi

echo "==> Backend image: $BACKEND_IMAGE"
echo "==> Chat image: $CHAT_IMAGE"

if [[ "$DEPLOY_EKS" != "true" ]]; then
  echo "==> Images pushed; EKS deployment skipped"
  exit 0
fi

require_env EKS_CLUSTER_NAME

echo "==> Updating kubeconfig for $EKS_CLUSTER_NAME"
aws eks update-kubeconfig \
  --name "$EKS_CLUSTER_NAME" \
  --region "$AWS_REGION"

echo "==> Verifying Kubernetes access"
test "$(kubectl auth can-i get nodes)" = "yes"
kubectl get nodes

echo "==> Deploying to EKS"
bash scripts/k8s/deploy-eks.sh
