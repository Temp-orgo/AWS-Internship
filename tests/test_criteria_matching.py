"""Tests for advanced matching requirements."""
import os
import pytest
import asyncio
from unittest.mock import patch, MagicMock, PropertyMock

from ai_service.app import match_applications
from ai_service.criterion_matching import categorize_criterion, prioritize_evidence, get_exact_match_score
from ai_service.schemas import MatchApplicationsRequest
from ai_service.cv_schemas import CandidateProfile
from ai_service.job_schemas import ParsedJobProfile

class MockEvidence:
    def __init__(self, evidence_type, name, source_text=""):
        self.evidence_type = evidence_type
        self.name = name
        self.source_text = source_text

def test_education_degree():
    q = "Degree in Computer Science or Software Engineering"
    cat = categorize_criterion(q)
    assert cat == "education_degree"
    
    e1 = MockEvidence("work_experience", "Software Engineer")
    e2 = MockEvidence("education", "BSc Computer Science", "Graduated with a degree in computer science")
    
    preferred = prioritize_evidence(cat, q, [e1, e2])
    assert len(preferred) == 1
    assert preferred[0].name == "BSc Computer Science"
    
    exact_score = get_exact_match_score(cat, q, preferred[0])
    assert exact_score == 1.0

def test_programming_languages():
    q = "Programming languages: C#.NET, JavaScript, Java"
    cat = categorize_criterion(q)
    assert cat == "programming_language"
    
    e1 = MockEvidence("work_experience", "Design database schema")
    e2 = MockEvidence("technical_skill", "JavaScript")
    e3 = MockEvidence("technical_skill", "Python")
    
    preferred = prioritize_evidence(cat, q, [e1, e2, e3])
    # Should select Javascript and Python (because both are languages, but Javascript matches directly)
    assert len(preferred) == 2
    names = [e.name for e in preferred]
    assert "JavaScript" in names
    
    assert get_exact_match_score(cat, q, e2) == 1.0
    # Python is not mentioned in criteria, so no exact 1.0 score
    assert get_exact_match_score(cat, q, e3) is None

def test_database():
    q = "Database management: SQL, MS SQL Server, MySQL"
    cat = categorize_criterion(q)
    assert cat == "database"
    
    e1 = MockEvidence("work_experience", "Database-design work")
    e2 = MockEvidence("technical_skill", "MS SQL Server")
    
    preferred = prioritize_evidence(cat, q, [e1, e2])
    assert len(preferred) == 1
    assert preferred[0].name == "MS SQL Server"
    
    assert get_exact_match_score(cat, q, e2) == 1.0

def test_version_control():
    q = "Version control"
    cat = categorize_criterion(q)
    assert cat == "version_control"
    
    e1 = MockEvidence("technical_skill", "Git")
    e2 = MockEvidence("technical_skill", "GitHub")
    
    preferred = prioritize_evidence(cat, q, [e1, e2])
    assert len(preferred) == 1
    assert preferred[0].name == "Git"
    
    assert get_exact_match_score(cat, q, e1) == 1.0
    assert get_exact_match_score(cat, q, e2) is None

def test_javascript_not_java():
    q = "Programming language: Java"
    cat = categorize_criterion(q)
    assert cat == "programming_language"
    
    e1 = MockEvidence("technical_skill", "JavaScript")
    
    # Javascript is a language, so it might be preferred over non-languages
    preferred = prioritize_evidence(cat, q, [e1])
    assert len(preferred) == 1
    
    # But it shouldn't get exact match for Java
    assert get_exact_match_score(cat, q, e1) is None

def test_non_direct():
    q = "Teamwork and collaboration"
    cat = categorize_criterion(q)
    assert cat is None

