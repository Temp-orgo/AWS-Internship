# Local Service And Component Map

This document describes the current local architecture after the kind deployment and AI integration.

## Current Local Runtime

There are two local runtimes working together:

1. `kind` Kubernetes cluster `internship-local` runs the core platform.
2. Docker Compose runs the GPU AI service externally and exposes it on the host at `127.0.0.1:8010`.

The backend and processing worker pods in kind call the external AI service through:

```text
AI_SERVICE_BASE_URL=http://host.docker.internal:8010
```

This avoids loading a very large CUDA AI image into every kind node during local development. The in-cluster `ai-service` manifest is still available for production-like GPU node deployments.

## Running Components

| Component | Runtime | Kubernetes/Docker resource | Main files | Local endpoint |
| --- | --- | --- | --- | --- |
| Frontend | kind | `Deployment/frontend`, `Service/frontend`, `Ingress/frontend` | `frontend/`, `frontend/Dockerfile`, `k8s/app/frontend.yaml` | `http://app.internship.localhost:8080` |
| Backend API | kind | `Deployment/backend`, `Service/backend`, `Ingress/backend` | `backend/app/main.py`, `k8s/app/backend.yaml` | `http://api.internship.localhost:8080` |
| Processing worker | kind | `Deployment/backend-processing-worker`, `Service/backend-processing-worker` | `backend/app/workers/processing_worker.py`, `k8s/app/backend-processing-worker.yaml` | metrics only, port `9102` inside cluster |
| Outbox dispatcher | kind | `Deployment/backend-outbox-dispatcher`, `Service/backend-outbox-dispatcher` | `backend/app/workers/outbox_dispatcher.py`, `k8s/app/backend-outbox-dispatcher.yaml` | metrics only, port `9101` inside cluster |
| Chat service | kind | `Deployment/chat-service`, `Service/chat-service`, `Ingress/chat-service` | `chat-service/server.js`, `k8s/app/chat.yaml` | `http://chat.internship.localhost:8080` |
| PostgreSQL | kind | `Deployment/postgres`, `Service/postgres`, `PVC/postgres-data` | `k8s/app/dependencies.yaml` | cluster DNS `postgres:5432` |
| Redis | kind | `Deployment/redis`, `Service/redis` | `k8s/app/dependencies.yaml` | cluster DNS `redis:6379` |
| DynamoDB Local | kind | `Deployment/dynamodb-local`, `Service/dynamodb-local`, `PVC/dynamodb-data` | `k8s/app/dependencies.yaml` | cluster DNS `dynamodb-local:8000` |
| AI service | Docker Compose | `internship-application-ai-service-1` | `ai_service/`, `Dockerfile.ai-service`, `docker-compose.ai-service.yml` | `http://127.0.0.1:8010` |
| AI service, in-cluster option | kind | `Deployment/ai-service`, `Service/ai-service`, `PVC/ai-models` | `k8s/app/ai-service.yaml`, `k8s/tools/ai-model-loader.yaml` | cluster DNS `ai-service:8010` when enabled |
| Ingress controller | kind | `ingress-nginx-controller` | `k8s/platform/ingress-nginx-values.yaml` | host port `8080` to nodePort `30080` |
| Metrics server | kind | `metrics-server` | `k8s/platform/metrics-server-values.yaml` | Kubernetes metrics API |

## Current Request Flow

```mermaid
flowchart TB
	Browser[Browser]

	subgraph Host[Windows / Docker Desktop host]
		AiDocker[Docker Compose ai-service<br/>127.0.0.1:8010]
	end

	subgraph Kind[kind cluster: internship-local]
		Nginx[ingress-nginx<br/>127.0.0.1:8080]

		subgraph App[namespace: internship]
			Frontend[frontend pods x2]
			Backend[backend pods x2]
			Worker[processing-worker pods x2]
			Outbox[outbox-dispatcher pod x1]
			Chat[chat-service pods x2]
			Postgres[(PostgreSQL)]
			Redis[(Redis)]
			Dynamo[(DynamoDB Local)]
		end
	end

	Browser -->|app.internship.localhost| Nginx --> Frontend
	Browser -->|api.internship.localhost| Nginx --> Backend
	Browser -->|chat.internship.localhost| Nginx --> Chat

	Frontend --> Backend
	Frontend --> Chat

	Backend --> Postgres
	Worker --> Postgres
	Outbox --> Postgres
	Worker -->|host.docker.internal:8010| AiDocker
	Backend -->|host.docker.internal:8010| AiDocker

	Chat --> Redis
	Chat --> Dynamo
```

## Backend And AI Integration

