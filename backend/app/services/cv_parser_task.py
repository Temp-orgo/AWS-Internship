"""Background task for CV parsing.

Owns its own database sessions and respects ai_cv_parse_revision
for optimistic concurrency control.
"""

import logging
import time
from datetime import datetime, timezone

from app.db import models
from app.db.database import SessionLocal
from app.services.cv_parser_client import AICVParserError, parse_cv_document
from app.services.document_text_service import extract_document_text

logger = logging.getLogger(__name__)


async def background_parse_cv(application_id: int, expected_revision: int) -> None:
    """
    Background task to extract CV text and parse it via the AI service.
    Owns its own database sessions and respects ai_cv_parse_revision.

    Status transitions:
        pending -> processing -> completed
        pending -> processing -> failed
        pending -> failed  (if no CV / extraction fails before processing)
    """
    t_start = time.perf_counter()
    t_doc_load = 0.0
    t_extraction = 0.0
    t_cleaning = 0.0
    t_generation = 0.0
    original_chars = 0
    compacted_chars = 0
    repair_used = False
    evidence_count = 0
    logger.info("worker started application_id=%d expected_revision=%d", application_id, expected_revision)

    db = SessionLocal()
    cv_document = None
    raw_cv_text = None
    try:
        # 1. Fetch application and check revision
        application = (
            db.query(models.JobApplication)
            .filter(models.JobApplication.id == application_id)
            .first()
        )
        if not application:
            logger.warning("worker skipped application %d not found for parsing.", application_id)
            return

        if application.ai_cv_parse_revision != expected_revision:
            logger.info(
                "worker skipped application %d revision changed (%d != %d)",
                application_id, application.ai_cv_parse_revision, expected_revision,
            )
            return

        # Skip if already completed for this revision
        if application.ai_cv_parse_status == "completed":
            logger.info(
                "worker skipped application %d already completed for revision %d",
                application_id, expected_revision,
            )
            return

        # Skip if another worker is already processing this revision
        if application.ai_cv_parse_status == "processing":
            logger.info(
                "worker skipped application %d already processing for revision %d",
                application_id, expected_revision,
            )
            return

        # 2. Find CV document
        t_doc_start = time.perf_counter()
        attached = (
            db.query(models.JobApplicationDocument)
            .filter(
                models.JobApplicationDocument.job_application_id == application.id,
                models.JobApplicationDocument.document_type == "CV",
            )
            .first()
        )
        if not attached:
            logger.info("Application %d has no CV attached. Skipping.", application_id)
            application.ai_cv_parse_status = "failed"
            application.ai_cv_parse_error = "No CV document attached."
            db.commit()
            return

        cv_document = (
            db.query(models.Document).filter(models.Document.id == attached.document_id).first()
        )
        if not cv_document:
            logger.warning("CV document %d not found.", attached.document_id)
            application.ai_cv_parse_status = "failed"
            application.ai_cv_parse_error = "CV document not found in DB."
            db.commit()
            return
        t_doc_load = time.perf_counter() - t_doc_start

        # 3. Mark processing
        application.ai_cv_parse_status = "processing"
        application.ai_cv_parse_error = None
        db.commit()

        # 4. Extract document text using the existing PDF extractor
        t_ext_start = time.perf_counter()
        extraction_result = extract_document_text(db, cv_document)
        document_text_record = extraction_result.document_text
        t_extraction = time.perf_counter() - t_ext_start

        if (
            document_text_record.extraction_status != "succeeded"
            or not document_text_record.raw_text
        ):
            extraction_error = document_text_record.error_message or "CV text_unavailable"
            application.ai_cv_parse_status = "failed"
            application.ai_cv_parse_error = f"PDF Extraction failed: {extraction_error}"
            db.commit()
            logger.error("parse failed PDF extraction failed for app %d: %s", application_id, extraction_error)
            return

        raw_cv_text = document_text_record.raw_text
        original_chars = len(raw_cv_text)

    except Exception as e:
        logger.error("Error preparing application %d for parsing: %s", application_id, e)
        return
    finally:
        db.close()

    # 5. Call AI Service (long-running) outside of DB session
    error_msg: str | None = None
    parsed_profile = None
    raw_cv_text = document_text_record.raw_text
    blocks_json = document_text_record.blocks_json

    t_gen_start = time.perf_counter()
    logger.info("AI request started application_id=%d", application_id)
    try:
        parsed_profile = await parse_cv_document(raw_cv_text, blocks=blocks_json)
        evidence_count = len(parsed_profile.get("evidence_items", []))
        logger.info("AI request completed application_id=%d", application_id)
    except AICVParserError as e:
        logger.error("parse failed AI CV parsing failed for app %d: %s", application_id, str(e))
        error_msg = str(e)
    except Exception as e:
        logger.error("parse failed Unexpected error parsing CV for app %d: %s", application_id, str(e))
        error_msg = "An unexpected error occurred during AI parsing."
    t_generation = time.perf_counter() - t_gen_start

    # 6. Save result with a fresh DB session
    db_save = SessionLocal()
    try:
        application = (
            db_save.query(models.JobApplication)
            .filter(models.JobApplication.id == application_id)
            .first()
        )
        if not application:
            return

        if application.ai_cv_parse_revision != expected_revision:
            logger.info(
                "Application %d revision changed during CV parsing. Discarding stale result.",
                application_id,
            )
            return

        if error_msg:
            application.ai_cv_parse_status = "failed"
            application.ai_cv_parse_error = error_msg
        elif parsed_profile:
            application.ai_cv_parse_status = "completed"
            application.ai_cv_parsed_profile = parsed_profile
            application.ai_cv_parsed_at = datetime.now(UTC)

        db_save.commit()
    except Exception as e:
        logger.error("Error saving parsed result for application %d: %s", application_id, e)
    finally:
        db_save.close()

    # 7. Log timing summary
    total_ms = (time.perf_counter() - t_start) * 1000
    logger.info(
        "CV parse completed application_id=%d revision=%d "
        "total_ms=%.0f generation_ms=%.0f extraction_ms=%.0f "
        "document_load_ms=%.0f original_chars=%d "
        "evidence_count=%d repair_used=%s status=%s",
        application_id,
        expected_revision,
        total_ms,
        t_generation * 1000,
        t_extraction * 1000,
        t_doc_load * 1000,
        original_chars,
        evidence_count,
        repair_used,
        "completed" if parsed_profile else "failed",
    )
