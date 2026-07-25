# Internship Application Platform

Full-stack internship application platform with candidate/HR workflows, document upload, CV-job matching, realtime chat, local Kubernetes, and an EKS deployment path.

The current architecture is centered on Kubernetes:

- Local demo/dev: `kind` cluster named `internship-local`.
- Local app dependencies: PostgreSQL, Redis, and DynamoDB Local in Kubernetes.
- Backend: FastAPI + SQLAlchemy + Alembic.
- Chat: Node.js + Express + Socket.IO + Redis adapter + DynamoDB tables.
- Frontend: React + Vite, run locally in dev, deployed in local Kubernetes, and deployable either behind ALB or through S3/CloudFront in production.
- AI service: standalone FastAPI Qwen service, deployable to Kubernetes when model weights are available.
- Observability: Prometheus, Grafana, Loki, Alloy, OpenTelemetry Collector, and Tempo.
- Production path: EKS + ALB + ECR + RDS PostgreSQL + DynamoDB + ElastiCache/Valkey + S3 + CloudFront + GitHub Actions OIDC.

## Quick Links

- Kubernetes runbook: [k8s/RUNBOOK.md](k8s/RUNBOOK.md)
- Direct terminal runbook: [LOCAL_TERMINAL_RUNBOOK.md](LOCAL_TERMINAL_RUNBOOK.md)
- Local Kubernetes script for Windows: [scripts/k8s/deploy-local.ps1](scripts/k8s/deploy-local.ps1)
- Local Kubernetes script for macOS/Linux: [scripts/k8s/deploy-local.sh](scripts/k8s/deploy-local.sh)
- EKS deploy script: [scripts/k8s/deploy-eks.sh](scripts/k8s/deploy-eks.sh)
- GitHub Actions workflows: [.github/workflows](.github/workflows)

## Kubernetes Component Architecture

Local Kubernetes runs the same service boundaries used for the production path. The local cluster is a `kind` cluster with one control-plane node and two worker nodes.

| Component | Local Kubernetes resource | Purpose | Production equivalent |
| --- | --- | --- | --- |
| Frontend | `Deployment/frontend`, `Service/frontend`, host `app.internship.localhost` | React/Vite UI | ALB-hosted container or S3/CloudFront |
| Backend API | `Deployment/backend`, `Service/backend`, host `api.internship.localhost` | FastAPI REST API, auth, HR/candidate workflows | EKS pods behind ALB |
| Processing worker | `Deployment/backend-processing-worker` | Claims async parse/rerank/document jobs from Postgres | EKS pods using RDS and AI endpoint |
| Outbox dispatcher | `Deployment/backend-outbox-dispatcher` | Claims transactional outbox events | EKS pod publishing to SQS |
| Chat service | `Deployment/chat-service`, `Service/chat-service`, host `chat.internship.localhost` | REST + Socket.IO realtime chat | EKS pods behind ALB |
| PostgreSQL | `Deployment/postgres`, `Service/postgres` | Local backend database | RDS PostgreSQL |
| Redis | `Deployment/redis`, `Service/redis` | Socket.IO adapter pub/sub | ElastiCache/Valkey Redis |
| DynamoDB Local | `Deployment/dynamodb-local`, `Service/dynamodb-local` | Local chat tables | DynamoDB tables |
| AI service | `Deployment/ai-service`, `Service/ai-service` | Qwen parse/rerank/match provider | GPU-capable EKS node group or external AI endpoint |
| Observability | `monitoring` namespace | Metrics, logs, traces, dashboards | Managed or self-hosted observability stack |

AI service is not deployed by default because it loads large model weights at startup. Use the `IncludeAi` or `--include-ai` path only after the `ai-models` PVC contains the model directories or your AI image provides the same `/app/models` layout.

```mermaid
flowchart TB
  Browser[Browser or test client]

  subgraph Kind[Kind cluster internship-local]
    Ingress[ingress-nginx]

    subgraph App[namespace internship]
      Frontend[frontend pods]
      Backend[backend pods x2]
      Worker[processing worker pods]
      Outbox[outbox dispatcher]
      Chat[chat-service pods]
      AI[ai-service optional]
      Postgres[(Postgres)]
      Redis[(Redis)]
      Dynamo[(DynamoDB Local)]
    end

    subgraph Obs[namespace monitoring]
      Prometheus[Prometheus]
      Grafana[Grafana]
      Loki[Loki]
      OTel[OTel Collector]
      Tempo[Tempo]
    end
  end

  Browser --> Ingress
  Ingress --> Frontend
  Ingress --> Backend
  Ingress --> Chat
  Frontend --> Backend
  Frontend --> Chat
  Backend --> Postgres
  Worker --> Postgres
  Worker -. parse and match .-> AI
  Outbox --> Postgres
  Chat --> Redis
  Chat --> Dynamo
  Prometheus --> Backend
  Prometheus --> Worker
  Prometheus --> Chat
  Backend -. traces .-> OTel --> Tempo
  Chat -. traces .-> OTel
  Grafana --> Prometheus
  Grafana --> Loki
  Grafana --> Tempo
```

