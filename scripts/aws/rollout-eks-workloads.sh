#!/usr/bin/env bash
# Restart existing EKS workloads without building or changing image tags.
set -euo pipefail

AWS_REGION="${AWS_REGION:-ap-southeast-1}"
EKS_CLUSTER_NAME="${EKS_CLUSTER_NAME:-internship-prod}"
K8S_NAMESPACE="${K8S_NAMESPACE:-internship}"
AI_DEPLOY_ENABLED="${AI_DEPLOY_ENABLED:-false}"
PROCESSING_WORKER_ENABLED="${PROCESSING_WORKER_ENABLED:-false}"
SAGEMAKER_ENDPOINT_NAME="${SAGEMAKER_ENDPOINT_NAME:-internship-qwen3-4b}"
PROCESSING_WORKER_REPLICAS="${PROCESSING_WORKER_REPLICAS:-1}"

rolled_out=()
sagemaker_status="not-checked"

require_bool() {
  local name="$1"
  local value="${!name:-false}"
  case "$value" in
    true|false) ;;
    *)
      echo "${name} must be true or false, got '${value}'." >&2
      exit 1
      ;;
  esac
}

deployment_exists() {
  kubectl get deployment "$1" --namespace "$K8S_NAMESPACE" >/dev/null 2>&1
}

restart_if_present() {
  local deployment="$1"
  if deployment_exists "$deployment"; then
    echo "==> Restarting deployment/${deployment}"
    kubectl rollout restart "deployment/${deployment}" --namespace "$K8S_NAMESPACE"
    rolled_out+=("$deployment")
  else
    echo "::warning::Deployment does not exist: ${deployment}"
  fi
}

ready_endpoint_addresses() {
  local service="$1"
  kubectl get endpoints "$service" \
    --namespace "$K8S_NAMESPACE" \
    -o jsonpath='{range .subsets[*].addresses[*]}{.ip}{" "}{end}' \
    2>/dev/null || true
}

describe_sagemaker_endpoint() {
  local output
  if output="$(aws sagemaker describe-endpoint \
    --endpoint-name "$SAGEMAKER_ENDPOINT_NAME" \
    --region "$AWS_REGION" \
    --query EndpointStatus \
    --output text 2>&1)"; then
    if [[ -z "$output" || "$output" == "None" ]]; then
      sagemaker_status="not-found"
    else
      sagemaker_status="$output"
    fi
  elif [[ "$output" == *"AccessDenied"* ]]; then
    sagemaker_status="access-denied"
    echo "::warning::Cannot describe SageMaker endpoint ${SAGEMAKER_ENDPOINT_NAME}; grant sagemaker:DescribeEndpoint to verify it during rollout."
  elif [[ "$output" == *"ValidationException"* || "$output" == *"Could not find endpoint"* ]]; then
    sagemaker_status="not-found"
  else
    sagemaker_status="unknown"
    echo "::warning::Could not describe SageMaker endpoint ${SAGEMAKER_ENDPOINT_NAME}: ${output}"
  fi
  echo "==> SageMaker endpoint ${SAGEMAKER_ENDPOINT_NAME}: ${sagemaker_status}"
}

write_outputs() {
  if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
    {
      echo "ROLLOUT_READY=true"
      echo "SAGEMAKER_STATUS=${sagemaker_status}"
    } >> "$GITHUB_OUTPUT"
  fi

  if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then
    {
      echo "## EKS rollout"
      echo
      echo "| Item | Value |"
      echo "|---|---|"
      echo "| Cluster | ${EKS_CLUSTER_NAME} |"
      echo "| Namespace | ${K8S_NAMESPACE} |"
      echo "| SageMaker endpoint | ${SAGEMAKER_ENDPOINT_NAME} |"
      echo "| SageMaker status | ${sagemaker_status} |"
      echo "| AI deploy enabled | ${AI_DEPLOY_ENABLED} |"
      echo "| Processing worker enabled | ${PROCESSING_WORKER_ENABLED} |"
      echo "| Restarted deployments | ${rolled_out[*]:-none} |"
    } >> "$GITHUB_STEP_SUMMARY"
  fi
}

require_bool AI_DEPLOY_ENABLED
require_bool PROCESSING_WORKER_ENABLED

if ! [[ "$PROCESSING_WORKER_REPLICAS" =~ ^[0-9]+$ ]] || [[ "$PROCESSING_WORKER_REPLICAS" -lt 1 ]]; then
  echo "PROCESSING_WORKER_REPLICAS must be a positive integer." >&2
  exit 1
fi

echo "==> Configuring kubeconfig for ${EKS_CLUSTER_NAME}"
aws eks update-kubeconfig \
  --name "$EKS_CLUSTER_NAME" \
  --region "$AWS_REGION"

