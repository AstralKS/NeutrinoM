"""Tests for daily per-user and global analysis quota enforcement."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from advisor.api.deps import AuthenticatedUser, get_current_user
from advisor.api.endpoints import app

FAKE_USER_ID = "00000000-0000-0000-0000-000000000001"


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
    """Verify authentication and 429 quota enforcement on POST /analyze."""

    def test_analyze_requires_authentication(self):
        client = TestClient(app)
        response = client.post(
            "/analyze",
            json={"repo_url": "https://github.com/example/repo"},
        )
        assert response.status_code == 401

    def test_per_user_daily_limit_returns_429(self, authed_client):
        mock_settings = MagicMock()
        mock_settings.max_analyses_per_user_per_day = 5
        mock_settings.max_analyses_global_per_day = 50

        mock_repo = MagicMock()
        mock_repo.count_recent_by_user = AsyncMock(return_value=5)
        mock_repo.count_recent_global = AsyncMock(return_value=5)

        with (
            patch("advisor.api.endpoints.get_settings", return_value=mock_settings),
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
        mock_settings = MagicMock()
        mock_settings.max_analyses_per_user_per_day = 5
        mock_settings.max_analyses_global_per_day = 50

        mock_repo = MagicMock()
        mock_repo.count_recent_by_user = AsyncMock(return_value=1)
        mock_repo.count_recent_global = AsyncMock(return_value=50)

        with (
            patch("advisor.api.endpoints.get_settings", return_value=mock_settings),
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
