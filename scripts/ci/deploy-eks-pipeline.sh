#!/usr/bin/env bash
# Builds backend/chat images, pushes them to ECR, and optionally deploys to EKS.
#
# Required for image build/push:
#   ECR_REGISTRY, ECR_REPOSITORY_BACKEND, ECR_REPOSITORY_CHAT,
#   GITHUB_SHA, AWS_REGION
#
# Optional:
#   DEPLOY_EKS=false|true        Defaults to false.
#   BUILD_IMAGE_SCRIPT=<path>    Overrides helper script discovery.
#
# Required only when DEPLOY_EKS=true:
#   EKS_CLUSTER_NAME and every variable required by scripts/k8s/deploy-eks.sh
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

if [[ -n "${BUILD_IMAGE_SCRIPT:-}" ]]; then
  build_script="$BUILD_IMAGE_SCRIPT"
else
  build_script=""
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
  echo "Cannot find build-and-push-image.sh." >&2
  echo "Set BUILD_IMAGE_SCRIPT to its real repository path." >&2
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

# Keep one immutable image tag across build, ECR verification, and EKS manifests.
export BACKEND_IMAGE="${ECR_REGISTRY}/${ECR_REPOSITORY_BACKEND}:${GITHUB_SHA}"
export CHAT_IMAGE="${ECR_REGISTRY}/${ECR_REPOSITORY_CHAT}:${GITHUB_SHA}"

# Make the image URIs available to later GitHub Actions steps when applicable.
if [[ -n "${GITHUB_ENV:-}" ]]; then
  {
    echo "BACKEND_IMAGE=$BACKEND_IMAGE"
    echo "CHAT_IMAGE=$CHAT_IMAGE"
  } >> "$GITHUB_ENV"
fi

echo "==> Backend image: $BACKEND_IMAGE"
echo "==> Chat image: $CHAT_IMAGE"

if [[ "$DEPLOY_EKS" != "true" ]]; then
  echo "==> DEPLOY_EKS=$DEPLOY_EKS; images were pushed, EKS deployment skipped"
  exit 0
fi

require_env EKS_CLUSTER_NAME

echo "==> Updating kubeconfig for ${EKS_CLUSTER_NAME}"
aws eks update-kubeconfig \
  --name "$EKS_CLUSTER_NAME" \
  --region "$AWS_REGION"

echo "==> Verifying Kubernetes access"
kubectl auth can-i get deployments --all-namespaces
kubectl get nodes

echo "==> Deploying backend, workers, dispatcher, chat, and migration job to EKS"
bash scripts/k8s/deploy-eks.sh