def test_three_state_labels():
    req = {
        "job_profile": {
            "normalized_title": "Test",
            "criteria": [
                {"name": "Require A", "importance": "required", "criterion_type": "technical_skill", "source_text": "A"},
                {"name": "Require B", "importance": "required", "criterion_type": "technical_skill", "source_text": "B"},
                {"name": "Require C", "importance": "required", "criterion_type": "technical_skill", "source_text": "C"}
            ]
        },
        "applications": [
            {
                "application_id": 1,
                "cv_parse_revision": 1,
                "candidate_profile": {
                    "evidence_items": [
                        {"evidence_id": "1", "evidence_type": "other", "name": "ev", "source_text": ""}
                    ],
                    "search_keywords": [],
                    "truncation_metadata": {"truncated": False, "original_count": 1, "final_count": 1}
                }
            }
        ]
    }
    
    # Mock model generation
    def mock_predict(*args, **kwargs):
        return [0.9, 0.5, -5.0], [0.9, 0.5, 0.01]
        
    with patch("ai_service.app.reranker.predict_both", side_effect=mock_predict):
        with patch("ai_service.app.reranker.__class__.model_loaded", new_callable=PropertyMock) as mock_loaded:
            mock_loaded.return_value = True
            req_obj = MatchApplicationsRequest(**req)
            response = match_applications(req_obj)
            res = response.results[0].criterion_results
            
            assert res[0].match_status == "matched"
            assert res[0].matched is True
            assert "strongly matches" in res[0].explanation
            
            assert res[1].match_status == "partially_matched"
            assert res[1].matched is False
            assert "partially matches" in res[1].explanation
            
            assert res[2].match_status == "not_matched"
            assert res[2].matched is False
            assert "does not sufficiently match" in res[2].explanation

def test_frontend_logic():
    with open("A:/Internship-Application/frontend/src/pages/HrApplicationDetail.jsx", "r", encoding="utf-8") as f:
        content = f.read()
    assert "Matched" in content
    assert "Partially matched" in content
    assert "Not matched" in content
    assert "c.matched" in content

def test_prioritization_logic():
    # Code-writing criteria
    assert categorize_criterion("code writing and optimization") == "code_writing_optimization"
    
    evs = [
        MockEvidence("work_experience", "Develop backend service", "performance"),
        MockEvidence("work_experience", "implement framework", ""),
        MockEvidence("technical_skill", "Teamwork", ""),
    ]
    pref = prioritize_evidence("code_writing_optimization", "", evs)
    assert len(pref) == 1
    assert "backend" in pref[0].name.lower()
    
    # Testing/debugging remains unchanged
    assert categorize_criterion("Testing and debugging") == "testing_debugging"
    evs = [
        MockEvidence("work_experience", "fix defects", "found bugs"),
        MockEvidence("technical_skill", "Teamwork", "")
    ]
    pref = prioritize_evidence("testing_debugging", "", evs)
    assert len(pref) == 1
    assert "defects" in pref[0].name
    
    # Maintenance/support
    assert categorize_criterion("System maintenance and support") == "maintenance_support"
    evs = [
        MockEvidence("work_experience", "maintain existing systems", "application defects"),
        MockEvidence("technical_skill", "Teamwork", "")
    ]
    pref = prioritize_evidence("maintenance_support", "", evs)
    assert len(pref) == 1
    assert "maintain" in pref[0].name
    
    # Problem solving
    assert categorize_criterion("Problem-solving capabilities") == "problem_solving"
    evs = [
        MockEvidence("work_experience", "validation framework", "saved time"),
        MockEvidence("technical_skill", "Teamwork", "")
    ]
    pref = prioritize_evidence("problem_solving", "", evs)
    assert len(pref) == 1
    assert "validation" in pref[0].name
    
    # Analytical skills
    assert categorize_criterion("Analytical skills") == "analytical_skills"
    evs = [
        MockEvidence("work_experience", "Database schema design", ""),
        MockEvidence("technical_skill", "Teamwork", "")
    ]
    pref = prioritize_evidence("analytical_skills", "", evs)
    assert len(pref) == 1
    assert "schema" in pref[0].name
    
    # Verify unrelated remain unchanged
    assert categorize_criterion("Experience with CI/CD pipelines") is None
    assert categorize_criterion("Proficiency in programming languages") == "programming_language"