## New Developer Setup

Use this section first when you clone the repository on a new machine. Start with
Docker Compose because it creates PostgreSQL, Redis, DynamoDB Local, backend,
chat-service, and frontend together. Use the Kubernetes path after the Compose
path works.

### Required Tools

| Tool | Recommended version | Required for |
| --- | --- | --- |
| Git | Current stable | Cloning and commits |
| Docker Desktop or Docker Engine | Current stable with Compose v2 | First run, local dependencies, CI smoke parity |
| Node.js | `22.x` | Frontend and chat-service local commands |
| Python | `3.12.x` | Backend and repository quality commands |
| kubectl | Current stable | Local Kubernetes mode |
| kind | Current stable | Local Kubernetes mode |
| Helm | Current stable | Local Kubernetes observability installs |

Verify the tools before running the app:

```powershell
git --version
docker version
docker compose version
node --version
npm --version
py -3.12 --version
kubectl version --client
kind version
helm version
```

On macOS/Linux, use `python3.12 --version` instead of `py -3.12 --version`.
Docker Desktop must be open and fully started before any `docker compose`,
`docker build`, or `kind` command.

### Clone And Configure

```bash
git clone https://github.com/AWS-internship-26floor/AWS-Internship.git
cd AWS-Internship
```

Create the local Compose environment file:

```powershell
Copy-Item .env.example .env
```

macOS/Linux:

```bash
cp .env.example .env
```

For local development the example values are enough to boot. If you change
`SECRET_KEY`, keep every JWT secret value in local env files aligned with it.
The browser-facing URLs intentionally use `127.0.0.1` because it avoids common
Windows/WSL `localhost` listener surprises.

### Fastest First Run With Docker Compose

Run this from the repository root:

```bash
docker compose up -d --build db redis dynamodb-local backend chat-service frontend
```

Start the AI service only when local model weights exist under `models/`:

```bash
docker compose -f docker-compose.yml -f docker-compose.ai-service.yml up -d --build
```

Wait for health checks:

```bash
python scripts/ci/wait_for_http.py --timeout 180 --interval 5 http://127.0.0.1:8001/health/live http://127.0.0.1:8001/health/ready http://127.0.0.1:3000/health/live http://127.0.0.1:3000/health/ready
```

If Python is not installed yet, open these URLs manually in the browser:

```text
http://127.0.0.1:8001/health/ready
http://127.0.0.1:3000/health/ready
```

Seed demo data after backend is healthy:

```bash
docker compose exec backend python -m app.seed
```

Open the app:

```text
Frontend: http://127.0.0.1:5173
Backend:  http://127.0.0.1:8001
API docs: http://127.0.0.1:8001/docs
Chat:     http://127.0.0.1:3000
```

Demo logins after seeding:

```text
Candidate: demo@student.edu / password123
HR:        hr@company.com / password123
```

Useful Compose commands:

```bash
docker compose ps
docker compose logs -f backend
docker compose logs -f chat-service
docker compose logs -f frontend
docker compose down
```

Reset all Compose database state only when you intentionally want a clean
machine:

```bash
docker compose down -v --remove-orphans
```

### Local Kubernetes Mode

Stop the Compose app first if it is running:

```bash
docker compose down
```

Windows PowerShell:

```powershell
Set-ExecutionPolicy -Scope Process Bypass -Force
.\scripts\k8s\deploy-local.ps1 -RecreateCluster
```

To include the AI service, prepare the AI model PVC first and add `-IncludeAi`:

```powershell
.\scripts\k8s\deploy-local.ps1 -RecreateCluster -IncludeAi
```

macOS/Linux:

```bash
chmod +x scripts/k8s/deploy-local.sh
./scripts/k8s/deploy-local.sh --recreate-cluster
```

To include the AI service:

```bash
./scripts/k8s/deploy-local.sh --recreate-cluster --include-ai
```

Open the in-cluster frontend through local ingress:

```text
http://app.internship.localhost:8080
```

For active frontend development, you can still run Vite outside the cluster against local Kubernetes ingress:

```powershell
Push-Location frontend
npm ci
$env:VITE_API_BASE_URL = "http://api.internship.localhost:8080"
$env:VITE_CHAT_API_BASE_URL = "http://chat.internship.localhost:8080"
npm run dev -- --host 127.0.0.1
Pop-Location
```

