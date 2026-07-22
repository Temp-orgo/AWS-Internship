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

echo "==> Building ${IMAGE} from ${BUILD_CONTEXT}"
docker build -t "${IMAGE}" "${BUILD_CONTEXT}"

echo "==> Pushing ${IMAGE}"
docker push "${IMAGE}"

echo "${ENV_VAR_NAME}=${IMAGE}" >> "${GITHUB_ENV}"
echo "==> Exported ${ENV_VAR_NAME}=${IMAGE}"
