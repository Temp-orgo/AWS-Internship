import pytest
import asyncio
from unittest.mock import patch, AsyncMock
from app.db.database import SessionLocal
from app.db import models
from app.services.cv_parser_client import AICVParserError

def register_and_login(client, *, email, role, full_name):
    client.post(
        "/auth/register",
        json={"email": email, "full_name": full_name, "password": "Strong!Pass123", "role": role},
    )
    login_response = client.post(
        "/auth/login",
        json={"email": email, "password": "Strong!Pass123"},
    )
    return {"Authorization": f"Bearer {login_response.json()['access_token']}"}

def setup_hr_and_company(client):
    hr_headers = register_and_login(client, email="hr-cv-retry@example.com", role="hr", full_name="Retry HR")
    client.post(
        "/companies",
        json={"name": "Retry Company", "description": "Company for retry testing.", "industry": "Technology"},
        headers=hr_headers,
    )
    return hr_headers

def setup_job_and_app(client, hr_headers, db, status="failed"):
    # Create Job
    with patch("app.routers.hr.background_parse_job"):
        response = client.post("/hr/jobs", json={"title": "Test Retry", "description": "Desc", "requirements": "Req"}, headers=hr_headers)
    job_id = response.json()["id"]

    cand_headers = register_and_login(client, email="cand-retry@example.com", role="candidate", full_name="Retry Cand")
    cand_user = db.query(models.User).filter_by(email="cand-retry@example.com").first()

    # Create App manually
    app = models.JobApplication(
        job_posting_id=job_id,
        candidate_user_id=cand_user.id,
        status="submitted",
        ai_cv_parse_status=status,
        ai_cv_parse_revision=1,
        ai_cv_parsed_profile={"evidence": "fake"} if status == "completed" else None,
        ai_cv_parse_error="Some error" if status == "failed" else None
    )
    db.add(app)
    db.commit()
    db.refresh(app)

    # Attach fake CV
    doc = models.Document(
        user_id=cand_user.id,
        application_id=1,
        document_type="CV",
        file_name="test.pdf",
        file_url="test.pdf",
        s3_key="test.pdf"
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)
    
    link = models.JobApplicationDocument(
        job_application_id=app.id,
        document_id=doc.id,
        document_type="CV"
    )
    db.add(link)
    db.commit()

    return app, hr_headers

def test_failed_retry_increments_revision_and_schedules(client):
    db = SessionLocal()
    hr_headers = setup_hr_and_company(client)
    app, _ = setup_job_and_app(client, hr_headers, db, status="failed")

    with patch("app.routers.hr.background_parse_cv") as mock_task:
        resp = client.post(f"/hr/applications/{app.id}/parse-cv", headers=hr_headers)
        assert resp.status_code == 200
        
        db.refresh(app)
        assert app.ai_cv_parse_revision == 2
        assert app.ai_cv_parse_status == "pending"
        assert app.ai_cv_parse_error is None
        assert app.ai_cv_parsed_profile is None
        
        mock_task.assert_called_once_with(app.id, 2)
    
    db.close()

def test_pending_does_not_schedule_duplicate(client):
    db = SessionLocal()
    hr_headers = setup_hr_and_company(client)
    app, _ = setup_job_and_app(client, hr_headers, db, status="pending")

    with patch("app.routers.hr.background_parse_cv") as mock_task:
        resp = client.post(f"/hr/applications/{app.id}/parse-cv", headers=hr_headers)
        assert resp.status_code == 200
        
        db.refresh(app)
        assert app.ai_cv_parse_revision == 1  # unchanged
        assert app.ai_cv_parse_status == "pending"
        
        mock_task.assert_not_called()
    
    db.close()

def test_retry_worker_reaches_mocked_client():
    from app.services.cv_parser_task import background_parse_cv
    db = SessionLocal()
    app = models.JobApplication(job_posting_id=1, candidate_user_id=1, status="submitted", ai_cv_parse_status="pending", ai_cv_parse_revision=1)
    db.add(app)
    db.commit()
    db.refresh(app)

    # Attach fake CV
    doc = models.Document(user_id=1, application_id=1, document_type="CV", file_name="test.pdf", file_url="test.pdf", s3_key="test.pdf")
    db.add(doc)
    db.commit()
    db.refresh(doc)
    
    link = models.JobApplicationDocument(job_application_id=app.id, document_id=doc.id, document_type="CV")
    db.add(link)
    db.commit()

    with patch("app.services.cv_parser_task.extract_document_text") as mock_extract:
        class MockExtractResult:
            class DocText:
                extraction_status = "succeeded"
                raw_text = "mocked text"
                blocks_json = []
                error_message = None
            document_text = DocText()
            skipped_cached = False
        mock_extract.return_value = MockExtractResult()

        with patch("app.services.cv_parser_task.parse_cv_document", new_callable=AsyncMock) as mock_ai:
            mock_ai.return_value = {"evidence_items": []}
            asyncio.run(background_parse_cv(app.id, 1))
            
            mock_ai.assert_called_once_with("mocked text", blocks=[])
    
    db.refresh(app)
    assert app.ai_cv_parse_status == "completed"
    assert app.ai_cv_parsed_profile == {"evidence_items": []}
    db.close()

def test_stale_previous_revision_cannot_overwrite():
    from app.services.cv_parser_task import background_parse_cv
    db = SessionLocal()
    app = models.JobApplication(job_posting_id=1, candidate_user_id=1, status="submitted", ai_cv_parse_status="pending", ai_cv_parse_revision=2)
    db.add(app)
    db.commit()
    db.refresh(app)

    # Attach fake CV
    doc = models.Document(user_id=1, application_id=1, document_type="CV", file_name="test.pdf", file_url="test.pdf", s3_key="test.pdf")
    db.add(doc)
    db.commit()
    db.refresh(doc)
    link = models.JobApplicationDocument(job_application_id=app.id, document_id=doc.id, document_type="CV")
    db.add(link)
    db.commit()

    with patch("app.services.cv_parser_task.extract_document_text") as mock_extract:
        class MockExtractResult:
            class DocText:
                extraction_status = "succeeded"
                raw_text = "mocked text"
                blocks_json = []
                error_message = None
            document_text = DocText()
            skipped_cached = False
        mock_extract.return_value = MockExtractResult()

        with patch("app.services.cv_parser_task.parse_cv_document", new_callable=AsyncMock) as mock_ai:
            mock_ai.return_value = {"evidence_items": []}
            
            # call with stale expected_revision=1
            asyncio.run(background_parse_cv(app.id, 1))
            
            # mock_ai should NOT be called because it fails at the first DB fetch
            mock_ai.assert_not_called()
    
    db.refresh(app)
    assert app.ai_cv_parse_status == "pending"  # unchanged
    db.close()
