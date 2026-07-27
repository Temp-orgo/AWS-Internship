#!/usr/bin/env bash
# Apply the hostless ALB ingress and verify public health paths.
set -euo pipefail

NAMESPACE="${K8S_NAMESPACE:-internship}"
INGRESS_MANIFEST="${INGRESS_MANIFEST:-k8s/eks/ingress-alb-no-domain.yaml}"
INGRESS_NAME="${INGRESS_NAME:-internship-public}"
ALB_WAIT_SECONDS="${ALB_WAIT_SECONDS:-600}"

diagnostics() {
  echo "==> Ingress diagnostics" >&2
  kubectl describe ingress "$INGRESS_NAME" -n "$NAMESPACE" >&2 || true
  kubectl get events -n "$NAMESPACE" --sort-by=.lastTimestamp >&2 || true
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

echo "==> Verifying backend and chat rollouts before exposing public ingress"
kubectl rollout status deployment/backend -n "$NAMESPACE" --timeout=300s
kubectl rollout status deployment/chat-service -n "$NAMESPACE" --timeout=300s
kubectl get endpoints backend chat-service -n "$NAMESPACE"

echo "==> Applying hostless ALB ingress"
kubectl apply -f "$INGRESS_MANIFEST"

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

echo "==> Smoke testing ALB health paths"
curl -fsS "http://${alb_dns}/api/health/ready" >/dev/null
curl -fsS "http://${alb_dns}/chat/health/ready" >/dev/null

if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
  echo "ALB_DNS=${alb_dns}" >> "$GITHUB_OUTPUT"
fi
if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then
  {
    echo
    echo "ALB DNS: ${alb_dns}"
  } >> "$GITHUB_STEP_SUMMARY"
fi