macOS/Linux:

```bash
cd frontend
npm ci
VITE_API_BASE_URL=http://api.internship.localhost:8080 \
VITE_CHAT_API_BASE_URL=http://chat.internship.localhost:8080 \
npm run dev -- --host 127.0.0.1
```

Kubernetes health URLs:

```text
http://app.internship.localhost:8080
http://api.internship.localhost:8080/health/ready
http://chat.internship.localhost:8080/health/ready
```

Seed demo data in Kubernetes mode:

```bash
kubectl exec deployment/backend -n internship -- python -m app.seed
```

### Local Quality Checks

Run the same core checks before opening a PR.

Backend:

```powershell
Push-Location backend
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
$env:PYTHONPATH = (Get-Location).Path
$env:DATABASE_URL = "sqlite:///./test.db"
$env:SECRET_KEY = "test-secret"
python -m ruff format --check .
python -m ruff check .
python -m mypy app tests
python -m pytest
Pop-Location
```

macOS/Linux backend:

```bash
cd backend
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
PYTHONPATH="$PWD" DATABASE_URL="sqlite:///./test.db" SECRET_KEY="test-secret" \
  python -m pytest
python -m ruff format --check .
python -m ruff check .
python -m mypy app tests
```

Chat service:

```bash
cd chat-service
npm ci
npm run check
npm run lint
npm run format:check
npm run test:ci
```

Frontend:

```bash
cd frontend
npm ci
npm run build
```

Repository quality:

```bash
python -m pip install PyYAML==6.0.3 pre-commit==4.6.0
python scripts/ci/repository_quality.py
python -m pre_commit run --all-files --show-diff-on-failure
```

### Common First-Run Problems

| Symptom | Fix |
| --- | --- |
| `docker` cannot connect | Open Docker Desktop and wait until the engine is running. |
| Port already in use | Stop the other service or change the matching port in `.env`; check with `Get-NetTCPConnection -LocalPort 5173,8001,3000,8080 -State Listen` on Windows. |
| Backend cannot reach Postgres from Compose | Keep Compose `DATABASE_URL` pointed at `db:5432`; use `127.0.0.1:5432` only when running backend directly on the host. |
| Chat readiness fails | Ensure `redis` and `dynamodb-local` are running; restart with `docker compose up -d redis dynamodb-local chat-service`. |
| Browser works on `127.0.0.1` but not `localhost` | Use `127.0.0.1` for local checks when Windows/WSL resolves `localhost` to a different listener. |
| Kubernetes ingress returns `503` | Check `kubectl get pods,endpoints -n internship`; a `503` usually means no ready backend/chat pod, not a browser CORS issue. |
| kind runs stale code | Rebuild images, load them into `internship-local`, then restart deployments with the commands in the local Kubernetes section below. |

## Architecture

```mermaid
flowchart LR
    Browser["Browser"]
    Frontend["React + Vite frontend\nlocal dev: 5173\nprod: S3 + CloudFront"]

    subgraph LocalKind["Local kind cluster: internship-local"]
        Nginx["ingress-nginx\n127.0.0.1:8080"]
        Backend["FastAPI backend\n2+ pods, /metrics, OTLP"]
        Chat["Node Socket.IO chat\n2+ pods, /metrics, OTLP"]
        Postgres[("PostgreSQL")]
        Redis[("Redis")]
        DynamoLocal[("DynamoDB Local")]

        Prom["Prometheus"]
        Grafana["Grafana"]
        Loki["Loki"]
        Alloy["Alloy"]
        OTel["OpenTelemetry Collector"]
        Tempo["Tempo"]
    end

    Browser --> Frontend
    Frontend -->|"REST API"| Nginx
    Frontend -->|"Socket.IO / chat API"| Nginx
    Nginx --> Backend
    Nginx --> Chat
    Backend --> Postgres
    Chat --> Redis
    Chat --> DynamoLocal

    Backend -->|"metrics"| Prom
    Chat -->|"metrics"| Prom
    Backend -->|"traces"| OTel
    Chat -->|"traces"| OTel
    OTel --> Tempo
    Alloy -->|"pod logs"| Loki
    Prom --> Grafana
    Loki --> Grafana
    Tempo --> Grafana

    subgraph AWS["AWS production path"]
        ALB["AWS ALB ingress"]
        EKS["EKS"]
        ECR["ECR images"]
        RDS[("RDS PostgreSQL")]
        DDB[("DynamoDB")]
        Valkey[("ElastiCache / Valkey Redis")]
        S3["S3 frontend/assets"]
        CF["CloudFront"]
    end

    ECR --> EKS
    ALB --> EKS
    EKS --> RDS
    EKS --> DDB
    EKS --> Valkey
    S3 --> CF
```

