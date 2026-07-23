# Local Terminal Runbook

This guide shows how to run the project directly from terminals on Windows, macOS, or Linux.

Use this path when you want:

- backend running in one terminal
- async AI/document processing worker running in one terminal
- chat-service running in one terminal
- frontend running in one terminal
- local dependencies running through Docker Compose or an existing kind cluster

For the full Kubernetes workflow, use `k8s/RUNBOOK.md` instead.

## Architecture In This Mode

```text
Browser
  -> React/Vite frontend on 127.0.0.1:5173
    -> FastAPI backend on 127.0.0.1:8001
    -> Node Socket.IO chat-service on 127.0.0.1:3000

Backend uses PostgreSQL on 127.0.0.1:5432.
Processing worker uses PostgreSQL on 127.0.0.1:5432 and exposes metrics on 127.0.0.1:9102.
Chat-service uses Redis on 127.0.0.1:6379 and DynamoDB Local on 127.0.0.1:8000.
```

The local dependencies can come from Docker Compose:

```text
db              -> PostgreSQL
redis           -> Redis
dynamodb-local  -> DynamoDB Local
```

Or they can come from a running `kind` cluster through `kubectl port-forward`.

## Prerequisites

Install:

- Git
- Docker Desktop or Docker Engine
- Python 3.12
- Node.js 22
- npm

Optional:

- DBeaver for PostgreSQL
- AWS CLI for DynamoDB Local checks
- `kubectl` if using the kind port-forward option

Check tools:

Windows PowerShell:

```powershell
git --version
docker version
python --version
node --version
npm --version
```

macOS/Linux:

```bash
git --version
docker version
python3 --version
node --version
npm --version
```

## 1. Create Local Environment Files

From the repository root:

Windows PowerShell:

```powershell
Copy-Item .env.example .env
Copy-Item backend\.env.example backend\.env
Copy-Item chat-service\.env.example chat-service\.env
Copy-Item frontend\.env.example frontend\.env
```

macOS/Linux:

```bash
cp .env.example .env
cp backend/.env.example backend/.env
cp chat-service/.env.example chat-service/.env
cp frontend/.env.example frontend/.env
```

Important:

- Keep `SECRET_KEY` and `JWT_SECRET` the same in `backend/.env` and `chat-service/.env`.
- The example files use safe placeholder values. Replace them for real deployments.
- The root `.env` is mainly for Docker Compose.
- `backend/.env`, `chat-service/.env`, and `frontend/.env` are for direct terminal runs.

## 2. Start Dependencies

Choose one option.

### Option A: Docker Compose Dependencies

This is the easiest path for direct terminal development.

From the repository root:

```bash
docker compose up -d db redis dynamodb-local
```

This exposes:

```text
PostgreSQL:     127.0.0.1:5432
Redis:          127.0.0.1:6379
DynamoDB Local: 127.0.0.1:8000
```

Check containers:

```bash
docker compose ps db redis dynamodb-local
```

View dependency logs:

```bash
docker compose logs -f db
docker compose logs -f redis
docker compose logs -f dynamodb-local
```

### Option B: Existing kind Cluster Dependencies

Use this if `kind` is already running and you want terminal services to connect to in-cluster dependencies.

Open three long-running terminals:

Terminal 1:

```bash
kubectl port-forward service/postgres 5432:5432 -n internship
```

Terminal 2:

```bash
kubectl port-forward service/redis 6379:6379 -n internship
```

Terminal 3:

```bash
kubectl port-forward service/dynamodb-local 8000:8000 -n internship
```

Keep those terminals open while backend and chat-service are running.

## 3. Run Backend

Open a new terminal.

Windows PowerShell:

```powershell
Set-Location backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
alembic upgrade head
python -m uvicorn app.main:app --host 127.0.0.1 --port 8001 --reload
```

