import pytest
from unittest.mock import patch
from app.db.database import SessionLocal
from app.db import models

def register_and_login(client, *, email, role, full_name="Test User"):
    client.post(
        "/auth/register",
        json={"email": email, "full_name": full_name, "password": "Strong!Pass123", "role": role},
    )
    login_response = client.post(
        "/auth/login",
        json={"email": email, "password": "Strong!Pass123"},
    )
    return {"Authorization": f"Bearer {login_response.json()['access_token']}"}

def setup_scenario(client, db):
    # HR 1
    hr1_headers = register_and_login(client, email="hr1@example.com", role="hr")
    client.post("/companies", json={"name": "Comp 1", "description": "D", "industry": "I"}, headers=hr1_headers)
    
    # HR 2
    hr2_headers = register_and_login(client, email="hr2@example.com", role="hr")
    client.post("/companies", json={"name": "Comp 2", "description": "D", "industry": "I"}, headers=hr2_headers)

    # Candidate 1
    c1_headers = register_and_login(client, email="c1@example.com", role="candidate")
    client.post("/candidates/profile", json={"title": "T", "skills": [], "bio": "B"}, headers=c1_headers)
    # Candidate 2
    c2_headers = register_and_login(client, email="c2@example.com", role="candidate")
    client.post("/candidates/profile", json={"title": "T", "skills": [], "bio": "B"}, headers=c2_headers)
    # Candidate 3
    c3_headers = register_and_login(client, email="c3@example.com", role="candidate")
    client.post("/candidates/profile", json={"title": "T", "skills": [], "bio": "B"}, headers=c3_headers)

    # Job 1 (Company 1)
    with patch("app.routers.hr.background_parse_job"):
        j1_res = client.post("/hr/jobs", json={
            "title": "J1", "description": "D", "requirements": "R", "responsibilities": "R", 
            "employmentType": "full_time", "workMode": "onsite", "deadline": "2026-12-31"
        }, headers=hr1_headers)
    job1_id = j1_res.json()["id"]

    # Job 2 (Company 2)
    with patch("app.routers.hr.background_parse_job"):
        j2_res = client.post("/hr/jobs", json={
            "title": "J2", "description": "D", "requirements": "R", "responsibilities": "R", 
            "employmentType": "full_time", "workMode": "onsite", "deadline": "2026-12-31"
        }, headers=hr2_headers)
    job2_id = j2_res.json()["id"]

    # Applications to Job 1 (by C1, C2, C3)
    user_c1 = db.query(models.User).filter_by(email="c1@example.com").first()
    user_c2 = db.query(models.User).filter_by(email="c2@example.com").first()
    user_c3 = db.query(models.User).filter_by(email="c3@example.com").first()
    
    app1 = models.JobApplication(job_posting_id=job1_id, candidate_user_id=user_c1.id)
    app2 = models.JobApplication(job_posting_id=job1_id, candidate_user_id=user_c2.id)
    app3 = models.JobApplication(job_posting_id=job1_id, candidate_user_id=user_c3.id)
    
    # Application to Job 2 (by C1)
    app4 = models.JobApplication(job_posting_id=job2_id, candidate_user_id=user_c1.id)
    
    db.add_all([app1, app2, app3, app4])
    db.commit()

    # Mark Job 1 parsed
    job1 = db.query(models.JobPosting).get(job1_id)
    job1.ai_parse_status = "completed"
    job1.ai_parsed_profile = {"reqs": []}
    
    app1.ai_cv_parse_status = "completed"
    app1.ai_cv_parsed_profile = {"skills": []}

    app2.ai_cv_parse_status = "completed"
    app2.ai_cv_parsed_profile = {"skills": []}

    app3.ai_cv_parse_status = "failed"
    app3.ai_cv_parse_error = "Extraction failed"

    db.commit()

    return {
        "hr1": hr1_headers,
        "hr2": hr2_headers,
        "c1": c1_headers,
        "job1_id": job1_id,
        "app1_id": app1.id, # completed (C1)
        "app2_id": app2.id, # completed (C2)
        "app3_id": app3.id, # failed (C3)
        "app4_id": app4.id # C1 applying to Job2
    }