## Main Features

- JWT authentication with candidate and HR roles.
- Candidate dashboard, profile, job browsing, applications, documents, and status timeline.
- HR company profile, job posting, applicant review, document download, and status updates.
- Document upload with local storage in development and S3-compatible storage in production.
- Local CV-job matching using skill extraction and TF-IDF cosine similarity.
- Realtime chat with Socket.IO, Redis scaling adapter, and DynamoDB-backed chat data.
- Kubernetes health probes, Alembic migration Job, chat table initialization Job, HPA, PDB, ingress, and sticky chat sessions.
- Metrics, logs, and traces through Prometheus, Loki, Alloy, OpenTelemetry, Tempo, and Grafana.
- CI and deployment workflows for tests, image build/push, EKS rollout, frontend S3 upload, and CloudFront invalidation.

## Repository Layout

```text
backend/                 FastAPI app, Alembic migrations, tests
chat-service/            Node.js chat service, Socket.IO, DynamoDB, Redis
frontend/                React + Vite frontend
k8s/app/                 App namespaces, config, deps, jobs, deployments, ingress, HPA, PDB
k8s/platform/            ingress-nginx and metrics-server Helm values
k8s/observability/       Prometheus, Grafana, Loki, Alloy, Tempo, OTel manifests/values
k8s/eks/                 EKS config, ALB ingress, service account, secret template
scripts/k8s/             Local and EKS deployment scripts
observability/           Docker Compose observability reference configs
.github/workflows/       CI, EKS deploy, frontend deploy
docker-compose.yml       Optional Compose stack for local non-k8s development
```

## Architecture And Local Operations Map

Use this section when you need to answer three practical questions quickly: what each piece is for, where to open it locally, and which AWS service it maps to in production.

### Runtime Modes

| Mode | Use it for | Notes |
| --- | --- | --- |
| Local Kubernetes with `kind` | Default local architecture and EKS-like workflow | Runs backend, chat-service, PostgreSQL, Redis, DynamoDB Local, ingress, and monitoring inside the `internship-local` cluster. |
| Docker Compose | Simpler local development without Kubernetes | Useful for quick app checks, but the main project workflow is the `kind` path. |
| EKS production path | AWS deployment | Uses managed AWS services for compute, data, ingress, frontend hosting, and CI/CD. |

### What Each Tool Does

| Part | Tooling | What it really does here |
| --- | --- | --- |
| Frontend | React + Vite | Candidate/HR UI for login, dashboards, job board, applications, profile, documents, and chat. |
| Backend API | FastAPI + SQLAlchemy + Alembic | REST API for auth, users, companies, jobs, applications, documents, dashboards, and AI matching. |
| Processing worker | FastAPI backend image + SQLAlchemy | Separate runtime for queued PDF text extraction, AI job parsing, AI CV parsing, and application reranking. |
| SQL database | PostgreSQL | Main business data: `users`, `companies`, `job_postings`, `job_applications`, `documents`, `candidate_profiles`, and related history/AI tables. |
| Chat service | Node.js + Express + Socket.IO | Chat REST endpoints plus realtime events such as `conversation:join`, `message:send`, and `message:new`. |
| Chat database | DynamoDB Local | Local chat tables: `ChatUsers`, `ChatGroups`, and `ChatMessages`. |
| Realtime scaling | Redis | Socket.IO pub/sub between chat-service pods. This is not the main business database. |
| Upload storage | Local disk or S3-compatible storage | Local development stores files under `backend/uploads`; production can store files in S3 and return presigned download URLs. |
| Metrics | Prometheus | Scrapes `/metrics` from backend and chat-service. |
| Dashboards | Grafana | Shows Prometheus metrics, Loki logs, and Tempo traces. |
| Logs | Grafana Loki + Alloy | Alloy collects pod/container logs and sends them to Loki. |
| Traces | OpenTelemetry Collector + Tempo | Backend and chat-service send OTLP traces through the collector to Tempo. |
| Cluster UI | `k9s` | Terminal UI for inspecting Kubernetes pods, logs, services, jobs, and events. |
| SQL client | DBeaver | GUI client for PostgreSQL only. It does not inspect DynamoDB tables. |

### Local Addresses

After the local `kind` stack is running:

| What | Address |
| --- | --- |
| Frontend | `http://127.0.0.1:5173` |
| Backend API | `http://api.internship.localhost:8080` |
| Backend health | `http://api.internship.localhost:8080/health/ready` |
| Backend OpenAPI docs | `http://api.internship.localhost:8080/docs` |
| Processing worker metrics | Service `backend-processing-worker` port `9102` in the `internship` namespace |
| Chat API | `http://chat.internship.localhost:8080` |
| Chat health | `http://chat.internship.localhost:8080/health/ready` |
| Grafana | Port-forward, then open `http://127.0.0.1:3001` with `admin / admin123` |
| Prometheus targets | Port-forward, then open `http://127.0.0.1:9092/targets` |
| Loki API | Port-forward, then query `http://127.0.0.1:3101/loki/api/v1/query_range` |
| Tempo metrics | Port-forward, then open `http://127.0.0.1:3201/metrics` |

Start the local Kubernetes stack:

```powershell
Set-ExecutionPolicy -Scope Process Bypass -Force
.\scripts\k8s\deploy-local.ps1 -RecreateCluster
```

Run the frontend against the local Kubernetes ingress:

```powershell
Push-Location frontend
$env:VITE_API_BASE_URL = "http://api.internship.localhost:8080"
$env:VITE_CHAT_API_BASE_URL = "http://chat.internship.localhost:8080"
npm run dev -- --host 127.0.0.1
```

### Logs And Cluster UI

Common logs:

```powershell
kubectl logs deployment/backend -n internship -f --tail=100
kubectl logs deployment/backend-processing-worker -n internship -f --tail=100
kubectl logs deployment/chat-service -n internship -f --tail=100
kubectl logs deployment/postgres -n internship --tail=100
kubectl logs deployment/redis -n internship --tail=100
kubectl logs deployment/dynamodb-local -n internship --tail=100
kubectl logs -n ingress-nginx -l app.kubernetes.io/component=controller -f --tail=100
```

Install and open `k9s` on Windows:

```powershell
winget install --id Derailed.k9s -e --accept-package-agreements --accept-source-agreements
k9s --context kind-internship-local -n internship
```

If the current shell does not see `k9s` immediately after installation, open a new PowerShell window so the updated `PATH` is loaded.

### Database Inspection

#### PostgreSQL With DBeaver

Open a long-running port-forward in one terminal:

```powershell
kubectl port-forward service/postgres 5432:5432 -n internship
```

DBeaver connection:

| Field | Value |
| --- | --- |
| Driver | PostgreSQL |
| Host | `127.0.0.1` |
| Port | `5432` |
| Database | `internship_tracker` |
| User | `postgres` |
| Password | `postgres` |
| Schema | `public` |

If local port `5432` is busy, forward to another local port:

```powershell
kubectl port-forward service/postgres 5433:5432 -n internship
```

Then use port `5433` in DBeaver.

Useful SQL checks:

```sql
select current_database(), current_schema();

select table_name
from information_schema.tables
where table_schema = 'public'
order by table_name;

select count(*) from public.users;
```

If DBeaver shows `Navigator node ... not found`, close the stale table editor tab, disconnect/reconnect the database, refresh the `public` schema, and open the table again from the refreshed navigator. This usually happens after recreating the local cluster or database because DBeaver kept an old object reference.

#### DynamoDB Local

DynamoDB Local is not visible in DBeaver. Use AWS CLI or `dynamodb-admin`.

Open a port-forward:

```powershell
kubectl port-forward service/dynamodb-local 8000:8000 -n internship
```

List local chat tables:

```powershell
$env:AWS_ACCESS_KEY_ID = "local"
$env:AWS_SECRET_ACCESS_KEY = "local"
aws dynamodb list-tables --endpoint-url http://127.0.0.1:8000 --region ap-southeast-1
```

Open the DynamoDB browser UI:

```powershell
$env:DYNAMO_ENDPOINT = "http://127.0.0.1:8000"
$env:AWS_REGION = "ap-southeast-1"
$env:AWS_ACCESS_KEY_ID = "local"
$env:AWS_SECRET_ACCESS_KEY = "local"
$env:PORT = "8002"
npx dynamodb-admin
```

Then open:

```text
http://127.0.0.1:8002
```

### AWS Service Mapping

| Local component | AWS production equivalent |
| --- | --- |
| `kind` Kubernetes cluster | Amazon EKS |
| `ingress-nginx` local ingress | AWS Load Balancer Controller + Application Load Balancer |
| Local Docker images | Amazon ECR |
| PostgreSQL container | Amazon RDS PostgreSQL |
| DynamoDB Local | Amazon DynamoDB |
| Redis container | Amazon ElastiCache / Valkey Redis |
| React/Vite dev server | S3 static hosting + CloudFront |
| Local file uploads | S3 bucket |
| Kubernetes Secret / GitHub environment secrets | AWS Secrets Manager, Kubernetes Secret, or GitHub Environment Secrets |
| Prometheus/Grafana/Loki/Tempo local stack | Self-hosted observability on EKS, or AWS-managed observability services where appropriate |
| GitHub Actions deployment | GitHub OIDC role assumption into AWS |
| Local API/chat hostnames | Route 53 + ACM + ALB host rules |