kubectl cluster-info

echo "==> Verifying EKS compute"
if ! aws eks list-nodegroups \
  --cluster-name "$EKS_CLUSTER_NAME" \
  --region "$AWS_REGION" \
  --output table; then
  echo "::warning::Could not list EKS managed node groups. Continuing because rollout only requires kubectl node readiness. Grant eks:ListNodegroups to remove this warning."
fi

kubectl get nodes -o wide

node_total="$(kubectl get nodes --no-headers 2>/dev/null | wc -l | tr -d ' ')"
node_ready="$(
  kubectl get nodes --no-headers 2>/dev/null |
    awk '$2 ~ /(^|,)Ready(,|$)/ { count++ } END { print count + 0 }'
)"

if [[ "$node_total" -eq 0 ]]; then
  echo "::error::EKS has no worker nodes. Run mode=restore-compute first."
  exit 1
fi

if [[ "$node_ready" -ne "$node_total" ]]; then
  echo "::error::Only ${node_ready}/${node_total} node(s) are Ready."
  exit 1
fi

echo "==> EKS compute ready: ${node_ready}/${node_total}"

echo "==> Verifying core Kubernetes components"
kubectl rollout status deployment/coredns --namespace kube-system --timeout=300s
kubectl rollout status daemonset/aws-node --namespace kube-system --timeout=300s
kubectl rollout status daemonset/kube-proxy --namespace kube-system --timeout=300s

describe_sagemaker_endpoint

if [[ "$AI_DEPLOY_ENABLED" == "true" && "$sagemaker_status" != "InService" ]]; then
  echo "::warning::AI adapter will restart, but SageMaker endpoint is ${sagemaker_status}. AI calls will not work until the endpoint is InService."
fi

echo "==> Rolling out core application deployments"
restart_if_present backend
restart_if_present chat-service
restart_if_present backend-outbox-dispatcher

if [[ "$AI_DEPLOY_ENABLED" == "true" ]]; then
  restart_if_present ai-service
else
  echo "==> AI_DEPLOY_ENABLED=false; skipping ai-service rollout"
fi

if [[ "$PROCESSING_WORKER_ENABLED" == "true" ]]; then
  if [[ "$sagemaker_status" == "access-denied" ]]; then
    echo "::error::Processing worker cannot run until the workflow can verify SageMaker endpoint readiness. Grant sagemaker:DescribeEndpoint to the GitHub deploy role."
    exit 1
  fi

  if [[ "$sagemaker_status" != "InService" ]]; then
    echo "::error::Processing worker cannot run until SageMaker endpoint is InService. Current status: ${sagemaker_status}."
    exit 1
  fi

  ai_endpoints="$(ready_endpoint_addresses ai-service)"
  if [[ -z "$ai_endpoints" ]]; then
    echo "::error::ai-service has no Ready endpoint."
    exit 1
  fi

  echo "==> Scaling processing worker to ${PROCESSING_WORKER_REPLICAS}"
  kubectl scale deployment/backend-processing-worker \
    --replicas="$PROCESSING_WORKER_REPLICAS" \
    --namespace "$K8S_NAMESPACE"
  restart_if_present backend-processing-worker
else
  if deployment_exists backend-processing-worker; then
    echo "==> PROCESSING_WORKER_ENABLED=false; keeping backend-processing-worker at 0 replicas"
    kubectl scale deployment/backend-processing-worker \
      --replicas=0 \
      --namespace "$K8S_NAMESPACE"
  else
    echo "::warning::Deployment does not exist: backend-processing-worker"
  fi
  kubectl delete hpa backend-processing-worker --namespace "$K8S_NAMESPACE" --ignore-not-found
  kubectl delete pdb backend-processing-worker --namespace "$K8S_NAMESPACE" --ignore-not-found
fi

echo "==> Waiting for restarted deployments"
for deployment in "${rolled_out[@]}"; do
  kubectl rollout status "deployment/${deployment}" \
    --namespace "$K8S_NAMESPACE" \
    --timeout=600s
done

echo "==> Verifying services and endpoints"
kubectl get deployments,pods --namespace "$K8S_NAMESPACE" -o wide
kubectl get services,endpoints --namespace "$K8S_NAMESPACE"

if [[ "$AI_DEPLOY_ENABLED" == "true" ]]; then
  ai_endpoints="$(ready_endpoint_addresses ai-service)"
  if [[ -z "$ai_endpoints" ]]; then
    echo "::warning::ai-service exists but has no Ready endpoint."
  else
    echo "==> ai-service Ready endpoint(s): ${ai_endpoints}"
  fi
fi

write_outputs
