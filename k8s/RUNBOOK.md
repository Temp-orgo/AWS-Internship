# Chapter 9 Kubernetes/EKS Runbook

This runbook is for teammates who want to run the project from a clean laptop on Windows, macOS, or Linux.

Local Kubernetes runs on `kind` and uses in-cluster PostgreSQL, Redis, DynamoDB Local, frontend, backend, workers, chat, and optional AI service. Production/EKS uses AWS managed services and GitHub Actions.

## 0. What You Will Get

After a successful local run:

- Frontend: `http://app.internship.localhost:8080`
- API: `http://api.internship.localhost:8080/health/ready`
- Chat: `http://chat.internship.localhost:8080/health/ready`
- Backend port-forward fallback: `http://127.0.0.1:8001/health/ready`
- Chat port-forward fallback: `http://127.0.0.1:3002/health/ready`
- AI service fallback when enabled: `http://127.0.0.1:8010/health`
- Grafana: `http://127.0.0.1:3001`
- Kubernetes namespaces:
  - `internship` for app and local databases
  - `monitoring` for Prometheus, Grafana, Loki, Alloy, Tempo, and OTel Collector

The first full run can take 10-25 minutes because Docker images and Helm charts are downloaded.

AI service is opt-in for local Kubernetes. It loads Qwen model weights at startup, so enable it only after the `ai-models` PVC contains `qwen3-reranker-0.6b` and any parser model you plan to use, or after you build an AI image that expects the same `/app/models` layout.

## 0.1 Current Component Map

| Component | Local resource | Exposed by | Production equivalent |
| --- | --- | --- | --- |
| Frontend | `Deployment/frontend`, `Service/frontend` | `app.internship.localhost:8080` | ALB container route or S3/CloudFront |
| Backend API | `Deployment/backend`, `Service/backend` | `api.internship.localhost:8080` | EKS pods behind ALB |
| Processing worker | `Deployment/backend-processing-worker` | metrics service only | EKS worker pods |
| Outbox dispatcher | `Deployment/backend-outbox-dispatcher` | metrics service only | EKS dispatcher publishing SQS |
| Chat service | `Deployment/chat-service`, `Service/chat-service` | `chat.internship.localhost:8080` | EKS pods behind ALB |
| Postgres | `Deployment/postgres`, `Service/postgres` | cluster DNS only | RDS PostgreSQL |
| Redis | `Deployment/redis`, `Service/redis` | cluster DNS only | ElastiCache/Valkey |
| DynamoDB Local | `Deployment/dynamodb-local`, `Service/dynamodb-local` | cluster DNS only | DynamoDB tables |
| AI service | `Deployment/ai-service`, `Service/ai-service` | port-forward or cluster DNS | GPU EKS node group or external AI endpoint |

## 0.2 Integrate The AI Model Into kind

Skip this section until you have local model directories. The backend and processing workers run without AI, but parse/rerank jobs need `ai-service` plus model weights.

Expected local layout from the repository root:

```text
models/
  qwen3-reranker-0.6b/
  qwen3-4b-instruct/          # optional unless you need job/CV parser generation
```

Recommended local mode: run the AI service outside kind with Docker Compose and point kind workloads to `host.docker.internal`. This avoids copying the large CUDA image into every kind node.

```powershell
docker compose -f docker-compose.ai-service.yml up -d --build ai-service
Invoke-RestMethod http://127.0.0.1:8010/health

$tmp = Join-Path $env:TEMP 'internship-config-ai.yaml'
kubectl get configmap internship-config -n internship -o yaml | Set-Content $tmp
(Get-Content $tmp) -replace 'AI_SERVICE_BASE_URL: http://ai-service:8010','AI_SERVICE_BASE_URL: http://host.docker.internal:8010' | Set-Content $tmp
kubectl apply -f $tmp
kubectl rollout restart deployment/backend deployment/backend-processing-worker -n internship
kubectl rollout status deployment/backend -n internship --timeout=180s
kubectl rollout status deployment/backend-processing-worker -n internship --timeout=180s
```

Verify from inside the cluster:

