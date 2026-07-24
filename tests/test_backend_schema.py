import json
from app.db.schemas import CriterionResultRead

def test_backend_schema_retains_match_status():
    # Simulate data coming from AI service and DB
    data = {
        "criterion_index": 0,
        "criterion_name": "Testing",
        "importance": "required",
        "status": "partial",
        "match_status": "partially_matched",
        "matched": False,
        "explanation": "test explanation",
        "evidence_text": "evidence",
        "evidence_name": "evidence name"
    }
    
    # 2 & 3. Parse with schema used for GET response
    parsed = CriterionResultRead(**data)
    assert parsed.match_status == "partially_matched"
    assert parsed.matched is False

if __name__ == "__main__":
    test_backend_schema_retains_match_status()
    print("Backend schema test passed.")