## Local Kubernetes Quick Start

Prerequisites:

- Docker Desktop or Docker Engine
- kubectl
- kind
- Helm

Windows PowerShell:

```powershell
Set-ExecutionPolicy -Scope Process Bypass -Force
.\scripts\k8s\deploy-local.ps1 -RecreateCluster
```

macOS/Linux:

```bash
chmod +x scripts/k8s/deploy-local.sh
./scripts/k8s/deploy-local.sh --recreate-cluster
```

The local cluster exposes:

```text
Backend API: http://api.internship.localhost:8080
Chat API:    http://chat.internship.localhost:8080
```

Health checks:

Windows:

```powershell
Invoke-RestMethod http://api.internship.localhost:8080/health/ready
Invoke-RestMethod http://chat.internship.localhost:8080/health/ready
```

macOS/Linux:

```bash
curl --noproxy '*' http://api.internship.localhost:8080/health/ready
curl --noproxy '*' http://chat.internship.localhost:8080/health/ready
```

Expected responses:

```json
{"status":"ready","service":"internship-api","dependencies":{"postgres":true}}
{"status":"ready","dependencies":{"redis":true,"dynamodb":true}}
```

## Open The Current Web App

The frontend is not deployed into local `kind`. Run it as a local Vite dev server and point it to the Kubernetes ingress.

Windows PowerShell:

```powershell
Push-Location frontend
npm install
$env:VITE_API_BASE_URL = "http://api.internship.localhost:8080"
$env:VITE_CHAT_API_BASE_URL = "http://chat.internship.localhost:8080"
npm run dev -- --host 127.0.0.1
```

macOS/Linux:

```bash
cd frontend
npm install
VITE_API_BASE_URL=http://api.internship.localhost:8080 \
VITE_CHAT_API_BASE_URL=http://chat.internship.localhost:8080 \
npm run dev -- --host 127.0.0.1
```

Open:

```text
http://127.0.0.1:5173
```

Keep the Vite terminal open while using the site.

Alternative: run only the frontend with Docker Compose while backend/chat stay in kind:

Windows:

```powershell
$env:VITE_API_BASE_URL = "http://api.internship.localhost:8080"
$env:VITE_CHAT_API_BASE_URL = "http://chat.internship.localhost:8080"
docker compose up -d --build --no-deps frontend
docker compose logs -f frontend
```

macOS/Linux:

```bash
VITE_API_BASE_URL=http://api.internship.localhost:8080 \
VITE_CHAT_API_BASE_URL=http://chat.internship.localhost:8080 \
docker compose up -d --build --no-deps frontend
docker compose logs -f frontend
```

Then open `http://127.0.0.1:5173`.

If port `5173` is busy:

Windows:

```powershell
Get-NetTCPConnection -LocalPort 5173 -State Listen -ErrorAction SilentlyContinue |
  Select-Object LocalAddress,LocalPort,OwningProcess
```

macOS/Linux:

```bash
lsof -nP -iTCP:5173 -sTCP:LISTEN
```

## Check What Is Running

Use `kubectl` for pods. Docker Desktop usually shows only the `kind` node containers, not every Kubernetes pod.

```bash
kubectl config current-context
kubectl get nodes -o wide
kubectl get pods -n internship
kubectl get pods -n monitoring
kubectl get pods -A
```

App overview:

```bash
kubectl get pods,svc,ingress,hpa,pdb -n internship
kubectl wait --for=condition=complete job/backend-migrate job/chat-init -n internship --timeout=30s
```

If you use Docker Desktop, the containers you should expect to see are the kind nodes:

```text
internship-local-control-plane
internship-local-worker
internship-local-worker2
```

For a terminal UI:

Windows:

```powershell
winget install derailed.k9s
k9s --context kind-internship-local -n internship
```

macOS:

```bash
brew install k9s
k9s --context kind-internship-local -n internship
```

## Check Logs

Backend logs:

```bash
kubectl logs deployment/backend -n internship --tail=100
kubectl logs deployment/backend -n internship -f --tail=100
```

Chat logs:

```bash
kubectl logs deployment/chat-service -n internship --tail=100
kubectl logs deployment/chat-service -n internship -f --tail=100
```

Migration/init job logs:

```bash
kubectl logs job/backend-migrate -n internship
kubectl logs job/chat-init -n internship
```

Local dependency logs:

```bash
kubectl logs deployment/postgres -n internship --tail=100
kubectl logs deployment/redis -n internship --tail=100
kubectl logs deployment/dynamodb-local -n internship --tail=100
```

Ingress logs:

```bash
kubectl logs -n ingress-nginx -l app.kubernetes.io/component=controller -f --tail=100
```

Observability logs:

```bash
kubectl logs deployment/otel-collector -n monitoring --tail=100
kubectl logs statefulset/loki -n monitoring --tail=100
kubectl logs statefulset/tempo -n monitoring --tail=100
```

Describe a pod when it is not ready:

```bash
kubectl describe pod <pod-name> -n internship
```

## Open Observability

Grafana is exposed locally on port `3001`. Prometheus is exposed locally on port
`9092`. Keep each `kubectl port-forward` command running in its own terminal
while you use the URL from another terminal or browser.

Check that the monitoring services are running:

```bash
kubectl get pods,svc -n monitoring
```

### Grafana

Windows PowerShell:

```powershell
kubectl port-forward service/kube-prometheus-stack-grafana 3001:80 -n monitoring
```

macOS or Linux:

```bash
kubectl port-forward service/kube-prometheus-stack-grafana 3001:80 -n monitoring
```

Open:

```text
http://127.0.0.1:3001
```

Local login:

```text
admin / admin123
```

### Prometheus

Windows PowerShell:

```powershell
kubectl port-forward service/kube-prometheus-stack-prometheus 9092:9090 -n monitoring
```

macOS or Linux:

```bash
kubectl port-forward service/kube-prometheus-stack-prometheus 9092:9090 -n monitoring
```

Open:

```text
http://127.0.0.1:9092/targets
```

Expected app targets:

- `backend` is `up`
- `chat-service` is `up`

If the browser shows `ERR_CONNECTION_REFUSED`, the local port-forward is not
accepting connections. Leave the port-forward terminal open, confirm the service
exists, and check whether the local port is already in use.

Windows PowerShell:

```powershell
kubectl get pods,svc -n monitoring
Get-NetTCPConnection -LocalPort 3001,9092 -ErrorAction SilentlyContinue
```

macOS or Linux:

```bash
kubectl get pods,svc -n monitoring
lsof -nP -iTCP:3001 -sTCP:LISTEN
lsof -nP -iTCP:9092 -sTCP:LISTEN
```

Loki query through port-forward:

```bash
kubectl port-forward service/loki-gateway 3101:80 -n monitoring
```

Then:

```bash
curl --noproxy '*' -G "http://127.0.0.1:3101/loki/api/v1/query_range" --data-urlencode 'query={namespace="internship"}' --data-urlencode 'limit=5'
```

Tempo trace smoke test:

```bash
curl --noproxy '*' http://api.internship.localhost:8080/openapi.json >/dev/null
curl --noproxy '*' http://chat.internship.localhost:8080/api/status >/dev/null
kubectl port-forward service/tempo 3201:3200 -n monitoring
curl --noproxy '*' http://127.0.0.1:3201/metrics | grep tempo_distributor_spans_received_total
```

## Daily Development Loop

After backend or chat-service changes:

Windows:

```powershell
.\scripts\k8s\deploy-local.ps1 -SkipCluster -SkipObservability
```

macOS/Linux:

```bash
./scripts/k8s/deploy-local.sh --skip-cluster --skip-observability
```

If pods still run old behavior, rebuild, load images into kind, and restart:

```bash
docker build -t internship-api:local ./backend
docker build -t internship-chat:local ./chat-service
kind load docker-image internship-api:local --name internship-local
kind load docker-image internship-chat:local --name internship-local
kubectl rollout restart deployment/backend deployment/chat-service -n internship
```

After frontend changes:

```bash
cd frontend
npm run build
npm run dev -- --host 127.0.0.1
```

## Optional Docker Compose Mode

Docker Compose is still useful for simpler local development without Kubernetes.

Copy the env file:

Windows:

```powershell
Copy-Item .env.example .env
```

macOS/Linux:

```bash
cp .env.example .env
```

Start the core Compose app:

```bash
docker compose up -d --build db redis dynamodb-local backend chat-service frontend
```

Open:

```text
Frontend: http://127.0.0.1:5173
Backend:  http://127.0.0.1:8001
Chat:     http://127.0.0.1:3000
```

Compose logs:

```bash
docker compose logs -f backend
docker compose logs -f chat-service
docker compose logs -f frontend
```

