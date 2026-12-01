"""Export an existing analysis record from Supabase into a sanitized demo fixture.

Usage (from backend/ directory):
    python scripts/export_sample.py <analysis_id> <slug>
"""

import asyncio
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from dotenv import load_dotenv

# Ensure backend/src is importable when invoked directly
BACKEND_DIR = Path(__file__).resolve().parent.parent
SRC_DIR = BACKEND_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from advisor.database.client import get_supabase_client  # noqa: E402
from advisor.database.repository import AnalysisRepository  # noqa: E402
from advisor.demo.loader import DemoSampleDetail, DemoSampleStats, SAMPLES_DIR  # noqa: E402


async def export_sample(analysis_id: UUID, slug: str, output_dir: Path | None = None) -> Path:
    """Fetch an analysis record, strip private fields, and write a demo JSON fixture."""
    client = get_supabase_client()
    repo = AnalysisRepository(client)
    record = await repo.get_by_id(analysis_id)

    if record is None:
        raise ValueError(f"Analysis {analysis_id} not found in database")
    if record.status != "completed":
        raise ValueError(
            f"Cannot export analysis {analysis_id}: status is '{record.status}', expected 'completed'"
        )

    primary_stack: list[str] = []
    if record.tech_stack:
        primary_stack = (
            list(record.tech_stack.languages[:3])
            + list(record.tech_stack.frameworks[:3])
        )[:6]

    exec_stats = record.executive_stats
    stats = DemoSampleStats(
        overall_health_score=exec_stats.overall_health_score if exec_stats else None,
        risk_level=exec_stats.risk_level if exec_stats else None,
        tech_debt_estimate_days=exec_stats.tech_debt_estimate_days if exec_stats else None,
        files_analyzed=record.files_analyzed,
    )

    api_timings = None
    if record.timeline:
        timings = []
        for phase_data in record.timeline.get("phases", {}).values():
            timings.extend(phase_data.get("api_calls", []))
        api_timings = timings or None

    # Build sanitized payload (no user_id, no access_token, no internal DB ID)
    sample = DemoSampleDetail(
        slug=slug,
        repo_name=record.repo_name,
        repo_url=record.repo_url,
        description=f"Pre-analyzed intelligence report for {record.repo_name}.",
        primary_stack=primary_stack,
        stats=stats,
        generated_at=record.analyzed_at or datetime.now(UTC),
        ai_generated_note=(
            "This report is AI-generated from static repository analysis and is "
            "provided as a pre-analyzed guest demo."
        ),
        is_placeholder=False,
        success=True,
        analysis_id=None,
        message="Pre-analyzed demo sample",
        technical_summary=record.technical_summary,
        executive_summary=record.executive_summary,
        executive_stats=record.executive_stats,
        model_used=record.model_used,
        timeline=record.timeline,
        api_call_timings=api_timings,
        trend_data=record.trend_data,
    )

    target_dir = output_dir or SAMPLES_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    out_path = target_dir / f"{slug}.json"
    out_path.write_text(
        json.dumps(sample.model_dump(mode="json"), indent=2) + "\n",
        encoding="utf-8",
    )
    return out_path


def main() -> None:
    if len(sys.argv) != 3:
        print("Usage: python scripts/export_sample.py <analysis_id> <slug>", file=sys.stderr)
        sys.exit(1)

    # Load .env from repo root or backend/
    repo_env = BACKEND_DIR.parent / ".env"
    backend_env = BACKEND_DIR / ".env"
    if repo_env.exists():
        load_dotenv(repo_env)
    elif backend_env.exists():
        load_dotenv(backend_env)

    analysis_id = UUID(sys.argv[1])
    slug = sys.argv[2].strip()
    if not slug:
        print("Error: slug must not be empty", file=sys.stderr)
        sys.exit(1)

    out_path = asyncio.run(export_sample(analysis_id, slug))
    print(f"Exported sanitized demo sample to {out_path}")


if __name__ == "__main__":
    main()
