#!/usr/bin/env bash
set -euo pipefail

secrets_mode="staged"
skip_security_scans="false"
no_docker_fallback="false"

usage() {
  cat <<'USAGE'
Usage: scripts/check-infra.sh [options]

Runs the infrastructure quality gate before commit or in CI.

Options:
  --staged-secrets          Scan staged changes with Gitleaks (default).
  --git-diff-secrets        Scan the git diff in GITLEAKS_DIFF_RANGE with Gitleaks.
  --filesystem-secrets      Scan the working tree with Gitleaks.
  --git-history-secrets     Scan git history with Gitleaks.
  --skip-security-scans     Skip Trivy and Gitleaks.
  --no-docker-fallback      Require local CLI installs instead of Docker fallback.
  -h, --help                Show this help.

Docker image overrides:
  HADOLINT_IMAGE, SHELLCHECK_IMAGE, KUBECONFORM_IMAGE, ACTIONLINT_IMAGE,
  TRIVY_IMAGE, GITLEAKS_IMAGE.
USAGE
}

while (($# > 0)); do
  case "$1" in
    --staged-secrets)
      secrets_mode="staged"
      ;;
    --git-diff-secrets)
      secrets_mode="git-diff"
      ;;
    --filesystem-secrets)
      secrets_mode="filesystem"
      ;;
    --git-history-secrets)
      secrets_mode="git-history"
      ;;
    --skip-security-scans)
      skip_security_scans="true"
      ;;
    --no-docker-fallback)
      no_docker_fallback="true"
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
  shift
done

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$repo_root"

hadolint_image="${HADOLINT_IMAGE:-hadolint/hadolint:latest}"
shellcheck_image="${SHELLCHECK_IMAGE:-koalaman/shellcheck:stable}"
kubeconform_image="${KUBECONFORM_IMAGE:-ghcr.io/yannh/kubeconform:latest}"
actionlint_image="${ACTIONLINT_IMAGE:-rhysd/actionlint:latest}"
trivy_image="${TRIVY_IMAGE:-aquasec/trivy:latest}"
gitleaks_image="${GITLEAKS_IMAGE:-zricethezav/gitleaks:latest}"

log_step() {
  printf '\n==> %s\n' "$1"
}

require_git() {
  if ! command -v git >/dev/null 2>&1; then
    echo "git is required to discover tracked infra files." >&2
    exit 1
  fi
}

run_tool() {
  local tool="$1"
  local image="$2"
  shift 2

  if command -v "$tool" >/dev/null 2>&1; then
    "$tool" "$@"
    return
  fi

  if [[ "$no_docker_fallback" == "true" ]]; then
    echo "$tool is required. Install it or remove --no-docker-fallback." >&2
    exit 1
  fi

  if ! command -v docker >/dev/null 2>&1; then
    echo "$tool is required, and Docker is not available for fallback image $image." >&2
    exit 1
  fi

  docker run --rm \
    -v "${repo_root}:/repo:ro" \
    -w /repo \
    "$image" \
    "$@"
}

run_tool_stdin() {
  local tool="$1"
  local image="$2"
  shift 2

  if command -v "$tool" >/dev/null 2>&1; then
    "$tool" "$@"
    return
  fi

  if [[ "$no_docker_fallback" == "true" ]]; then
    echo "$tool is required. Install it or remove --no-docker-fallback." >&2
    exit 1
  fi

  if ! command -v docker >/dev/null 2>&1; then
    echo "$tool is required, and Docker is not available for fallback image $image." >&2
    exit 1
  fi

  docker run --rm -i \
    -v "${repo_root}:/repo:ro" \
    -w /repo \
    "$image" \
    "$@"
}

run_hadolint() {
  if command -v hadolint >/dev/null 2>&1; then
    hadolint "$@"
    return
  fi

  if [[ "$no_docker_fallback" == "true" ]]; then
    echo "hadolint is required. Install it or remove --no-docker-fallback." >&2
    exit 1
  fi

  if ! command -v docker >/dev/null 2>&1; then
    echo "hadolint is required, and Docker is not available for fallback image $hadolint_image." >&2
    exit 1
  fi

  docker run --rm \
    -v "${repo_root}:/repo:ro" \
    -w /repo \
    "$hadolint_image" \
    hadolint \
    "$@"
}

