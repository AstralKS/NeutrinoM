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
    orchestrator._llm.total_tokens_used = 0

    async def fake_complete(**kwargs):
        orchestrator._llm.total_tokens_used += 18450
        return {"content": "Analysis findings", "model": "openrouter/free"}

    orchestrator._llm.complete = fake_complete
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


@pytest.mark.asyncio
async def test_deep_review_per_analysis_token_usage_on_shared_client() -> None:
    class SharedFakeLLM:
        def __init__(self) -> None:
            self.total_tokens_used = 0
            self._deltas = [1200, 2300]

        async def complete(self, **kwargs):
            return {"content": "Analysis findings", "model": "openrouter/free"}

    shared_llm = SharedFakeLLM()
    orchestrator = DeepReviewOrchestrator.__new__(DeepReviewOrchestrator)
    orchestrator._llm = shared_llm
    orchestrator._optimizer = MagicMock()
    orchestrator._optimizer.optimize = MagicMock(
        return_value=(
            {"server/app.js": "const app = express();"},
            SimpleNamespace(original_chars=25, compressed_chars=25, savings_percent=0.0),
        )
    )
    orchestrator._trend_context = ""
    orchestrator._tech_tags = []

    call_idx = 0

    async def fake_generate_reports(*args, **kwargs):
        nonlocal call_idx
        shared_llm.total_tokens_used += shared_llm._deltas[call_idx]
        call_idx += 1
        return ("Tech", "Exec", None, "openrouter/free")

    orchestrator._report_agent = MagicMock()
    orchestrator._report_agent.generate_reports = fake_generate_reports

    r1 = await orchestrator.review("owner/repo1", {"server/app.js": "const app = express();"})
    r2 = await orchestrator.review("owner/repo2", {"server/app.js": "const app = express();"})

    assert r1.total_tokens == 1200
    assert r2.total_tokens == 2300


def test_sanitize_analysis_record_redacts_all_text_fields() -> None:
    from advisor.database.models import (
        AnalysisRecord,
        DeepSection,
        Feature,
        Integration,
        Recommendation,
        RiskItem,
        TechStackInfo,
    )
    from advisor.reports.sanitizer import sanitize_analysis_record

    record = AnalysisRecord(
        repo_url="https://github.com/owner/repo",
        repo_name="owner/repo",
        model_used="openrouter/free",
        tech_stack=TechStackInfo(languages=["Python"]),
        risks_and_gaps=[
            RiskItem(
                category="security",
                severity="high",
                title='Hardcoded secret JWT_SECRET = "risk-secret-111"',
                description='Found api_key = "risk-desc-222"',
                impact='Exposes token = "risk-impact-333"',
                recommendation='Remove password = "risk-rec-444"',
            )
        ],
        recommendations=[
            Recommendation(
                category="security",
                priority="high",
                title='Rotate JWT_SECRET = "rec-title-555"',
                description='Replace api_key = "rec-desc-666"',
                effort_estimate="small",
                business_impact='Stops leak of token = "rec-biz-777"',
                technical_steps=['Unset password = "rec-step-888"'],
            )
        ],
        features=[
            Feature(
                name='Auth with api_key = "feat-name-999"',
                description='Uses JWT_SECRET = "feat-desc-000"',
                endpoints=["/login"],
                integrations=["Auth0"],
                user_journey_stage="onboarding",
            )
        ],
        integrations=[
            Integration(
                name='Stripe token = "int-name-123"',
                category="payment",
                detected_from="package.json",
                description='Configured with api_key = "int-desc-456"',
                cost_tier="low",
            )
        ],
        technical_summary='Tech summary leaked JWT_SECRET = "tech-secret-789"',
        executive_summary='Exec summary leaked password = "exec-secret-101"',
        executive_stats=ExecutiveStats(
            overall_health_score=70,
            radar_metrics={"Security": 60},
            tech_debt_estimate_days=5,
            risk_level="Medium",
            sections=[
                DeepSection(
                    title="Security",
                    detailed_markdown='Section leaked api_key = "sec-secret-202"',
                )
            ],
        ),
    )

    sanitized = sanitize_analysis_record(record)
    dumped = sanitized.model_dump_json()

    for leaked in (
        "risk-secret-111",
        "risk-desc-222",
        "risk-impact-333",
        "risk-rec-444",
        "rec-title-555",
        "rec-desc-666",
        "rec-biz-777",
        "rec-step-888",
        "feat-name-999",
        "feat-desc-000",
        "int-name-123",
        "int-desc-456",
        "tech-secret-789",
        "exec-secret-101",
        "sec-secret-202",
    ):
        assert leaked not in dumped


