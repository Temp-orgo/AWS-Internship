"""Deterministic text cleaning and compaction for CV input.

Removes contact-only lines, repeated blank lines, and excessive
boilerplate while preserving all professional content.
"""

from __future__ import annotations

import logging
import os
import re

from ai_service.job_cleaning import clean_text_block

logger = logging.getLogger(__name__)

_DEFAULT_MAX_CHARS = 16000
_DEFAULT_MIN_CHARS = 100

CV_PARSER_MAX_CHARS = int(os.getenv("CV_PARSER_MAX_CHARS", str(_DEFAULT_MAX_CHARS)))
CV_PARSER_MIN_TEXT_CHARS = int(os.getenv("CV_PARSER_MIN_TEXT_CHARS", str(_DEFAULT_MIN_CHARS)))

# Patterns for contact-only lines
_EMAIL_LINE = re.compile(r"^\s*[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}\s*$")
_PHONE_LINE = re.compile(r"^\s*[\+]?[\d\s\-().]{7,20}\s*$")
_URL_LINE = re.compile(
    r"^\s*(?:https?://)?(?:www\.)?(?:linkedin\.com|github\.com|facebook\.com|twitter\.com|instagram\.com)"
    r"/[\w./-]*\s*$",
    re.IGNORECASE,
)
_ADDRESS_LINE = re.compile(
    r"^\s*\d+[\s,]+[\w\s,]+(?:street|st|road|rd|avenue|ave|district|ward|city|province|country)\b",
    re.IGNORECASE,
)


def _is_contact_only_line(line: str) -> bool:
    """Return True if a line contains only contact info with no professional content."""
    stripped = line.strip()
    if not stripped or len(stripped) < 3:
        return False
    if _EMAIL_LINE.match(stripped):
        return True
    if _PHONE_LINE.match(stripped):
        return True
    if _URL_LINE.match(stripped):
        return True
    if _ADDRESS_LINE.match(stripped) and len(stripped) < 120:
        return True
    return False


def _remove_contact_lines(text: str) -> str:
    """Remove lines that contain only contact information."""
    lines = text.split("\n")
    kept = [line for line in lines if not _is_contact_only_line(line)]
    return "\n".join(kept)


def _collapse_blank_lines(text: str) -> str:
    """Replace 3+ consecutive blank lines with 2."""
    return re.sub(r"\n{3,}", "\n\n", text)


def _dedup_lines(text: str) -> str:
    """Remove exact duplicate consecutive lines."""
    lines = text.split("\n")
    result = []
    prev = None
    for line in lines:
        normalized = line.strip().lower()
        if normalized == prev and normalized:
            continue
        prev = normalized
        result.append(line)
    return "\n".join(result)


def _smart_truncate(text: str, max_chars: int) -> str:
    """Truncate text to max_chars at a line boundary.
    
    Prioritizes keeping content from the beginning (which typically
    contains summary, skills, experience) and trims from the end.
    """
    if len(text) <= max_chars:
        return text
    
    # Find last newline before max_chars
    cut_point = text.rfind("\n", 0, max_chars)
    if cut_point < max_chars // 2:
        # If we'd lose too much, just cut at max_chars
        cut_point = max_chars
    
    return text[:cut_point].rstrip()


def clean_cv_text(text: str) -> str:
    """Clean and compact raw CV text for LLM parsing.
    
    Normalizes whitespace, removes contact-only lines, deduplicates
    consecutive lines, and truncates to the configured maximum.
    
    Returns empty string if the cleaned text is too short to parse.
    """
    if not text or not text.strip():
        return ""
    
    original_len = len(text)
    
    # Step 1: Basic cleaning (HTML strip, whitespace normalize)
    result = clean_text_block(text)
    
    # Step 2: Remove contact-only lines
    result = _remove_contact_lines(result)
    
    # Step 3: Deduplicate consecutive lines
    result = _dedup_lines(result)
    
    # Step 4: Collapse excessive blank lines
    result = _collapse_blank_lines(result)
    
    result = result.strip()
    
    # Step 5: Check minimum length
    if len(result) < CV_PARSER_MIN_TEXT_CHARS:
        logger.warning(
            "CV text too short after cleaning: %d chars (min %d)",
            len(result), CV_PARSER_MIN_TEXT_CHARS,
        )
        return ""
    
    # Step 6: Truncate if needed
    if len(result) > CV_PARSER_MAX_CHARS:
        result = _smart_truncate(result, CV_PARSER_MAX_CHARS)
        logger.info(
            "CV text compacted: %d -> %d chars (max %d)",
            original_len, len(result), CV_PARSER_MAX_CHARS,
        )
    
    if original_len != len(result):
        logger.debug(
            "CV cleaning: original=%d compacted=%d chars",
            original_len, len(result),
        )
    
    return result
