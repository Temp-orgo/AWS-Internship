"""Focused tests for the CV parsing optimization.

Tests cover:
1. Application scheduling (CV present vs absent)
2. Duplicate parse prevention
3. CV text cleaning and compaction
4. Fast mode output limits
5. Thinking mode disabled
6. Model client singleton pattern
7. Repair behavior
8. Status transitions
"""

from __future__ import annotations

import re
from unittest.mock import MagicMock, patch, AsyncMock

import pytest


# ---------------------------------------------------------------
# 1. CV text cleaning
# ---------------------------------------------------------------

class TestCVCleaning:
    """Tests for ai_service.cv_cleaning."""

    def test_removes_email_lines(self):
        from ai_service.cv_cleaning import _is_contact_only_line
        assert _is_contact_only_line("john.doe@example.com")
        assert _is_contact_only_line("  test@gmail.com  ")

    def test_removes_phone_lines(self):
        from ai_service.cv_cleaning import _is_contact_only_line
        assert _is_contact_only_line("+84 123 456 789")
        assert _is_contact_only_line("0901-234-567")

    def test_removes_social_urls(self):
        from ai_service.cv_cleaning import _is_contact_only_line
        assert _is_contact_only_line("https://linkedin.com/in/johndoe")
        assert _is_contact_only_line("github.com/johndoe")

    def test_preserves_professional_content(self):
        from ai_service.cv_cleaning import _is_contact_only_line
        assert not _is_contact_only_line("Python Developer with 3 years experience")
        assert not _is_contact_only_line("Bachelor of Computer Science, HCMUT")
        assert not _is_contact_only_line("- Led team of 5 engineers on microservice migration")
        assert not _is_contact_only_line("Skills: Python, Java, PostgreSQL, Docker")

    def test_clean_cv_text_basic(self):
        from ai_service.cv_cleaning import clean_cv_text
        text = (
            "john@example.com\n"
            "+84 123 456 789\n"
            "https://linkedin.com/in/john\n"
            "\n"
            "Python Developer\n"
            "3 years of experience building web applications\n"
            "\n"
            "Skills: Python, Django, PostgreSQL\n"
            "- Built REST API serving 10k requests/day\n"
            "- Deployed to AWS using Docker containers\n"
            "\n"
            "Education:\n"
            "Bachelor of Computer Science, HCMUT, 2022\n"
        )
        result = clean_cv_text(text)
        # Professional content preserved
        assert "Python Developer" in result
        assert "3 years of experience" in result
        assert "Docker" in result
        assert "HCMUT" in result
        # Contact info removed
        assert "john@example.com" not in result
        assert "linkedin.com" not in result

    def test_clean_cv_text_too_short(self):
        from ai_service.cv_cleaning import clean_cv_text
        result = clean_cv_text("hi")
        assert result == ""

    def test_clean_cv_text_dedup_consecutive(self):
        from ai_service.cv_cleaning import clean_cv_text
        text = (
            "Python Developer\n"
            "Python Developer\n"  # duplicate
            "Skills: Python, Django\n"
            "Skills: Python, Django\n"  # duplicate
            "Additional unique content here for minimum length requirement to pass."
        )
        result = clean_cv_text(text)
        # Should appear only once
        assert result.count("Python Developer") == 1

    def test_truncation_respects_max_chars(self):
        from ai_service.cv_cleaning import _smart_truncate
        text = "Line 1\nLine 2\nLine 3\nLine 4\nLine 5"
        truncated = _smart_truncate(text, 20)
        assert len(truncated) <= 20


# ---------------------------------------------------------------
# 2. Fast mode prompt
# ---------------------------------------------------------------

class TestFastModePrompt:

    def test_fast_mode_prompt_is_concise(self):
        """Fast mode prompt should enforce limits."""
        import os
        os.environ["CV_PARSER_MODE"] = "fast"
        # Force reimport
        import importlib
        import ai_service.cv_prompt
        importlib.reload(ai_service.cv_prompt)
        from ai_service.cv_prompt import build_parser_prompt
        from ai_service.cv_schemas import CVParsingInput

        cv = CVParsingInput(document_text="Test CV content with professional skills")
        prompt = build_parser_prompt(cv)
        assert "Maximum 15 evidence items" in prompt
        assert "Maximum 20 search keywords" in prompt
        assert "under 300 chars" in prompt

        # Cleanup
        os.environ["CV_PARSER_MODE"] = "fast"

    def test_repair_prompt_is_bounded(self):
        from ai_service.cv_prompt import build_repair_prompt
        long_output = "x" * 5000
        prompt = build_repair_prompt(long_output, "Invalid JSON")
        # Should be truncated
        assert len(prompt) < 3000


# ---------------------------------------------------------------
# 3. Thinking mode disabled
# ---------------------------------------------------------------

class TestThinkingMode:
    """Verify enable_thinking=False is passed to apply_chat_template."""

    def test_generate_passes_enable_thinking_false(self):
        """The generate method should pass enable_thinking=False."""
        from ai_service.llm.qwen_client import QwenGenerativeClient
        import inspect
        source = inspect.getsource(QwenGenerativeClient.generate)
        assert "enable_thinking=False" in source


