"""Tests for daily per-user/global quotas, pending-at-start, and concurrency caps."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

import advisor.api.endpoints as endpoints_mod
from advisor.api.deps import AuthenticatedUser, get_current_user
from advisor.api.endpoints import app
from advisor.database.models import AnalysisRecord, TechStackInfo

FAKE_USER_ID = "00000000-0000-0000-0000-000000000001"
SECOND_USER_ID = "00000000-0000-0000-0000-000000000002"


def _make_settings(user_day: int = 5, global_day: int = 50, max_concurrent: int = 2):
    mock_settings = MagicMock()
    mock_settings.max_analyses_per_user_per_day = user_day
    mock_settings.max_analyses_global_per_day = global_day
    mock_settings.max_concurrent_analyses = max_concurrent
    return mock_settings


@pytest.fixture(autouse=True)
def reset_in_flight():
    """Ensure in-flight concurrency state is clean before and after each test."""
    endpoints_mod._in_flight_users.clear()
    endpoints_mod._in_flight_global = 0
    yield
    endpoints_mod._in_flight_users.clear()
    endpoints_mod._in_flight_global = 0


@pytest.fixture
def authed_client():
    """TestClient with get_current_user overridden."""
    app.dependency_overrides[get_current_user] = lambda: AuthenticatedUser(
        id=FAKE_USER_ID,
        email="tester@example.com",
        provider="github",
    )
    yield TestClient(app)
    app.dependency_overrides.clear()


class TestAnalyzeRateLimit:
    """Verify authentication, 429 daily quotas, pending tracking, and concurrency caps."""

    def test_analyze_requires_authentication(self):
        client = TestClient(app)
        response = client.post(
            "/analyze",
            json={"repo_url": "https://github.com/example/repo"},
        )
        assert response.status_code == 401

    def test_invalid_repo_url_rejected_before_pending_record(self, authed_client):
        mock_repo = MagicMock()
        mock_repo.create = AsyncMock()

        with (
            patch("advisor.api.endpoints.get_settings", return_value=_make_settings()),
            patch("advisor.api.endpoints.get_supabase_client"),
            patch("advisor.api.endpoints.AnalysisRepository", return_value=mock_repo),
        ):
            response = authed_client.post(
                "/analyze",
                json={"repo_url": "not-a-valid-github-url"},
            )
            assert response.status_code == 400
            mock_repo.create.assert_not_called()

    def test_per_user_daily_limit_returns_429(self, authed_client):
        mock_repo = MagicMock()
        mock_repo.count_recent_by_user = AsyncMock(return_value=5)
        mock_repo.count_recent_global = AsyncMock(return_value=5)

        with (
            patch("advisor.api.endpoints.get_settings", return_value=_make_settings()),
            patch("advisor.api.endpoints.get_supabase_client"),
            patch("advisor.api.endpoints.AnalysisRepository", return_value=mock_repo),
            patch("advisor.api.endpoints.AnalysisOrchestrator") as mock_orch,
        ):
            response = authed_client.post(
                "/analyze",
                json={"repo_url": "https://github.com/example/repo"},
            )
            assert response.status_code == 429
            assert "Daily analysis limit reached" in response.json()["detail"]
            mock_orch.assert_not_called()

    def test_global_daily_limit_returns_429(self, authed_client):
        mock_repo = MagicMock()
        mock_repo.count_recent_by_user = AsyncMock(return_value=1)
        mock_repo.count_recent_global = AsyncMock(return_value=50)

        with (
            patch("advisor.api.endpoints.get_settings", return_value=_make_settings()),
            patch("advisor.api.endpoints.get_supabase_client"),
            patch("advisor.api.endpoints.AnalysisRepository", return_value=mock_repo),
            patch("advisor.api.endpoints.AnalysisOrchestrator") as mock_orch,
        ):
            response = authed_client.post(
                "/analyze",
                json={"repo_url": "https://github.com/example/repo"},
            )
            assert response.status_code == 429
            assert "Global daily analysis capacity reached" in response.json()["detail"]
            mock_orch.assert_not_called()

    def test_pending_record_created_at_start_and_updated_on_completion(self, authed_client):
        call_order: list[str] = []
        created_id = uuid4()

        pending_saved = AnalysisRecord(
            id=created_id,
            repo_url="https://github.com/example/repo",
            repo_name="example/repo",
            model_used="pending",
            tech_stack=TechStackInfo(),
            technical_summary="",
            executive_summary="",
            status="pending",
        )
        completed_record = AnalysisRecord(
            id=created_id,
            repo_url="https://github.com/example/repo",
            repo_name="example/repo",
            model_used="test-model",
            tech_stack=TechStackInfo(languages=["Python"]),
            technical_summary="Tech",
            executive_summary="Exec",
            status="completed",
        )

        async def mock_create(rec: AnalysisRecord) -> AnalysisRecord:
            call_order.append(f"create:{rec.status}")
            return pending_saved

        async def mock_update(aid, rec: AnalysisRecord) -> AnalysisRecord:
            call_order.append(f"update:{rec.status}")
            return completed_record

        async def mock_analyze(url: str) -> AnalysisRecord:
            call_order.append("orchestrator")
            return completed_record

        mock_repo = MagicMock()
        mock_repo.count_recent_by_user = AsyncMock(return_value=0)
        mock_repo.count_recent_global = AsyncMock(return_value=0)
        mock_repo.create = AsyncMock(side_effect=mock_create)
        mock_repo.update = AsyncMock(side_effect=mock_update)

        mock_orch_instance = MagicMock()
        mock_orch_instance.analyze = AsyncMock(side_effect=mock_analyze)

        with (
            patch("advisor.api.endpoints.get_settings", return_value=_make_settings()),
            patch("advisor.api.endpoints.get_supabase_client"),
            patch("advisor.api.endpoints.AnalysisRepository", return_value=mock_repo),
            patch("advisor.api.endpoints.AnalysisOrchestrator", return_value=mock_orch_instance),
        ):
            response = authed_client.post(
                "/analyze",
                json={"repo_url": "https://github.com/example/repo"},
            )
            assert response.status_code == 202
            assert call_order == ["create:pending", "orchestrator", "update:completed"]
            assert FAKE_USER_ID not in endpoints_mod._in_flight_users
            assert endpoints_mod._in_flight_global == 0

    def test_failed_analysis_marks_failed_and_releases_slot(self, authed_client):
        created_id = uuid4()
        pending_saved = AnalysisRecord(
            id=created_id,
            repo_url="https://github.com/example/repo",
            repo_name="example/repo",
            model_used="pending",
            tech_stack=TechStackInfo(),
            technical_summary="",
            executive_summary="",
            status="pending",
        )
        updated_statuses: list[str] = []

        async def mock_update(aid, rec: AnalysisRecord) -> AnalysisRecord:
            updated_statuses.append(rec.status)
            return rec

        mock_repo = MagicMock()
        mock_repo.count_recent_by_user = AsyncMock(return_value=0)
        mock_repo.count_recent_global = AsyncMock(return_value=0)
        mock_repo.create = AsyncMock(return_value=pending_saved)
        mock_repo.update = AsyncMock(side_effect=mock_update)

        mock_orch_instance = MagicMock()
        mock_orch_instance.analyze = AsyncMock(side_effect=RuntimeError("LLM boom"))

        with (
            patch("advisor.api.endpoints.get_settings", return_value=_make_settings()),
            patch("advisor.api.endpoints.get_supabase_client"),
            patch("advisor.api.endpoints.AnalysisRepository", return_value=mock_repo),
            patch("advisor.api.endpoints.AnalysisOrchestrator", return_value=mock_orch_instance),
        ):
            response = authed_client.post(
                "/analyze",
                json={"repo_url": "https://github.com/example/repo"},
            )
            assert response.status_code == 500
            assert updated_statuses == ["failed"]
            assert FAKE_USER_ID not in endpoints_mod._in_flight_users
            assert endpoints_mod._in_flight_global == 0

            # Subsequent request from same user should NOT be blocked by stale slot
            response2 = authed_client.post(
                "/analyze",
                json={"repo_url": "https://github.com/example/repo"},
            )
            assert response2.status_code == 500
            assert FAKE_USER_ID not in endpoints_mod._in_flight_users
            assert endpoints_mod._in_flight_global == 0

    def test_quota_check_fails_closed_with_503_and_recovers(self, authed_client):
        completed_record = AnalysisRecord(
            id=uuid4(),
            repo_url="https://github.com/example/repo",
            repo_name="example/repo",
            model_used="test-model",
            tech_stack=TechStackInfo(languages=["Python"]),
            technical_summary="Tech",
            executive_summary="Exec",
            status="completed",
        )

        mock_repo = MagicMock()
        mock_repo.count_recent_by_user = AsyncMock(side_effect=RuntimeError("DB connection refused"))
        mock_repo.count_recent_global = AsyncMock(return_value=0)
        mock_repo.create = AsyncMock(return_value=completed_record)
        mock_repo.update = AsyncMock(return_value=completed_record)

        mock_orch_instance = MagicMock()
        mock_orch_instance.analyze = AsyncMock(return_value=completed_record)

        with (
            patch("advisor.api.endpoints.get_settings", return_value=_make_settings()),
            patch("advisor.api.endpoints.get_supabase_client"),
            patch("advisor.api.endpoints.AnalysisRepository", return_value=mock_repo),
            patch("advisor.api.endpoints.AnalysisOrchestrator", return_value=mock_orch_instance) as mock_orch_cls,
        ):
            # (a) DB failure -> 503, no orchestrator, no pending record, slots released
            resp = authed_client.post(
                "/analyze",
                json={"repo_url": "https://github.com/example/repo"},
            )
            assert resp.status_code == 503
            assert resp.json()["detail"] == "Service temporarily unavailable. Please try again shortly."
            mock_orch_cls.assert_not_called()
            mock_repo.create.assert_not_called()
            assert FAKE_USER_ID not in endpoints_mod._in_flight_users
            assert endpoints_mod._in_flight_global == 0

            # (b) Subsequent normal request succeeds when DB recovers
            mock_repo.count_recent_by_user = AsyncMock(return_value=0)
            resp2 = authed_client.post(
                "/analyze",
                json={"repo_url": "https://github.com/example/repo"},
            )
            assert resp2.status_code == 202
            assert FAKE_USER_ID not in endpoints_mod._in_flight_users
            assert endpoints_mod._in_flight_global == 0

    async def test_per_user_parallel_request_returns_429_and_releases_slot(self):
        started = asyncio.Event()
        release = asyncio.Event()

        completed_record = AnalysisRecord(
            id=uuid4(),
            repo_url="https://github.com/example/repo",
            repo_name="example/repo",
            model_used="test-model",
            tech_stack=TechStackInfo(languages=["Python"]),
            technical_summary="Tech",
            executive_summary="Exec",
            status="completed",
        )

        async def slow_analyze(url: str) -> AnalysisRecord:
            started.set()
            await release.wait()
            return completed_record

        mock_repo = MagicMock()
        mock_repo.count_recent_by_user = AsyncMock(return_value=0)
        mock_repo.count_recent_global = AsyncMock(return_value=0)
        mock_repo.create = AsyncMock(return_value=completed_record)
        mock_repo.update = AsyncMock(return_value=completed_record)

        mock_orch_instance = MagicMock()
        mock_orch_instance.analyze = AsyncMock(side_effect=slow_analyze)

        app.dependency_overrides[get_current_user] = lambda: AuthenticatedUser(
            id=FAKE_USER_ID, email="tester@example.com", provider="github"
        )
        try:
            with (
                patch("advisor.api.endpoints.get_settings", return_value=_make_settings()),
                patch("advisor.api.endpoints.get_supabase_client"),
                patch("advisor.api.endpoints.AnalysisRepository", return_value=mock_repo),
                patch("advisor.api.endpoints.AnalysisOrchestrator", return_value=mock_orch_instance),
            ):
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                    task1 = asyncio.create_task(
                        client.post("/analyze", json={"repo_url": "https://github.com/example/repo"})
                    )
                    await started.wait()

                    # Second parallel request for same user must be rejected with 429
                    resp2 = await client.post(
                        "/analyze",
                        json={"repo_url": "https://github.com/example/repo"},
                    )
                    assert resp2.status_code == 429
                    assert "already have an analysis in progress" in resp2.json()["detail"]

                    release.set()
                    resp1 = await task1
                    assert resp1.status_code == 202
        finally:
            app.dependency_overrides.clear()

        assert FAKE_USER_ID not in endpoints_mod._in_flight_users
        assert endpoints_mod._in_flight_global == 0

    async def test_global_concurrency_cap_returns_429(self):
        started = asyncio.Event()
        release = asyncio.Event()

        completed_record = AnalysisRecord(
            id=uuid4(),
            repo_url="https://github.com/example/repo",
            repo_name="example/repo",
            model_used="test-model",
            tech_stack=TechStackInfo(languages=["Python"]),
            technical_summary="Tech",
            executive_summary="Exec",
            status="completed",
        )

        async def slow_analyze(url: str) -> AnalysisRecord:
            started.set()
            await release.wait()
            return completed_record

        mock_repo = MagicMock()
        mock_repo.count_recent_by_user = AsyncMock(return_value=0)
        mock_repo.count_recent_global = AsyncMock(return_value=0)
        mock_repo.create = AsyncMock(return_value=completed_record)
        mock_repo.update = AsyncMock(return_value=completed_record)

        mock_orch_instance = MagicMock()
        mock_orch_instance.analyze = AsyncMock(side_effect=slow_analyze)

        current_uid = FAKE_USER_ID
        app.dependency_overrides[get_current_user] = lambda: AuthenticatedUser(
            id=current_uid, email="tester@example.com", provider="github"
        )
        try:
            with (
                patch(
                    "advisor.api.endpoints.get_settings",
                    return_value=_make_settings(max_concurrent=1),
                ),
                patch("advisor.api.endpoints.get_supabase_client"),
                patch("advisor.api.endpoints.AnalysisRepository", return_value=mock_repo),
                patch("advisor.api.endpoints.AnalysisOrchestrator", return_value=mock_orch_instance),
            ):
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                    task1 = asyncio.create_task(
                        client.post("/analyze", json={"repo_url": "https://github.com/example/repo"})
                    )
                    await started.wait()

                    # Different user hits global concurrency cap = 1
                    current_uid = SECOND_USER_ID
                    resp2 = await client.post(
                        "/analyze",
                        json={"repo_url": "https://github.com/example/repo"},
                    )
                    assert resp2.status_code == 429
                    assert "maximum concurrent analysis capacity" in resp2.json()["detail"]

                    release.set()
                    resp1 = await task1
                    assert resp1.status_code == 202
        finally:
            app.dependency_overrides.clear()

        assert len(endpoints_mod._in_flight_users) == 0
        assert endpoints_mod._in_flight_global == 0