```powershell
kubectl exec -n internship deployment/backend -- python -c "import urllib.request; print(urllib.request.urlopen('http://host.docker.internal:8010/health', timeout=20).read().decode())"
```

In-cluster mode is also supported when the kind cluster or EKS node group has enough disk, memory, and GPU runtime support.

Build and load the AI service image:

```powershell
docker build -t internship-ai-service:local -f Dockerfile.ai-service .
kind load docker-image internship-ai-service:local --name internship-local
```

Create the AI PVC and temporarily stop the AI deployment if it starts before models are copied:

```powershell
kubectl apply --validate=false -f k8s\app\ai-service.yaml
kubectl scale deployment/ai-service --replicas=0 -n internship
```

Start a temporary model-loader pod with the same `ai-models` PVC mounted read/write:

```powershell
kubectl apply --validate=false -f k8s\tools\ai-model-loader.yaml
kubectl wait --for=condition=Ready pod/ai-model-loader -n internship --timeout=120s
```

Copy model directories into the PVC:

```powershell
kubectl cp .\models\qwen3-reranker-0.6b internship/ai-model-loader:/models/qwen3-reranker-0.6b
kubectl cp .\models\qwen3-4b-instruct internship/ai-model-loader:/models/qwen3-4b-instruct
kubectl exec -n internship ai-model-loader -- chmod -R a+rX /models
kubectl delete pod ai-model-loader -n internship
```

Start and verify the AI service:

```powershell
kubectl scale deployment/ai-service --replicas=1 -n internship
kubectl rollout status deployment/ai-service -n internship --timeout=900s
kubectl port-forward service/ai-service 8010:8010 -n internship
```

In another terminal:

```powershell
Invoke-RestMethod http://127.0.0.1:8010/health
```

If the parser model is not available yet, keep `JOB_PARSER_PRELOAD=false`; the reranker health endpoint can still be used to verify the service boots.

## 1. Prerequisites

Use a terminal opened at the repository root.

```text
C:\disk D\Internship-Application          # Windows example
~/code/Internship-Application             # macOS/Linux example
```

Required tools:

- Git
- Docker Desktop or Docker Engine
- kubectl
- kind
- Helm

Recommended Docker Desktop resources:

- CPU: 4 cores minimum, 6+ better
- Memory: 8 GB minimum, 12+ GB better
- Disk: 20 GB free

Docker Desktop Kubernetes does not need to be enabled. `kind` creates its own cluster inside Docker.

## 2. Install Tools

### Windows

Install with `winget` from PowerShell:

```powershell
winget install Git.Git
winget install Docker.DockerDesktop
winget install Kubernetes.kubectl
winget install Kubernetes.kind
winget install Helm.Helm
```

Restart PowerShell after installing. Then check:

```powershell
git --version
docker version
kubectl version --client
kind version
helm version
```

If `kind` is installed but not on `PATH`, this repo's PowerShell script also checks:

```powershell
$env:USERPROFILE\bin\kind.exe
```

### macOS

Install with Homebrew:

```bash
brew install git kubectl kind helm
brew install --cask docker
```

Open Docker Desktop once and wait until it says Docker is running. Then check:

```bash
git --version
docker version
kubectl version --client
kind version
helm version
```

### Linux

Use your package manager for Docker, Git, and curl. For Kubernetes tools:

```bash
brew install kubectl kind helm
```

Linux without Homebrew is fine too; just install the official `kubectl`, `kind`, and `helm` binaries and make sure they are on `PATH`.

## 3. Before You Run

Make sure ports `8080` and `8443` are free. Local ingress uses them.

Windows:

```powershell
Get-NetTCPConnection -LocalPort 8080,8443 -State Listen -ErrorAction SilentlyContinue |
  Select-Object LocalAddress,LocalPort,OwningProcess
```

macOS/Linux:

```bash
lsof -nP -iTCP:8080 -sTCP:LISTEN
lsof -nP -iTCP:8443 -sTCP:LISTEN
```

If the old Docker Compose stack is running, stop it first so it does not compete for ports or CPU:

Windows:

