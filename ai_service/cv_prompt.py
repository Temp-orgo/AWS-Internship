"""Prompt construction for the CV parser.

Builds a structured prompt that instructs the generative LLM to convert
a ``CVParsingInput`` into a ``CandidateProfile`` JSON object.

Supports fast and quality modes via CV_PARSER_MODE env var.
"""

from __future__ import annotations

import os

from ai_service.cv_schemas import CVParsingInput

_CV_PARSER_MODE = os.getenv("CV_PARSER_MODE", "fast").strip().lower()

_SYSTEM_INSTRUCTION_FAST = """\
You are a CV block classifier. 
I will give you a list of CV text blocks as JSON. Each block has an ID, heading, and text.
Your task is to classify and extract distinct evidence items (skills, experiences, education, etc.) from these blocks.

RULES:
1. Return ONLY valid JSON array of objects. No markdown, no prose.
2. For each distinct skill, role, education, or project you find in a block, create an object.
3. You can create multiple objects per block (e.g., if a block lists multiple skills, create one object per skill).
4. Do NOT rewrite or summarize the source text. I already have the source text. Just give me the block_id and the classified properties.
5. "name" should be a concise summary of the evidence (e.g., "Python", "Software Engineer at Google", "Bachelors in CS").
"""

_SYSTEM_INSTRUCTION_QUALITY = """\
You are a structured CV parser.

TASK:
Convert the candidate's CV text below into a single JSON object matching the schema.

RULES:
1. Return ONLY valid JSON. No markdown fences, no prose, no explanation.
2. Create one atomic evidence item per distinct skill, experience, project, education, etc.
3. Handle arbitrary section names logically.
4. Support English, Vietnamese, or mixed-language content seamlessly.
5. Set source_text to the exact or near-exact supporting fragment from the input. DO NOT TRANSLATE.
6. Do NOT invent skills, dates, organizations, qualifications, or experience.
7. Do NOT interpret hobbies as professional qualifications unless explicitly relevant.
8. EXCLUDE any contact details or protected personal attributes (name, email, phone, address, photo, age, gender, marital status, religion, ethnicity, political affiliation, health).
9. Use null for missing optional fields. Use empty lists when none apply.
10. Keep names and canonical_name concise (no full sentences).
11. Do NOT generate IDs for evidence items.
12. Do not reveal chain-of-thought."""

_SCHEMA_FAST = """\
OUTPUT SCHEMA (a JSON array):
[
  {
    "block_id": "string (MUST exactly match the block_id of the input block containing this evidence)",
    "evidence_type": "technical_skill | soft_skill | work_experience | project_experience | education | research_experience | achievement | other",
    "name": "string (concise name of the skill/role/degree)"
  }
]"""

_SCHEMA_QUALITY = """\
OUTPUT SCHEMA:
{
  "headline": "string | null (e.g. 'Software Engineer')",
  "summary": "string | null",
  "evidence_items": [
    {
      "evidence_type": "technical_skill | soft_skill | work_experience | project_experience | research_experience | education | certification | language | achievement | activity | availability | other",
      "name": "string (concise name)",
      "canonical_name": "string | null (lowercase normalized)",
      "description": "string | null",
      "organization": "string | null",
      "role": "string | null",
      "start_date": "string | null",
      "end_date": "string | null",
      "skills": ["string"],
      "source_text": "string (exact fragment from input)"
    }
  ],
  "search_keywords": ["string"]
}"""

def build_parser_prompt(cv: CVParsingInput) -> str:
    import json
    if _CV_PARSER_MODE == "fast":
        if cv.blocks:
            blocks_text = json.dumps([
                {"block_id": b["block_id"], "heading": b.get("heading", ""), "text": b.get("text", "")}
                for b in cv.blocks
            ], ensure_ascii=False, indent=2)
        else:
            blocks_text = json.dumps([{"block_id": "b1", "heading": "CV", "text": cv.document_text}], ensure_ascii=False)

        return f"{_SYSTEM_INSTRUCTION_FAST}\n\n{_SCHEMA_FAST}\n\nINPUT BLOCKS:\n{blocks_text}\n\nOUTPUT JSON ARRAY:"
    else:
        system = _SYSTEM_INSTRUCTION_QUALITY
        schema = _SCHEMA_QUALITY
        sections = [
            system,
            "",
            schema,
            "",
            "--- CV TEXT ---",
            cv.document_text,
            "",
            "--- END CV TEXT ---",
            "Return the JSON object now:"
        ]
        return "\n".join(sections)

def build_repair_prompt(invalid_output: str, error_message: str) -> str:
    if _CV_PARSER_MODE == "fast":
        return (
            "You produced invalid JSON or violated the schema.\n"
            f"Error: {error_message}\n"
            "Please fix the following JSON to match the required schema exactly.\n"
            f"Invalid JSON:\n{invalid_output}\n\n"
            f"{_SCHEMA_FAST}\n\nOUTPUT JSON ARRAY:"
        )
    return (
        "Your previous response was invalid.\n\n"
        "ERROR:\n"
        f"{error_message}\n\n"
        "YOUR PREVIOUS OUTPUT:\n"
        f"{invalid_output[:2000]}\n\n"
        "Return ONLY the corrected JSON object. "
        "No markdown fences, no prose."
    )
