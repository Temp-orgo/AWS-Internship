import argparse
import json
import os
import time
from pathlib import Path
from sqlalchemy.orm import Session

# Add backend dir to path if run from scripts
import sys
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '../backend')))

from app.db.database import SessionLocal
from app.db import models
from app.services.storage_service import StorageService
from app.services.document_text_service import extract_pdf_pages, normalize_raw_text, build_blocks_from_pages, build_semantic_groups

# Import directly from ai_service to bypass HTTP
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from ai_service.cv_parser import parse_cv
from ai_service.cv_schemas import CVParsingInput

from app.services.job_parser_client import parse_job_description
from app.core.config import get_settings

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--application-id", type=int, required=True)
    parser.add_argument("--job-id", type=int, required=True)
    parser.add_argument("--output-dir", type=str, required=True)
    args = parser.parse_args()

    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    db: Session = SessionLocal()
    
    app = db.query(models.JobApplication).get(args.application_id)
    job = db.query(models.JobPosting).get(args.job_id)
    
    if not app:
        print("Application not found.")
        return
    if not job:
        print("Job not found.")
        return

    doc = None
    for jad in app.attached_documents:
        doc = jad.document
        break
    
    if not doc:
        print("No document found for application.")
        return

    # 01
    meta = {
        "source_filename": doc.file_name,
        "s3_key": doc.s3_key,
        "document_type": doc.document_type
    }
    with open(out_dir / "01_document_metadata.json", "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2)

    storage = StorageService()
    file_bytes = storage.read_file_bytes(doc.s3_key)
    meta["file_size"] = len(file_bytes)
    
    t0 = time.time()
    pages = extract_pdf_pages(file_bytes)
    t1 = time.time()
    pdf_ext_time = t1 - t0

    # 02
    raw_text = "\n\n---PAGE BREAK---\n\n".join([p["text"] for p in pages])
    with open(out_dir / "02_raw_pdf_text.txt", "w", encoding="utf-8") as f:
        f.write(raw_text)

    # 03
    t0 = time.time()
    clean_text = normalize_raw_text("\n\n".join([p["text"] for p in pages if p["text"].strip()]))
    t1 = time.time()
    clean_ext_time = t1 - t0
    
    with open(out_dir / "03_cleaned_text.txt", "w", encoding="utf-8") as f:
        f.write(clean_text)

    # 04
    t0 = time.time()
    blocks = build_blocks_from_pages(pages)
    t1 = time.time()
    seg_time = t1 - t0
    
    with open(out_dir / "04_section_blocks.json", "w", encoding="utf-8") as f:
        json.dump(blocks, f, indent=2)

    # 05
    t0 = time.time()
    cv_input = CVParsingInput(document_text=clean_text, blocks=blocks)
    candidate_profile = parse_cv(cv_input, None)
    t1 = time.time()
    cv_gen_time = t1 - t0
    
    # candidate_profile is a CandidateProfile object, need to convert to dict for json
    with open(out_dir / "05_candidate_profile.json", "w", encoding="utf-8") as f:
        json.dump(candidate_profile.model_dump(), f, indent=2)

    # 06
    with open(out_dir / "06_job_profile.json", "r", encoding="utf-8") as f:
        job_profile_dict = json.load(f)
    with open(out_dir / "06_job_profile.json", "w", encoding="utf-8") as f:
        json.dump(job_profile_dict, f, indent=2)

    # 07
    req = {
        "job_profile": job_profile_dict,
        "applications": [{
            "application_id": app.id,
            "cv_parse_revision": 1,
            "candidate_profile": candidate_profile.model_dump()
        }]
    }
    with open(out_dir / "07_match_request.json", "w", encoding="utf-8") as f:
        json.dump(req, f, indent=2)

    # 08
    import httpx
    t0 = time.time()
    settings = get_settings()
    url = f"{settings.AI_SERVICE_BASE_URL.rstrip('/')}/match-applications"
    headers = {"X-AI-Service-Key": settings.AI_SERVICE_API_KEY} if getattr(settings, "AI_SERVICE_API_KEY", None) else {}
    with httpx.Client(timeout=600) as client:
        response = client.post(url, json=req, headers=headers)
        if response.status_code >= 400:
            print("ERROR:", response.text)
        response.raise_for_status()
        res = response.json()
    t1 = time.time()
    rerank_time = t1 - t0
    with open(out_dir / "08_match_response.json", "w", encoding="utf-8") as f:
        json.dump(res, f, indent=2)

    # 09 summary
    app_res = res["results"][0]["criterion_results"]
    summary = {
        "source_filename": doc.file_name,
        "MIME type": "application/pdf",
        "file size": len(file_bytes),
        "page count": len(pages),
        "extracted character count per page": {p["page"]: len(p["text"]) for p in pages},
        "extracted line count per page": {p["page"]: len(p["text"].splitlines()) for p in pages},
        "total cleaned character count": len(clean_text),
        "detected sections": list(set([b.get("heading") for b in blocks if b.get("heading")])),
        "evidence count by evidence type": {},
        "evidence count by section": {},
        "criterion count": len(app_res),
        "candidate blocks considered per criterion": "N/A - using full text mostly?",
        "reranker score or normalized score per criterion": [r.get("internal_evidence_score") for r in app_res],
        "final match decision": [r.get("status") for r in app_res],
        "selected evidence name": [r.get("evidence_name") for r in app_res],
        "parser generation duration": cv_gen_time,
        "reranker duration": rerank_time,
        "whether model repair was used": False,
        "whether any text was truncated": False,
        "pdf_extraction_time": pdf_ext_time,
        "cleaning_time": clean_ext_time,
        "segmentation_time": seg_time,
    }
    
    # calc ev
    for ev in candidate_profile.evidence_items:
        t = ev.evidence_type
        s = ev.section
        summary["evidence count by evidence type"][t] = summary["evidence count by evidence type"].get(t, 0) + 1
        summary["evidence count by section"][s] = summary["evidence count by section"].get(s, 0) + 1

    with open(out_dir / "09_audit_summary.json", "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)

    print("Audit done. See", out_dir)

if __name__ == "__main__":
    main()