```powershell
docker compose -f docker-compose.yml -f docker-compose.observability.yml stop
```

macOS/Linux:

```bash
docker compose -f docker-compose.yml -f docker-compose.observability.yml stop
```

The local secret file is created automatically from `k8s/app/secret.local.example.yaml` if it does not exist:

```text
k8s/app/secret.local.yaml
```

Keep it local. Do not commit real secrets.

## 4. Quick Start

### Windows PowerShell

From the repository root:

```powershell
Set-ExecutionPolicy -Scope Process Bypass -Force
.\scripts\k8s\deploy-local.ps1 -RecreateCluster
```

For a faster app-only rerun after the cluster already exists:

```powershell
.\scripts\k8s\deploy-local.ps1 -SkipCluster -SkipObservability
```

For a lightweight laptop run without Grafana/Loki/Tempo:

```powershell
.\scripts\k8s\deploy-local.ps1 -RecreateCluster -SkipObservability
```

To deploy the AI service too, first populate the `ai-models` PVC or use an AI image compatible with `/app/models`, then run:

```powershell
.\scripts\k8s\deploy-local.ps1 -RecreateCluster -IncludeAi
```

### macOS/Linux

From the repository root:

```bash
chmod +x scripts/k8s/deploy-local.sh
./scripts/k8s/deploy-local.sh --recreate-cluster
```

For a faster app-only rerun after the cluster already exists:

```bash
./scripts/k8s/deploy-local.sh --skip-cluster --skip-observability
```

For a lightweight laptop run without Grafana/Loki/Tempo:

```bash
./scripts/k8s/deploy-local.sh --recreate-cluster --skip-observability
```

To deploy the AI service too:

```bash
./scripts/k8s/deploy-local.sh --recreate-cluster --include-ai
```

## 5. Verify The App

Check Kubernetes resources:

Windows:

```powershell
kubectl get pods,svc,ingress,hpa,pdb -n internship
kubectl wait --for=condition=complete job/backend-migrate job/chat-init -n internship --timeout=30s
```

macOS/Linux:

```bash
kubectl get pods,svc,ingress,hpa,pdb -n internship
kubectl wait --for=condition=complete job/backend-migrate job/chat-init -n internship --timeout=30s
```

Expected:

- `frontend` pods are `Running`
- `backend` pods are `Running`
- `backend-processing-worker` pods are `Running`
- `chat-service` pods are `Running`
- `backend-migrate` is `Completed`
- `chat-init` is `Completed`
- HPA shows CPU values after one metrics-server scrape cycle

Health through local ingress:

Windows:

```powershell
Invoke-RestMethod -Headers @{ Host = "app.internship.localhost" } http://127.0.0.1:8080/
Invoke-RestMethod http://api.internship.localhost:8080/health/ready
Invoke-RestMethod http://chat.internship.localhost:8080/health/ready
```

macOS/Linux:

```bash
curl --noproxy '*' -H 'Host: app.internship.localhost' http://127.0.0.1:8080/
curl --noproxy '*' http://api.internship.localhost:8080/health/ready
curl --noproxy '*' http://chat.internship.localhost:8080/health/ready
```

Expected API response:

```json
{"status":"ready","service":"internship-api","dependencies":{"postgres":true}}
```

Expected chat response:

```json
{"status":"ready","dependencies":{"redis":true,"dynamodb":true}}
```

## 6. Port-Forward Fallback

Use this when ingress is being debugged or ports `8080/8443` are not available.

Windows, use two terminal windows:

For frontend:

```powershell
kubectl port-forward service/frontend 5173:5173 -n internship
```

```powershell
Invoke-WebRequest http://127.0.0.1:5173/ -UseBasicParsing
```

For backend:

```powershell
kubectl port-forward service/backend 8001:8000 -n internship
```

```powershell
Invoke-RestMethod http://127.0.0.1:8001/health/ready
```

Then for chat:

```powershell
kubectl port-forward service/chat-service 3002:3000 -n internship
```

```powershell
Invoke-RestMethod http://127.0.0.1:3002/health/ready
```

Then for AI when it was deployed:

