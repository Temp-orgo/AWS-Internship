"""FastAPI SageMaker adapter for the standalone AI service.

The backend processing worker owns the HTTP contract.  This service keeps those
routes stable and delegates generation/scoring to a SageMaker endpoint.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import time
from pathlib import Path
from typing import Any, Dict, Sequence

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Header, HTTPException, status
from pydantic import BaseModel, ValidationError

from ai_service.cv_cleaning import clean_cv_text
from ai_service.cv_parser import parse_cv
from ai_service.cv_schemas import CVParsingInput, CandidateProfile
from ai_service.job_parser import JobParserError, extract_json, parse_job
from ai_service.job_schemas import ParsedJobProfile, RawJobCreate
from ai_service.schemas import (
    BatchGroupScoreRequest,
    BatchGroupScoreResponse,
    CVJobGroupScoreRequest,
    CVJobGroupScoreResponse,
    CandidateMatchResult,
    CriterionMatchResult,
    HealthResponse,
    MatchApplicationsRequest,
    MatchApplicationsResponse,
    ModelInfoResponse,
    ParserHealthResponse,
    RankedCandidateResponse,
    RerankRequest,
    RerankResponse,
    ScoreResult,
)
from ai_service.scoring import aggregate_group_scores, join_cv_groups, truncate_pairs


load_dotenv(Path(__file__).with_name(".env"))
load_dotenv()


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except ValueError:
        return default


AWS_REGION = os.getenv("AWS_REGION", "ap-southeast-1").strip() or "ap-southeast-1"
MAX_TEXT_CHARS = _env_int("QWEN_MAX_TEXT_CHARS", 12000)
MAX_PAIRS = _env_int("QWEN_MAX_PAIRS", 128)
MAX_CANDIDATES = _env_int("QWEN_MAX_CANDIDATES", 50)
BATCH_PAIR_SIZE = _env_int("QWEN_BATCH_PAIR_SIZE", 32)
BATCH_MAX_TOTAL_PAIRS = _env_int("QWEN_BATCH_MAX_TOTAL_PAIRS", 512)
RERANKER_MATCH_THRESHOLD = _env_float("RERANKER_MATCH_THRESHOLD", 0.65)
AI_SERVICE_API_KEY = os.getenv("AI_SERVICE_API_KEY", "").strip()
SAGEMAKER_CONNECT_TIMEOUT_SECONDS = _env_int("SAGEMAKER_CONNECT_TIMEOUT_SECONDS", 5)
SAGEMAKER_INVOKE_TIMEOUT_SECONDS = _env_int("SAGEMAKER_INVOKE_TIMEOUT_SECONDS", 120)
SAGEMAKER_INVOKE_MAX_ATTEMPTS = max(_env_int("SAGEMAKER_INVOKE_MAX_ATTEMPTS", 2), 1)
SAGEMAKER_MAX_NEW_TOKENS = _env_int("SAGEMAKER_MAX_NEW_TOKENS", 1024)
SAGEMAKER_TEMPERATURE = _env_float("SAGEMAKER_TEMPERATURE", 0.1)
SAGEMAKER_TOP_P = _env_float("SAGEMAKER_TOP_P", 0.9)
SAGEMAKER_PAIR_TEXT_CHARS = _env_int("SAGEMAKER_PAIR_TEXT_CHARS", 2500)

MODEL_NAME = "sagemaker-qwen-adapter"
MODEL_VERSION = os.getenv("SAGEMAKER_ENDPOINT_NAME", "unconfigured").strip() or "unconfigured"
DEVICE_NAME = "sagemaker-runtime"
FIT_NOTES = [
    "This score is a semantic relevance estimate, not an automatic hiring decision.",
    "Scores should be preferred for ranking candidates within the same job.",
]

logger = logging.getLogger("ai_service.app")

runtime_client: Any | None = None
parser_semaphore = asyncio.Semaphore(max(_env_int("JOB_PARSER_MAX_CONCURRENCY", 1), 1))


class SageMakerConfigurationError(Exception):
    """Raised when required SageMaker configuration is missing."""


class SageMakerInvocationError(Exception):
    """Raised when SageMaker invocation fails after bounded retry."""

    def __init__(self, message: str, *, status_code: int = 502) -> None:
        super().__init__(message)
        self.status_code = status_code


class PairScorePayload(BaseModel):
    pair_id: str
    score: float | None = None
    raw_score: float | None = None
    sigmoid_score: float | None = None
    calibrated_score: float | None = None
    display_score: int | None = None


class PairScoreResponse(BaseModel):
    results: list[PairScorePayload]


def require_api_key(
    x_ai_service_key: str | None = Header(default=None, alias="X-AI-Service-Key"),
) -> None:
    if not AI_SERVICE_API_KEY:
        return
    if x_ai_service_key != AI_SERVICE_API_KEY:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing AI service API key",
        )


def _endpoint_name() -> str:
    endpoint = os.getenv("SAGEMAKER_ENDPOINT_NAME", "").strip()
    if not endpoint:
        raise SageMakerConfigurationError("SAGEMAKER_ENDPOINT_NAME is not configured")
    return endpoint


def _runtime() -> Any:
    global runtime_client
    if runtime_client is None:
        runtime_client = boto3.client(
            "sagemaker-runtime",
            region_name=AWS_REGION,
            config=Config(
                connect_timeout=SAGEMAKER_CONNECT_TIMEOUT_SECONDS,
                read_timeout=SAGEMAKER_INVOKE_TIMEOUT_SECONDS,
                retries={"max_attempts": 0},
            ),
        )
    return runtime_client


def _payload_for_prompt(prompt: str) -> bytes:
    payload = {
        "inputs": prompt,
        "parameters": {
            "max_new_tokens": SAGEMAKER_MAX_NEW_TOKENS,
            "temperature": SAGEMAKER_TEMPERATURE,
            "top_p": SAGEMAKER_TOP_P,
            "do_sample": False,
        },
    }
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


def _request_fingerprint(prompt: str) -> str:
    return hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:12]


def _client_error_status(exc: ClientError) -> int:
    metadata = exc.response.get("ResponseMetadata", {})
    status_code = metadata.get("HTTPStatusCode")
    if isinstance(status_code, int):
        return status_code
    return 500


def _is_retryable_client_error(exc: ClientError) -> bool:
    status_code = _client_error_status(exc)
    code = exc.response.get("Error", {}).get("Code", "")
    return status_code in {408, 429, 500, 502, 503, 504} or code in {
        "InternalFailure",
        "ModelError",
        "ModelNotReadyException",
        "ServiceUnavailable",
        "ThrottlingException",
        "TooManyRequestsException",
    }


def invoke_qwen(prompt: str, *, operation: str) -> dict[str, Any]:
    endpoint = _endpoint_name()
    digest = _request_fingerprint(prompt)
    body = _payload_for_prompt(prompt)
    started = time.monotonic()
    last_error = "unknown SageMaker error"

    for attempt in range(1, SAGEMAKER_INVOKE_MAX_ATTEMPTS + 1):
        try:
            logger.info(
                "sagemaker_invoke_start operation=%s endpoint=%s prompt_chars=%d "
                "prompt_hash=%s attempt=%d",
                operation,
                endpoint,
                len(prompt),
                digest,
                attempt,
            )
            response = _runtime().invoke_endpoint(
                EndpointName=endpoint,
                ContentType="application/json",
                Accept="application/json",
                Body=body,
            )
            raw_body = response["Body"].read()
            parsed = json.loads(raw_body)
            elapsed = time.monotonic() - started
            logger.info(
                "sagemaker_invoke_success operation=%s endpoint=%s prompt_hash=%s "
                "attempt=%d elapsed_ms=%d",
                operation,
                endpoint,
                digest,
                attempt,
                round(elapsed * 1000),
            )
            return parsed
        except ClientError as exc:
            retryable = _is_retryable_client_error(exc)
            error = exc.response.get("Error", {})
            last_error = f"{error.get('Code', 'ClientError')}: {error.get('Message', str(exc))}"
            logger.warning(
                "sagemaker_invoke_client_error operation=%s endpoint=%s prompt_hash=%s "
                "attempt=%d retryable=%s status=%s code=%s",
                operation,
                endpoint,
                digest,
                attempt,
                retryable,
                _client_error_status(exc),
                error.get("Code", "unknown"),
            )
            if not retryable or attempt >= SAGEMAKER_INVOKE_MAX_ATTEMPTS:
                raise SageMakerInvocationError(last_error) from exc
        except (BotoCoreError, TimeoutError, json.JSONDecodeError) as exc:
            last_error = str(exc)
            logger.warning(
                "sagemaker_invoke_error operation=%s endpoint=%s prompt_hash=%s "
                "attempt=%d error_type=%s",
                operation,
                endpoint,
                digest,
                attempt,
                type(exc).__name__,
            )
            if attempt >= SAGEMAKER_INVOKE_MAX_ATTEMPTS:
                raise SageMakerInvocationError(last_error) from exc

        time.sleep(min(2 ** (attempt - 1), 4))

    raise SageMakerInvocationError(last_error)


def _extract_generated_text(payload: Any) -> str:
    if isinstance(payload, str):
        return payload.strip()

    if isinstance(payload, list):
        for item in payload:
            text = _extract_generated_text(item)
            if text:
                return text
        return ""

    if not isinstance(payload, dict):
        return ""

    for key in ("generated_text", "generation", "text", "answer", "output"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()

    outputs = payload.get("outputs")
    if outputs is not None:
        text = _extract_generated_text(outputs)
        if text:
            return text

    choices = payload.get("choices")
    if isinstance(choices, list):
        for choice in choices:
            if not isinstance(choice, dict):
                continue
            message = choice.get("message")
            if isinstance(message, dict):
                content = message.get("content")
                if isinstance(content, str) and content.strip():
                    return content.strip()
            text = choice.get("text")
            if isinstance(text, str) and text.strip():
                return text.strip()

    return ""


class SageMakerTextClient:
    """LLM protocol adapter used by the existing parser pipelines."""

    def __init__(self, operation: str) -> None:
        self.operation = operation

    def generate(self, prompt: str) -> str:
        payload = invoke_qwen(prompt, operation=self.operation)
        text = _extract_generated_text(payload)
        if text.startswith(prompt):
            text = text[len(prompt) :].strip()
        if not text:
            raise SageMakerInvocationError("SageMaker returned an empty text generation")
        return text


def _http_exception_from_sagemaker(exc: Exception) -> HTTPException:
    if isinstance(exc, SageMakerConfigurationError):
        return HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"error": "sagemaker_not_configured", "message": str(exc)},
        )
    if isinstance(exc, SageMakerInvocationError):
        return HTTPException(
            status_code=exc.status_code,
            detail={"error": "sagemaker_invocation_failed", "message": str(exc)},
        )
    return HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail={"error": "internal_error", "message": "An unexpected error occurred."},
    )


app = FastAPI(title="Internship AI SageMaker Adapter", version="0.2.0")


@app.get("/health/ready")
def ready() -> dict[str, str]:
    try:
        endpoint = _endpoint_name()
    except SageMakerConfigurationError as exc:
        raise _http_exception_from_sagemaker(exc)
    return {"status": "ready", "endpoint": endpoint}


@app.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(
        status="ok",
        model_loaded=bool(os.getenv("SAGEMAKER_ENDPOINT_NAME", "").strip()),
        device=DEVICE_NAME,
        gpu=None,
    )


@app.get("/health/parser", response_model=ParserHealthResponse)
def health_parser() -> ParserHealthResponse:
    endpoint = os.getenv("SAGEMAKER_ENDPOINT_NAME", "").strip()
    return ParserHealthResponse(
        configured=bool(endpoint),
        loaded=bool(endpoint),
        device=DEVICE_NAME,
        model=endpoint or "unconfigured",
    )


@app.post("/parse-job", response_model=ParsedJobProfile)
async def parse_job_endpoint(
    request: RawJobCreate, _: None = Depends(require_api_key)
) -> ParsedJobProfile:
    try:
        job_input = request.to_parsing_input()
    except Exception as exc:
        raise HTTPException(
            status_code=422,
            detail={"error": "invalid_input", "message": str(exc)},
        )

    started = time.perf_counter()
    async with parser_semaphore:
        wait_time = time.perf_counter() - started
        if wait_time > 1.0:
            logger.info("parser_slot_wait operation=parse_job wait_seconds=%.2f", wait_time)

        try:
            profile = await asyncio.to_thread(
                parse_job,
                job_input,
                SageMakerTextClient("parse_job"),
            )
        except (SageMakerConfigurationError, SageMakerInvocationError) as exc:
            logger.error("job_parser_sagemaker_error error_type=%s", type(exc).__name__)
            raise _http_exception_from_sagemaker(exc)
        except JobParserError as exc:
            logger.error("job_parser_domain_error error_type=%s message=%s", type(exc).__name__, exc)
            raise HTTPException(
                status_code=502,
                detail={
                    "error": "job_parser_failed",
                    "message": "The AI parser returned output that could not be normalized.",
                },
            ) from exc
        except Exception as exc:
            logger.exception("job_parser_unexpected_error")
            raise HTTPException(
                status_code=500,
                detail={"error": "internal_error", "message": "An unexpected error occurred."},
            ) from exc

    logger.info(
        "job_parser_success normalized_title=%s criteria=%d elapsed_ms=%d",
        profile.normalized_title,
        len(profile.criteria),
        round((time.perf_counter() - started) * 1000),
    )
    return profile


@app.post("/parse", response_model=ParsedJobProfile, include_in_schema=False)
async def parse_job_alias(
    request: RawJobCreate, _: None = Depends(require_api_key)
) -> ParsedJobProfile:
    return await parse_job_endpoint(request, None)


@app.post("/parse-cv", response_model=CandidateProfile)
async def parse_cv_endpoint(
    request: CVParsingInput, _: None = Depends(require_api_key)
) -> CandidateProfile:
    try:
        cleaned_text = clean_cv_text(request.document_text)
        if not cleaned_text:
            raise ValueError("CV text is empty after cleaning.")
        cv_input = CVParsingInput(document_text=cleaned_text)
    except Exception as exc:
        raise HTTPException(
            status_code=422,
            detail={"error": "invalid_input", "message": str(exc)},
        )

    started = time.perf_counter()
    async with parser_semaphore:
        wait_time = time.perf_counter() - started
        if wait_time > 1.0:
            logger.info("parser_slot_wait operation=parse_cv wait_seconds=%.2f", wait_time)

        try:
            profile = await asyncio.to_thread(
                parse_cv,
                cv_input,
                SageMakerTextClient("parse_cv"),
            )
        except (SageMakerConfigurationError, SageMakerInvocationError) as exc:
            logger.error("cv_parser_sagemaker_error error_type=%s", type(exc).__name__)
            raise _http_exception_from_sagemaker(exc)
        except JobParserError as exc:
            logger.error("cv_parser_domain_error error_type=%s message=%s", type(exc).__name__, exc)
            raise HTTPException(
                status_code=502,
                detail={
                    "error": "cv_parser_failed",
                    "message": "The AI parser returned output that could not be normalized.",
                },
            ) from exc
        except Exception as exc:
            logger.exception("cv_parser_unexpected_error")
            raise HTTPException(
                status_code=500,
                detail={"error": "internal_error", "message": "An unexpected error occurred."},
            ) from exc

    logger.info(
        "cv_parser_success evidence_items=%d elapsed_ms=%d",
        len(profile.evidence_items),
        round((time.perf_counter() - started) * 1000),
    )
    return profile


@app.post("/extract", response_model=CandidateProfile, include_in_schema=False)
async def parse_cv_alias(
    request: CVParsingInput, _: None = Depends(require_api_key)
) -> CandidateProfile:
    return await parse_cv_endpoint(request, None)


@app.get("/model-info", response_model=ModelInfoResponse)
def model_info(_: None = Depends(require_api_key)) -> ModelInfoResponse:
    endpoint = os.getenv("SAGEMAKER_ENDPOINT_NAME", "").strip() or "unconfigured"
    return ModelInfoResponse(
        model_name=MODEL_NAME,
        model_version=endpoint,
        model_path=endpoint,
        device=DEVICE_NAME,
        score_type="llm_json_relevance_score",
        score_temperature=1.0,
        max_text_chars=MAX_TEXT_CHARS,
        max_pairs=MAX_PAIRS,
        max_candidates=MAX_CANDIDATES,
        batch_pair_size=BATCH_PAIR_SIZE,
        batch_max_total_pairs=BATCH_MAX_TOTAL_PAIRS,
    )


@app.post("/rerank", response_model=RerankResponse)
def rerank(request: RerankRequest, _: None = Depends(require_api_key)) -> RerankResponse:
    _validate_rerank_request(request)
    pair_records = [
        (pair.pair_id.strip(), pair.query.strip(), pair.document.strip())
        for pair in request.pairs
    ]
    score_map = _score_pairs_with_sagemaker(pair_records, operation="rerank")
    return RerankResponse(
        model_name=MODEL_NAME,
        model_version=_safe_endpoint_name(),
        device=DEVICE_NAME,
        results=[{"pair_id": pair_id, **_score_to_dict(score_map[pair_id])} for pair_id, _, _ in pair_records],
    )


@app.post("/cv-job/group-score", response_model=CVJobGroupScoreResponse)
def cv_job_group_score(
    request: CVJobGroupScoreRequest,
    _: None = Depends(require_api_key),
) -> CVJobGroupScoreResponse:
    job_text = request.job_text.strip()
    cv_groups = _clean_cv_groups(request.cv_groups)

    if not job_text:
        raise HTTPException(status_code=400, detail="job_text must not be empty")
    if not cv_groups:
        raise HTTPException(
            status_code=400,
            detail="cv_groups must contain at least one non-empty group",
        )

    full_cv = join_cv_groups(cv_groups)
    ordered_pairs: list[tuple[str, str, str]] = [("overall", job_text, full_cv)]
    ordered_pairs.extend(
        (
            group_name,
            job_text,
            f"[CV GROUP: {group_name.upper()}]\n{group_text}",
        )
        for group_name, group_text in cv_groups.items()
    )

    if len(ordered_pairs) > MAX_PAIRS:
        raise HTTPException(status_code=400, detail=f"Too many groups. Maximum is {MAX_PAIRS}")

    score_map = _score_pairs_with_sagemaker(ordered_pairs, operation="group_score")
    overall = score_map["overall"]
    group_scores = {
        group_name: score_map[group_name]
        for group_name in score_map
        if group_name != "overall"
    }
    aggregate = aggregate_group_scores(
        _score_to_dict(overall),
        {group_name: _score_to_dict(score) for group_name, score in group_scores.items()},
    )

    return CVJobGroupScoreResponse(
        model_name=MODEL_NAME,
        model_version=_safe_endpoint_name(),
        device=DEVICE_NAME,
        overall=overall,
        group_scores=group_scores,
        final_score=aggregate["final_score"],
        label=aggregate["label"],
        best_groups=aggregate["best_groups"],
        weak_groups=aggregate["weak_groups"],
        notes=FIT_NOTES,
    )


@app.post("/cv-job/batch-group-score", response_model=BatchGroupScoreResponse)
def cv_job_batch_group_score(
    request: BatchGroupScoreRequest,
    _: None = Depends(require_api_key),
) -> BatchGroupScoreResponse:
    started_at = time.perf_counter()
    job_text = request.job_text.strip()
    if not job_text:
        raise HTTPException(status_code=400, detail="job_text must not be empty")
    if not request.candidates:
        raise HTTPException(status_code=400, detail="candidates must not be empty")
    if len(request.candidates) > MAX_CANDIDATES:
        raise HTTPException(status_code=400, detail=f"Too many candidates. Maximum is {MAX_CANDIDATES}")

    candidate_records: list[dict[str, Any]] = []
    flat_pairs: list[tuple[str, str, str]] = []
    for index, candidate in enumerate(request.candidates):
        candidate_id = candidate.candidate_id.strip()
        if not candidate_id:
            raise HTTPException(status_code=400, detail=f"candidates[{index}].candidate_id must not be empty")
        cv_groups = _clean_cv_groups(candidate.cv_groups)
        if not cv_groups:
            raise HTTPException(
                status_code=400,
                detail=f"candidates[{index}].cv_groups must contain at least one non-empty group",
            )

        pair_ids = [f"{candidate_id}:overall"]
        pair_ids.extend(f"{candidate_id}:{group_name}" for group_name in cv_groups)
        candidate_records.append(
            {
                "candidate_id": candidate_id,
                "candidate_name": candidate.candidate_name,
                "pair_ids": pair_ids,
                "group_names": list(cv_groups),
            }
        )

        full_cv = join_cv_groups(cv_groups)
        flat_pairs.append((pair_ids[0], job_text, full_cv))
        flat_pairs.extend(
            (
                f"{candidate_id}:{group_name}",
                job_text,
                f"[CV GROUP: {group_name.upper()}]\n{group_text}",
            )
            for group_name, group_text in cv_groups.items()
        )

    pair_count = len(flat_pairs)
    if pair_count > BATCH_MAX_TOTAL_PAIRS:
        raise HTTPException(
            status_code=400,
            detail=f"Too many total pairs. Maximum is {BATCH_MAX_TOTAL_PAIRS}",
        )

    score_map = _score_pairs_with_sagemaker(flat_pairs, operation="batch_group_score")
    ranked_candidates: list[RankedCandidateResponse] = []
    for record in candidate_records:
        overall_pair_id = record["pair_ids"][0]
        overall = score_map[overall_pair_id]
        group_scores = {
            group_name: score_map[f"{record['candidate_id']}:{group_name}"]
            for group_name in record["group_names"]
        }
        aggregate = aggregate_group_scores(
            _score_to_dict(overall),
            {group_name: _score_to_dict(score) for group_name, score in group_scores.items()},
        )
        ranked_candidates.append(
            RankedCandidateResponse(
                rank=0,
                candidate_id=record["candidate_id"],
                candidate_name=record["candidate_name"],
                overall=overall,
                group_scores=group_scores,
                final_score=aggregate["final_score"],
                label=aggregate["label"],
                best_groups=aggregate["best_groups"],
                weak_groups=aggregate["weak_groups"],
                ranking_raw_score=float(overall.raw_score),
                notes=FIT_NOTES,
            )
        )

    ranked_candidates.sort(
        key=lambda candidate: (
            -candidate.final_score,
            -candidate.ranking_raw_score,
            candidate.candidate_id,
        )
    )
    for rank, candidate in enumerate(ranked_candidates, start=1):
        candidate.rank = rank

    return BatchGroupScoreResponse(
        model_name=MODEL_NAME,
        model_version=_safe_endpoint_name(),
        device=DEVICE_NAME,
        candidate_count=len(candidate_records),
        pair_count=pair_count,
        batch_pair_size=BATCH_PAIR_SIZE,
        elapsed_ms=round((time.perf_counter() - started_at) * 1000),
        ranked_candidates=ranked_candidates,
    )


@app.post("/match-applications", response_model=MatchApplicationsResponse)
def match_applications(
    request: MatchApplicationsRequest, _: None = Depends(require_api_key)
) -> MatchApplicationsResponse:
    if not request.job_profile.criteria:
        raise HTTPException(status_code=400, detail="Job profile has no criteria")
    if not request.applications:
        raise HTTPException(status_code=400, detail="No applications provided")
    if len(request.applications) > MAX_CANDIDATES:
        raise HTTPException(status_code=400, detail=f"Too many applications. Maximum is {MAX_CANDIDATES}")

    criteria_queries = [_criterion_query(criterion) for criterion in request.job_profile.criteria]
    candidate_evidences: list[list[tuple[str, str]]] = []
    for app_req in request.applications:
        evidences = [
            (evidence.name, _evidence_document(evidence))
            for evidence in app_req.candidate_profile.evidence_items
        ]
        candidate_evidences.append(evidences)

    flat_pairs: list[tuple[str, str, str]] = []
    candidate_offsets: list[tuple[int, int, list[tuple[int, int]]]] = []
    current_idx = 0

    for app_req, evidences in zip(request.applications, candidate_evidences):
        candidate_start = current_idx
        criterion_offsets: list[tuple[int, int]] = []
        for c_idx, query in enumerate(criteria_queries):
            crit_start = current_idx
            for e_idx, (_, document) in enumerate(evidences):
                pair_id = f"app:{app_req.application_id}:c:{c_idx}:e:{e_idx}"
                flat_pairs.append((pair_id, query, document))
                current_idx += 1
            criterion_offsets.append((crit_start, current_idx))
        candidate_offsets.append((candidate_start, current_idx, criterion_offsets))

    if len(flat_pairs) > BATCH_MAX_TOTAL_PAIRS:
        raise HTTPException(
            status_code=400,
            detail=f"Too many total pairs. Maximum is {BATCH_MAX_TOTAL_PAIRS}",
        )

    score_values: list[float] = []
    if flat_pairs:
        score_map = _score_pairs_with_sagemaker(flat_pairs, operation="match_applications")
        score_values = [score_map[pair_id].sigmoid_score for pair_id, _, _ in flat_pairs]

    results: list[CandidateMatchResult] = []
    for app_req, (_, _, crit_offsets), evidences in zip(
        request.applications,
        candidate_offsets,
        candidate_evidences,
    ):
        crit_results: list[CriterionMatchResult] = []
        for c_idx, (criterion, (start, end)) in enumerate(
            zip(request.job_profile.criteria, crit_offsets)
        ):
            if start == end:
                crit_results.append(
                    CriterionMatchResult(
                        criterion_index=c_idx,
                        criterion_name=criterion.name,
                        criterion_source_text=criterion.source_text,
                        importance=criterion.importance,
                        status="not_matched",
                        explanation="Candidate provided no evidence.",
                    )
                )
                continue

            crit_scores = score_values[start:end]
            best_idx = max(range(len(crit_scores)), key=crit_scores.__getitem__)
            best_score = float(crit_scores[best_idx])
            best_evidence_name, best_evidence_doc = evidences[best_idx]
            matched = best_score >= RERANKER_MATCH_THRESHOLD
            crit_results.append(
                CriterionMatchResult(
                    criterion_index=c_idx,
                    criterion_name=criterion.name,
                    criterion_source_text=criterion.source_text,
                    importance=criterion.importance,
                    status="matched" if matched else "not_matched",
                    explanation=(
                        "Candidate evidence strongly matches the criterion."
                        if matched
                        else "Candidate evidence does not sufficiently match the criterion."
                    ),
                    evidence_text=_clip(best_evidence_doc, 700),
                    evidence_name=best_evidence_name,
                    internal_evidence_score=best_score,
                )
            )

        results.append(
            CandidateMatchResult(
                application_id=app_req.application_id,
                criterion_results=crit_results,
            )
        )

    return MatchApplicationsResponse(model_name=MODEL_NAME, results=results)


def _safe_endpoint_name() -> str:
    return os.getenv("SAGEMAKER_ENDPOINT_NAME", "").strip() or "unconfigured"


def _validate_rerank_request(request: RerankRequest) -> None:
    if not request.pairs:
        raise HTTPException(status_code=400, detail="pairs must not be empty")
    if len(request.pairs) > MAX_PAIRS:
        raise HTTPException(status_code=400, detail=f"Too many pairs. Maximum is {MAX_PAIRS}")

    for index, pair in enumerate(request.pairs):
        if not pair.pair_id.strip():
            raise HTTPException(status_code=400, detail=f"pairs[{index}].pair_id must not be empty")
        if not pair.query.strip():
            raise HTTPException(status_code=400, detail=f"pairs[{index}].query must not be empty")
        if not pair.document.strip():
            raise HTTPException(status_code=400, detail=f"pairs[{index}].document must not be empty")


def _clean_cv_groups(cv_groups: Dict[str, str]) -> Dict[str, str]:
    return {
        group_name.strip(): group_text.strip()
        for group_name, group_text in cv_groups.items()
        if group_name and group_name.strip() and group_text and group_text.strip()
    }


def _score_to_dict(score: ScoreResult) -> Dict[str, float | int]:
    if hasattr(score, "model_dump"):
        return score.model_dump()
    return score.dict()


def _score_pairs_with_sagemaker(
    pair_records: Sequence[tuple[str, str, str]],
    *,
    operation: str,
) -> dict[str, ScoreResult]:
    if not pair_records:
        return {}

    if len(pair_records) > BATCH_MAX_TOTAL_PAIRS:
        raise HTTPException(
            status_code=400,
            detail=f"Too many total pairs. Maximum is {BATCH_MAX_TOTAL_PAIRS}",
        )

    ids = [pair_id for pair_id, _, _ in pair_records]
    prompt = _build_pair_score_prompt(pair_records)
    last_error = ""

    for attempt in range(2):
        current_prompt = prompt
        if attempt:
            current_prompt = (
                f"{prompt}\n\n"
                "The previous response was invalid.\n"
                f"Validation error: {last_error[:1000]}\n"
                "Return ONLY corrected JSON for every pair_id listed above."
            )

        try:
            payload = invoke_qwen(current_prompt, operation=operation)
            text = _extract_generated_text(payload)
            if text.startswith(current_prompt):
                text = text[len(current_prompt) :].strip()
            raw_json = extract_json(text)
            response = PairScoreResponse.model_validate(raw_json)
            score_map = _normalise_pair_scores(response.results, ids)
            if set(score_map) == set(ids):
                return score_map
            missing = sorted(set(ids) - set(score_map))
            last_error = f"Missing scores for pair IDs: {missing[:10]}"
        except (SageMakerConfigurationError, SageMakerInvocationError) as exc:
            raise _http_exception_from_sagemaker(exc)
        except (JobParserError, ValidationError, ValueError) as exc:
            last_error = str(exc)

        logger.warning(
            "pair_score_normalization_failed operation=%s attempt=%d error=%s",
            operation,
            attempt + 1,
            last_error[:500],
        )

    raise HTTPException(
        status_code=502,
        detail={
            "error": "rerank_generation_failed",
            "message": "The AI service could not normalize pair scores.",
        },
    )


def _build_pair_score_prompt(pair_records: Sequence[tuple[str, str, str]]) -> str:
    truncated = truncate_pairs(
        [(query, document) for _, query, document in pair_records],
        min(MAX_TEXT_CHARS, SAGEMAKER_PAIR_TEXT_CHARS),
    )
    payload = [
        {
            "pair_id": pair_id,
            "query": query,
            "document": document,
        }
        for (pair_id, _, _), (query, document) in zip(pair_records, truncated)
    ]
    return (
        "You score whether each document provides evidence for its query.\n"
        "Return ONLY valid JSON with this exact shape:\n"
        '{"results":[{"pair_id":"string","score":0.0}]}\n'
        "Rules:\n"
        "- score must be a number from 0.0 to 1.0.\n"
        "- 1.0 means direct, strong evidence; 0.0 means no meaningful evidence.\n"
        "- Do not add prose, markdown, or unrequested fields.\n\n"
        "Pairs:\n"
        f"{json.dumps(payload, ensure_ascii=False)}\n\n"
        "Return the JSON object now:"
    )


def _normalise_pair_scores(
    results: Sequence[PairScorePayload],
    expected_ids: Sequence[str],
) -> dict[str, ScoreResult]:
    expected = set(expected_ids)
    scores: dict[str, ScoreResult] = {}
    for item in results:
        pair_id = item.pair_id.strip()
        if pair_id not in expected:
            continue
        score_value = item.score
        if score_value is None:
            score_value = item.sigmoid_score
        if score_value is None:
            score_value = item.calibrated_score
        if score_value is None:
            score_value = item.raw_score
        if score_value is None:
            raise ValueError(f"Missing score for pair_id={pair_id}")

        sigmoid = _clamp_float(score_value, 0.0, 1.0)
        raw_score = float(item.raw_score if item.raw_score is not None else sigmoid)
        calibrated = _clamp_float(
            item.calibrated_score if item.calibrated_score is not None else sigmoid,
            0.0,
            1.0,
        )
        display = item.display_score
        if display is None:
            display = round(calibrated * 100)
        scores[pair_id] = ScoreResult(
            raw_score=raw_score,
            sigmoid_score=sigmoid,
            calibrated_score=calibrated,
            display_score=int(_clamp_float(float(display), 0.0, 100.0)),
        )
    return scores


def _clamp_float(value: float, minimum: float, maximum: float) -> float:
    return max(minimum, min(maximum, float(value)))


def _criterion_query(criterion: Any) -> str:
    query = f"[{criterion.importance.upper()}] {criterion.name}"
    if criterion.minimum_years:
        query += f" (Minimum {criterion.minimum_years} years)"
    if criterion.proficiency:
        query += f" ({criterion.proficiency})"
    query += f" - {criterion.source_text}"
    return query


def _evidence_document(evidence: Any) -> str:
    document = f"[{evidence.evidence_type}] {evidence.name}"
    if evidence.role:
        document += f" - Role: {evidence.role}"
    if evidence.skills:
        document += f" - Skills: {', '.join(evidence.skills)}"
    document += f" - {evidence.source_text}"
    return document


def _clip(value: str, limit: int) -> str:
    if len(value) <= limit:
        return value
    return value[: limit - 3].rstrip() + "..."
