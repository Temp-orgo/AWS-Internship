#!/usr/bin/env bash
# Usage: build-and-push-image.sh <registry> <repo-name> <build-context> <env-var-name>
#
# Builds a Docker image tagged with GITHUB_SHA, pushes it to the given
# registry, and exports the full image reference into GITHUB_ENV under
# the specified variable name.
set -euo pipefail

REGISTRY="${1:?Usage: build-and-push-image.sh <registry> <repo-name> <build-context> <env-var-name>}"
REPO_NAME="${2:?Repository name is required}"
BUILD_CONTEXT="${3:?Build context path is required}"
ENV_VAR_NAME="${4:?Environment variable name is required}"

IMAGE="${REGISTRY}/${REPO_NAME}:${GITHUB_SHA}"

if [[ -z "${AWS_REGION:-}" ]]; then
  echo "AWS_REGION is required so the ECR repository can be verified before push." >&2
  exit 1
fi

echo "==> Verifying ECR repository ${REPO_NAME}"
aws ecr describe-repositories \
  --region "${AWS_REGION}" \
  --repository-names "${REPO_NAME}" \
  >/dev/null

echo "==> Building ${IMAGE} from ${BUILD_CONTEXT}"
docker build -t "${IMAGE}" "${BUILD_CONTEXT}"

echo "==> Pushing ${IMAGE}"
docker push "${IMAGE}"

if [[ -n "${GITHUB_ENV:-}" ]]; then
  echo "${ENV_VAR_NAME}=${IMAGE}" >> "${GITHUB_ENV}"
fi
if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
  echo "${ENV_VAR_NAME}=${IMAGE}" >> "${GITHUB_OUTPUT}"
fi
echo "==> Exported ${ENV_VAR_NAME}=${IMAGE}"