def test_hr_can_delete_application(client):
    db = SessionLocal()
    try:
        ctx = setup_scenario(client, db)
        
        # Scenario 1: Authorized HR can delete an application owned by their company.
        res = client.delete(f"/hr/applications/{ctx['app3_id']}", headers=ctx["hr1"])
        assert res.status_code == 204

        app = db.query(models.JobApplication).get(ctx["app3_id"])
        assert app is None

        # Scenario 2: HR cannot delete another company's application.
        res = client.delete(f"/hr/applications/{ctx['app1_id']}", headers=ctx["hr2"])
        assert res.status_code == 403

        # Scenario 3: Deleting an application does not delete the candidate user.
        user = db.query(models.User).filter_by(email="c3@example.com").first()
        assert user is not None

        # Scenario 4: Deleting one application does not delete the candidate’s other applications.
        # C1 applied to Job 1 (app1) and Job 2 (app4)
        client.delete(f"/hr/applications/{ctx['app1_id']}", headers=ctx["hr1"])
        app4 = db.query(models.JobApplication).get(ctx['app4_id'])
        assert app4 is not None

        # Scenario 5: Dependent ApplicationRerankResult rows are safely removed.
        # We'll trigger a rerank first to generate them.
    finally:
        db.close()

def test_hr_rerank_eligibility_and_results(client):
    db = SessionLocal()
    try:
        ctx = setup_scenario(client, db)
        # We have app1(completed), app2(completed), app3(failed). All in job 1.
        
        # Scenario 6: Two completed CV profiles plus one failed profile can trigger rerank.
        with patch("app.routers.hr.background_match_applications") as mock_worker:
            res = client.post(f"/hr/jobs/{ctx['job1_id']}/rerank", headers=ctx["hr1"])
            assert res.status_code == 200
            run_id = res.json()["id"]

            # Mock the worker execution
            from app.services.matching_task import background_match_applications
            
            # Scenario 9: Only completed CandidateProfiles are sent to the AI matching service.
            # (In test we just run the worker directly but mock httpx)
            with patch("httpx.Client.post") as mock_post:
                mock_post.return_value.json.return_value = {
                    "model_name": "qwen",
                    "results": [
                        {
                            "application_id": ctx["app1_id"], 
                            "criterion_results": [{"status": "not_matched"}],
                            "internal_candidate_score": 10.5
                        },
                        {
                            "application_id": ctx["app2_id"], 
                            "criterion_results": [{"status": "matched"}],
                            "internal_candidate_score": 25.0
                        }
                    ]
                }
                mock_post.return_value.raise_for_status = lambda: None
                background_match_applications(run_id)
                
                # Check what was sent to AI
                sent_payload = mock_post.call_args[1]["json"]
                sent_apps = sent_payload["applications"]
                assert len(sent_apps) == 2
                assert sent_apps[0]["application_id"] in (ctx["app1_id"], ctx["app2_id"])
        
        # Check rerank list for unavailable ones
        res = client.get(f"/hr/jobs/{ctx['job1_id']}/reranks", headers=ctx["hr1"])
        assert res.status_code == 200
        runs = res.json()
        assert len(runs) == 1
        results = runs[0]["application_results"]
        
        # Scenario 7 & 8: Failed/Pending application remains visible as unavailable.
        assert len(results) == 3
        # find the failed one
        failed_res = next(r for r in results if r["job_application_id"] == ctx["app3_id"])
        
        assert failed_res["availability_reason"] == "CV analysis failed"
        assert failed_res["rank_position"] is None
        assert failed_res["criterion_results_json"] == []
        
        # Test 8: Candidate rank is based on internal score descending
        # App2 has 25.0, App1 has 10.5
        app2_res = next(r for r in results if r["job_application_id"] == ctx["app2_id"])
        app1_res = next(r for r in results if r["job_application_id"] == ctx["app1_id"])
        assert app2_res["rank_position"] == 1
        assert app1_res["rank_position"] == 2
        
        # Test 9: API response does not expose raw numeric scores to HR
        assert "global_relevance_score" not in app2_res
        assert "internal_evidence_score" not in app2_res["criterion_results_json"][0]
        
        # Test 10: Duplicate rerank jobs are still blocked
        run = db.query(models.JobRerankRun).get(run_id)
        run.status = "processing"
        db.commit()
        res = client.post(f"/hr/jobs/{ctx['job1_id']}/rerank", headers=ctx["hr1"])
        assert res.status_code == 409
        
        run.status = "completed"
        db.commit()

        # Scenario 10: Fewer than two completed profiles blocks rerank clearly.
        client.delete(f"/hr/applications/{ctx['app2_id']}", headers=ctx["hr1"])
        res = client.post(f"/hr/jobs/{ctx['job1_id']}/rerank", headers=ctx["hr1"])
        assert res.status_code == 400
        assert "two AI-ready CVs" in res.json()["detail"]

        # Also verify Scenario 5: Deleting app1 removes its result
        client.delete(f"/hr/applications/{ctx['app1_id']}", headers=ctx["hr1"])
        db.expire_all()
        # The ApplicationRerankResult should be cascade deleted
        count = db.query(models.ApplicationRerankResult).filter_by(job_application_id=ctx['app1_id']).count()
        assert count == 0

    finally:
        db.close()