macOS/Linux:

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
alembic upgrade head
python -m uvicorn app.main:app --host 127.0.0.1 --port 8001 --reload
```

Backend URLs:

```text
Health:   http://127.0.0.1:8001/health/ready
OpenAPI:  http://127.0.0.1:8001/docs
Metrics:  http://127.0.0.1:8001/metrics
```

Quick health check:

Windows PowerShell:

```powershell
Invoke-RestMethod http://127.0.0.1:8001/health/ready
```

macOS/Linux:

```bash
curl http://127.0.0.1:8001/health/ready
```

## 4. Run Processing Worker

Open a new terminal after migrations have been applied by the backend setup.

The worker handles queued PDF text extraction, AI job parsing, AI CV parsing, and application reranking. It uses the same `backend/.env` as the API, including `DATABASE_URL`, `STORAGE_BACKEND`, `LOCAL_UPLOAD_DIR`, `AI_SERVICE_BASE_URL`, and any optional `AI_SERVICE_API_KEY`.

Windows PowerShell:

```powershell
Set-Location backend
.\.venv\Scripts\Activate.ps1
python -m app.workers.processing_worker
```

macOS/Linux:

```bash
cd backend
source .venv/bin/activate
python -m app.workers.processing_worker
```

Run one batch and exit:

Windows PowerShell:

```powershell
Set-Location backend
.\.venv\Scripts\Activate.ps1
python -m app.workers.processing_worker --once
```

macOS/Linux:

```bash
cd backend
source .venv/bin/activate
python -m app.workers.processing_worker --once
```

Worker metrics:

```text
Metrics: http://127.0.0.1:9102/metrics
```

## 5. Run Chat Service

Open a new terminal.

Windows PowerShell:

```powershell
Set-Location chat-service
npm install
npm run init:db
npm run dev
```

macOS/Linux:

```bash
cd chat-service
npm install
npm run init:db
npm run dev
```

Chat-service URLs:

```text
Health:   http://127.0.0.1:3000/health/ready
Status:   http://127.0.0.1:3000/api/status
Metrics:  http://127.0.0.1:3000/metrics
```

Quick health check:

Windows PowerShell:

```powershell
Invoke-RestMethod http://127.0.0.1:3000/health/ready
```

macOS/Linux:

```bash
curl http://127.0.0.1:3000/health/ready
```

## 6. Run Frontend

Open a new terminal.

Windows PowerShell:

```powershell
Set-Location frontend
npm install
npm run dev -- --host 127.0.0.1
```

macOS/Linux:

```bash
cd frontend
npm install
npm run dev -- --host 127.0.0.1
```

Open:

```text
http://127.0.0.1:5173
```

The default `frontend/.env` points to:

```text
VITE_API_BASE_URL=http://127.0.0.1:8001
VITE_CHAT_API_BASE_URL=http://127.0.0.1:3000
```

## 7. Inspect Databases

### PostgreSQL With DBeaver

Connection:

```text
Driver:   PostgreSQL
Host:     127.0.0.1
Port:     5432
Database: internship_tracker
User:     postgres
Password: postgres
Schema:   public
```

Useful SQL:

```sql
select current_database(), current_schema();

select table_name
from information_schema.tables
where table_schema = 'public'
order by table_name;