def test_executive_pdf_and_demo_loader_with_executive_stats_none(tmp_path) -> None:
    from fastapi.testclient import TestClient

    from advisor.api.endpoints import app
    from advisor.database.models import AnalysisRecord, TechStackInfo
    from advisor.demo.loader import load_demo_samples

    # 1. Executive PDF export works without executive_stats
    client = TestClient(app)
    pdf_resp = client.post(
        "/report/pdf",
        json={
            "report_type": "executive",
            "repo_url": "https://github.com/owner/repo",
            "content": "# Executive Summary\n\nAll checks complete.",
            "model_used": "openrouter/free",
        },
    )
    assert pdf_resp.status_code == 200
    assert pdf_resp.content.startswith(b"%PDF-")

    # 2. AnalysisRecord & Demo loader accept executive_stats=None
    record = AnalysisRecord(
        repo_url="https://github.com/owner/repo",
        repo_name="owner/repo",
        model_used="openrouter/free",
        tech_stack=TechStackInfo(languages=["Python"]),
        technical_summary="Tech",
        executive_summary="Exec",
        executive_stats=None,
    )
    assert record.executive_stats is None

    fixture = {
        "success": True,
        "slug": "no-stats-sample",
        "repo_name": "owner/repo",
        "repo_url": "https://github.com/owner/repo",
        "description": "Sample with unavailable executive_stats",
        "primary_stack": ["Python"],
        "generated_at": "2026-12-01T00:00:00Z",
        "technical_summary": "Tech",
        "executive_summary": "Exec",
        "executive_stats": None,
    }
    (tmp_path / "no-stats.json").write_text(json.dumps(fixture), encoding="utf-8")
    loaded = load_demo_samples(tmp_path)
    assert "no-stats-sample" in loaded
    assert loaded["no-stats-sample"].executive_stats is None


