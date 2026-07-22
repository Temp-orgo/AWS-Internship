#!/usr/bin/env bash
set -euo pipefail

echo "==> Running infrastructure checks..."

# Simple wrapper for the infra-checks CI job
if [[ "${1:-}" == "--git-diff-secrets" ]]; then
    echo "Running secrets scan for diff..."
    python scripts/ci/security_scan.py
else
    python scripts/ci/infrastructure.py
fi
