#!/usr/bin/env bash
# Builds backend/chat images, optionally builds the AI adapter image, pushes
# them to ECR, and optionally deploys to EKS.
#
# Required for image build/push:
#   ECR_REGISTRY, ECR_REPOSITORY_BACKEND, ECR_REPOSITORY_CHAT,
#   GITHUB_SHA, AWS_REGION
#
# Optional:
#   DEPLOY_EKS=false|true        Defaults to false.
#   AI_DEPLOY_ENABLED=false|true Defaults to false.
#   ECR_REPOSITORY_AI            Required when AI_DEPLOY_ENABLED=true.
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
AI_DEPLOY_ENABLED="${AI_DEPLOY_ENABLED:-false}"

case "${AI_DEPLOY_ENABLED}" in
  true|false)
    ;;
  *)
    echo "AI_DEPLOY_ENABLED must be 'true' or 'false', got '${AI_DEPLOY_ENABLED}'." >&2
    exit 1
    ;;
esac

if [[ "${AI_DEPLOY_ENABLED}" == "true" ]]; then
  require_env ECR_REPOSITORY_AI
fi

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

if [[ "${AI_DEPLOY_ENABLED}" == "true" ]]; then
  AI_IMAGE="${ECR_REGISTRY}/${ECR_REPOSITORY_AI}:${GITHUB_SHA}"
  echo "==> Verifying ECR repository ${ECR_REPOSITORY_AI}"
  aws ecr describe-repositories \
    --region "$AWS_REGION" \
    --repository-names "$ECR_REPOSITORY_AI" \
    >/dev/null

  echo "==> Building and pushing AI adapter image"
  docker build \
    --file Dockerfile.ai-service \
    --tag "$AI_IMAGE" \
    .

  docker push "$AI_IMAGE"
  export AI_IMAGE
fi

# Keep one immutable image tag across build, ECR verification, and EKS manifests.
export BACKEND_IMAGE="${ECR_REGISTRY}/${ECR_REPOSITORY_BACKEND}:${GITHUB_SHA}"
export CHAT_IMAGE="${ECR_REGISTRY}/${ECR_REPOSITORY_CHAT}:${GITHUB_SHA}"

# Make the image URIs available to later GitHub Actions steps when applicable.
if [[ -n "${GITHUB_ENV:-}" ]]; then
  {
    echo "BACKEND_IMAGE=$BACKEND_IMAGE"
    echo "CHAT_IMAGE=$CHAT_IMAGE"
    if [[ -n "${AI_IMAGE:-}" ]]; then
      echo "AI_IMAGE=$AI_IMAGE"
    fi
  } >> "$GITHUB_ENV"
fi
if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
  {
    echo "BACKEND_IMAGE=$BACKEND_IMAGE"
    echo "backend_image=$BACKEND_IMAGE"
    echo "CHAT_IMAGE=$CHAT_IMAGE"
    echo "chat_image=$CHAT_IMAGE"
    if [[ -n "${AI_IMAGE:-}" ]]; then
      echo "AI_IMAGE=$AI_IMAGE"
      echo "ai_image=$AI_IMAGE"
    fi
  } >> "$GITHUB_OUTPUT"
fi

echo "==> Backend image: $BACKEND_IMAGE"
echo "==> Chat image: $CHAT_IMAGE"
if [[ -n "${AI_IMAGE:-}" ]]; then
  echo "==> AI adapter image: $AI_IMAGE"
fi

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