Do not run the Compose observability stack at the same time as kind ingress unless you move `CADVISOR_PORT`, because cAdvisor also uses `8080`.

## Testing And Validation

Backend syntax/import smoke check:

```bash
python -m py_compile backend/app/main.py backend/app/core/tracing.py
```

Chat syntax check:

```bash
cd chat-service
npm run check
```

Frontend build:

```bash
cd frontend
npm run build
```

Shell script syntax:

```bash
docker run --rm -v "${PWD}:/repo" -w /repo bash:5.2 bash -n scripts/k8s/deploy-local.sh scripts/k8s/deploy-eks.sh
```

Infrastructure gate before commit:

```powershell
.\scripts\check-infra.ps1 -SecretsMode Staged
```

```bash
bash scripts/check-infra.sh --staged-secrets
```

This gate covers Dockerfiles with Hadolint, shell scripts with ShellCheck, Docker Compose config, Kubernetes manifests with Kubeconform, Kustomize and Helm when present, GitHub Actions with actionlint, HIGH/CRITICAL Trivy scans, and staged secrets with Gitleaks. The scripts use local CLIs when installed and fall back to Docker images when they are missing.

Enable the repository pre-commit hook:

```bash
git config core.hooksPath .githooks
```

Whitespace check:

```bash
git diff --check
```

## Production/EKS Path

The EKS path uses AWS managed services:

- EKS for backend/chat workloads
- AWS Load Balancer Controller with ALB ingress
- ECR for backend/chat images
- RDS PostgreSQL for backend data
- DynamoDB for chat tables
- ElastiCache/Valkey Redis for Socket.IO scaling
- S3 + CloudFront for frontend static hosting
- GitHub Actions OIDC for deployment

Required GitHub Environment secrets:

- `AWS_ROLE_TO_ASSUME`
- `SECRET_KEY`
- `DATABASE_URL`
- `REDIS_URL`
- `S3_BUCKET` when uploads use S3

Required GitHub Environment variables:

- `AWS_REGION`
- `EKS_CLUSTER_NAME`
- `ECR_REPOSITORY_BACKEND`
- `ECR_REPOSITORY_CHAT`
- `FRONTEND_ORIGIN`
- `API_HOST`
- `CHAT_HOST`
- `IRSA_ROLE_ARN`
- `VITE_API_BASE_URL`
- `VITE_CHAT_API_BASE_URL`
- `FRONTEND_BUCKET`
- `CLOUDFRONT_DISTRIBUTION_ID`

Workflows:

- `.github/workflows/ci.yml`
- `.github/workflows/deploy-eks.yml`
- `.github/workflows/deploy-frontend.yml`

The backend/chat workflow builds SHA-tagged ECR images, applies Kubernetes manifests, runs Alembic and chat init Jobs, rolls out deployments, and can smoke-test public health URLs.

The frontend workflow builds Vite with production API/chat URLs, uploads `frontend/dist` to S3, and invalidates CloudFront.

## Useful Health URLs

Local Kubernetes:

```text
http://api.internship.localhost:8080/health/live
http://api.internship.localhost:8080/health/ready
http://chat.internship.localhost:8080/health/live
http://chat.internship.localhost:8080/health/ready
```

Port-forward fallback:

```text
http://127.0.0.1:8001/health/ready
http://127.0.0.1:3002/health/ready
```

Compose mode:

```text
http://127.0.0.1:8001/health/ready
http://127.0.0.1:3000/health/ready
```

## Troubleshooting Shortcuts

Current context:

```bash
kubectl config current-context
kubectl config get-contexts
kubectl config use-context kind-internship-local
```

Port ownership:

Windows:

```powershell
Get-NetTCPConnection -LocalPort 5173,8001,8080,8443,3000,3002 -State Listen -ErrorAction SilentlyContinue |
  Select-Object LocalAddress,LocalPort,OwningProcess
```

macOS/Linux:

```bash
lsof -nP -iTCP:5173 -sTCP:LISTEN
lsof -nP -iTCP:8001 -sTCP:LISTEN
lsof -nP -iTCP:8080 -sTCP:LISTEN
lsof -nP -iTCP:8443 -sTCP:LISTEN
```

Ingress details:

```bash
docker ps --filter name=internship-local-control-plane
kubectl get svc -n ingress-nginx ingress-nginx-controller -o wide
kubectl describe ingress backend chat-service -n internship
```

Expected kind port mapping:

```text
127.0.0.1:8080->30080/tcp
127.0.0.1:8443->30443/tcp
```

HPA metrics:

```bash
kubectl get apiservice v1beta1.metrics.k8s.io
kubectl top pods -n internship
kubectl get hpa -n internship
```

Reset local kind:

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
