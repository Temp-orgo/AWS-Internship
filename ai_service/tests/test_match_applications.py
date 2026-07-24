import sys
from unittest.mock import MagicMock
sys.modules['torch'] = MagicMock()
sys.modules['transformers'] = MagicMock()
sys.modules['sentence_transformers'] = MagicMock()

import pytest
from fastapi.testclient import TestClient
from ai_service.app import app, MAX_TEXT_CHARS, BATCH_PAIR_SIZE
from ai_service.schemas import MatchApplicationsRequest
import ai_service.app as app_module

@pytest.fixture
def client():
    app_module.AI_SERVICE_API_KEY = "test-key"
    app_module.INFERENCE_CHUNK_SIZE = 128
    return TestClient(app)

def test_match_applications_micro_batching(client, monkeypatch):
    calls = []
    
    def mock_predict_both(pairs, batch_size=None):
        calls.append(len(pairs))
        return [0.8] * len(pairs), [0.8] * len(pairs)
        
    monkeypatch.setattr(app_module.reranker, "predict_both", mock_predict_both)
    
    # 2 candidates * 13 criteria * 51 evidence = 1326 pairs
    criteria = []
    for i in range(13):
        criteria.append({
            "name": f"Crit {i}",
            "criterion_type": "technical_skill",
            "importance": "required",
            "source_text": "text"
        })
        
    evidence_items = []
    for i in range(51):
        evidence_items.append({
            "name": f"Ev {i}",
            "evidence_type": "technical_skill",
            "source_text": "text"
        })
        
    applications = [
        {
            "application_id": 1,
            "cv_parse_revision": 1,
            "candidate_profile": {
                "headline": "H1",
                "summary": "S1",
                "evidence_items": evidence_items,
                "search_keywords": []
            }
        },
        {
            "application_id": 2,
            "cv_parse_revision": 1,
            "candidate_profile": {
                "headline": "H2",
                "summary": "S2",
                "evidence_items": evidence_items,
                "search_keywords": []
            }
        }
    ]
    
    payload = {
        "job_profile": {
            "normalized_title": "job",
            "criteria": criteria
        },
        "applications": applications
    }
    
    res = client.post("/match-applications", json=payload, headers={"X-AI-Service-Key": "test-key"})
    assert res.status_code == 200, res.text
    data = res.json()
    
    assert len(data["results"]) == 2
    
    # Total pairs = 663 per candidate. Chunks of 128: 5 chunks of 128, 1 of 23
    # For two candidates, that is 6 + 6 = 12 chunks
    assert len(calls) == 12
    assert sum(calls) == 1326

def test_match_applications_independent_failure(client, monkeypatch):
    calls = []
    
    def mock_predict_both(pairs, batch_size=None):
        if len(calls) == 0:
            calls.append(True)
            raise RuntimeError("CUDA Error")
        return [0.8] * len(pairs), [0.8] * len(pairs)
        
    monkeypatch.setattr(app_module.reranker, "predict_both", mock_predict_both)
    
    payload = {
        "job_profile": {
            "normalized_title": "job",
            "criteria": [{"name": "Crit", "criterion_type": "technical_skill", "importance": "required", "source_text": "text"}]
        },
        "applications": [
            {
                "application_id": 1,
                "cv_parse_revision": 1,
                "candidate_profile": {
                    "headline": "H1",
                    "summary": "S1",
                    "evidence_items": [{"name": "Ev", "evidence_type": "technical_skill", "source_text": "text"}],
                    "search_keywords": []
                }
            },
            {
                "application_id": 2,
                "cv_parse_revision": 1,
                "candidate_profile": {
                    "headline": "H2",
                    "summary": "S2",
                    "evidence_items": [{"name": "Ev", "evidence_type": "technical_skill", "source_text": "text"}],
                    "search_keywords": []
                }
            }
        ]
    }
    
    res = client.post("/match-applications", json=payload, headers={"X-AI-Service-Key": "test-key"})
    assert res.status_code == 200, res.text
    data = res.json()
    
    assert len(data["results"]) == 2
    assert "error" in data["results"][0] and data["results"][0]["error"] is not None
    assert data["results"][1]["error"] is None
    assert len(data["results"][1]["criterion_results"]) == 1
