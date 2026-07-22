import pytest
import asyncio
from unittest.mock import patch, AsyncMock
from app.db.database import SessionLocal
from app.db import models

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
    hr_headers = register_and_login(client, email="hr-matching@example.com", role="hr", full_name="Matching HR")
    client.post(
        "/companies",
        json={"name": "Matching Company", "description": "Company for matching testing.", "industry": "Technology"},
        headers=hr_headers,
    )
    return hr_headers

def test_hr_rerank_stores_sorted_candidate_results(client):
    """Test 1 - Complete HR rerank happy path"""
    db = SessionLocal()
    hr_headers = setup_hr_and_company(client)

    with patch("app.routers.hr.background_parse_job"):
        response = client.post("/hr/jobs", json={"title": "Backend Dev", "description": "Backend", "requirements": "Python"}, headers=hr_headers)
    job_id = response.json()["id"]

    job = db.query(models.JobPosting).filter_by(id=job_id).first()
    with patch("app.services.job_parser_task.parse_job_description", new_callable=AsyncMock) as mock_ai:
        mock_ai.return_value = {"criteria": [{"name": "Python", "importance": "required"}]}
        from app.services.job_parser_task import background_parse_job
        asyncio.run(background_parse_job(job_id, job.ai_parse_revision))

    # Add candidate and application via DB directly
    register_and_login(client, email="cand1@example.com", role="candidate", full_name="Cand 1")
    cand_user = db.query(models.User).filter_by(email="cand1@example.com").first()
    app = models.JobApplication(
        job_posting_id=job_id,
        candidate_user_id=cand_user.id,
        status="submitted",
        ai_cv_parse_status="completed",
        ai_cv_parse_revision=1,
        ai_cv_parsed_profile={"evidence_items": [{"name": "Python Exp", "evidence_type": "experience"}]}
    )
    db.add(app)
    db.commit()
    db.refresh(app)

    # Make sure job is updated in the current session
    job = db.query(models.JobPosting).filter_by(id=job_id).first()
    db.refresh(job)

    with patch("app.routers.hr.background_match_applications"):
        rerank_resp = client.post(f"/hr/jobs/{job_id}/rerank", headers=hr_headers)
        assert rerank_resp.status_code == 200, rerank_resp.text
        run_id = rerank_resp.json()["id"]

    # Request rerank background task
    with patch("httpx.Client.post") as mock_httpx_post:
        class MockResponse:
            def raise_for_status(self): pass
            def json(self): return {
                "model_name": "qwen",
                "results": [{
                    "application_id": app.id,
                    "criterion_results": [{
                        "criterion_index": 0, "criterion_name": "Python", "importance": "required",
                        "status": "matched", "explanation": "Matches.", "evidence_text": "Python Exp", "internal_evidence_score": 0.9
                    }]
                }]
            }
        mock_httpx_post.return_value = MockResponse()

        from app.services.matching_task import background_match_applications
        background_match_applications(run_id)

    list_resp = client.get(f"/hr/jobs/{job_id}/reranks", headers=hr_headers)
    list_data = list_resp.json()
    assert list_data[0]["status"] == "completed"
    assert len(list_data[0]["application_results"]) == 1
    assert list_data[0]["application_results"][0]["job_application_id"] == app.id
    db.close()


def test_stale_job_or_cv_revision_cannot_publish_rerank_results(client):
    """Test 2 - Stale revision protection"""
    db = SessionLocal()
    hr_headers = setup_hr_and_company(client)

    with patch("app.routers.hr.background_parse_job"):
        response = client.post("/hr/jobs", json={"title": "Test Stale", "description": "Test", "requirements": "Python"}, headers=hr_headers)
    job_id = response.json()["id"]

    job = db.query(models.JobPosting).filter_by(id=job_id).first()
    with patch("app.services.job_parser_task.parse_job_description", new_callable=AsyncMock) as mock_ai:
        mock_ai.return_value = {"criteria": [{"name": "Python", "importance": "required"}]}
        from app.services.job_parser_task import background_parse_job
        asyncio.run(background_parse_job(job_id, job.ai_parse_revision))

    with patch("app.routers.hr.background_match_applications"):
        rerank_resp = client.post(f"/hr/jobs/{job_id}/rerank", headers=hr_headers)
        run_1_id = rerank_resp.json()["id"]

    with patch("app.routers.hr.background_parse_job"):
        client.put(f"/hr/jobs/{job_id}", json={"requirements": "Python, Java"}, headers=hr_headers)

    from app.services.matching_task import background_match_applications
    background_match_applications(run_1_id)

    list_resp = client.get(f"/hr/jobs/{job_id}/reranks", headers=hr_headers)
    run1 = [r for r in list_resp.json() if r["id"] == run_1_id][0]

    # In my logic, matching fails if the job's AI parsing status is not completed.
    # When I put the job above, its parse status goes back to pending.
    assert run1["status"] == "failed"
    db.close()


def test_rerank_authorization_visibility_and_unavailable_candidates(client):
    """Test 3 - Authorization, visibility, and unavailable candidates"""
    db = SessionLocal()
    hr_headers = setup_hr_and_company(client)

    with patch("app.routers.hr.background_parse_job"):
        response = client.post("/hr/jobs", json={"title": "Auth Job", "description": "Test", "requirements": "Python"}, headers=hr_headers)
    job_id = response.json()["id"]

    job = db.query(models.JobPosting).filter_by(id=job_id).first()
    with patch("app.services.job_parser_task.parse_job_description", new_callable=AsyncMock) as mock_ai:
        mock_ai.return_value = {"criteria": [{"name": "Python", "importance": "required"}]}
        from app.services.job_parser_task import background_parse_job
        asyncio.run(background_parse_job(job_id, job.ai_parse_revision))

    candidate_headers = register_and_login(client, email="hack@example.com", role="candidate", full_name="Hacker")

    assert client.post(f"/hr/jobs/{job_id}/rerank", headers=candidate_headers).status_code == 403
    assert client.get(f"/hr/jobs/{job_id}/reranks", headers=candidate_headers).status_code == 403

    # Create app but leave it pending
    hack_user = db.query(models.User).filter_by(email="hack@example.com").first()
    app = models.JobApplication(
        job_posting_id=job_id,
        candidate_user_id=hack_user.id,
        status="submitted",
        ai_cv_parse_status="pending",
        ai_cv_parse_revision=1,
    )
    db.add(app)
    db.commit()

    with patch("app.routers.hr.background_match_applications"):
        rerank_resp = client.post(f"/hr/jobs/{job_id}/rerank", headers=hr_headers)
        assert rerank_resp.status_code == 200, rerank_resp.text
        run_id = rerank_resp.json()["id"]

    with patch("httpx.Client.post") as mock_httpx_post:
        class MockResponse:
            def raise_for_status(self): pass
            def json(self): return {"model_name": "qwen", "results": []}
        mock_httpx_post.return_value = MockResponse()

        from app.services.matching_task import background_match_applications
        background_match_applications(run_id)

    list_resp = client.get(f"/hr/jobs/{job_id}/reranks", headers=hr_headers)
    run = list_resp.json()[0]
    assert run["status"] == "completed"
    assert len(run["application_results"]) == 0
    db.close()
