#!/usr/bin/env bash
set -euo pipefail

require_env() {
  local name="$1"
  if [[ -z "${!name:-}" ]]; then
    echo "Missing required environment variable: $name" >&2
    exit 1
  fi
}

require_bool() {
  local name="$1"
  local value="${!name:-false}"
  case "$value" in
    true|false) ;;
    *)
      echo "${name} must be 'true' or 'false', got '${value}'." >&2
      exit 1
      ;;
  esac
}

wait_for_endpoint_addresses() {
  local service="$1"
  local namespace="$2"
  local timeout_seconds="${3:-180}"
  local end_at=$((SECONDS + timeout_seconds))

  while (( SECONDS < end_at )); do
    local addresses
    addresses="$(kubectl get endpoints "$service" -n "$namespace" -o jsonpath='{.subsets[*].addresses[*].ip}' 2>/dev/null || true)"
    if [[ -n "$addresses" ]]; then
      echo "==> Endpoint ${service} has ready addresses: ${addresses}"
      return 0
    fi
    sleep 5
  done

  echo "Timed out waiting for endpoint addresses on service/${service}." >&2
  kubectl get endpoints "$service" -n "$namespace" -o yaml || true
  return 1
}

render_worker_manifest() {
  local source="$1"
  local target="$2"
  local replicas="$3"

  sed "s|image: internship-api:local|image: ${BACKEND_IMAGE}|g" "$source" |
    awk -v replicas="$replicas" '
      !done && $0 == "  replicas: 2" {
        print "  replicas: " replicas
        done = 1
        next
      }
      { print }
    ' > "$target"
}

start_port_forward() {
  local name="$1"
  local service="$2"
  local local_port="$3"
  local remote_port="$4"
  local namespace="$5"
  local log_file="${tmp_dir}/${name}-port-forward.log"

  kubectl port-forward "service/${service}" "${local_port}:${remote_port}" \
    -n "$namespace" > "$log_file" 2>&1 &
  pf_pids+=("$!")

  for _ in $(seq 1 30); do
    if curl -fsS "http://127.0.0.1:${local_port}/health/ready" >/dev/null 2>&1; then
      echo "==> ${name} health smoke passed on 127.0.0.1:${local_port}"
      return 0
    fi
    sleep 2
  done

  echo "Health smoke failed for ${name}. Port-forward log:" >&2
  cat "$log_file" >&2 || true
  return 1
}

cleanup() {
  for pid in "${pf_pids[@]:-}"; do
    if kill -0 "$pid" >/dev/null 2>&1; then
      kill "$pid" >/dev/null 2>&1 || true
    fi
  done
  rm -rf "${tmp_dir:-}"
}

for name in \
  BACKEND_IMAGE \
  CHAT_IMAGE \
  SECRET_KEY \
  DATABASE_URL \
  REDIS_URL \
  AWS_REGION \
  OUTBOX_QUEUE_URL; do
  require_env "$name"
done

NAMESPACE="${K8S_NAMESPACE:-internship}"
FRONTEND_ORIGIN="${FRONTEND_ORIGIN:-http://localhost:5173}"
API_HOST="${API_HOST:-}"
CHAT_HOST="${CHAT_HOST:-}"
APP_HOST="${APP_HOST:-}"
ENABLE_ALB_INGRESS="${ENABLE_ALB_INGRESS:-false}"
INGRESS_MANIFEST="${INGRESS_MANIFEST:-k8s/eks/ingress-alb-no-domain.yaml}"
AI_DEPLOY_ENABLED="${AI_DEPLOY_ENABLED:-false}"
AI_SERVICE_BASE_URL="${AI_SERVICE_BASE_URL:-http://ai-service:8010}"
FRONTEND_IMAGE="${FRONTEND_IMAGE:-}"
AI_IMAGE="${AI_IMAGE:-}"
SAGEMAKER_ENDPOINT_NAME="${SAGEMAKER_ENDPOINT_NAME:-internship-qwen3-4b}"
DYNAMODB_USERS_TABLE="${DYNAMODB_USERS_TABLE:-ChatUsers}"
DYNAMODB_GROUPS_TABLE="${DYNAMODB_GROUPS_TABLE:-ChatGroups}"
DYNAMODB_MESSAGES_TABLE="${DYNAMODB_MESSAGES_TABLE:-ChatMessages}"
PROCESSING_WORKER_ENABLED="${PROCESSING_WORKER_ENABLED:-false}"
REQUIRE_AI="${REQUIRE_AI:-$AI_DEPLOY_ENABLED}"

require_bool ENABLE_ALB_INGRESS
require_bool AI_DEPLOY_ENABLED
require_bool PROCESSING_WORKER_ENABLED
require_bool REQUIRE_AI

if [[ "$AI_DEPLOY_ENABLED" == "true" ]]; then
  require_env AI_IMAGE
