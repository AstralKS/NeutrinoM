"""Tests for analysis output quality fixes (sanitizer, stats retry, tech stack, token usage)."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from advisor.analysis.core.deep_review import DeepReviewOrchestrator
from advisor.analysis.core.orchestrator import AnalysisOrchestrator
from advisor.analysis.core.report_agent import ReportAgent
from advisor.database.models import ExecutiveStats
from advisor.reports.sanitizer import (
    redact_secrets,
    sanitize_report_text,
    strip_leaked_instructions,
)


def test_strip_leaked_instructions_removes_template_directives() -> None:
    raw = (
        "## Overview\n\n"
        "The service uses Express.\n\n"
        "*If no concrete optimizations are evident, say so in one sentence and skip the table.*\n\n"
        "(Trend data is present, so this sentence is omitted.)\n\n"
        "STRICT INSTRUCTION: Do not include placeholders.\n\n"
        "## Next Steps\n\nAdd rate limiting."
    )
    cleaned = strip_leaked_instructions(raw)
    assert "If no concrete optimizations are evident" not in cleaned
    assert "Trend data is present" not in cleaned
    assert "STRICT INSTRUCTION" not in cleaned
    assert "## Overview" in cleaned
    assert "## Next Steps" in cleaned


def test_redact_secrets_masks_literals_and_preserves_references() -> None:
    raw = (
        'In `src/auth.js`, `JWT_SECRET = "super-secret-value-123"` is hardcoded. '
        "Example token: eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U. "
        "Also found AWS key AKIAIOSFODNN7EXAMPLE and hardcoded jwt secret 'mysecretkey99'.\n"
        "-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA123456\n-----END RSA PRIVATE KEY-----"
    )
    redacted = redact_secrets(raw)
    assert "super-secret-value-123" not in redacted
    assert "dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U" not in redacted
    assert "AKIAIOSFODNN7EXAMPLE" not in redacted
    assert "mysecretkey99" not in redacted
    assert "MIIEowIBAAKCAQEA123456" not in redacted
    # Variable name and file reference remain intact
    assert "src/auth.js" in redacted
    assert "JWT_SECRET" in redacted


def test_sanitize_report_text_combines_both_passes() -> None:
    raw = (
        'Found `api_key = "sk-live-abcdef12345"` in config.\n'
        "If no concrete optimizations are evident, say so in one sentence and skip the table."
    )
    sanitized = sanitize_report_text(raw)
    assert "sk-live-abcdef12345" not in sanitized
    assert "If no concrete optimizations are evident" not in sanitized
    assert "api_key" in sanitized


@pytest.mark.asyncio
async def test_report_agent_retries_stats_and_strips_generic_diagram() -> None:
    valid_stats = {
        "overall_health_score": 72,
        "radar_metrics": {
            "Security": 55,
            "Scalability": 68,
            "Maintainability": 80,
            "Performance": 74,
            "Modernity": 78,
        },
        "tech_debt_estimate_days": 12,
        "risk_level": "Medium",
        "architecture_diagram": "graph LR\n  A[Frontend] --> B[API Gateway]\n  B --> C[Database]",
        "sections": [
            {
                "title": "Overview",
                "detailed_markdown": 'Uses `JWT_SECRET = "leak123"`.',
            }
        ],
    }

    llm = MagicMock()
    llm.complete = AsyncMock(
        side_effect=[
            {"content": "Technical report body", "model": "openrouter/free"},
            {
                "content": "Executive report body\n(Trend data is present, so this sentence is omitted.)",
                "model": "openrouter/free",
            },
            # First stats call returns invalid JSON
            {"content": "{unterminated", "model": "openrouter/free"},
            # Retry succeeds with valid JSON
            {"content": json.dumps(valid_stats), "model": "openrouter/free"},
        ]
    )

    agent = ReportAgent(llm=llm)
    tech, exec_summary, stats, _ = await agent.generate_reports(
        repo_name="owner/repo",
        backend_findings="Express API",
        frontend_findings="React + Vite",
        infra_findings="None",
    )

    assert tech == "Technical report body"
    assert "Trend data is present" not in exec_summary
    assert isinstance(stats, ExecutiveStats)
    assert stats.overall_health_score == 72
    # Generic placeholder diagram must be stripped
    assert stats.architecture_diagram is None
    # Section content must be sanitized
    assert "leak123" not in stats.sections[0].detailed_markdown


@pytest.mark.asyncio
async def test_report_agent_returns_none_stats_when_retry_fails() -> None:
    llm = MagicMock()
    llm.complete = AsyncMock(
        side_effect=[
            {"content": "Technical", "model": "openrouter/free"},
            {"content": "Executive", "model": "openrouter/free"},
            {"content": "not json", "model": "openrouter/free"},
            {"content": "still not json", "model": "openrouter/free"},
        ]
    )

    agent = ReportAgent(llm=llm)
    _, _, stats, _ = await agent.generate_reports(
        repo_name="owner/repo",
        backend_findings="BE",
        frontend_findings="FE",
        infra_findings="Infra",
    )

    assert stats is None


def test_extract_tech_stack_avoids_nextjs_and_aws_false_positives() -> None:
    orchestrator = AnalysisOrchestrator.__new__(AnalysisOrchestrator)
    file_contents = {
        "package.json": json.dumps(
            {
                "dependencies": {
                    "react": "^18.2.0",
                    "express": "^4.18.2",
                    "mongoose": "^8.0.0",
                },
                "devDependencies": {
                    "vite": "^5.0.0",
                },
            }
        ),
        "server/middleware/auth.js": (
            "// Not deployed on aws yet\n"
            "export function requireAuth(req, res, next) {\n"
            "  return next();\n"
            "}\n"
        ),
        "src/App.jsx": "export default function App() { return <div>Hello</div>; }",
    }
    file_tree = [{"path": p, "type": "blob"} for p in file_contents]

    stack = orchestrator._extract_tech_stack(file_contents, file_tree)

    assert "React" in stack.frameworks
    assert "Express.js" in stack.frameworks
    assert "Next.js" not in stack.frameworks
    assert "AWS" not in stack.tools


@pytest.mark.asyncio
async def test_deep_review_reports_actual_llm_token_usage() -> None:
    orchestrator = DeepReviewOrchestrator.__new__(DeepReviewOrchestrator)
    orchestrator._llm = MagicMock()
    orchestrator._llm.total_tokens_used = 18450
    orchestrator._llm.complete = AsyncMock(
        return_value=SimpleNamespace(content="Analysis findings", model="openrouter/free")
    )
    orchestrator._optimizer = MagicMock()
    orchestrator._optimizer.optimize = MagicMock(
        return_value=(
            {"server/app.js": "const app = express();"},
            SimpleNamespace(original_chars=25, compressed_chars=25, savings_percent=0.0),
        )
    )
    orchestrator._report_agent = MagicMock()
    orchestrator._report_agent.generate_reports = AsyncMock(
        return_value=("Tech", "Exec", None, "")
    )
    orchestrator._trend_context = ""
    orchestrator._tech_tags = []

    result = await orchestrator.review("owner/repo", {"server/app.js": "const app = express();"})

    assert result.total_tokens == 18450