```powershell
kubectl port-forward service/ai-service 8010:8010 -n internship
```

```powershell
Invoke-RestMethod http://127.0.0.1:8010/health
```

macOS/Linux:

```bash
kubectl port-forward service/frontend 5173:5173 -n internship
curl --noproxy '*' http://127.0.0.1:5173/
```

```bash
kubectl port-forward service/backend 8001:8000 -n internship
curl --noproxy '*' http://127.0.0.1:8001/health/ready
```

```bash
kubectl port-forward service/chat-service 3002:3000 -n internship
curl --noproxy '*' http://127.0.0.1:3002/health/ready
```

```bash
kubectl port-forward service/ai-service 8010:8010 -n internship
curl --noproxy '*' http://127.0.0.1:8010/health
```

`kubectl port-forward` is a long-running command. Keep it open while you send the request from another terminal.

## 7. Observability

Check monitoring pods:

```bash
kubectl get pods,svc,servicemonitor,prometheusrule -n monitoring
```

Open Grafana:

Windows:

```powershell
kubectl port-forward service/kube-prometheus-stack-grafana 3001:80 -n monitoring
```

macOS/Linux:

```bash
kubectl port-forward service/kube-prometheus-stack-grafana 3001:80 -n monitoring
```

Then open:

```text
http://127.0.0.1:3001
```

Local login:

```text
admin / admin123
```

Prometheus target check:

Windows:

```powershell
$job = Start-Job -ScriptBlock { kubectl port-forward service/kube-prometheus-stack-prometheus 9092:9090 -n monitoring }
Start-Sleep -Seconds 8
$targets = Invoke-RestMethod "http://127.0.0.1:9092/api/v1/targets?state=active"
$targets.data.activeTargets |
  Where-Object { $_.labels.namespace -eq "internship" -or $_.discoveredLabels.__meta_kubernetes_namespace -eq "internship" } |
  Select-Object @{Name="job";Expression={$_.labels.job}}, @{Name="instance";Expression={$_.labels.instance}}, health, lastError
Stop-Job $job
Remove-Job $job
```

macOS/Linux:

```bash
kubectl port-forward service/kube-prometheus-stack-prometheus 9092:9090 -n monitoring
```

In another terminal:

```bash
curl --noproxy '*' "http://127.0.0.1:9092/api/v1/targets?state=active"
```

Expected internship targets:

- `backend` is `up`
- `backend-processing-worker` is `up`
- `chat-service` is `up`

Tempo trace smoke test:

```bash
curl --noproxy '*' http://api.internship.localhost:8080/openapi.json >/dev/null
curl --noproxy '*' http://chat.internship.localhost:8080/api/status >/dev/null
kubectl port-forward service/tempo 3201:3200 -n monitoring
curl --noproxy '*' http://127.0.0.1:3201/metrics | grep tempo_distributor_spans_received_total
```

Loki smoke test:

```bash
kubectl port-forward service/loki-gateway 3101:80 -n monitoring
curl --noproxy '*' -G "http://127.0.0.1:3101/loki/api/v1/query_range" --data-urlencode 'query={namespace="internship"}' --data-urlencode 'limit=5'
```

## 8. Daily Development Loop

After code changes in frontend, backend, processing worker, or chat:

Windows:

```powershell
.\scripts\k8s\deploy-local.ps1 -SkipCluster -SkipObservability
```

macOS/Linux:

```bash
./scripts/k8s/deploy-local.sh --skip-cluster --skip-observability
```

If behavior does not change after a rebuild, make sure the image was loaded into kind and the deployment restarted:

```bash
kind load docker-image internship-api:local --name internship-local
kind load docker-image internship-chat:local --name internship-local
kind load docker-image internship-frontend:local --name internship-local
kubectl rollout restart deployment/frontend deployment/backend deployment/backend-processing-worker deployment/chat-service -n internship
```

For AI service changes, build and load the AI image only when the model volume is prepared:

```bash
docker build -t internship-ai-service:local -f Dockerfile.ai-service .
kind load docker-image internship-ai-service:local --name internship-local
kubectl apply -f k8s/app/ai-service.yaml
kubectl rollout restart deployment/ai-service -n internship
```

