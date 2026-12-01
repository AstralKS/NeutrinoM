"""Loader and Pydantic schemas for pre-analyzed guest demo samples.

Reads JSON fixtures from ``backend/src/advisor/demo/samples/*.json`` and
validates them against the existing Pydantic response models at startup.
"""

import json
import logging
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from advisor.database.models import AnalysisResponse

logger = logging.getLogger(__name__)

SAMPLES_DIR = Path(__file__).parent / "samples"


class DemoSampleStats(BaseModel):
    """Lightweight summary metrics shown on the demo sample switcher."""

    overall_health_score: int | None = None
    risk_level: str | None = None
    tech_debt_estimate_days: int | None = None
    files_analyzed: int | None = None


class DemoSampleSummary(BaseModel):
    """Summary metadata for a pre-analyzed demo repository."""

    slug: str
    repo_name: str
    repo_url: str
    description: str
    primary_stack: list[str] = Field(default_factory=list)
    stats: DemoSampleStats = Field(default_factory=DemoSampleStats)
    generated_at: datetime
    is_placeholder: bool = False


class DemoSampleDetail(AnalysisResponse):
    """Full demo payload matching ``AnalysisResponse`` plus demo metadata."""

    slug: str
    repo_name: str
    description: str
    primary_stack: list[str] = Field(default_factory=list)
    stats: DemoSampleStats = Field(default_factory=DemoSampleStats)
    generated_at: datetime
    ai_generated_note: str = (
        "This report is AI-generated from static repository analysis and is "
        "provided as a pre-analyzed guest demo."
    )
    is_placeholder: bool = False

    def to_summary(self) -> DemoSampleSummary:
        """Convert full sample detail to summary metadata."""
        return DemoSampleSummary(
            slug=self.slug,
            repo_name=self.repo_name,
            repo_url=self.repo_url or "",
            description=self.description,
            primary_stack=self.primary_stack,
            stats=self.stats,
            generated_at=self.generated_at,
            is_placeholder=self.is_placeholder,
        )


def load_demo_samples(samples_dir: Path | None = None) -> dict[str, DemoSampleDetail]:
    """Load and validate all JSON fixtures in the samples directory.

    Args:
        samples_dir: Optional override directory for testing.

    Returns:
        Mapping of sample slug to validated ``DemoSampleDetail``.

    Raises:
        ValueError: If any fixture fails JSON parsing or Pydantic validation.
    """
    target_dir = samples_dir or SAMPLES_DIR
    if not target_dir.exists():
        logger.warning(f"Demo samples directory does not exist: {target_dir}")
        return {}

    loaded: dict[str, DemoSampleDetail] = {}
    for file_path in sorted(target_dir.glob("*.json")):
        raw_data: dict[str, Any] = json.loads(file_path.read_text(encoding="utf-8"))
        sample = DemoSampleDetail.model_validate(raw_data)
        loaded[sample.slug] = sample

    logger.info(f"Validated {len(loaded)} demo sample fixture(s) from {target_dir}")
    return loaded


@lru_cache(maxsize=1)
def _cached_samples() -> dict[str, DemoSampleDetail]:
    """Cached sample registry populated on first access / startup."""
    return load_demo_samples()


def list_demo_samples() -> list[DemoSampleSummary]:
    """Return summary metadata for all available demo samples."""
    return [sample.to_summary() for sample in _cached_samples().values()]


def get_demo_sample(slug: str) -> DemoSampleDetail | None:
    """Return the full demo sample payload for ``slug``, or None if missing."""
    return _cached_samples().get(slug)