fi

if [[ "$PROCESSING_WORKER_ENABLED" == "true" ]]; then
  if [[ "$AI_DEPLOY_ENABLED" != "true" || -z "$AI_IMAGE" ]]; then
    echo "PROCESSING_WORKER_ENABLED=true requires AI_DEPLOY_ENABLED=true and AI_IMAGE." >&2
    exit 1
  fi

  endpoint_status="$(aws sagemaker describe-endpoint \
    --region "$AWS_REGION" \
    --endpoint-name "$SAGEMAKER_ENDPOINT_NAME" \
    --query 'EndpointStatus' \
    --output text 2>/dev/null || true)"
  if [[ "$endpoint_status" != "InService" ]]; then
    echo "SageMaker endpoint ${SAGEMAKER_ENDPOINT_NAME} must be InService before processing worker can run. Current status: ${endpoint_status:-not-found}" >&2
    exit 1
  fi
fi

if [[ -n "$FRONTEND_IMAGE" ]]; then
  require_env API_HOST
  require_env CHAT_HOST
  require_env APP_HOST
fi

if [[ "$ENABLE_ALB_INGRESS" == "true" && ! -f "$INGRESS_MANIFEST" ]]; then
  echo "ENABLE_ALB_INGRESS=true but INGRESS_MANIFEST does not exist: ${INGRESS_MANIFEST}" >&2
  exit 1
fi

tmp_dir="$(mktemp -d)"
pf_pids=()
trap cleanup EXIT

kubectl apply -f k8s/app/namespace.yaml
kubectl apply -f k8s/app/serviceaccount.yaml

if [[ -n "${IRSA_ROLE_ARN:-}" ]]; then
  sed "s|arn:aws:iam::123456789012:role/internship-app-irsa|${IRSA_ROLE_ARN}|g" \
    k8s/eks/serviceaccount.yaml |
    kubectl apply -f -
fi

secret_args=(
  "--from-literal=SECRET_KEY=${SECRET_KEY}"
  "--from-literal=DATABASE_URL=${DATABASE_URL}"
  "--from-literal=REDIS_URL=${REDIS_URL}"
  "--from-literal=OUTBOX_QUEUE_URL=${OUTBOX_QUEUE_URL}"
)

if [[ -n "${S3_BUCKET:-}" ]]; then
  secret_args+=("--from-literal=S3_BUCKET=${S3_BUCKET}")
fi

if [[ -n "${S3_PUBLIC_BASE_URL:-}" ]]; then
  secret_args+=("--from-literal=S3_PUBLIC_BASE_URL=${S3_PUBLIC_BASE_URL}")
fi

if [[ -n "${AI_SERVICE_API_KEY:-}" ]]; then
  secret_args+=("--from-literal=AI_SERVICE_API_KEY=${AI_SERVICE_API_KEY}")
fi

kubectl create secret generic internship-secrets \
  --namespace "$NAMESPACE" \
  "${secret_args[@]}" \
  --dry-run=client \
  -o yaml |
  kubectl apply -f -

sed \
  -e "s|http://localhost:5173|${FRONTEND_ORIGIN}|g" \
  -e "s|ap-southeast-1|${AWS_REGION}|g" \
  -e "s|http://ai-service:8010|${AI_SERVICE_BASE_URL}|g" \
  -e "s|ChatUsers|${DYNAMODB_USERS_TABLE}|g" \
  -e "s|ChatGroups|${DYNAMODB_GROUPS_TABLE}|g" \
  -e "s|ChatMessages|${DYNAMODB_MESSAGES_TABLE}|g" \
  k8s/eks/configmap.yaml > "${tmp_dir}/configmap.yaml"

sed "s|image: internship-api:local|image: ${BACKEND_IMAGE}|g" \
  k8s/app/backend-migration-job.yaml > "${tmp_dir}/backend-migration-job.yaml"

sed "s|image: internship-chat:local|image: ${CHAT_IMAGE}|g" \
  k8s/app/chat-init-job.yaml > "${tmp_dir}/chat-init-job.yaml"

sed "s|image: internship-api:local|image: ${BACKEND_IMAGE}|g" \
  k8s/app/backend.yaml > "${tmp_dir}/backend.yaml"

sed "s|image: internship-api:local|image: ${BACKEND_IMAGE}|g" \
  k8s/app/backend-outbox-dispatcher.yaml > "${tmp_dir}/backend-outbox-dispatcher.yaml"

if [[ "$PROCESSING_WORKER_ENABLED" == "true" ]]; then
  render_worker_manifest k8s/app/backend-processing-worker.yaml "${tmp_dir}/backend-processing-worker.yaml" 2
else
  render_worker_manifest k8s/app/backend-processing-worker.yaml "${tmp_dir}/backend-processing-worker.yaml" 0
fi