The backend and processing worker read `AI_SERVICE_BASE_URL` from `internship-config`.

Current local value:

```text
http://host.docker.internal:8010
```

Relevant code paths:

| Flow | Backend file | AI endpoint |
| --- | --- | --- |
| Job parsing | `backend/app/services/job_parser_client.py` | `POST /parse-job` |
| CV parsing | `backend/app/services/cv_parser_client.py` | `POST /parse-cv` |
| Application rerank/matching | `backend/app/services/processing_executors.py` | `POST /match-applications` |

AI service endpoints:

| Endpoint | Purpose |
| --- | --- |
| `GET /health` | Health and model load state |
| `GET /health/parser` | Parser model configuration state |
| `POST /parse-job` | Extract structured job profile |
| `POST /parse-cv` | Extract structured candidate profile |
| `POST /match-applications` | Match parsed CV profiles against parsed job profile |
| `POST /rerank` | Standalone rerank smoke tests |
| `POST /cv-job/group-score` | Group scoring smoke tests |

## Current Health Checks

Use these commands from the repository root:

```powershell
Invoke-WebRequest -Headers @{ Host = 'app.internship.localhost' } http://127.0.0.1:8080/ -UseBasicParsing
Invoke-RestMethod -Headers @{ Host = 'api.internship.localhost' } http://127.0.0.1:8080/health/ready
Invoke-RestMethod -Headers @{ Host = 'chat.internship.localhost' } http://127.0.0.1:8080/health/ready
Invoke-RestMethod http://127.0.0.1:8010/health
```

Expected AI health shape:

```json
{
  "status": "ok",
  "model_loaded": true,
  "device": "cuda",
  "gpu": "NVIDIA GeForce RTX 3060 Laptop GPU"
}
```

## How To Start The Current Local Architecture

Start Docker Desktop first, then run:

```powershell
# Start core kind stack without the heavy monitoring stack.
.\scripts\k8s\deploy-local.ps1 -RecreateCluster -SkipObservability

# Start AI outside kind with local model mount.
docker compose -f docker-compose.ai-service.yml up -d --build ai-service

# Point kind backend and worker to the host AI service.
$tmp = Join-Path $env:TEMP 'internship-config-ai.yaml'
kubectl get configmap internship-config -n internship -o yaml | Set-Content $tmp
(Get-Content $tmp) -replace 'AI_SERVICE_BASE_URL: http://ai-service:8010','AI_SERVICE_BASE_URL: http://host.docker.internal:8010' | Set-Content $tmp
kubectl apply -f $tmp
kubectl rollout restart deployment/backend deployment/backend-processing-worker -n internship
kubectl rollout status deployment/backend -n internship --timeout=180s
kubectl rollout status deployment/backend-processing-worker -n internship --timeout=180s

# Seed demo users and data.
kubectl exec -n internship deployment/backend -- python -m app.seed
```

## In-Cluster AI Option

Use in-cluster AI only when the kind cluster has enough disk and memory/GPU runtime support.

Files:

```text
k8s/app/ai-service.yaml
k8s/tools/ai-model-loader.yaml
```

High-level steps:

```powershell
docker build -t internship-ai-service:local -f Dockerfile.ai-service .
kind load docker-image internship-ai-service:local --name internship-local
kubectl apply --validate=false -f k8s\app\ai-service.yaml
kubectl scale deployment/ai-service --replicas=0 -n internship
kubectl apply --validate=false -f k8s\tools\ai-model-loader.yaml
kubectl cp .\models\qwen3-reranker-0.6b internship/ai-model-loader:/models/qwen3-reranker-0.6b
kubectl cp .\models\qwen3-4b-instruct internship/ai-model-loader:/models/qwen3-4b-instruct
kubectl delete pod ai-model-loader -n internship
kubectl scale deployment/ai-service --replicas=1 -n internship
```

For this machine, the external Docker Compose AI mode is currently the practical local mode because the AI image is large.

## Production Component Mapping

| Local component | Production target |
| --- | --- |
| `frontend` | S3/CloudFront or frontend container behind ALB |
| `backend` | EKS deployment behind ALB |
| `backend-processing-worker` | EKS deployment, private access to RDS and AI endpoint |
| `backend-outbox-dispatcher` | EKS deployment publishing to SQS |
| `chat-service` | EKS deployment behind ALB with sticky target group |
| `postgres` | Amazon RDS PostgreSQL |
| `redis` | ElastiCache/Valkey Redis |
| `dynamodb-local` | DynamoDB tables |
| external Docker AI service | GPU EKS node group or external GPU inference endpoint |
