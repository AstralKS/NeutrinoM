"""Tests for OpenRouter fallback chain, error classification, wall-clock budget, and quota exclusion."""

import asyncio
import json
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from advisor.analysis.core.deep_review import DeepReviewOrchestrator
from advisor.api import endpoints
from advisor.config.settings import Settings
from advisor.database.models import AnalysisRecord
from advisor.database.repository import AnalysisRepository
from advisor.llm import client as llm_client_mod
from advisor.llm.client import OpenRouterClient, OpenRouterError
from advisor.llm.models import AvailableModels


@pytest.fixture(autouse=True)
def clear_unavailable_models():
    llm_client_mod._UNAVAILABLE_MODELS.clear()
    yield
    llm_client_mod._UNAVAILABLE_MODELS.clear()


def _make_settings(**overrides) -> Settings:
    defaults = {
        "supabase_url": "https://mock.supabase.co",
        "supabase_service_role_key": "mock-service-key",
        "supabase_jwt_secret": "mock-jwt-secret",
        "openrouter_api_key_1": "sk-or-v1-test-key-1",
    }
    defaults.update(overrides)
    return Settings(**defaults)


def _mock_http_response(status_code: int, json_body: dict | None = None, text: str = "") -> MagicMock:
    resp = MagicMock(spec=httpx.Response)
    resp.status_code = status_code
    resp.text = text or (json.dumps(json_body) if json_body is not None else "")
    resp.json.return_value = json_body if json_body is not None else {}
    return resp


def test_gemini_removed_and_fallback_models_configurable() -> None:
    assert "google/gemini-2.0-flash-001" not in AvailableModels.get_fallback_order()
    s = _make_settings(openrouter_fallback_models="model/a, model/b , ")
    assert s.openrouter_fallback_model_list == ["model/a", "model/b"]


@pytest.mark.asyncio
async def test_402_is_fatal_with_credits_message_and_stops_immediately() -> None:
    client = OpenRouterClient.__new__(OpenRouterClient)
    client._settings = _make_settings(openrouter_fallback_models="model/a,model/b")
    client._api_keys = ["sk-or-v1-secret-1"]
    client._current_key_index = 0
    client._total_tokens_used = 0

    called_models: list[str] = []

    async def fake_post(url, headers=None, json=None):
        called_models.append(json["model"])
        return _mock_http_response(402, text="Insufficient credits")

    mock_http = MagicMock()
    mock_http.post = fake_post
    client._get_http_client = lambda: mock_http

    with pytest.raises(OpenRouterError) as exc_info:
        await client.complete(prompt="hello", model_id="model/a")

    assert exc_info.value.is_fatal is True
    assert exc_info.value.status_code == 402
    assert str(exc_info.value) == "AI provider credits are too low for this request."
    # Must fail fast on model/a without trying model/b
    assert called_models == ["model/a"]


@pytest.mark.asyncio
async def test_401_rotates_keys_and_403_is_fatal() -> None:
    # 401 rotates across keys then fails fatally
    client = OpenRouterClient.__new__(OpenRouterClient)
    client._settings = _make_settings(openrouter_fallback_models="model/a,model/b")
    client._api_keys = ["key-1", "key-2"]
    client._current_key_index = 0
    client._total_tokens_used = 0

    seen_auth_headers: list[str] = []

    async def fake_post_401(url, headers=None, json=None):
        seen_auth_headers.append(headers["Authorization"])
        return _mock_http_response(401, text="Unauthorized")

    mock_http = MagicMock()
    mock_http.post = fake_post_401
    client._get_http_client = lambda: mock_http

    with pytest.raises(OpenRouterError) as exc_401:
        await client.complete(prompt="hello", model_id="model/a")

    assert exc_401.value.is_fatal is True
    assert exc_401.value.status_code == 401
    assert seen_auth_headers == ["Bearer key-1", "Bearer key-2"]

    # 403 is immediately fatal without trying model/b
    client._current_key_index = 0
    called_models: list[str] = []

    async def fake_post_403(url, headers=None, json=None):
        called_models.append(json["model"])
        return _mock_http_response(403, text="Forbidden")

    mock_http.post = fake_post_403
    with pytest.raises(OpenRouterError) as exc_403:
        await client.complete(prompt="hello", model_id="model/a")

    assert exc_403.value.is_fatal is True
    assert exc_403.value.status_code == 403
    assert called_models == ["model/a"]


