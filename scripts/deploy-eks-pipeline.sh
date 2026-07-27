#!/usr/bin/env bash
# Backward-compatible entrypoint for the production ECR/EKS deploy pipeline.
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$repo_root"

exec bash scripts/ci/deploy-eks-pipeline.sh "$@"
