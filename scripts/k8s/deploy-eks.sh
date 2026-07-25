#!/usr/bin/env bash
set -euo pipefail

: "${BACKEND_IMAGE:?BACKEND_IMAGE is required}"
: "${CHAT_IMAGE:?CHAT_IMAGE is required}"
: "${SECRET_KEY:?SECRET_KEY is required}"
: "${DATABASE_URL:?DATABASE_URL is required}"
: "${REDIS_URL:?REDIS_URL is required}"
: "${AWS_REGION:?AWS_REGION is required}"
: "${OUTBOX_QUEUE_URL:?OUTBOX_QUEUE_URL is required}"

NAMESPACE="${K8S_NAMESPACE:-internship}"
FRONTEND_ORIGIN="${FRONTEND_ORIGIN:-https://app.example.com}"
API_HOST="${API_HOST:-api.example.com}"
CHAT_HOST="${CHAT_HOST:-realtime.example.com}"
APP_HOST="${APP_HOST:-app.example.com}"
AI_SERVICE_BASE_URL="${AI_SERVICE_BASE_URL:-http://ai-service:8010}"
FRONTEND_IMAGE="${FRONTEND_IMAGE:-}"
AI_IMAGE="${AI_IMAGE:-}"
DYNAMODB_USERS_TABLE="${DYNAMODB_USERS_TABLE:-ChatUsers}"
DYNAMODB_GROUPS_TABLE="${DYNAMODB_GROUPS_TABLE:-ChatGroups}"
DYNAMODB_MESSAGES_TABLE="${DYNAMODB_MESSAGES_TABLE:-ChatMessages}"

tmp_dir="$(mktemp -d)"
trap 'rm -rf "${tmp_dir}"' EXIT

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
  --namespace "${NAMESPACE}" \
  "${secret_args[@]}" \
  --dry-run=client \
  -o yaml |
  kubectl apply -f -

sed \
  -e "s|https://app.example.com|${FRONTEND_ORIGIN}|g" \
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

sed "s|image: internship-api:local|image: ${BACKEND_IMAGE}|g" \
  k8s/app/backend-processing-worker.yaml > "${tmp_dir}/backend-processing-worker.yaml"

sed "s|image: internship-chat:local|image: ${CHAT_IMAGE}|g" \
  k8s/app/chat.yaml > "${tmp_dir}/chat.yaml"

if [[ -n "${FRONTEND_IMAGE}" ]]; then
  sed \
    -e "s|image: internship-frontend:local|image: ${FRONTEND_IMAGE}|g" \
    -e "s|http://api.internship.localhost:8080|https://${API_HOST}|g" \
    -e "s|http://chat.internship.localhost:8080|https://${CHAT_HOST}|g" \
    k8s/app/frontend.yaml > "${tmp_dir}/frontend.yaml"

  sed \
    -e "s|app.example.com|${APP_HOST}|g" \
    k8s/eks/ingress-frontend-alb.yaml > "${tmp_dir}/ingress-frontend-alb.yaml"
fi

if [[ -n "${AI_IMAGE}" ]]; then
  sed "s|image: internship-ai-service:local|image: ${AI_IMAGE}|g" \
    k8s/app/ai-service.yaml > "${tmp_dir}/ai-service.yaml"
fi

sed \
  -e "s|api.example.com|${API_HOST}|g" \
  -e "s|realtime.example.com|${CHAT_HOST}|g" \
  k8s/eks/ingress-alb.yaml > "${tmp_dir}/ingress-alb.yaml"

kubectl apply -f "${tmp_dir}/configmap.yaml"

kubectl delete job backend-migrate chat-init -n "${NAMESPACE}" --ignore-not-found
kubectl apply -f "${tmp_dir}/backend-migration-job.yaml"
kubectl apply -f "${tmp_dir}/chat-init-job.yaml"
kubectl wait --for=condition=complete job/backend-migrate -n "${NAMESPACE}" --timeout=300s
kubectl wait --for=condition=complete job/chat-init -n "${NAMESPACE}" --timeout=300s

kubectl apply -f "${tmp_dir}/backend.yaml"
if [[ -n "${FRONTEND_IMAGE}" ]]; then
  kubectl apply -f "${tmp_dir}/frontend.yaml"
fi
kubectl apply -f "${tmp_dir}/chat.yaml"
kubectl apply -f "${tmp_dir}/backend-outbox-dispatcher.yaml"
kubectl apply -f "${tmp_dir}/backend-processing-worker.yaml"
if [[ -n "${AI_IMAGE}" ]]; then
  kubectl apply -f "${tmp_dir}/ai-service.yaml"
fi
kubectl apply -f k8s/app/autoscaling.yaml
kubectl apply -f "${tmp_dir}/ingress-alb.yaml"
if [[ -n "${FRONTEND_IMAGE}" ]]; then
  kubectl apply -f "${tmp_dir}/ingress-frontend-alb.yaml"
fi

if kubectl api-resources | grep -q '^servicemonitors'; then
  kubectl apply -f k8s/observability/service-monitors.yaml
  kubectl apply -f k8s/observability/prometheus-rules.yaml
fi

kubectl rollout status deployment/backend -n "${NAMESPACE}" --timeout=300s
if [[ -n "${FRONTEND_IMAGE}" ]]; then
  kubectl rollout status deployment/frontend -n "${NAMESPACE}" --timeout=300s
fi
kubectl rollout status deployment/chat-service -n "${NAMESPACE}" --timeout=300s
kubectl rollout status deployment/backend-outbox-dispatcher -n "${NAMESPACE}" --timeout=300s
kubectl rollout status deployment/backend-processing-worker -n "${NAMESPACE}" --timeout=300s
if [[ -n "${AI_IMAGE}" ]]; then
  kubectl rollout status deployment/ai-service -n "${NAMESPACE}" --timeout=900s
fi

if [[ -n "${API_HEALTH_URL:-}" ]]; then
  curl -fsS "${API_HEALTH_URL%/}/health/ready"
fi

if [[ -n "${CHAT_HEALTH_URL:-}" ]]; then
  curl -fsS "${CHAT_HEALTH_URL%/}/health/ready"
fi