@pytest.mark.asyncio
async def test_404_skips_model_for_process_lifetime() -> None:
    client = OpenRouterClient.__new__(OpenRouterClient)
    client._settings = _make_settings(openrouter_fallback_models="gone/model,good/model")
    client._api_keys = ["key-1"]
    client._current_key_index = 0
    client._total_tokens_used = 0

    called_models: list[str] = []

    async def fake_post(url, headers=None, json=None):
        model = json["model"]
        called_models.append(model)
        if model == "gone/model":
            return _mock_http_response(404, text="Not found")
        return _mock_http_response(
            200,
            json_body={
                "choices": [{"message": {"content": "ok"}}],
                "usage": {"total_tokens": 10},
            },
        )

    mock_http = MagicMock()
    mock_http.post = fake_post
    client._get_http_client = lambda: mock_http

    res1 = await client.complete(prompt="hello", model_id="gone/model")
    assert res1["model"] == "good/model"
    assert called_models == ["gone/model", "good/model"]
    assert "gone/model" in llm_client_mod._UNAVAILABLE_MODELS

    called_models.clear()
    res2 = await client.complete(prompt="hello again", model_id="gone/model")
    assert res2["model"] == "good/model"
    # gone/model must be skipped immediately without HTTP call
    assert called_models == ["good/model"]


@pytest.mark.asyncio
async def test_empty_content_and_429_retry_once_then_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(llm_client_mod.asyncio, "sleep", AsyncMock())

    client = OpenRouterClient.__new__(OpenRouterClient)
    client._settings = _make_settings(openrouter_fallback_models="flaky/model,good/model")
    client._api_keys = ["key-1"]
    client._current_key_index = 0
    client._total_tokens_used = 0

    attempts_per_model: dict[str, int] = {}

    async def fake_post(url, headers=None, json=None):
        model = json["model"]
        attempts_per_model[model] = attempts_per_model.get(model, 0) + 1
        if model == "flaky/model":
            if attempts_per_model[model] == 1:
                return _mock_http_response(429, text="Rate limited")
            return _mock_http_response(
                200,
                json_body={"choices": [{"message": {"content": "   "}}], "usage": {}},
            )
        return _mock_http_response(
            200,
            json_body={
                "choices": [{"message": {"content": "valid"}}],
                "usage": {"total_tokens": 5},
            },
        )

    mock_http = MagicMock()
    mock_http.post = fake_post
    client._get_http_client = lambda: mock_http

    res = await client.complete(prompt="hello", model_id="flaky/model")
    assert res["model"] == "good/model"
    assert attempts_per_model["flaky/model"] == 2
    assert attempts_per_model["good/model"] == 1


@pytest.mark.asyncio
async def test_deep_review_fails_once_on_fatal_error_without_per_component_retry() -> None:
    orchestrator = DeepReviewOrchestrator.__new__(DeepReviewOrchestrator)
    orchestrator._llm = MagicMock()
    orchestrator._llm.total_tokens_used = 0

    async def fatal_complete(**kwargs):
        raise OpenRouterError(
            "AI provider credits are too low for this request.",
            status_code=402,
            is_fatal=True,
            error_code="provider_unavailable",
        )

    orchestrator._llm.complete = fatal_complete
    from advisor.analysis.core.token_optimizer import TokenOptimizer
    orchestrator._optimizer = TokenOptimizer(max_file_chars=15000, max_total_chars=700000)
    orchestrator._report_agent = MagicMock()
    orchestrator._report_agent.generate_reports = AsyncMock()
    orchestrator._trend_context = ""
    orchestrator._tech_tags = []

    files = {
        "backend/app.py": "print('hi')\n",
        "src/App.tsx": "export default function App() {}\n",
        "Dockerfile": "FROM python:3.12\n",
    }

    with pytest.raises(OpenRouterError) as exc_info:
        await orchestrator.review("owner/repo", files)

    assert exc_info.value.status_code == 402
    # ReportAgent must NEVER be invoked after a fatal chunk failure
    orchestrator._report_agent.generate_reports.assert_not_called()