## 9. Reset Or Clean Up

Full local reset:

Windows:

```powershell
kind delete cluster --name internship-local
.\scripts\k8s\deploy-local.ps1 -RecreateCluster
```

macOS/Linux:

```bash
kind delete cluster --name internship-local
./scripts/k8s/deploy-local.sh --recreate-cluster
```

Stop local Docker Compose stack if it was started separately:

```bash
docker compose -f docker-compose.yml -f docker-compose.observability.yml stop
```

Delete unused Docker data only when you understand the impact:

```bash
docker system df
```

## 10. Troubleshooting

### `kind` cannot bind port 8080 or 8443

Another process is already listening.

Windows:

```powershell
Get-NetTCPConnection -LocalPort 8080,8443 -State Listen -ErrorAction SilentlyContinue |
  Select-Object LocalAddress,LocalPort,OwningProcess
Get-Process -Id <PID>
```

macOS/Linux:

```bash
lsof -nP -iTCP:8080 -sTCP:LISTEN
lsof -nP -iTCP:8443 -sTCP:LISTEN
```

Stop the process or use port-forward fallback.

### Ingress does not answer, but pods are healthy

Check these:

```bash
docker ps --filter name=internship-local-control-plane
kubectl get svc -n ingress-nginx ingress-nginx-controller -o wide
kubectl describe ingress frontend backend chat-service -n internship
kubectl logs -n ingress-nginx -l app.kubernetes.io/component=controller --tail=120
```

Expected Docker port mapping:

```text
127.0.0.1:8080->30080/tcp
127.0.0.1:8443->30443/tcp
```

### HPA shows `<unknown>`

Metrics-server may need one or two scrape cycles.

```bash
kubectl get apiservice v1beta1.metrics.k8s.io
kubectl top pods -n internship
kubectl describe hpa frontend backend backend-processing-worker chat-service -n internship
```

If metrics-server is not available, inspect:

```bash
kubectl logs deployment/metrics-server -n kube-system --tail=120
```

### Health check returns 404 on localhost

You may be hitting another local process instead of the kind service. Prefer explicit `127.0.0.1` for port-forward checks and inspect port ownership.

Windows:

```powershell
Get-NetTCPConnection -LocalPort 8001,3000,3002 -State Listen -ErrorAction SilentlyContinue |
  Select-Object LocalAddress,LocalPort,OwningProcess
```

macOS/Linux:

```bash
lsof -nP -iTCP:8001 -sTCP:LISTEN
lsof -nP -iTCP:3000 -sTCP:LISTEN
lsof -nP -iTCP:3002 -sTCP:LISTEN
```

### Pods still run old code

Rebuilding a Docker image is not enough for kind. Load the image and restart the deployment:

```bash
docker build -t internship-api:local ./backend
docker build -t internship-chat:local ./chat-service
docker build -t internship-frontend:local ./frontend
kind load docker-image internship-api:local --name internship-local
kind load docker-image internship-chat:local --name internship-local
kind load docker-image internship-frontend:local --name internship-local
kubectl rollout restart deployment/frontend deployment/backend deployment/backend-processing-worker deployment/chat-service -n internship
```

### AI service pod crashes on startup

The AI service loads the reranker model during FastAPI startup. A CrashLoop usually means the model directory is missing from `/app/models/qwen3-reranker-0.6b`, the model is too large for the node, or CUDA was requested on a CPU-only machine.

Inspect:

```bash
kubectl logs deployment/ai-service -n internship --tail=120
kubectl describe pod -n internship -l app=ai-service
kubectl get pvc ai-models -n internship
```

For CPU-only local tests, keep `QWEN_RERANKER_DEVICE=auto` or `cpu`. For production GPU nodes, use `cuda` only when the node runtime exposes NVIDIA devices.

### Laptop is slow or pods restart

Run the app without observability first:

Windows:

```powershell
.\scripts\k8s\deploy-local.ps1 -RecreateCluster -SkipObservability
```

