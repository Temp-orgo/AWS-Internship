import logging
from datetime import UTC, datetime

import httpx
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import get_settings
from app.db import models

logger = logging.getLogger(__name__)


def get_session():
    engine = create_engine(get_settings().DATABASE_URL)
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    return SessionLocal()


def background_match_applications(rerank_run_id: int) -> None:
    db = get_session()
    try:
        run = db.query(models.JobRerankRun).filter(models.JobRerankRun.id == rerank_run_id).first()
        if not run:
            logger.error(f"JobRerankRun {rerank_run_id} not found.")
            return

        run.status = "processing"
        db.commit()

        job = run.job_posting
        if not job or job.ai_parse_status != "completed" or not job.ai_parsed_profile:
            run.status = "failed"
            run.error_message = "Job not parsed."
            run.completed_at = datetime.now(UTC)
            db.commit()
            return

        # Fetch all applications for the job
        all_applications = (
            db.query(models.JobApplication)
            .filter(models.JobApplication.job_posting_id == job.id)
            .order_by(models.JobApplication.submitted_at.asc())
            .all()
        )

        ready_applications = []
        unavailable_applications = []

        for app in all_applications:
            if app.ai_cv_parse_status == "completed" and app.ai_cv_parsed_profile:
                ready_applications.append(app)
            else:
                reason = f"CV analysis {app.ai_cv_parse_status}"
                if app.ai_cv_parse_status == "completed" and not app.ai_cv_parsed_profile:
                    reason = "Candidate profile unavailable"
                unavailable_applications.append({"app": app, "reason": reason})

        if len(ready_applications) < 2:
            run.status = "failed"
            run.error_message = "Fewer than two applications are AI-ready."
            run.completed_at = datetime.now(UTC)
            db.commit()
            return

        app_requests = []
        for app in ready_applications:
            app_requests.append({
                "application_id": app.id,
                "cv_parse_revision": app.ai_cv_parse_revision,
                "candidate_profile": app.ai_cv_parsed_profile
            })

        payload = {"job_profile": job.ai_parsed_profile, "applications": app_requests}

        # Call AI service
        settings = get_settings()
        url = f"{settings.AI_SERVICE_BASE_URL.rstrip('/')}/match-applications"
        headers: dict[str, str] = {}
        ai_service_key = getattr(settings, "AI_SERVICE_API_KEY", None)
        if ai_service_key:
            headers["X-AI-Service-Key"] = ai_service_key

        timeout = 600.0  # Matching can take some time

        with httpx.Client(timeout=timeout) as client:
            response = client.post(url, json=payload, headers=headers)
            response.raise_for_status()
            data = response.json()

        run.model_name = data.get("model_name")

        results = data.get("results", [])

        # Map results by application_id
        result_map = {res["application_id"]: res for res in results}

        # Filter ready applications into successful and failed
        successful_candidates = []
        for app in ready_applications:
            res = result_map.get(app.id)
            if not res or res.get("error"):
                reason = res.get("error") if res else "Unknown error during AI processing"
                unavailable_applications.append({"app": app, "reason": reason})
            else:
                successful_candidates.append({
                    "app": app,
                    "res": res,
                    "score": res.get("internal_candidate_score", 0.0)
                })

        # Sort successful candidates by internal score descending
        successful_candidates.sort(key=lambda x: x["score"], reverse=True)

        # Persist results for successful applications
        for rank_idx, candidate_data in enumerate(successful_candidates, start=1):
            app = candidate_data["app"]
            res = candidate_data["res"]
            crit_results = res.get("criterion_results", [])
            
            existing = db.query(models.ApplicationRerankResult).filter(
                models.ApplicationRerankResult.rerank_run_id == run.id,
                models.ApplicationRerankResult.job_application_id == app.id
            ).first()

            if existing:
                existing.criterion_results_json = crit_results
                existing.availability_reason = None
                existing.rank_position = rank_idx
            else:
                new_result = models.ApplicationRerankResult(
                    rerank_run_id=run.id,
                    job_application_id=app.id,
                    criterion_results_json=crit_results,
                    availability_reason=None,
                    rank_position=rank_idx
                )
                db.add(new_result)

        # Persist results for unavailable applications
        for unavail in unavailable_applications:
            app = unavail["app"]
            reason = unavail["reason"]
            existing = db.query(models.ApplicationRerankResult).filter(
                models.ApplicationRerankResult.rerank_run_id == run.id,
                models.ApplicationRerankResult.job_application_id == app.id
            ).first()

            if existing:
                existing.criterion_results_json = []
                existing.availability_reason = reason
            else:
                new_result = models.ApplicationRerankResult(
                    rerank_run_id=run.id,
                    job_application_id=app.id,
                    criterion_results_json=[],
                    availability_reason=reason
                )
                db.add(new_result)

        run.status = "completed"
        run.completed_at = datetime.now(UTC)
        db.commit()

    except Exception as e:
        logger.error(f"Error matching applications: {e}", exc_info=True)
        if "db" in locals() and "run" in locals():
            run.status = "failed"
            run.error_message = str(e)
            run.completed_at = datetime.now(UTC)
            db.commit()
    finally:
        if "db" in locals():
            db.close()