select count(*) from public.users;
```

If DBeaver shows `Navigator node ... not found`, close the stale table editor tab, disconnect/reconnect, refresh the `public` schema, and open the table again from the refreshed navigator.

### DynamoDB Local

With AWS CLI:

Windows PowerShell:

```powershell
$env:AWS_ACCESS_KEY_ID = "local"
$env:AWS_SECRET_ACCESS_KEY = "local"
aws dynamodb list-tables --endpoint-url http://127.0.0.1:8000 --region ap-southeast-1
```

macOS/Linux:

```bash
AWS_ACCESS_KEY_ID=local AWS_SECRET_ACCESS_KEY=local \
aws dynamodb list-tables --endpoint-url http://127.0.0.1:8000 --region ap-southeast-1
```

Expected chat tables:

```text
ChatUsers
ChatGroups
ChatMessages
```

Optional browser UI:

Windows PowerShell:

```powershell
$env:DYNAMO_ENDPOINT = "http://127.0.0.1:8000"
$env:AWS_REGION = "ap-southeast-1"
$env:AWS_ACCESS_KEY_ID = "local"
$env:AWS_SECRET_ACCESS_KEY = "local"
$env:PORT = "8002"
npx dynamodb-admin
```

macOS/Linux:

```bash
DYNAMO_ENDPOINT=http://127.0.0.1:8000 \
AWS_REGION=ap-southeast-1 \
AWS_ACCESS_KEY_ID=local \
AWS_SECRET_ACCESS_KEY=local \
PORT=8002 \
npx dynamodb-admin
```

Open:

```text
http://127.0.0.1:8002
```

## 8. Common Problems

### Port Already In Use

Windows PowerShell:

```powershell
Get-NetTCPConnection -LocalPort 5173,8001,3000,5432,6379,8000 -State Listen -ErrorAction SilentlyContinue |
  Select-Object LocalAddress,LocalPort,OwningProcess
```

macOS/Linux:

```bash
lsof -nP -iTCP:5173 -sTCP:LISTEN
lsof -nP -iTCP:8001 -sTCP:LISTEN
lsof -nP -iTCP:3000 -sTCP:LISTEN
lsof -nP -iTCP:5432 -sTCP:LISTEN
lsof -nP -iTCP:6379 -sTCP:LISTEN
lsof -nP -iTCP:8000 -sTCP:LISTEN
```

### Backend Says `DATABASE_URL is required`

Make sure `backend/.env` exists and the backend command is run from the `backend/` directory:

```bash
cd backend
python -m uvicorn app.main:app --host 127.0.0.1 --port 8001 --reload
```

### Backend Cannot Connect To PostgreSQL

Check one of these is true:

- Docker Compose dependency `db` is running and exposes `127.0.0.1:5432`.
- A kind port-forward is running with `service/postgres 5432:5432`.

Then check:

```bash
docker compose ps db
```

### Processing Jobs Stay Queued

Start the processing worker and confirm it uses the same database as the backend:

```bash
cd backend
python -m app.workers.processing_worker --once
```

Check queued jobs in PostgreSQL:

```sql
select job_type, status, count(*)
from public.async_processing_jobs
group by job_type, status
order by job_type, status;
```

If AI jobs fail, confirm `AI_SERVICE_BASE_URL` is reachable from the worker terminal. If document extraction fails locally, confirm `backend/uploads` still contains the uploaded file.

### Chat Service Is `not_ready`

`/health/ready` requires Redis and DynamoDB Local.

Check one of these is true:

- Docker Compose dependencies `redis` and `dynamodb-local` are running.
- kind port-forwards for Redis and DynamoDB Local are running.

Then rerun:

```bash
cd chat-service
npm run init:db
npm run dev
```

### Frontend Cannot Login Or Chat Token Fails

Make sure these match:

```text
backend/.env SECRET_KEY
backend/.env JWT_SECRET
chat-service/.env SECRET_KEY
chat-service/.env JWT_SECRET
```

Use the same long random local secret for all four values.

### Use 127.0.0.1 Instead Of localhost If Localhost Acts Weird

On some Windows/WSL setups, `localhost` can prefer IPv6 or another listener. Prefer:

```text
http://127.0.0.1:5173
http://127.0.0.1:8001
http://127.0.0.1:3000
```

## 9. Stop Local Services

Stop frontend/backend/processing-worker/chat-service with `Ctrl+C` in their terminals.

Stop Docker Compose dependencies:

```bash
docker compose stop db redis dynamodb-local
```

Remove dependency containers:

```bash
docker compose down
```

Remove dependency containers and volumes:

```bash
docker compose down -v
```

Warning: `docker compose down -v` deletes local PostgreSQL and Redis volumes.
