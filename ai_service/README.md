# AI Service SageMaker Adapter

This FastAPI service preserves the backend worker's AI HTTP contract and
delegates inference to a SageMaker endpoint.

The worker-facing routes are:

- `GET /health/ready`
- `POST /parse-job`
- `POST /parse-cv`
- `POST /match-applications`
- `POST /rerank`

Legacy scoring routes remain available for smoke tests:

- `POST /cv-job/group-score`
- `POST /cv-job/batch-group-score`

## Configuration

Required in Kubernetes:

```powershell
$env:AWS_REGION = "ap-southeast-1"
$env:SAGEMAKER_ENDPOINT_NAME = "internship-qwen3-4b"
```

Optional:

```powershell
$env:AI_SERVICE_API_KEY = "dev-secret"
$env:SAGEMAKER_CONNECT_TIMEOUT_SECONDS = "5"
$env:SAGEMAKER_INVOKE_TIMEOUT_SECONDS = "120"
$env:SAGEMAKER_INVOKE_MAX_ATTEMPTS = "2"
$env:SAGEMAKER_MAX_NEW_TOKENS = "1024"
```

When `AI_SERVICE_API_KEY` is set, clients must send `X-AI-Service-Key`.

## Local Build

```powershell
docker build -f Dockerfile.ai-service -t internship-ai-service:local .
docker run --rm -p 8010:8010 `
  -e AWS_REGION=ap-southeast-1 `
  -e SAGEMAKER_ENDPOINT_NAME=internship-qwen3-4b `
  internship-ai-service:local
```

Health check:

```powershell
Invoke-RestMethod http://127.0.0.1:8010/health/ready
```

Expected shape:

```json
{
  "status": "ready",
  "endpoint": "internship-qwen3-4b"
}
```

## Contract Notes

The adapter does not return raw SageMaker responses to the worker. It:

- builds task-specific prompts,
- invokes SageMaker Runtime with bounded retry and timeout settings,
- extracts generated text from common SageMaker response shapes,
- validates and normalizes JSON through the existing Pydantic schemas,
- logs operation metadata, prompt length, and prompt hash without logging full CV text.
