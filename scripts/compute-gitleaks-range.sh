#!/usr/bin/env bash
# Computes the appropriate git diff range for Gitleaks scanning.
#
# Required env vars: GITHUB_EVENT_NAME, GITHUB_OUTPUT
# Optional env vars: PR_BASE_SHA, PUSH_BEFORE_SHA
set -euo pipefail

if [[ "${GITHUB_EVENT_NAME}" == "pull_request" ]]; then
  echo "range=${PR_BASE_SHA:?PR_BASE_SHA is required for pull_request events}...HEAD" >> "${GITHUB_OUTPUT}"
elif [[ "${PUSH_BEFORE_SHA:-}" =~ ^0+$ ]]; then
  if git rev-parse HEAD~1 >/dev/null 2>&1; then
    echo "range=HEAD~1..HEAD" >> "${GITHUB_OUTPUT}"
  else
    echo "range=" >> "${GITHUB_OUTPUT}"
  fi
else
  echo "range=${PUSH_BEFORE_SHA:-}..HEAD" >> "${GITHUB_OUTPUT}"
fi
