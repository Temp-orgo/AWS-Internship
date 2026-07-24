"""CV parser service.

Orchestrates the full parsing pipeline for a CV:

    CVParsingInput
        -> prompt construction
        -> LLM generation
        -> JSON extraction
        -> Pydantic validation
        -> grounding validation
        -> post-processing
        -> CandidateProfile
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

from pydantic import ValidationError

from ai_service.cv_prompt import build_parser_prompt, build_repair_prompt
from ai_service.cv_schemas import (
    CandidateEvidence,
    CandidateProfile,
    CVParsingInput,
)
from ai_service.job_parser import (
    EmptyModelOutputError,
    GroundingError,
    JobParserError,
    JsonExtractionError,
    MAX_RETRIES,
    SchemaValidationError,
    extract_json,
)
from ai_service.llm import JobParserLLM

logger = logging.getLogger(__name__)

@dataclass
class CVGroundingResult:
    accepted: list[CandidateEvidence] = field(default_factory=list)
    rejected: list[CandidateEvidence] = field(default_factory=list)
    rejection_reasons: list[str] = field(default_factory=list)

def _normalize_for_grounding(text: str) -> str:
    result = " ".join(text.lower().split())
    result = re.sub(r"[^\w\s]", " ", result)
    return " ".join(result.split())

def _is_grounded(source_text: str, corpus_parts: list[str]) -> bool:
    norm_source = _normalize_for_grounding(source_text)
    if not norm_source or len(norm_source) < 3:
        return False

    for part in corpus_parts:
        norm_part = _normalize_for_grounding(part)
        if norm_source in norm_part:
            return True

    source_words = set(norm_source.split())
    if len(source_words) < 2:
        return False

    for part in corpus_parts:
        part_words = set(_normalize_for_grounding(part).split())
        overlap = source_words & part_words
        if len(overlap) / len(source_words) >= 0.6:
            return True

    return False

def validate_cv_grounding(
    profile: CandidateProfile,
    cv: CVParsingInput,
) -> CVGroundingResult:
    corpus_parts = [cv.document_text]
    result = CVGroundingResult()

    for evidence in profile.evidence_items:
        if _is_grounded(evidence.source_text, corpus_parts):
            result.accepted.append(evidence)
        else:
            result.rejected.append(evidence)
            reason = f"Evidence '{evidence.name}' rejected: source_text not found in input"
            result.rejection_reasons.append(reason)
            logger.debug(reason)

    return result

def _evidence_dedup_key(e: CandidateEvidence) -> tuple:
    name = (e.canonical_name or e.name).strip().lower()
    return (
        e.evidence_type,
        name,
        e.organization.strip().lower() if e.organization else None,
        e.role.strip().lower() if e.role else None,
        e.start_date.strip().lower() if e.start_date else None,
        e.end_date.strip().lower() if e.end_date else None,
    )

def _deduplicate_evidence(
    evidence_items: list[CandidateEvidence],
) -> list[CandidateEvidence]:
    seen: set[tuple] = set()
    result: list[CandidateEvidence] = []
    for e in evidence_items:
        key = _evidence_dedup_key(e)
        if key not in seen:
            seen.add(key)
            result.append(e)
    return result

def _deduplicate_strings(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        key = item.strip().lower()
        if key and key not in seen:
            seen.add(key)
            result.append(item.strip())
    return result

def post_process_cv(
    profile: CandidateProfile,
    grounded_evidence: list[CandidateEvidence],
) -> CandidateProfile:
    return CandidateProfile(
        headline=profile.headline.strip() if profile.headline else None,
        summary=profile.summary.strip() if profile.summary else None,
        evidence_items=_deduplicate_evidence(grounded_evidence),
        search_keywords=_deduplicate_strings(profile.search_keywords),
    )

def parse_cv(
    cv: CVParsingInput,
    llm: JobParserLLM,
    max_retries: int = MAX_RETRIES,
) -> CandidateProfile:
    import os
    import re
    import uuid
    mode = os.getenv("CV_PARSER_MODE", "fast").strip().lower()
    
    # In fast mode, bypass the generative LLM entirely and map blocks to evidence directly.
    # This solves the 5-second SLA requirement for CV parsing.
    if mode == "fast" and cv.blocks:
        evidence_items = []
        max_evidence = int(os.getenv("CV_PARSER_MAX_EVIDENCE_ITEMS", "300"))
        blocks = cv.blocks

        # Ensure we don't drop important sections if we have to truncate
        # Determine priority: Education > Experience > Skills > Others
        def block_priority(b):
            h = (b.get("heading") or "").lower()
            if "education" in h: return 0
            if "experience" in h or "work" in h or "employment" in h: return 1
            if "skill" in h: return 2
            return 3

        # We want to process sequentially, but if processing sequentially would exceed max_evidence,
        # we might need to prioritize. Actually, we can just parse them all, then sort/truncate if needed.
        all_parsed_items = []
        current_section = "other"

        for b in blocks:
            heading = b.get("heading") or "Unknown"
            h_lower = heading.lower()
            text = b.get("text", "")
            page_num = b.get("source_page")
            block_id = b.get("id") or str(uuid.uuid4())

            # Determine major section from heading
            if re.search(r'\b(education|university|college)\b', h_lower):
                current_section = "education"
            elif re.search(r'\b(experience|work|employment|engineer|developer)\b', h_lower):
                current_section = "work_experience"
            elif re.search(r'\b(skill|skills|technologies|programming|framework|frameworks|database|databases|version|software)\b', h_lower):
                current_section = "technical_skill"
            elif re.search(r'\b(project|projects)\b', h_lower):
                current_section = "project_experience"
            elif re.search(r'\b(publication|publications|research)\b', h_lower):
                current_section = "research_experience"
            elif re.search(r'\b(achievement|achievements|award|awards)\b', h_lower):
                current_section = "achievement"
            elif re.search(r'\b(pastime|pastimes|activity|activities|hobby|hobbies)\b', h_lower):
                current_section = "other"
            
            ev_type = current_section
            
            # If the text itself screams 'work_experience' (e.g. Responsibilities), override
            if "responsibilities:" in text.lower():
                ev_type = "work_experience"

            # Determine prefix context (role, company, dates)
            prefix = ""
            lines = text.strip().split('\n')
            if ev_type in ("work_experience", "project_experience"):
                for line in lines[:4]:
                    if __import__("re").match(r'^\s*[-*\u2022\u25E6\u2023\u2043]', line) or len(line) > 120:
                        break
                    prefix += line.strip() + " | "
                prefix = prefix.strip(" | ")

            # Split logic for all types to extract atomic evidence items
            import re
            
            if ev_type == "technical_skill":
                # For skills, split by comma, newline, or bullets
                parts = re.split(r'[,\n\u2022\u25E6\u2023\u2043]+', text)
            else:
                # For non-skills, split by double newlines or bullets
                parts = re.split(r'\n\s*\n|\n\s*(?:[-*\u2022\u25E6\u2023\u2043])\s*|\s+(?:[-*\u2022\u25E6\u2023\u2043])\s+', text)
                
                # If block is very long and didn't split, try splitting by sentences
                if len(parts) <= 1 and len(text) > 200:
                    if ev_type in ("work_experience", "project_experience"):
                        # Handle fused responsibilities without punctuation
                        verbs = ["Design", "Implement", "Collaborate", "Communicate", "Develop", "Write", "Prepare", "Fix", "Reduce", "Create", "Manage", "Lead", "Build", "Optimized"]
                        modified_text = text
                        for verb in verbs:
                            modified_text = re.sub(r'([a-z0-9:,])\s+(' + verb + r'\b)', r'\1\n\2', modified_text)
                        
                        parts = []
                        for chunk in modified_text.split("\n"):
                            if ". " in chunk:
                                parts.extend([s.strip() + "." for s in chunk.split(". ") if s.strip()])
                            else:
                                parts.append(chunk.strip())
                    elif ". " in text:
                        parts = [s.strip() + "." for s in text.split(". ") if s.strip()]

            for p in parts:
                p = p.strip().strip("-*•◦‣⁃,.")
                if len(p) < 3: 
                    continue
                
                # Determine a concise name
                if ev_type == "technical_skill" and len(p) < 60:
                    name = p
                else:
                    words = p.split()
                    name = " ".join(words[:5])
                    if len(words) > 5:
                        name += "..."
                    
                all_parsed_items.append({
                    "evidence_id": str(uuid.uuid4()),
                    "evidence_type": ev_type,
                    "name": name.strip(),
                    "normalized_name": name.strip().lower(),
                    "source_text": p,
                    "source_block_id": block_id,
                    "page_number": page_num,
                    "section": heading,
                    "priority": block_priority(b),
                    "role": prefix if prefix else None
                })

        # Truncation logic
        total_parsed = len(all_parsed_items)
        truncated = False
        if total_parsed > max_evidence:
            truncated = True
            # deterministic selection: sort by priority, then by original order (using index)
            for i, item in enumerate(all_parsed_items):
                item["_orig_idx"] = i
            all_parsed_items.sort(key=lambda x: (x["priority"], x["_orig_idx"]))
            all_parsed_items = all_parsed_items[:max_evidence]
            # restore original order
            all_parsed_items.sort(key=lambda x: x["_orig_idx"])
            for item in all_parsed_items:
                del item["_orig_idx"]
                del item["priority"]
        else:
            for item in all_parsed_items:
                if "priority" in item:
                    del item["priority"]

        profile = CandidateProfile(
            evidence_items=all_parsed_items,
            truncation_metadata={
                "truncated": truncated,
                "original_count": total_parsed,
                "final_count": len(all_parsed_items)
            }
        )
        return profile

    prompt = build_parser_prompt(cv)
    last_error = ""
    last_raw = ""

    for attempt in range(1 + max_retries):
        if attempt == 0:
            current_prompt = prompt
        else:
            logger.info("CV Parser retry %d/%d", attempt, max_retries)
            current_prompt = build_repair_prompt(last_raw, last_error)

        raw_output = llm.generate(current_prompt)
        last_raw = raw_output

        if not raw_output or not raw_output.strip():
            last_error = "Model returned empty output"
            if attempt < max_retries:
                continue
            raise EmptyModelOutputError(last_error)

        try:
            raw_json = extract_json(raw_output)
        except JsonExtractionError as exc:
            last_error = str(exc)
            if attempt < max_retries:
                continue
            raise

        try:
            if isinstance(raw_json, list):
                # Fast mode block classification
                evidence_items = []
                block_map = {b["block_id"]: b for b in (cv.blocks or [])}
                for item in raw_json:
                    block_id = item.get("block_id")
                    b = block_map.get(block_id)
                    if not b:
                        continue
                    evidence_items.append({
                        "evidence_type": item.get("evidence_type", "other"),
                        "name": item.get("name", "Unknown"),
                        "source_text": b.get("text", ""),
                        "page_number": b.get("source_page"),
                        "section": b.get("heading")
                    })
                profile = CandidateProfile(evidence_items=evidence_items)
            else:
                profile = CandidateProfile.model_validate(raw_json)
        except ValidationError as exc:
            last_error = str(exc)
            if attempt < max_retries:
                continue
            raise SchemaValidationError(
                f"Schema validation failed: {exc}",
                raw_json=raw_json,
            ) from exc

        grounding = validate_cv_grounding(profile, cv)

        if grounding.rejected:
            logger.info(
                "CV Grounding rejected %d/%d evidence items",
                len(grounding.rejected),
                len(profile.evidence_items),
            )

        if len(cv.document_text) > 20 and not grounding.accepted and profile.evidence_items:
            last_error = "All evidence items were rejected by grounding validation."
            if attempt < max_retries:
                continue
            raise GroundingError(last_error)

        return post_process_cv(profile, grounding.accepted)

    raise JobParserError(f"CV parser exhausted all attempts. Last error: {last_error}")
