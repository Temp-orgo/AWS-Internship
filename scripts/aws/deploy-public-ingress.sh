#!/usr/bin/env bash
# Apply the hostless ALB ingress and verify public health paths.
set -euo pipefail

NAMESPACE="${K8S_NAMESPACE:-internship}"
INGRESS_MANIFEST="${INGRESS_MANIFEST:-k8s/eks/ingress-alb-no-domain.yaml}"
INGRESS_NAME="${INGRESS_NAME:-internship-public}"
ALB_WAIT_SECONDS="${ALB_WAIT_SECONDS:-600}"
ALB_CONTROLLER_WAIT_SECONDS="${ALB_CONTROLLER_WAIT_SECONDS:-300}"
ALB_HEALTH_WAIT_SECONDS="${ALB_HEALTH_WAIT_SECONDS:-600}"
ALB_INGRESS_APPLY_RETRIES="${ALB_INGRESS_APPLY_RETRIES:-6}"

diagnostics() {
  echo "==> Ingress diagnostics" >&2
  kubectl describe ingress "$INGRESS_NAME" -n "$NAMESPACE" >&2 || true
  kubectl get events -n "$NAMESPACE" --sort-by=.lastTimestamp >&2 || true
  kubectl get deployment,pods,service,endpoints -n kube-system \
    -l app.kubernetes.io/name=aws-load-balancer-controller \
    -o wide >&2 || true
  kubectl get service,endpoints aws-load-balancer-webhook-service \
    -n kube-system \
    -o wide >&2 || true
  kubectl logs -n kube-system deployment/aws-load-balancer-controller --tail=200 >&2 || true
}

on_exit() {
  local exit_status=$?
  if [[ $exit_status -ne 0 ]]; then
    diagnostics
  fi
}

trap on_exit EXIT

if [[ "${ENABLE_ALB_INGRESS:-false}" != "true" ]]; then
  echo "ENABLE_ALB_INGRESS must be true for public ingress deployment." >&2
  exit 1
fi

if [[ ! -f "$INGRESS_MANIFEST" ]]; then
  echo "Ingress manifest not found: $INGRESS_MANIFEST" >&2
  exit 1
fi

webhook_endpoint_addresses() {
  kubectl get endpoints aws-load-balancer-webhook-service \
    -n kube-system \
    -o jsonpath='{range .subsets[*].addresses[*]}{.ip}{" "}{end}' \
    2>/dev/null || true
}

wait_for_alb_controller_webhook() {
  local end_at
  local endpoints

  echo "==> Verifying AWS Load Balancer Controller webhook"
  kubectl rollout status deployment/aws-load-balancer-controller \
    -n kube-system \
    --timeout="${ALB_CONTROLLER_WAIT_SECONDS}s"

  end_at=$((SECONDS + ALB_CONTROLLER_WAIT_SECONDS))
  while (( SECONDS < end_at )); do
    endpoints="$(webhook_endpoint_addresses)"
    if [[ -n "$endpoints" ]]; then
      echo "==> AWS Load Balancer webhook endpoint(s): ${endpoints}"
      return 0
    fi
    echo "Waiting for aws-load-balancer-webhook-service endpoint(s)..."
    sleep 10
  done

  echo "Timed out waiting for aws-load-balancer-webhook-service endpoint(s)." >&2
  return 1
}

apply_ingress_with_retry() {
  local attempt=1

  while true; do
    if kubectl apply -f "$INGRESS_MANIFEST"; then
      return 0
    fi

    if (( attempt >= ALB_INGRESS_APPLY_RETRIES )); then
      echo "Failed to apply ${INGRESS_MANIFEST} after ${attempt} attempt(s)." >&2
      return 1
    fi

    echo "::warning::Ingress apply failed; waiting for AWS Load Balancer webhook and retrying (${attempt}/${ALB_INGRESS_APPLY_RETRIES})."
    sleep 10
    wait_for_alb_controller_webhook
    attempt=$((attempt + 1))
  done
}

smoke_test_alb_health_paths() {
  local alb_dns="$1"
  local end_at
  local api_ready="false"
  local chat_ready="false"

  echo "==> Smoke testing ALB health paths"
  end_at=$((SECONDS + ALB_HEALTH_WAIT_SECONDS))

  while (( SECONDS < end_at )); do
    if [[ "$api_ready" != "true" ]] &&
      curl -fsS --connect-timeout 5 --max-time 15 "http://${alb_dns}/api/health/ready" >/dev/null; then
      api_ready="true"
      echo "==> API health path is reachable"
    fi

    if [[ "$chat_ready" != "true" ]] &&
      curl -fsS --connect-timeout 5 --max-time 15 "http://${alb_dns}/chat/health/ready" >/dev/null; then
      chat_ready="true"
      echo "==> Chat health path is reachable"
    fi

    if [[ "$api_ready" == "true" && "$chat_ready" == "true" ]]; then
      return 0
    fi

    echo "Waiting for ALB health paths (api=${api_ready}, chat=${chat_ready})..."
    sleep 15
  done

  echo "Timed out waiting for ALB health paths (api=${api_ready}, chat=${chat_ready})." >&2
  return 1
}

echo "==> Verifying backend and chat rollouts before exposing public ingress"
kubectl rollout status deployment/backend -n "$NAMESPACE" --timeout=300s
kubectl rollout status deployment/chat-service -n "$NAMESPACE" --timeout=300s
kubectl get endpoints backend chat-service -n "$NAMESPACE"

wait_for_alb_controller_webhook

echo "==> Applying hostless ALB ingress"
apply_ingress_with_retry

echo "==> Waiting for ALB hostname"
end_at=$((SECONDS + ALB_WAIT_SECONDS))
alb_dns=""
while (( SECONDS < end_at )); do
  alb_dns="$(kubectl get ingress "$INGRESS_NAME" -n "$NAMESPACE" -o jsonpath='{.status.loadBalancer.ingress[0].hostname}' 2>/dev/null || true)"
  if [[ -n "$alb_dns" ]]; then
    break
  fi
  sleep 10
done

if [[ -z "$alb_dns" ]]; then
  echo "Timed out waiting for ALB hostname on ingress/${INGRESS_NAME}." >&2
  exit 1
fi

echo "==> ALB DNS: ${alb_dns}"

smoke_test_alb_health_paths "$alb_dns"

if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
  echo "ALB_DNS=${alb_dns}" >> "$GITHUB_OUTPUT"
fi
if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then
  {
    echo
    echo "ALB DNS: ${alb_dns}"
  } >> "$GITHUB_STEP_SUMMARY"
fi