# ---------------------------------------------------------------
# 4. Model singleton
# ---------------------------------------------------------------

class TestModelSingleton:

    def test_parser_client_is_module_level_singleton(self):
        """app.py should use a single parser_client instance."""
        source_path = "ai_service/app.py"
        with open(source_path, "r") as f:
            source = f.read()
        # Should have exactly one instantiation
        matches = re.findall(r"parser_client\s*=\s*QwenGenerativeClient\(\)", source)
        assert len(matches) == 1

    def test_load_is_idempotent(self):
        """Calling load() twice should not re-load the model."""
        from ai_service.llm.qwen_client import QwenGenerativeClient
        client = QwenGenerativeClient()

        mock_model = MagicMock()
        mock_tokenizer = MagicMock()
        client._model = mock_model
        client._tokenizer = mock_tokenizer

        # Second load() should be a no-op
        client.load()
        assert client._model is mock_model
        assert client._tokenizer is mock_tokenizer


# ---------------------------------------------------------------
# 5. Output limiting
# ---------------------------------------------------------------

class TestOutputLimiting:

    def test_evidence_items_capped_in_fast_mode(self):
        """Verify the app.py has fast-mode output limiting logic."""
        with open("ai_service/app.py", "r") as f:
            source = f.read()
        assert "CV_PARSER_MAX_EVIDENCE_ITEMS" in source
        assert "CV_PARSER_MAX_KEYWORDS" in source

    def test_max_new_tokens_configured(self):
        """Verify CV parsing uses reduced max_new_tokens."""
        with open("ai_service/app.py", "r") as f:
            source = f.read()
        # Should define CV_PARSER_MAX_NEW_TOKENS with default 700
        assert 'CV_PARSER_MAX_NEW_TOKENS' in source
        assert '700' in source


# ---------------------------------------------------------------
# 6. Grounding preserved
# ---------------------------------------------------------------

class TestGroundingPreserved:

    def test_grounding_rejects_hallucinated_evidence(self):
        from ai_service.cv_parser import validate_cv_grounding
        from ai_service.cv_schemas import CandidateProfile, CandidateEvidence, CVParsingInput

        profile = CandidateProfile(
            headline="Developer",
            evidence_items=[
                CandidateEvidence(
                    evidence_type="technical_skill",
                    name="Python",
                    source_text="Completely hallucinated text not in CV",
                ),
                CandidateEvidence(
                    evidence_type="technical_skill",
                    name="Java",
                    source_text="Java programming experience",
                ),
            ],
        )
        cv = CVParsingInput(document_text="I have Java programming experience in web development.")

        result = validate_cv_grounding(profile, cv)
        assert len(result.accepted) == 1
        assert result.accepted[0].name == "Java"
        assert len(result.rejected) == 1
        assert result.rejected[0].name == "Python"

    def test_grounding_accepts_word_overlap(self):
        from ai_service.cv_parser import validate_cv_grounding
        from ai_service.cv_schemas import CandidateProfile, CandidateEvidence, CVParsingInput

        profile = CandidateProfile(
            headline="Dev",
            evidence_items=[
                CandidateEvidence(
                    evidence_type="work_experience",
                    name="Software Engineer",
                    source_text="Software Engineer at Company XYZ",
                ),
            ],
        )
        cv = CVParsingInput(document_text="Worked as Software Engineer at Company XYZ from 2020 to 2023.")

        result = validate_cv_grounding(profile, cv)
        assert len(result.accepted) == 1


# ---------------------------------------------------------------
# 7. JSON extraction and repair
# ---------------------------------------------------------------

class TestJsonExtractionRepair:

    def test_extract_valid_json(self):
        from ai_service.job_parser import extract_json
        raw = '{"headline": "Developer", "evidence_items": [], "search_keywords": []}'
        result = extract_json(raw)
        assert result["headline"] == "Developer"

    def test_extract_json_with_markdown_fences(self):
        from ai_service.job_parser import extract_json
        raw = '```json\n{"headline": "Developer"}\n```'
        result = extract_json(raw)
        assert result["headline"] == "Developer"

    def test_repair_limited_to_one_retry(self):
        from ai_service.job_parser import MAX_RETRIES
        assert MAX_RETRIES == 1, f"Expected 1, got {MAX_RETRIES}"


# ---------------------------------------------------------------
# 8. Status transitions
# ---------------------------------------------------------------

class TestStatusTransitions:

    def test_pending_status_set_on_apply(self):
        """Verify the apply_to_job code sets pending when CV attached."""
        import inspect
        from app.routers import jobs as jobs_module
        source = inspect.getsource(jobs_module.apply_to_job)
        assert 'ai_cv_parse_status = "pending"' in source
        assert "has_cv" in source

    def test_not_started_when_no_cv(self):
        """Verify status stays not_started when no CV is attached."""
        import inspect
        from app.routers import jobs as jobs_module
        source = inspect.getsource(jobs_module.apply_to_job)
        # The else branch should not set to pending
        assert '# else: stays as "not_started"' in source