macOS/Linux:

```bash
./scripts/k8s/deploy-local.sh --recreate-cluster --skip-observability
```

Then install observability later:

Windows:

```powershell
.\scripts\k8s\deploy-local.ps1 -SkipCluster -SkipImages
```

macOS/Linux:

```bash
./scripts/k8s/deploy-local.sh --skip-cluster --skip-images
```

## 11. EKS Deployment

Most teammates do not need this for local development. Use this section only when deploying to AWS.

Required AWS resources:

- EKS cluster
- AWS Load Balancer Controller
- ECR repositories for backend, chat, and optionally frontend and AI service
- RDS PostgreSQL
- DynamoDB tables
- ElastiCache/Valkey Redis
- SQS Standard queue for transactional outbox production transport
- S3 bucket and CloudFront distribution for frontend, or an ALB frontend host when running frontend in Kubernetes
- GPU-capable node group or external AI endpoint when using AI parse/rerank in production
- GitHub OIDC role for deploy workflow

GitHub Environment secrets:

- `AWS_ROLE_TO_ASSUME`
- `SECRET_KEY`
- `DATABASE_URL`
- `REDIS_URL`
- `S3_BUCKET` when uploads use S3
- `AI_SERVICE_API_KEY` when the AI provider requires a shared secret

GitHub Environment variables:

- `AWS_REGION`
- `EKS_CLUSTER_NAME`
- `ECR_REPOSITORY_BACKEND`
- `ECR_REPOSITORY_CHAT`
- `ECR_REPOSITORY_FRONTEND` when deploying frontend in Kubernetes
- `ECR_REPOSITORY_AI` when deploying AI service in Kubernetes
- `FRONTEND_ORIGIN`
- `APP_HOST` when deploying frontend in Kubernetes
- `API_HOST`
- `CHAT_HOST`
- `AI_SERVICE_BASE_URL`
- `FRONTEND_IMAGE` when deploying frontend in Kubernetes
- `AI_IMAGE` when deploying AI service in Kubernetes
- `IRSA_ROLE_ARN`
- `VITE_API_BASE_URL`
- `VITE_CHAT_API_BASE_URL`
- `FRONTEND_BUCKET`
- `CLOUDFRONT_DISTRIBUTION_ID`

Deploy backend/chat/processing worker manually from GitHub Actions:

```text
Actions -> Deploy EKS -> Run workflow
```

Deploy frontend:

```text
Actions -> Deploy Frontend -> Run workflow
```

The backend/chat workflow builds and pushes SHA-tagged images to ECR, updates kubeconfig, applies manifests, runs migration/init jobs, rolls out API, processing-worker, outbox-dispatcher, and chat deployments, and optionally smoke-tests public health URLs. `scripts/k8s/deploy-eks.sh` also supports `FRONTEND_IMAGE` and `AI_IMAGE`; when those variables are set it applies the frontend and AI Kubernetes manifests too.

The frontend workflow can either build Vite with production API/chat URLs, upload `frontend/dist` to S3, and invalidate CloudFront, or publish a frontend container image and set `FRONTEND_IMAGE` plus `APP_HOST` for an ALB-backed Kubernetes frontend.

## 12. Maintainer Checks

Before opening a PR:

Windows:

```powershell
python -m py_compile backend\app\main.py backend\app\core\tracing.py
Push-Location chat-service; npm run check; Pop-Location
Push-Location frontend; npm run build; Pop-Location
.\scripts\check-infra.ps1 -SecretsMode Staged
git diff --check
```

macOS/Linux:

```bash
python -m py_compile backend/app/main.py backend/app/core/tracing.py
(cd chat-service && npm run check)
(cd frontend && npm run build)
bash scripts/check-infra.sh --staged-secrets
git diff --check
```

The infra gate runs Hadolint, ShellCheck, Docker Compose config validation, Kubeconform, optional Kustomize/Helm checks, actionlint, Trivy HIGH/CRITICAL scans, and Gitleaks staged-secret detection. To run it automatically before commits, enable the checked-in hook once:

```bash
git config core.hooksPath .githooks
```
