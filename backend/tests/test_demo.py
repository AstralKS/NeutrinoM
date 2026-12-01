"""Tests for guest demo sample loader and public demo endpoints."""

from fastapi.testclient import TestClient

from advisor.api.endpoints import app
from advisor.demo.loader import DemoSampleDetail, load_demo_samples


class TestDemoSampleLoader:
    """Validate all JSON fixtures in backend/src/advisor/demo/samples/."""

    def test_all_fixtures_validate_against_model(self):
        samples = load_demo_samples()
        assert len(samples) >= 1
        for slug, sample in samples.items():
            assert isinstance(sample, DemoSampleDetail)
            assert sample.slug == slug
            assert sample.repo_name
            assert sample.repo_url
            assert sample.generated_at is not None
            assert sample.ai_generated_note


class TestDemoEndpoints:
    """Verify public /demo/samples and /demo/samples/{slug} endpoints."""

    def test_list_demo_samples_returns_200_without_auth(self):
        client = TestClient(app)
        response = client.get("/demo/samples")
        assert response.status_code == 200
        data = response.json()
        assert isinstance(data, list)
        assert len(data) >= 1
        first = data[0]
        assert "slug" in first
        assert "repo_name" in first
        assert "description" in first
        assert "primary_stack" in first
        assert "stats" in first
        assert "generated_at" in first

    def test_get_demo_sample_returns_200_for_known_slug(self):
        client = TestClient(app)
        samples = load_demo_samples()
        known_slug = next(iter(samples.keys()))

        response = client.get(f"/demo/samples/{known_slug}")
        assert response.status_code == 200
        data = response.json()
        assert data["slug"] == known_slug
        assert data["success"] is True
        assert "technical_summary" in data
        assert "executive_summary" in data
        assert "user_id" not in data

    def test_get_demo_sample_returns_404_for_unknown_slug(self):
        client = TestClient(app)
        response = client.get("/demo/samples/does-not-exist-999")
        assert response.status_code == 404
