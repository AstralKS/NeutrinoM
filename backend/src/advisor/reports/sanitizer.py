"""Post-processing sanitizer for LLM-generated reports.

1. Strips leaked prompt/template instructions.
2. Redacts secret literals (JWTs, AWS keys, private keys, secret/password/token assignments).
"""

import re
from typing import Any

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


def _sanitize_value(value: Any) -> Any:
    """Recursively sanitize strings inside dicts, lists, and Pydantic models."""
    if isinstance(value, str):
        return sanitize_report_text(value)
    if isinstance(value, list):
        return [_sanitize_value(item) for item in value]
    if isinstance(value, dict):
        return {k: _sanitize_value(v) for k, v in value.items()}
    return value


def sanitize_analysis_record(record: Any) -> Any:
    """Sanitize all text fields on an AnalysisRecord before saving or returning."""
    record.technical_summary = sanitize_report_text(record.technical_summary)
    record.executive_summary = sanitize_report_text(record.executive_summary)

    for pattern in record.architecture_patterns:
        pattern.pattern_name = sanitize_report_text(pattern.pattern_name)
        pattern.description = sanitize_report_text(pattern.description)
        pattern.evidence = [sanitize_report_text(e) for e in pattern.evidence]

    for risk in record.risks_and_gaps:
        risk.title = sanitize_report_text(risk.title)
        risk.description = sanitize_report_text(risk.description)
        risk.impact = sanitize_report_text(risk.impact)
        risk.recommendation = sanitize_report_text(risk.recommendation)

    for rec in record.recommendations:
        rec.title = sanitize_report_text(rec.title)
        rec.description = sanitize_report_text(rec.description)
        rec.business_impact = sanitize_report_text(rec.business_impact)
        rec.technical_steps = [sanitize_report_text(s) for s in rec.technical_steps]

    for feature in record.features:
        feature.name = sanitize_report_text(feature.name)
        feature.description = sanitize_report_text(feature.description)
        feature.endpoints = [sanitize_report_text(ep) for ep in feature.endpoints]
        feature.integrations = [sanitize_report_text(i) for i in feature.integrations]
        feature.user_journey_stage = sanitize_report_text(feature.user_journey_stage)

    for integration in record.integrations:
        integration.name = sanitize_report_text(integration.name)
        integration.category = sanitize_report_text(integration.category)
        integration.detected_from = sanitize_report_text(integration.detected_from)
        integration.description = sanitize_report_text(integration.description)
        integration.cost_tier = sanitize_report_text(integration.cost_tier)

    if record.executive_stats is not None:
        record.executive_stats.risk_level = sanitize_report_text(
            record.executive_stats.risk_level
        )
        if record.executive_stats.architecture_diagram:
            record.executive_stats.architecture_diagram = redact_secrets(
                record.executive_stats.architecture_diagram
            )
        if record.executive_stats.tldr_strip:
            record.executive_stats.tldr_strip = _sanitize_value(
                record.executive_stats.tldr_strip
            )
        for section in record.executive_stats.sections:
            section.title = sanitize_report_text(section.title)
            section.detailed_markdown = sanitize_report_text(section.detailed_markdown)
            if section.associated_stat is not None:
                section.associated_stat.label = sanitize_report_text(
                    section.associated_stat.label
                )
                if isinstance(section.associated_stat.value, str):
                    section.associated_stat.value = sanitize_report_text(
                        section.associated_stat.value
                    )
                section.associated_stat.trend = sanitize_report_text(
                    section.associated_stat.trend
                )

    if record.trend_data:
        record.trend_data = _sanitize_value(record.trend_data)

    return record
