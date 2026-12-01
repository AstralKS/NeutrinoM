"""Post-processing sanitizer for LLM-generated reports.

1. Strips leaked prompt/template instructions.
2. Redacts secret literals (JWTs, AWS keys, private keys, secret/password/token assignments).
"""

import re

# Known conditional template instructions that LLMs occasionally echo verbatim
LEAKED_INSTRUCTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"^\s*\*?\s*If no concrete optimizations are evident,\s*say so in one sentence and skip the table\.?\s*\*?\s*$",
        re.IGNORECASE | re.MULTILINE,
    ),
    re.compile(
        r"^\s*\*?\s*\(?If no trend data[:\s].*?\)\s*\*?\s*$",
        re.IGNORECASE | re.MULTILINE,
    ),
    re.compile(
        r"^\s*\(Trend data is present,\s*so this sentence is omitted\.?\)\s*$",
        re.IGNORECASE | re.MULTILINE,
    ),
    re.compile(
        r"^\s*\*?\s*Say [\"']No data[\"'] if no trend data available\.?\s*\*?\s*$",
        re.IGNORECASE | re.MULTILINE,
    ),
    re.compile(
        r"^\s*\*?\s*STRICT INSTRUCTION:.*$",
        re.IGNORECASE | re.MULTILINE,
    ),
)

# Secret patterns to redact before persisting or returning reports
_PRIVATE_KEY_BLOCK_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
    re.MULTILINE,
)
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")
_AWS_KEY_RE = re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")
_SECRET_ASSIGNMENT_RE = re.compile(
    r"""(?i)\b([A-Za-z0-9_]*(?:secret|password|passwd|pwd|token|api_key|apikey|private_key)[A-Za-z0-9_]*)\b(\s*[:=]\s*)(["'`])([^"'`\n]{3,})\3"""
)
_SECRET_PHRASE_RE = re.compile(
    r"""(?i)(hardcoded\s+(?:jwt\s+)?(?:secret|password|token|key)\s+)(["'`])([^"'`\n]{3,})\2"""
)


def strip_leaked_instructions(text: str) -> str:
    """Remove known leaked prompt/template instructions from markdown text."""
    if not text:
        return text
    cleaned = text
    for pattern in LEAKED_INSTRUCTION_PATTERNS:
        cleaned = pattern.sub("", cleaned)
    # Collapse 3+ consecutive blank lines left by stripped lines
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def redact_secrets(text: str) -> str:
    """Redact literal secrets from report text while preserving variable/file references."""
    if not text:
        return text
    redacted = _PRIVATE_KEY_BLOCK_RE.sub("[REDACTED_PRIVATE_KEY]", text)
    redacted = _JWT_RE.sub("[REDACTED_JWT]", redacted)
    redacted = _AWS_KEY_RE.sub("[REDACTED_AWS_KEY]", redacted)
    redacted = _SECRET_ASSIGNMENT_RE.sub(r"\1\2\3[REDACTED]\3", redacted)
    redacted = _SECRET_PHRASE_RE.sub(r"\1\2[REDACTED]\2", redacted)
    return redacted


def sanitize_report_text(text: str) -> str:
    """Strip leaked template instructions and redact secret values."""
    return redact_secrets(strip_leaked_instructions(text))