def test_category_specific_partial_floor():
    req = {
        "job_profile": {
            "normalized_title": "Test Job",
            "criteria": [
                {"name": "Problem-solving capabilities", "importance": "required", "criterion_type": "soft_skill", "source_text": "x"},
                {"name": "Analytical skills", "importance": "required", "criterion_type": "soft_skill", "source_text": "x"},
                {"name": "Code writing and optimization", "importance": "required", "criterion_type": "soft_skill", "source_text": "x"},
                {"name": "System maintenance and support", "importance": "required", "criterion_type": "soft_skill", "source_text": "x"},
                {"name": "Degree in Computer Science", "importance": "required", "criterion_type": "education", "source_text": "x"},
                {"name": "Testing and debugging", "importance": "required", "criterion_type": "soft_skill", "source_text": "x"},
                {"name": "CI/CD pipelines", "importance": "required", "criterion_type": "technical_skill", "source_text": "x"}
            ]
        },
        "applications": [
            {
                "application_id": 1,
                "cv_parse_revision": 1,
                "candidate_profile": {
                    "evidence_items": [
                        {"evidence_id": "0", "evidence_type": "work_experience", "name": "validation framework", "source_text": "saved 20% development time fix issue"},
                        {"evidence_id": "1", "evidence_type": "work_experience", "name": "Design database schema", "source_text": "requirements analysis"},
                        {"evidence_id": "2", "evidence_type": "work_experience", "name": "develop backend service", "source_text": "optimize performance and save time"},
                        {"evidence_id": "3", "evidence_type": "work_experience", "name": "fix application defect", "source_text": "system support"},
                        {"evidence_id": "10", "evidence_type": "education", "name": "BSc Computer Science", "source_text": "computer science"},
                        {"evidence_id": "11", "evidence_type": "work_experience", "name": "Testing and debugging", "source_text": "fix bugs"},
                        {"evidence_id": "12", "evidence_type": "work_experience", "name": "CI/CD", "source_text": "jenkins"},
                    ],
                    "search_keywords": [],
                    "truncation_metadata": {"truncated": False, "original_count": 7, "final_count": 7}
                }
            },
            {
                "application_id": 2,
                "cv_parse_revision": 1,
                "candidate_profile": {
                    "evidence_items": [
                        {"evidence_id": "4", "evidence_type": "technical_skill", "name": "Teamwork", "source_text": "x"},
                        {"evidence_id": "5", "evidence_type": "technical_skill", "name": "Communication", "source_text": "x"},
                        {"evidence_id": "6", "evidence_type": "technical_skill", "name": "C#.NET", "source_text": "x"},
                        {"evidence_id": "7", "evidence_type": "other", "name": "Technical documentation", "source_text": "x"},
                        {"evidence_id": "8", "evidence_type": "technical_skill", "name": "GitHub", "source_text": "x"},
                        {"evidence_id": "9", "evidence_type": "work_experience", "name": "develop something", "source_text": "x"},
                    ],
                    "search_keywords": [],
                    "truncation_metadata": {"truncated": False, "original_count": 6, "final_count": 6}
                }
            }
        ]
    }
    
    def mock_predict(pairs, **kwargs):
        return [-5.0] * len(pairs), [0.01] * len(pairs)
        
    with patch("ai_service.app.reranker.predict_both", side_effect=mock_predict):
        with patch("ai_service.app.reranker.__class__.model_loaded", new_callable=PropertyMock) as mock_loaded:
            mock_loaded.return_value = True
            req_obj = MatchApplicationsRequest(**req)
            response = match_applications(req_obj)
            
            # Candidate 1: Positive cases
            c1_res = [c for c in response.results if c.application_id == 1][0].criterion_results
            assert c1_res[0].match_status == "partially_matched"
            assert "partially matches" in c1_res[0].explanation
            assert c1_res[1].match_status == "partially_matched"
            assert c1_res[2].match_status == "partially_matched"
            assert c1_res[3].match_status == "partially_matched"
            assert c1_res[4].match_status == "matched"
            assert c1_res[4].internal_evidence_score == 1.0
            assert c1_res[5].match_status == "not_matched"
            assert c1_res[6].match_status == "not_matched"
            
            # Candidate 2: Negative cases
            c2_res = [c for c in response.results if c.application_id == 2][0].criterion_results
            assert c2_res[0].match_status == "not_matched" # Teamwork for problem solving
            assert c2_res[1].match_status == "not_matched" # Communication for analytical
            assert c2_res[2].match_status == "not_matched" # C#.NET for code writing
            assert c2_res[3].match_status == "not_matched" # Technical doc for maintenance