@pytest.mark.asyncio
async def test_analysis_orchestrator_analyze_builds_tree_from_repository_structure() -> None:
    from advisor.analysis.core.deep_review import DeepReviewResult
    from advisor.analysis.core.timeline import AnalysisTimeline
    from advisor.github.parser import FileInfo, RepositoryStructure

    orchestrator = AnalysisOrchestrator.__new__(AnalysisOrchestrator)
    orchestrator._raw_file_tree = None
    orchestrator._timeline = AnalysisTimeline()
    orchestrator._enrich_with_trends = AsyncMock(return_value="")

    structure = RepositoryStructure(
        total_files=2,
        code_files=[FileInfo(path="src/app.py", type="code", extension=".py", size=120)],
        config_files=[FileInfo(path="requirements.txt", type="config", extension=".txt", size=30)],
    )
    file_contents = {
        "src/app.py": (
            "import stripe\n"
            "from fastapi import FastAPI\n"
            "app = FastAPI()\n\n"
            "@app.get('/health')\n"
            "def health():\n"
            "    return {'ok': True}\n"
        ),
        "requirements.txt": "fastapi==0.115.0\nstripe==7.0.0\n",
    }
    orchestrator._fetch_repository = AsyncMock(return_value=(structure, file_contents))

    orchestrator._deep_reviewer = MagicMock()
    orchestrator._deep_reviewer.review = AsyncMock(
        return_value=DeepReviewResult(
            total_files=2,
            total_tokens=500,
            compression_stats=None,
            frontend_analysis=None,
            backend_analysis=None,
            infra_analysis=None,
            aggregated_technical="Tech summary",
            aggregated_executive="Exec summary",
            executive_stats=None,
            model_used="openrouter/free",
        )
    )

    record = await orchestrator.analyze("https://github.com/owner/repo")

    assert record.repo_name == "owner/repo"
    assert "FastAPI" in record.tech_stack.frameworks
    assert record.token_usage == {"total": 500}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "analyzer_name,target_path,record_attr",
    [
        ("architecture", "advisor.analysis.analyzers.architecture.ArchitectureAnalyzer.analyze", "architecture_patterns"),
        ("risks", "advisor.analysis.analyzers.risk_analyzer.RiskAnalyzer.analyze", "risks_and_gaps"),
        ("recommendations", "advisor.analysis.analyzers.recommendations.RecommendationEngine.generate", "recommendations"),
        ("features", "advisor.analysis.detectors.feature_extractor.FeatureExtractor.extract", "features"),
        ("integrations", "advisor.analysis.detectors.integration_inventory.IntegrationInventory.scan", "integrations"),
    ],
)
async def test_each_analyzer_failure_is_non_fatal(
    monkeypatch: pytest.MonkeyPatch,
    analyzer_name: str,
    target_path: str,
    record_attr: str,
) -> None:
    from advisor.analysis.core.deep_review import DeepReviewResult
    from advisor.analysis.core.timeline import AnalysisTimeline
    from advisor.github.parser import FileInfo, RepositoryStructure

    def raise_boom(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(target_path, raise_boom)

    orchestrator = AnalysisOrchestrator.__new__(AnalysisOrchestrator)
    orchestrator._raw_file_tree = [
        {"path": "src/controllers/user.py", "type": "blob", "size": 100},
        {"path": "src/models/user.py", "type": "blob", "size": 100},
        {"path": "src/views/user.py", "type": "blob", "size": 100},
        {"path": "requirements.txt", "type": "blob", "size": 40},
    ]
    orchestrator._timeline = AnalysisTimeline()
    orchestrator._enrich_with_trends = AsyncMock(return_value="")

    structure = RepositoryStructure(
        total_files=4,
        code_files=[FileInfo(path="src/controllers/user.py", type="code", extension=".py", size=100)],
        config_files=[FileInfo(path="requirements.txt", type="config", extension=".txt", size=40)],
    )
    file_contents = {
        "src/controllers/user.py": (
            "import stripe\n"
            "from fastapi import FastAPI\n"
            "app = FastAPI()\n\n"
            "@app.get('/users')\n"
            "def list_users():\n"
            "    return []\n"
        ),
        "requirements.txt": "fastapi==0.115.0\nstripe==7.0.0\n",
    }
    orchestrator._fetch_repository = AsyncMock(return_value=(structure, file_contents))
    orchestrator._deep_reviewer = MagicMock()
    orchestrator._deep_reviewer.review = AsyncMock(
        return_value=DeepReviewResult(
            total_files=2,
            total_tokens=400,
            compression_stats=None,
            frontend_analysis=None,
            backend_analysis=None,
            infra_analysis=None,
            aggregated_technical="Tech report",
            aggregated_executive="Exec report",
            executive_stats=None,
            model_used="openrouter/free",
        )
    )

    record = await orchestrator.analyze("https://github.com/owner/repo")

    assert record.technical_summary == "Tech report"
    assert record.executive_summary == "Exec report"
    assert getattr(record, record_attr) == []
    assert record.timeline["phases"][f"analyzer_{analyzer_name}"]["status"] == "failed"
    assert record.timeline["phases"][f"analyzer_{analyzer_name}"]["error"] == "RuntimeError"

    # Other sections remain populated
    other_attrs = {
        "architecture_patterns",
        "risks_and_gaps",
        "recommendations",
        "features",
        "integrations",
    } - {record_attr}
    assert any(len(getattr(record, attr)) > 0 for attr in other_attrs)


@pytest.mark.asyncio
async def test_analyze_end_to_end_with_github_trees_fixture() -> None:
    from advisor.analysis.core.timeline import AnalysisTimeline

    github_trees_fixture = [
        {"path": "src", "mode": "040000", "type": "tree", "sha": "t1", "url": "https://api.github.com/..."},
        {"path": "src/controllers", "mode": "040000", "type": "tree", "sha": "t2", "url": "https://api.github.com/..."},
        {"path": "src/controllers/app.py", "mode": "100644", "type": "blob", "size": 240, "sha": "b1", "url": "https://api.github.com/..."},
        {"path": "src/models/item.py", "mode": "100644", "type": "blob", "size": 120, "sha": "b2", "url": "https://api.github.com/..."},
        {"path": "src/views/item.py", "mode": "100644", "type": "blob", "size": 120, "sha": "b3", "url": "https://api.github.com/..."},
        {"path": "requirements.txt", "mode": "100644", "type": "blob", "size": 45, "sha": "b4", "url": "https://api.github.com/..."},
    ]
    fetched_contents = {
        "src/controllers/app.py": (
            "import stripe\n"
            "from fastapi import FastAPI\n"
            "app = FastAPI()\n\n"
            "@app.get('/items')\n"
            "def list_items():\n"
            "    return []\n"
        ),
        "src/models/item.py": "class Item:\n    pass\n",
        "src/views/item.py": "def render_item():\n    return {}\n",
        "requirements.txt": "fastapi==0.115.0\nstripe==7.0.0\n",
    }

    orchestrator = AnalysisOrchestrator.__new__(AnalysisOrchestrator)
    orchestrator._raw_file_tree = None
    orchestrator._timeline = AnalysisTimeline()
    orchestrator._enrich_with_trends = AsyncMock(return_value="")

    orchestrator._github = MagicMock()
    orchestrator._github.get_repo_metadata = AsyncMock(return_value={"default_branch": "main"})
    orchestrator._github.get_file_tree = AsyncMock(return_value=github_trees_fixture)

    orchestrator._strategic_fetcher = MagicMock()
    orchestrator._strategic_fetcher.fetch_strategic_files = AsyncMock(return_value=fetched_contents)

    orchestrator._deep_reviewer = DeepReviewOrchestrator.__new__(DeepReviewOrchestrator)
    orchestrator._deep_reviewer._llm = MagicMock()
    orchestrator._deep_reviewer._llm.total_tokens_used = 0

    async def fake_complete(**kwargs):
        orchestrator._deep_reviewer._llm.total_tokens_used += 250
        return {"content": "Mocked LLM analysis output", "model": "openrouter/free"}

    orchestrator._deep_reviewer._llm.complete = fake_complete
    from advisor.analysis.core.token_optimizer import TokenOptimizer
    orchestrator._deep_reviewer._optimizer = TokenOptimizer(max_file_chars=15000, max_total_chars=700000)
    orchestrator._deep_reviewer._report_agent = MagicMock()
    orchestrator._deep_reviewer._report_agent.generate_reports = AsyncMock(
        return_value=("End-to-end tech", "End-to-end exec", None, "openrouter/free")
    )
    orchestrator._deep_reviewer._trend_context = ""
    orchestrator._deep_reviewer._tech_tags = []

    record = await orchestrator.analyze("https://github.com/owner/repo")

    assert record.repo_name == "owner/repo"
    assert "FastAPI" in record.tech_stack.frameworks
    assert len(record.features) >= 1
    assert len(record.integrations) >= 1
    assert record.token_usage == {"total": 500}
    assert record.technical_summary == "End-to-end tech"


def test_unexpected_exception_in_analyze_marks_failed_and_releases_slots(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace
    from uuid import uuid4

    from fastapi.testclient import TestClient

    from advisor.api import endpoints
    from advisor.database.models import AnalysisRecord, TechStackInfo

    endpoints._in_flight_users.clear()
    endpoints._in_flight_global = 0

    user = SimpleNamespace(id=str(uuid4()), email="user@example.com")
    saved_updates: list[AnalysisRecord] = []

    class FakeRepo:
        async def count_recent_by_user(self, user_id, hours=24):
            return 0

        async def count_recent_global(self, hours=24):
            return 0

        async def create(self, record):
            record.id = uuid4()
            return record

        async def update(self, analysis_id, record):
            saved_updates.append(record)
            return record

    monkeypatch.setattr(endpoints, "get_supabase_client", lambda: object())
    monkeypatch.setattr(endpoints, "AnalysisRepository", lambda client: FakeRepo())

    async def broken_analyze(self, repo_url):
        raise AttributeError("'RepositoryStructure' object has no attribute 'files'")

    monkeypatch.setattr(endpoints.AnalysisOrchestrator, "analyze", broken_analyze)
    endpoints.app.dependency_overrides[endpoints.get_current_user] = lambda: user

    try:
        client = TestClient(endpoints.app)
        resp = client.post("/analyze", json={"repo_url": "https://github.com/owner/repo"})
        assert resp.status_code == 500
        assert len(saved_updates) == 1
        assert saved_updates[0].status == "failed"
        assert endpoints._in_flight_global == 0
        assert user.id not in endpoints._in_flight_users

        # Subsequent request still succeeds once slot is released
        async def working_analyze(self, repo_url):
            return AnalysisRecord(
                repo_url=repo_url,
                repo_name="owner/repo",
                model_used="openrouter/free",
                tech_stack=TechStackInfo(languages=["Python"]),
                technical_summary="OK",
                executive_summary="OK",
            )

        monkeypatch.setattr(endpoints.AnalysisOrchestrator, "analyze", working_analyze)
        ok_resp = client.post("/analyze", json={"repo_url": "https://github.com/owner/repo"})
        assert ok_resp.status_code == 202
    finally:
        endpoints.app.dependency_overrides.clear()
        endpoints._in_flight_users.clear()
        endpoints._in_flight_global = 0
