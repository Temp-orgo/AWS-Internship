#!/usr/bin/env bash
# Full EKS deployment pipeline: build images, push to ECR, deploy to EKS.
#
# Required env vars:
#   ECR_REGISTRY, ECR_REPOSITORY_BACKEND, ECR_REPOSITORY_CHAT,
#   GITHUB_SHA, EKS_CLUSTER_NAME, AWS_REGION
#   (plus all vars required by scripts/k8s/deploy-eks.sh)
set -euo pipefail

echo "==> Building and pushing backend image"
bash scripts/ci/build-and-push-image.sh \
  "${ECR_REGISTRY}" "${ECR_REPOSITORY_BACKEND}" ./backend BACKEND_IMAGE

echo "==> Building and pushing chat image"
bash scripts/ci/build-and-push-image.sh \
  "${ECR_REGISTRY}" "${ECR_REPOSITORY_CHAT}" ./chat-service CHAT_IMAGE

# GITHUB_ENV writes are only picked up by subsequent workflow steps.
# Re-export for the current shell so deploy-eks.sh can use them.
export BACKEND_IMAGE="${ECR_REGISTRY}/${ECR_REPOSITORY_BACKEND}:${GITHUB_SHA}"
export CHAT_IMAGE="${ECR_REGISTRY}/${ECR_REPOSITORY_CHAT}:${GITHUB_SHA}"

echo "==> Updating kubeconfig"
aws eks update-kubeconfig --name "${EKS_CLUSTER_NAME}" --region "${AWS_REGION}"

echo "==> Deploying to EKS"
bash scripts/k8s/deploy-eks.sh