run_trivy() {
  if command -v trivy >/dev/null 2>&1; then
    trivy "$@"
    return
  fi

  if [[ "$no_docker_fallback" == "true" ]]; then
    echo "trivy is required. Install it or remove --no-docker-fallback." >&2
    exit 1
  fi

  if ! command -v docker >/dev/null 2>&1; then
    echo "trivy is required, and Docker is not available for fallback image $trivy_image." >&2
    exit 1
  fi

  docker run --rm \
    -v "${repo_root}:/repo:ro" \
    -v trivy-cache:/root/.cache/ \
    -w /repo \
    "$trivy_image" \
    "$@"
}

add_unique_dir() {
  local candidate="$1"
  local existing

  for existing in "${kustomize_dirs[@]}"; do
    if [[ "$existing" == "$candidate" ]]; then
      return
    fi
  done

  kustomize_dirs+=("$candidate")
}

require_git

log_step "Dockerfile lint (Hadolint)"
dockerfiles=()
while IFS= read -r file; do
  [[ -n "$file" ]] && dockerfiles+=("$file")
done < <(git ls-files -- 'Dockerfile*' ':(glob)**/Dockerfile' ':(glob)**/Dockerfile.*' ':(glob)**/*.Dockerfile')

if ((${#dockerfiles[@]} > 0)); then
  run_hadolint "${dockerfiles[@]}"
else
  echo "No Dockerfiles found."
fi

log_step "Shell scripts (ShellCheck)"
shell_scripts=()
while IFS= read -r file; do
  [[ -n "$file" ]] && shell_scripts+=("$file")
done < <(git ls-files -- ':(glob)**/*.sh')

if ((${#shell_scripts[@]} > 0)); then
  run_tool shellcheck "$shellcheck_image" "${shell_scripts[@]}"
else
  echo "No shell scripts found."
fi

log_step "Docker Compose config"
if ! command -v docker >/dev/null 2>&1; then
  echo "docker is required for Docker Compose validation." >&2
  exit 1
fi
docker compose config -q
if [[ -f docker-compose.observability.yml ]]; then
  docker compose -f docker-compose.yml -f docker-compose.observability.yml config -q
fi

log_step "Kubernetes manifests (Kubeconform)"
kubernetes_files=()
while IFS= read -r file; do
  case "$file" in
    k8s/cluster/*|k8s/platform/*|*-values.yaml|k8s/app/secret.local.yaml)
      continue
      ;;
  esac
  [[ -n "$file" ]] && kubernetes_files+=("$file")
done < <(git ls-files -- ':(glob)k8s/**/*.yaml' ':(glob)k8s/**/*.yml')

if ((${#kubernetes_files[@]} > 0)); then
  run_tool kubeconform "$kubeconform_image" \
    -strict \
    -summary \
    -ignore-missing-schemas \
    "${kubernetes_files[@]}"
else
  echo "No Kubernetes manifests found."
fi

log_step "Kustomize build"
kustomize_dirs=()
while IFS= read -r file; do
  [[ -n "$file" ]] && add_unique_dir "$(dirname "$file")"
done < <(git ls-files -- ':(glob)**/kustomization.yaml' ':(glob)**/kustomization.yml')

if ((${#kustomize_dirs[@]} > 0)); then
  for dir in "${kustomize_dirs[@]}"; do
    echo "Validating kustomize build: $dir"
    if command -v kubectl >/dev/null 2>&1; then
      kubectl kustomize "$dir" |
        run_tool_stdin kubeconform "$kubeconform_image" \
          -strict \
          -summary \
          -ignore-missing-schemas \
          -
    elif command -v kustomize >/dev/null 2>&1; then
      kustomize build "$dir" |
        run_tool_stdin kubeconform "$kubeconform_image" \
          -strict \
          -summary \
          -ignore-missing-schemas \
          -
    else
      echo "kubectl or kustomize is required to validate $dir." >&2
      exit 1
    fi
  done
else
  echo "No kustomization.yaml files found."
fi

log_step "Helm charts"
chart_dirs=()
while IFS= read -r file; do
  [[ -n "$file" ]] && chart_dirs+=("$(dirname "$file")")
done < <(git ls-files -- ':(glob)**/Chart.yaml')

if ((${#chart_dirs[@]} > 0)); then
  if ! command -v helm >/dev/null 2>&1; then
    echo "helm is required to lint charts." >&2
    exit 1
  fi

  for dir in "${chart_dirs[@]}"; do
    helm lint "$dir"
  done
else
  echo "No Helm charts found."
fi

log_step "GitHub Actions workflows (actionlint)"
workflow_files=()
while IFS= read -r file; do
  [[ -n "$file" ]] && workflow_files+=("$file")
done < <(git ls-files -- ':(glob).github/workflows/*.yml' ':(glob).github/workflows/*.yaml')

if ((${#workflow_files[@]} > 0)); then
  run_tool actionlint "$actionlint_image" -color=false "${workflow_files[@]}"
else
  echo "No GitHub Actions workflows found."
fi

if [[ "$skip_security_scans" == "true" ]]; then
  log_step "Security scans"
  echo "Skipped Trivy and Gitleaks."
else
  log_step "Misconfiguration/security scan (Trivy)"
  trivy_args=(
    fs \
    --scanners "vuln,secret,misconfig" \
    --severity "HIGH,CRITICAL" \
    --exit-code 1 \
    --timeout 10m \
    --skip-dirs .git \
    --skip-dirs .agents \
    --skip-dirs .codex \
    --skip-dirs .pytest_cache \
    --skip-dirs .test_uploads \
    --skip-dirs .venv \
    --skip-dirs venv \
    --skip-dirs backend/.venv \
    --skip-dirs backend/backend \
    --skip-dirs backend/uploads \
    --skip-dirs chat-service/coverage \
    --skip-dirs chat-service/node_modules \
    --skip-dirs design-system \
    --skip-dirs docs \
    --skip-dirs frontend/dist \
    --skip-dirs frontend/logs \
    --skip-dirs frontend/node_modules \
    --skip-dirs infra \
    --skip-files .env \
    --skip-files backend/.env \
    --skip-files chat-service/.env \
    --skip-files ai_internship_application_tracker_overview.pdf \
    --skip-files ai_powered_internship_tracker_aws.pdf \
    --skip-files app/secret.local.yaml \
    --skip-files k8s/app/secret.local.yaml \
    --skip-files repomix-output.xml \
    --skip-files test.db
  )
  trivy_targets=(
    backend/requirements.txt
    Dockerfile.ai-service
    backend/Dockerfile
    chat-service/package-lock.json
    chat-service/Dockerfile
    frontend/package-lock.json
    frontend/Dockerfile
    k8s
    observability
    .github
    scripts
    docker-compose.yml
    docker-compose.observability.yml
  )

  for target in "${trivy_targets[@]}"; do
    if [[ -e "$target" ]]; then
      echo "Trivy target: $target"
      run_trivy "${trivy_args[@]}" "$target"
    fi
  done

  log_step "Secret scan (Gitleaks)"
  case "$secrets_mode" in
    staged)
      run_tool gitleaks "$gitleaks_image" \
        protect \
        --staged \
        --redact \
        --no-banner \
        --log-level warn
      ;;
    git-diff)
      if [[ -n "${GITLEAKS_DIFF_RANGE:-}" ]]; then
        git diff --unified=0 "$GITLEAKS_DIFF_RANGE" |
          run_tool_stdin gitleaks "$gitleaks_image" \
            detect \
            --pipe \
            --redact \
            --no-banner \
            --log-level warn
      else
        git diff --cached --unified=0 |
          run_tool_stdin gitleaks "$gitleaks_image" \
            detect \
            --pipe \
            --redact \
            --no-banner \
            --log-level warn
      fi
      ;;
    filesystem)
      run_tool gitleaks "$gitleaks_image" \
        detect \
        --source . \
        --redact \
        --no-banner \
        --no-git \
        --log-level warn
      ;;
    git-history)
      gitleaks_args=(detect --source . --redact --no-banner --log-level warn)
      if [[ -n "${GITLEAKS_LOG_OPTS:-}" ]]; then
        gitleaks_args+=(--log-opts "$GITLEAKS_LOG_OPTS")
      fi
      run_tool gitleaks "$gitleaks_image" "${gitleaks_args[@]}"
      ;;
    *)
      echo "Unknown secrets mode: $secrets_mode" >&2
      exit 2
      ;;
  esac
fi

printf '\nInfrastructure checks passed.\n'