@pytest.mark.asyncio
async def test_quota_counter_excludes_failed_provider_keeps_failed_and_completed() -> None:
    rows = [
        {"id": "1", "executive_summary": 'OK\n\n<!-- __META__:{"status": "completed"} -->'},
        {"id": "2", "executive_summary": 'User err\n\n<!-- __META__:{"status": "failed"} -->'},
        {"id": "3", "executive_summary": 'Provider err\n\n<!-- __META__:{"status": "failed_provider"} -->'},
        {"id": "4", "executive_summary": "Legacy row without meta"},
        {"id": "5", "executive_summary": 'Timeout\n\n<!-- __META__:{"status": "failed_provider"} -->'},
    ]

    class FakeQuery:
        def select(self, *args, **kwargs):
            return self

        def eq(self, *args, **kwargs):
            return self

        def gte(self, *args, **kwargs):
            return self

        def execute(self):
            return SimpleNamespace(data=rows, count=len(rows))

    fake_client = MagicMock()
    fake_client.table.return_value = FakeQuery()
    repo = AnalysisRepository(fake_client)

    user_count = await repo.count_recent_by_user(uuid4())
    global_count = await repo.count_recent_global()

    # completed (1) + failed (1) + legacy (1) = 3; both failed_provider rows excluded
    assert user_count == 3
    assert global_count == 3


def test_wall_clock_budget_timeout_marks_failed_provider_and_releases_slots(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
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
    monkeypatch.setattr(
        endpoints,
        "get_settings",
        lambda: _make_settings(analysis_timeout_seconds=30),
    )

    async def slow_analyze(self, repo_url):
        raise TimeoutError("timed out")

    monkeypatch.setattr(endpoints.AnalysisOrchestrator, "analyze", slow_analyze)
    endpoints.app.dependency_overrides[endpoints.get_current_user] = lambda: user

    try:
        client = TestClient(endpoints.app)
        resp = client.post("/analyze", json={"repo_url": "https://github.com/owner/repo"})
        assert resp.status_code == 504
        body = resp.json()
        assert body["error_code"] == "analysis_timeout"
        assert len(saved_updates) == 1
        assert saved_updates[0].status == "failed_provider"
        assert endpoints._in_flight_global == 0
        assert user.id not in endpoints._in_flight_users
    finally:
        endpoints.app.dependency_overrides.clear()
        endpoints._in_flight_users.clear()
        endpoints._in_flight_global = 0


@pytest.mark.asyncio
async def test_cancelled_error_marks_failed_provider_and_releases_slots(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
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
    monkeypatch.setattr(endpoints, "get_settings", lambda: _make_settings())

    async def cancelled_analyze(self, repo_url):
        raise asyncio.CancelledError()

    monkeypatch.setattr(endpoints.AnalysisOrchestrator, "analyze", cancelled_analyze)

    req = endpoints.AnalysisRequest(repo_url="https://github.com/owner/repo")
    with pytest.raises(asyncio.CancelledError):
        await endpoints.analyze_repository(request=req, user=user)

    assert len(saved_updates) == 1
    assert saved_updates[0].status == "failed_provider"
    assert endpoints._in_flight_global == 0
    assert user.id not in endpoints._in_flight_users


@pytest.mark.asyncio
async def test_startup_model_verification_warns_on_unknown_id(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url):
            return _mock_http_response(
                200,
                json_body={"data": [{"id": "openrouter/free"}]},
            )

    monkeypatch.setattr(endpoints.httpx, "AsyncClient", FakeAsyncClient)

    with caplog.at_level(logging.WARNING):
        await endpoints._verify_openrouter_models(
            "https://openrouter.ai/api/v1",
            ["openrouter/free", "missing/model-id"],
        )

    assert "missing/model-id" in caplog.text
