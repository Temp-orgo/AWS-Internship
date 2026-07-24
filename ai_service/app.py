"""FastAPI app for the standalone Qwen3-Reranker AI service."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Dict, List, Sequence

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Header, HTTPException, status
from fastapi.responses import JSONResponse

from ai_service.job_parser import JobParserError, parse_job
from ai_service.job_schemas import ParsedJobProfile, RawJobCreate
from ai_service.llm.qwen_client import (
    ModelGenerationError,
    ModelLoadError,
    QwenGenerativeClient,
)
from ai_service.qwen_reranker import MODEL_NAME, MODEL_VERSION, QwenReranker
from ai_service.schemas import (
    BatchGroupScoreRequest,
    BatchGroupScoreResponse,
    CVJobGroupScoreRequest,
    CVJobGroupScoreResponse,
    HealthResponse,
    ModelInfoResponse,
    ParserHealthResponse,
    RankedCandidateResponse,
    RerankRequest,
    RerankResponse,
    ScoreResult,
    MatchApplicationsRequest,
    MatchApplicationsResponse,
    CandidateMatchResult,
    CriterionMatchResult,
)
from ai_service.scoring import (
    aggregate_group_scores,
    calibrate_raw_score,
    join_cv_groups,
    truncate_pairs,
)

from ai_service.criterion_matching import (
    categorize_criterion,
    get_exact_match_score,
    prioritize_evidence,
    apply_partial_floor,
)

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


MAX_TEXT_CHARS = _env_int("QWEN_MAX_TEXT_CHARS", 12000)
MAX_PAIRS = _env_int("QWEN_MAX_PAIRS", 128)
SCORE_TEMPERATURE = _env_float("QWEN_SCORE_TEMPERATURE", 1.0)
MAX_CANDIDATES = _env_int("QWEN_MAX_CANDIDATES", 50)
BATCH_PAIR_SIZE = _env_int("QWEN_BATCH_PAIR_SIZE", 32)
BATCH_MAX_TOTAL_PAIRS = _env_int("QWEN_BATCH_MAX_TOTAL_PAIRS", 512)
INFERENCE_CHUNK_SIZE = _env_int("QWEN_INFERENCE_CHUNK_SIZE", 128)
RERANKER_MATCH_THRESHOLD = _env_float("RERANKER_MATCH_THRESHOLD", 0.65)
RERANKER_PARTIAL_THRESHOLD = _env_float("RERANKER_PARTIAL_THRESHOLD", 0.35)
AI_SERVICE_API_KEY = os.getenv("AI_SERVICE_API_KEY", "").strip()

CV_PARSER_MAX_NEW_TOKENS = _env_int("CV_PARSER_MAX_NEW_TOKENS", 700)
CV_PARSER_MODE = os.getenv("CV_PARSER_MODE", "fast").strip().lower()
CV_PARSER_MAX_EVIDENCE_ITEMS = _env_int("CV_PARSER_MAX_EVIDENCE_ITEMS", 100)
CV_PARSER_MAX_KEYWORDS = _env_int("CV_PARSER_MAX_KEYWORDS", 20)

FIT_NOTES = [
    "This score is a semantic relevance estimate, not an automatic hiring decision.",
    "Raw scores should be preferred for ranking candidates within the same job.",
]

logger = logging.getLogger("ai_service.app")

reranker = QwenReranker()
parser_client = QwenGenerativeClient()

# Protect the generative model from concurrent execution to avoid GPU OOM.
PARSER_MAX_CONCURRENCY = _env_int("AI_GENERATIVE_CONCURRENCY", _env_int("JOB_PARSER_MAX_CONCURRENCY", 1))
parser_semaphore = asyncio.Semaphore(PARSER_MAX_CONCURRENCY)
AI_MODEL_PRELOAD = (
    os.getenv("AI_MODEL_PRELOAD", os.getenv("JOB_PARSER_PRELOAD", "false")).strip().lower() == "true"
)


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


@asynccontextmanager
async def lifespan(_: FastAPI):
    reranker.load()
    if AI_MODEL_PRELOAD:
        logger.info("Preloading parser model (AI_MODEL_PRELOAD=true)")
        try:
            await asyncio.to_thread(parser_client.load)
            warmup_time = await asyncio.to_thread(parser_client.warmup)
            logger.info("Parser model preloaded and warmed up in %.2fs", warmup_time)
        except Exception as exc:
            logger.error(f"Failed to preload parser: {exc}")
    yield


app = FastAPI(
    title="Qwen3 AI Service",
    version="0.1.0",
    lifespan=lifespan,
)


@app.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(
        status="ok",
        model_loaded=reranker.model_loaded,
        device=reranker.device,
        gpu=reranker.gpu_name,
    )


@app.get("/health/parser", response_model=dict)
def health_parser() -> dict:
    return {
        "configured": True,
        "loaded": parser_client.is_loaded,
        "device": parser_client._device_setting,
        "model": os.path.basename(parser_client.model_path),
        "warm": parser_client.is_loaded,
        "max_new_tokens": parser_client.max_new_tokens,
        "concurrency_limit": PARSER_MAX_CONCURRENCY,
    }


@app.post("/parse-job", response_model=ParsedJobProfile)
async def parse_job_endpoint(
    request: RawJobCreate, _: None = Depends(require_api_key)
) -> ParsedJobProfile:
    # 1. Validation and preparation
    try:
        job_input = request.to_parsing_input()
    except Exception as exc:
        raise HTTPException(
            status_code=422,
            detail={"error": "invalid_input", "message": str(exc)},
        )

    # 2. Concurrency check and generation
    t0 = time.perf_counter()
    async with parser_semaphore:
        wait_time = time.perf_counter() - t0
        if wait_time > 1.0:
            logger.info(f"Parser slot wait time: {wait_time:.2f}s")

        t_gen_start = time.perf_counter()

        # Track if it retries internally by wrapping the client
        class _CountingClient:
            def __init__(self, inner):
                self._inner = inner
                self.calls = 0

            def generate(self, prompt: str) -> str:
                self.calls += 1
                return self._inner.generate(prompt)

        counting_client = _CountingClient(parser_client)

        try:
            # parse_job is fully synchronous and blocks. Must run in thread.
            profile = await asyncio.to_thread(parse_job, job_input, counting_client)
        except JobParserError as exc:
            logger.error(f"Job parser domain error: {exc}")
            raise HTTPException(
                status_code=500,
                detail={"error": "job_parser_failed", "message": str(exc)},
            )
        except ModelLoadError as exc:
            logger.error(f"Parser model load error: {exc}")
            raise HTTPException(
                status_code=503,
                detail={"error": "job_parser_unavailable", "message": "The job parser is temporarily unavailable."},
            )
        except ModelGenerationError as exc:
            logger.error(f"Parser model generation error: {exc}")
            raise HTTPException(
                status_code=502,
                detail={"error": "job_parser_generation_failed", "message": "The job parser failed to generate output."},
            )
        except Exception as exc:
            logger.error(f"Unexpected error during parsing: {exc}")
            raise HTTPException(
                status_code=500,
                detail={"error": "internal_error", "message": "An unexpected error occurred."},
            )

        gen_time = time.perf_counter() - t_gen_start
        logger.info(
            f"Parsed job '{profile.normalized_title}': "
            f"{len(profile.criteria)} criteria, "
            f"calls={counting_client.calls}, "
            f"gen_time={gen_time:.1f}s"
        )
        return profile


from ai_service.cv_parser import parse_cv
from ai_service.cv_schemas import CandidateProfile, CVParsingInput
from ai_service.cv_cleaning import clean_cv_text

@app.post("/parse-cv", response_model=CandidateProfile)
async def parse_cv_endpoint(
    request: CVParsingInput, _: None = Depends(require_api_key)
) -> CandidateProfile:
    # 1. Validation and preparation
    try:
        cv_input = CVParsingInput(
            document_text=request.document_text,
            blocks=request.blocks
        )
    except Exception as exc:
        raise HTTPException(
            status_code=422,
            detail={"error": "invalid_input", "message": str(exc)},
        )

    # 2. Concurrency check and generation
    t0 = time.perf_counter()
    async with parser_semaphore:
        wait_time = time.perf_counter() - t0
        if wait_time > 1.0:
            logger.info(f"CV Parser slot wait time: {wait_time:.2f}s")

        t_gen_start = time.perf_counter()

        class _CVCountingClient:
            def __init__(self, inner, max_tokens):
                self._inner = inner
                self._max_tokens = max_tokens
                self.calls = 0

            def generate(self, prompt: str) -> str:
                self.calls += 1
                return self._inner.generate(prompt, max_new_tokens=self._max_tokens)

        counting_client = _CVCountingClient(parser_client, CV_PARSER_MAX_NEW_TOKENS)

        try:
            profile = await asyncio.to_thread(parse_cv, cv_input, counting_client)
        except JobParserError as exc:
            logger.error(f"CV parser domain error: {exc}")
            raise HTTPException(
                status_code=500,
                detail={"error": "cv_parser_failed", "message": str(exc)},
            )
        except ModelLoadError as exc:
            logger.error(f"Parser model load error: {exc}")
            raise HTTPException(
                status_code=503,
                detail={"error": "job_parser_unavailable", "message": "The parser is temporarily unavailable."},
            )
        except ModelGenerationError as exc:
            logger.error(f"Parser model generation error: {exc}")
            raise HTTPException(
                status_code=502,
                detail={"error": "job_parser_generation_failed", "message": "The parser failed to generate output."},
            )
        except Exception as exc:
            logger.error(f"Unexpected error during parsing: {exc}")
            raise HTTPException(
                status_code=500,
                detail={"error": "internal_error", "message": "An unexpected error occurred."},
            )

        # Post-generation output limiting (fast mode)
        if CV_PARSER_MODE == "fast":
            if len(profile.evidence_items) > CV_PARSER_MAX_EVIDENCE_ITEMS:
                profile = CandidateProfile(
                    headline=profile.headline,
                    summary=profile.summary,
                    evidence_items=profile.evidence_items[:CV_PARSER_MAX_EVIDENCE_ITEMS],
                    search_keywords=profile.search_keywords[:CV_PARSER_MAX_KEYWORDS],
                )
            elif len(profile.search_keywords) > CV_PARSER_MAX_KEYWORDS:
                profile = CandidateProfile(
                    headline=profile.headline,
                    summary=profile.summary,
                    evidence_items=profile.evidence_items,
                    search_keywords=profile.search_keywords[:CV_PARSER_MAX_KEYWORDS],
                )

        gen_time = time.perf_counter() - t_gen_start
        total_time = time.perf_counter() - t0
        logger.info(
            "CV parse completed evidence_count=%d calls=%d "
            "generation_ms=%.0f queue_wait_ms=%.0f total_ms=%.0f repair_used=%s",
            len(profile.evidence_items),
            counting_client.calls,
            gen_time * 1000,
            wait_time * 1000,
            total_time * 1000,
            counting_client.calls > 1,
        )
        return profile



@app.get("/model-info", response_model=ModelInfoResponse)
def model_info(_: None = Depends(require_api_key)) -> ModelInfoResponse:
    return ModelInfoResponse(
        model_name=MODEL_NAME,
        model_version=MODEL_VERSION,
        model_path=reranker.model_path,
        device=reranker.device,
        score_type="raw_logit_sigmoid_and_calibrated",
        score_temperature=SCORE_TEMPERATURE,
        max_text_chars=MAX_TEXT_CHARS,
        max_pairs=MAX_PAIRS,
        max_candidates=MAX_CANDIDATES,
        batch_pair_size=BATCH_PAIR_SIZE,
        batch_max_total_pairs=BATCH_MAX_TOTAL_PAIRS,
    )


@app.post("/rerank", response_model=RerankResponse)
def rerank(request: RerankRequest, _: None = Depends(require_api_key)) -> RerankResponse:
    _validate_rerank_request(request)

    pair_ids = [pair.pair_id.strip() for pair in request.pairs]
    model_pairs = truncate_pairs(
        [(pair.query.strip(), pair.document.strip()) for pair in request.pairs],
        MAX_TEXT_CHARS,
    )

    raw_scores, sigmoid_scores = _predict_model_pairs(model_pairs)

    results = []
    for pair_id, raw_score, sigmoid_score in zip(pair_ids, raw_scores, sigmoid_scores):
        calibrated = calibrate_raw_score(raw_score, SCORE_TEMPERATURE)
        calibrated["sigmoid_score"] = float(sigmoid_score)
        results.append({"pair_id": pair_id, **calibrated})

    return RerankResponse(
        model_name=MODEL_NAME,
        model_version=MODEL_VERSION,
        device=reranker.device,
        results=results,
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
        raise HTTPException(status_code=400, detail="cv_groups must contain at least one non-empty group")

    full_cv = join_cv_groups(cv_groups)
    ordered_pairs: List[tuple[str, str, str]] = [("overall", job_text, full_cv)]
    ordered_pairs.extend(
        (
            group_name,
            job_text,
            f"[CV GROUP: {group_name.upper()}]\n{group_text}",
        )
        for group_name, group_text in cv_groups.items()
    )

    if len(ordered_pairs) > MAX_PAIRS:
        raise HTTPException(status_code=400, detail=f"Too many groups. Maximum pairs per request is {MAX_PAIRS}")

    model_pairs = truncate_pairs(
        [(query, document) for _, query, document in ordered_pairs],
        MAX_TEXT_CHARS,
    )

    scores = _score_model_pairs(model_pairs)
    scored = {
        pair_id: score
        for (pair_id, _, _), score in zip(ordered_pairs, scores)
    }

    overall = scored["overall"]
    group_scores = {group_name: score for group_name, score in scored.items() if group_name != "overall"}
    aggregate = aggregate_group_scores(
        _score_to_dict(overall),
        {group_name: _score_to_dict(score) for group_name, score in group_scores.items()},
    )

    return CVJobGroupScoreResponse(
        model_name=MODEL_NAME,
        model_version=MODEL_VERSION,
        device=reranker.device,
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

    candidate_records = []
    flat_pairs: List[tuple[str, str]] = []
    for index, candidate in enumerate(request.candidates):
        candidate_id = candidate.candidate_id.strip()
        if not candidate_id:
            raise HTTPException(status_code=400, detail=f"candidates[{index}].candidate_id must not be empty")
        if not candidate.cv_groups:
            raise HTTPException(status_code=400, detail=f"candidates[{index}].cv_groups must not be empty")

        cv_groups = _clean_cv_groups(candidate.cv_groups)
        if not cv_groups:
            raise HTTPException(
                status_code=400,
                detail=f"candidates[{index}].cv_groups must contain at least one non-empty group",
            )

        candidate_pair_ids = ["overall", *cv_groups.keys()]
        candidate_records.append(
            {
                "candidate_id": candidate_id,
                "candidate_name": candidate.candidate_name,
                "pair_ids": candidate_pair_ids,
            }
        )

        full_cv = join_cv_groups(cv_groups)
        flat_pairs.append((job_text, full_cv))
        flat_pairs.extend(
            (job_text, f"[CV GROUP: {group_name.upper()}]\n{group_text}")
            for group_name, group_text in cv_groups.items()
        )

    pair_count = len(flat_pairs)
    if pair_count > BATCH_MAX_TOTAL_PAIRS:
        raise HTTPException(
            status_code=400,
            detail=f"Too many total pairs. Maximum is {BATCH_MAX_TOTAL_PAIRS}",
        )

    model_pairs = truncate_pairs(flat_pairs, MAX_TEXT_CHARS)
    scores = _score_model_pairs(model_pairs, batch_size=BATCH_PAIR_SIZE)

    ranked_candidates: List[RankedCandidateResponse] = []
    cursor = 0
    for record in candidate_records:
        pair_ids = record["pair_ids"]
        candidate_scores = scores[cursor : cursor + len(pair_ids)]
        cursor += len(pair_ids)

        scored = {
            pair_id: score
            for pair_id, score in zip(pair_ids, candidate_scores)
        }
        overall = scored["overall"]
        group_scores = {group_name: score for group_name, score in scored.items() if group_name != "overall"}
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

    elapsed_ms = round((time.perf_counter() - started_at) * 1000)
    return BatchGroupScoreResponse(
        model_name=MODEL_NAME,
        model_version=MODEL_VERSION,
        device=reranker.device,
        candidate_count=len(candidate_records),
        pair_count=pair_count,
        batch_pair_size=BATCH_PAIR_SIZE,
        elapsed_ms=elapsed_ms,
        ranked_candidates=ranked_candidates,
    )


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


def _score_to_dict(score: ScoreResult) -> Dict[str, float | int]:
    if hasattr(score, "model_dump"):
        return score.model_dump()
    return score.dict()


def _clean_cv_groups(cv_groups: Dict[str, str]) -> Dict[str, str]:
    return {
        group_name.strip(): group_text.strip()
        for group_name, group_text in cv_groups.items()
        if group_name and group_name.strip() and group_text and group_text.strip()
    }


def _score_model_pairs(
    model_pairs: Sequence[tuple[str, str]],
    batch_size: int | None = None,
) -> List[ScoreResult]:
    raw_scores, sigmoid_scores = _predict_model_pairs(model_pairs, batch_size=batch_size)
    return [
        _build_score_result(raw_score, sigmoid_score)
        for raw_score, sigmoid_score in zip(raw_scores, sigmoid_scores)
    ]


def _predict_model_pairs(
    model_pairs: Sequence[tuple[str, str]],
    batch_size: int | None = None,
) -> tuple[List[float], List[float]]:
    try:
        raw_scores, sigmoid_scores = reranker.predict_both(model_pairs, batch_size=batch_size)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Unexpected inference error: {exc}") from exc

    if len(raw_scores) != len(model_pairs) or len(sigmoid_scores) != len(model_pairs):
        raise HTTPException(status_code=500, detail="Unexpected inference error: score count mismatch")
    return raw_scores, sigmoid_scores


def _build_score_result(raw_score: float, sigmoid_score: float) -> ScoreResult:
    calibrated = calibrate_raw_score(raw_score, SCORE_TEMPERATURE)
    calibrated["sigmoid_score"] = float(sigmoid_score)
    return ScoreResult(**calibrated)





@app.post("/match-applications", response_model=MatchApplicationsResponse)

def match_applications(
    request: MatchApplicationsRequest, _: None = Depends(require_api_key)
) -> MatchApplicationsResponse:
    if not request.job_profile.criteria:
        raise HTTPException(status_code=400, detail="Job profile has no criteria")
    if not request.applications:
        raise HTTPException(status_code=400, detail="No applications provided")
    if len(request.applications) > MAX_CANDIDATES:
        raise HTTPException(
            status_code=400,
            detail=f"Too many applications. Maximum is {MAX_CANDIDATES}",
        )

    # 1. Build queries for all criteria
    criteria_queries = []
    for c in request.job_profile.criteria:
        query = f"[{c.importance.upper()}] {c.name}"
        if c.minimum_years:
            query += f" (Minimum {c.minimum_years} years)"
        if c.proficiency:
            query += f" ({c.proficiency})"
        query += f" - {c.source_text}"
        criteria_queries.append(query)

    # Candidate-level processing
    results = []

    for app_req in request.applications:
        try:
            # Build all pairs for this candidate
            evidences = []
            candidate_pairs = []
            criterion_offsets = []
            current_idx = 0

            deterministic_scores = {}
            for q_idx, c in enumerate(request.job_profile.criteria):
                q = criteria_queries[q_idx]
                crit_start = current_idx
                
                category = categorize_criterion(q, c.name)
                if category:
                    ev_list = prioritize_evidence(category, q, app_req.candidate_profile.evidence_items)
                else:
                    ev_list = app_req.candidate_profile.evidence_items
                    
                if ev_list:
                    for e in ev_list:
                        doc = f"[{e.evidence_type}] {e.name}"
                        if e.role:
                            doc += f" - Role: {e.role}"
                        if e.section and str(e.section).strip().lower() not in ("unknown", "", "none"):
                            doc += f" - Context: {e.section}"
                        if e.skills:
                            doc += f" - Skills: {', '.join(e.skills)}"
                        doc += f" - {e.source_text}"
                        
                        candidate_pairs.append((q, doc))
                        evidences.append((e.name, doc))
                        
                        if category:
                            exact_score = get_exact_match_score(category, q, e)
                            if exact_score is not None:
                                deterministic_scores[current_idx] = exact_score
                                
                        current_idx += 1
                criterion_offsets.append((crit_start, current_idx))
                
            candidate_scores = []
            
            # GPU Micro-batching
            for chunk_start in range(0, len(candidate_pairs), INFERENCE_CHUNK_SIZE):
                chunk = candidate_pairs[chunk_start:chunk_start + INFERENCE_CHUNK_SIZE]
                raw_chunk, sig_chunk = _predict_model_pairs(
                    truncate_pairs(chunk, MAX_TEXT_CHARS),
                    batch_size=BATCH_PAIR_SIZE,
                )
                calibrated_chunk = []
                for i, r in enumerate(raw_chunk):
                    pair_idx = chunk_start + i
                    if pair_idx in deterministic_scores:
                        calibrated_chunk.append(deterministic_scores[pair_idx])
                    else:
                        calibrated_chunk.append(calibrate_raw_score(r, SCORE_TEMPERATURE)["calibrated_score"])
                # DEBUG START
                for i in range(len(raw_chunk)):
                    logger.info("PAIR: %s <--> %s", chunk[i][0][:50], chunk[i][1][:50])
                    logger.info("SCORES: raw=%.4f sig=%.4f cal=%.4f", raw_chunk[i], sig_chunk[i], calibrated_chunk[i])
                # DEBUG END
                candidate_scores.extend(calibrated_chunk)

            crit_results = []
            internal_candidate_score = 0.0

            for c_idx, (crit, (start, end)) in enumerate(
                zip(request.job_profile.criteria, criterion_offsets)
            ):
                if start == end:
                    crit_results.append(
                        CriterionMatchResult(
                            criterion_index=c_idx,
                            criterion_name=crit.name,
                            criterion_source_text=crit.source_text,
                            importance=crit.importance,
                            status="insufficient_evidence",
                            match_status="not_matched",
                            matched=False,
                            explanation="Candidate provided no evidence.",
                        )
                    )
                    continue

                crit_scores = candidate_scores[start:end]
                best_idx = max(range(len(crit_scores)), key=crit_scores.__getitem__)
                best_score = crit_scores[best_idx]
                best_evidence_name, best_evidence_doc = evidences[start + best_idx]

                cat = categorize_criterion(criteria_queries[c_idx], crit.name)
                best_score = apply_partial_floor(cat, best_score, best_evidence_doc, RERANKER_PARTIAL_THRESHOLD)

                if best_score >= RERANKER_MATCH_THRESHOLD:
                    status = "matched"
                    match_status = "matched"
                    matched = True
                    explanation = "Candidate evidence strongly matches the criterion."
                elif best_score >= RERANKER_PARTIAL_THRESHOLD:
                    status = "partial"
                    match_status = "partially_matched"
                    matched = False
                    explanation = "Candidate evidence partially matches the criterion."
                else:
                    status = "insufficient_evidence"
                    match_status = "not_matched"
                    matched = False
                    explanation = "Candidate evidence does not sufficiently match the criterion."

                # Update internal score
                # Weighting: Required=3, Preferred=1, matched=1.0, partial=0.5, insufficient=0.0
                weight = 3.0 if crit.importance.lower() == "required" else 1.0
                score_multiplier = 0.0
                if status == "matched":
                    score_multiplier = 1.0
                elif status == "partial":
                    score_multiplier = 0.5
                    
                internal_candidate_score += (weight * score_multiplier * best_score)

                crit_results.append(
                    CriterionMatchResult(
                        criterion_index=c_idx,
                        criterion_name=crit.name,
                        criterion_source_text=crit.source_text,
                        importance=crit.importance,
                        status=status,
                        match_status=match_status,
                        matched=matched,
                        explanation=explanation,
                        evidence_text=best_evidence_doc,
                        evidence_name=best_evidence_name,
                        internal_evidence_score=float(best_score),
                    )
                )

            results.append(
                CandidateMatchResult(
                    application_id=app_req.application_id,
                    criterion_results=crit_results,
                    internal_candidate_score=internal_candidate_score,
                )
            )
            
            # log pair count and chunk count
            logger.info(f"Candidate {app_req.application_id} processed: {len(candidate_pairs)} pairs in {(len(candidate_pairs) + INFERENCE_CHUNK_SIZE - 1) // INFERENCE_CHUNK_SIZE} chunks")

        except Exception as exc:
            logger.error(f"Error processing candidate {app_req.application_id}: {exc}")
            results.append(
                CandidateMatchResult(
                    application_id=app_req.application_id,
                    criterion_results=[],
                    error=str(exc)
                )
            )

    return MatchApplicationsResponse(
        model_name=MODEL_NAME,
        results=results,
    )