sed "s|image: internship-chat:local|image: ${CHAT_IMAGE}|g" \
  k8s/app/chat.yaml > "${tmp_dir}/chat.yaml"

if [[ -n "$FRONTEND_IMAGE" ]]; then
  sed \
    -e "s|image: internship-frontend:local|image: ${FRONTEND_IMAGE}|g" \
    -e "s|http://api.internship.localhost:8080|https://${API_HOST}|g" \
    -e "s|http://chat.internship.localhost:8080|https://${CHAT_HOST}|g" \
    k8s/app/frontend.yaml > "${tmp_dir}/frontend.yaml"
fi

if [[ "$AI_DEPLOY_ENABLED" == "true" ]]; then
  sed \
    -e "s|image: internship-ai-service:local|image: ${AI_IMAGE}|g" \
    -e "s|value: internship-qwen3-4b|value: ${SAGEMAKER_ENDPOINT_NAME}|g" \
    k8s/app/ai-service.yaml > "${tmp_dir}/ai-service.yaml"
fi

kubectl apply -f "${tmp_dir}/configmap.yaml"

kubectl delete job backend-migrate chat-init -n "$NAMESPACE" --ignore-not-found
kubectl apply -f "${tmp_dir}/backend-migration-job.yaml"
kubectl apply -f "${tmp_dir}/chat-init-job.yaml"
kubectl wait --for=condition=complete job/backend-migrate -n "$NAMESPACE" --timeout=300s
kubectl wait --for=condition=complete job/chat-init -n "$NAMESPACE" --timeout=300s

kubectl apply -f "${tmp_dir}/backend.yaml"
if [[ -n "$FRONTEND_IMAGE" ]]; then
  kubectl apply -f "${tmp_dir}/frontend.yaml"
fi
kubectl apply -f "${tmp_dir}/chat.yaml"
kubectl apply -f "${tmp_dir}/backend-outbox-dispatcher.yaml"
if [[ "$AI_DEPLOY_ENABLED" == "true" ]]; then
  kubectl apply -f "${tmp_dir}/ai-service.yaml"
fi

kubectl apply -f "${tmp_dir}/backend-processing-worker.yaml"
kubectl apply -f k8s/app/autoscaling.yaml

if [[ "$PROCESSING_WORKER_ENABLED" != "true" ]]; then
  kubectl delete hpa backend-processing-worker -n "$NAMESPACE" --ignore-not-found
  kubectl delete pdb backend-processing-worker -n "$NAMESPACE" --ignore-not-found
  kubectl scale deployment/backend-processing-worker -n "$NAMESPACE" --replicas=0
fi

if [[ "$ENABLE_ALB_INGRESS" == "true" ]]; then
  kubectl apply -f "$INGRESS_MANIFEST"
else
  echo "==> ENABLE_ALB_INGRESS=false; skipping ALB Ingress manifests"
fi

if kubectl api-resources | grep -q '^servicemonitors'; then
  kubectl apply -f k8s/observability/service-monitors.yaml
  kubectl apply -f k8s/observability/prometheus-rules.yaml
fi

kubectl rollout status deployment/backend -n "$NAMESPACE" --timeout=300s
if [[ -n "$FRONTEND_IMAGE" ]]; then
  kubectl rollout status deployment/frontend -n "$NAMESPACE" --timeout=300s
fi
kubectl rollout status deployment/chat-service -n "$NAMESPACE" --timeout=300s
kubectl rollout status deployment/backend-outbox-dispatcher -n "$NAMESPACE" --timeout=300s
kubectl rollout status deployment/backend-processing-worker -n "$NAMESPACE" --timeout=300s
if [[ "$AI_DEPLOY_ENABLED" == "true" ]]; then
  kubectl rollout status deployment/ai-service -n "$NAMESPACE" --timeout=900s
fi

wait_for_endpoint_addresses backend "$NAMESPACE" 180
wait_for_endpoint_addresses chat-service "$NAMESPACE" 180
wait_for_endpoint_addresses backend-outbox-dispatcher "$NAMESPACE" 180

if [[ "$AI_DEPLOY_ENABLED" == "true" ]]; then
  wait_for_endpoint_addresses ai-service "$NAMESPACE" 180
fi

if [[ "$PROCESSING_WORKER_ENABLED" == "true" ]]; then
  wait_for_endpoint_addresses ai-service "$NAMESPACE" 180
fi

start_port_forward backend backend 18080 8000 "$NAMESPACE"
start_port_forward chat-service chat-service 18081 3000 "$NAMESPACE"
if [[ "$REQUIRE_AI" == "true" ]]; then
  start_port_forward ai-service ai-service 18082 8010 "$NAMESPACE"
fi

kubectl get deployments,services,endpoints -n "$NAMESPACE" \
  -l app.kubernetes.io/part-of=internship-platform
