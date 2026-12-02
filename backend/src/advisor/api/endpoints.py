"""FastAPI application and endpoints.

Main API layer for the AI Development Advisor.
"""

import asyncio
import logging
import os
from contextlib import asynccontextmanager, suppress
from typing import Annotated
from uuid import UUID

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from advisor.analysis import AnalysisOrchestrator
from advisor.api.deps import AuthenticatedUser, get_current_user
from advisor.config import get_settings
from advisor.database.client import get_supabase_client
from advisor.database.models import (
    AnalysisRecord,
    AnalysisRequest,
    AnalysisResponse,
    TechStackInfo,
)
from advisor.database.repository import AnalysisRepository
from advisor.demo import (
    DemoSampleDetail,
    DemoSampleSummary,
    get_demo_sample,
    list_demo_samples,
)
from advisor.github.client import GitHubClient, GitHubError
from advisor.llm.client import OpenRouterError
from advisor.llm.models import AvailableModels
from advisor.reports.generator import generate_pdf

logger = logging.getLogger(__name__)


async def _verify_openrouter_models(
    base_url: str, configured_models: list[str]
) -> None:
    """Background task: verify configured model IDs against OpenRouter /models."""
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(f"{base_url.rstrip('/')}/models")
            if resp.status_code != 200:
                logger.warning(
                    f"OpenRouter /models startup check returned status={resp.status_code}"
                )
                return
            payload = resp.json()
            catalog_ids = {
                item.get("id")
                for item in payload.get("data", [])
                if isinstance(item, dict) and item.get("id")
            }
            for model_id in configured_models:
                if model_id not in catalog_ids:
                    logger.warning(
                        f"Configured OpenRouter model '{model_id}' not found in /models catalog"
                    )
    except Exception as e:
        logger.debug(f"Skipped OpenRouter /models startup check ({type(e).__name__})")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan handler for startup/shutdown."""
    model_check_task: asyncio.Task | None = None
    # Startup
    logger.info("Starting AI Development Advisor API")
    try:
        # Load environment variables explicitly (local dev only)
        # On Render/production, env vars are injected by the platform
        from pathlib import Path

        from dotenv import load_dotenv

        env_loaded = False
        # Try project root first (monorepo: NeutrinoM/.env)
        project_root = Path(__file__).parent.parent.parent.parent.parent
        env_path = project_root / ".env"

        if env_path.exists():
            load_dotenv(env_path, override=True)
            logger.info(f"Loaded environment from {env_path}")
            env_loaded = True

        # Also try CWD/.env (when running from backend/)
        if not env_loaded:
            cwd_env = Path.cwd() / ".env"
            if cwd_env.exists():
                load_dotenv(cwd_env, override=True)
                logger.info(f"Loaded environment from {cwd_env}")
                env_loaded = True

        if not env_loaded:
            logger.info("No .env file found — using platform-injected environment variables")

        settings = get_settings()
        logger.info(f"Loaded settings for {settings.app_name}")

        default_model = (
            settings.openrouter_default_model or AvailableModels.get_default().id
        )
        fallback_models = (
            settings.openrouter_fallback_model_list
            or AvailableModels.get_fallback_order()
        )
        configured_models = [default_model] + [
            m for m in fallback_models if m != default_model
        ]
        logger.info(f"Configured OpenRouter models: {configured_models}")
        model_check_task = asyncio.create_task(
            _verify_openrouter_models(settings.openrouter_base_url, configured_models)
        )

        demo_samples = list_demo_samples()
        logger.info(f"Validated {len(demo_samples)} guest demo sample(s)")
    except Exception as e:
        logger.error(f"Failed to load settings: {e}")
        raise

    yield

    # Shutdown
    if model_check_task is not None and not model_check_task.done():
        model_check_task.cancel()
    logger.info("Shutting down API")


app = FastAPI(
    title="AI Development Advisor API",
    description=(
        "Intelligence and advisory system for codebase analysis. "
        "Provides technical insights for engineers and strategic guidance "
        "for non-technical leaders."
    ),
    version="0.1.0",
    lifespan=lifespan,
)

# CORS middleware — environment-aware origins
_allowed_origins_env = os.getenv("ALLOWED_ORIGINS", "")
_allowed_origins = [
    "https://neutrino-m.vercel.app",
    "http://localhost:5173",
    "http://localhost:3000",
]
if _allowed_origins_env:
    _allowed_origins.extend([o.strip() for o in _allowed_origins_env.split(",") if o.strip()])

app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# Health check
class HealthResponse(BaseModel):
    """Health check response."""

    status: str = "healthy"
    version: str = "0.1.0"


@app.get("/health", response_model=HealthResponse, tags=["System"])
async def health_check() -> HealthResponse:
    """Check API health status."""
    return HealthResponse()


# ──────────────────────────────────────────────
# Public Guest Demo endpoints (zero LLM / DB / GitHub calls)
# ──────────────────────────────────────────────

@app.get(
    "/demo/samples",
    response_model=list[DemoSampleSummary],
    tags=["Demo"],
)
async def get_demo_samples() -> list[DemoSampleSummary]:
    """List pre-analyzed guest demo repository summaries."""
    return list_demo_samples()


@app.get(
    "/demo/samples/{slug}",
    response_model=DemoSampleDetail,
    tags=["Demo"],
)
async def get_demo_sample_detail(slug: str) -> DemoSampleDetail:
    """Return full pre-analyzed report payload for a demo sample slug."""
    sample = get_demo_sample(slug)
    if sample is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Demo sample '{slug}' not found",
        )
    return sample


# ──────────────────────────────────────────────
# In-flight concurrency guards (single-worker process)
# ──────────────────────────────────────────────
_in_flight_users: set[str] = set()
_in_flight_global: int = 0


# Analysis endpoints
@app.post(
    "/analyze",
    response_model=AnalysisResponse,
    status_code=status.HTTP_202_ACCEPTED,
    tags=["Analysis"],
)
async def analyze_repository(
    request: AnalysisRequest,
    user: AuthenticatedUser = Depends(get_current_user),
) -> AnalysisResponse:
    """Analyze a GitHub repository.

    Requires authentication and enforces:
    - Per-user in-flight limit (1 concurrent analysis)
    - Global in-flight limit (MAX_CONCURRENT_ANALYSES, default 2)
    - Rolling 24h per-user and global quotas (counted at start via pending record)
    Note: Access tokens are used ephemerally and never stored.
    """
    global _in_flight_global
    settings = get_settings()

    # Validate repo URL before acquiring slots or counting against daily quota
    try:
        owner, repo_slug = GitHubClient.parse_repo_url(request.repo_url)
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        ) from e

    if user.id in _in_flight_users:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="You already have an analysis in progress. Please wait for it to finish.",
        )

    if _in_flight_global >= settings.max_concurrent_analyses:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=(
                "Server is currently at maximum concurrent analysis capacity. "
                "Please try again shortly or explore the guest demo."
            ),
        )

    _in_flight_users.add(user.id)
    _in_flight_global += 1
    pending_record: AnalysisRecord | None = None
    repo: AnalysisRepository | None = None

    try:
        try:
            client = get_supabase_client()
            repo = AnalysisRepository(client)
            user_count = await repo.count_recent_by_user(UUID(user.id), hours=24)
            if user_count >= settings.max_analyses_per_user_per_day:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=(
                        f"Daily analysis limit reached ({settings.max_analyses_per_user_per_day} "
                        "per user in 24h). Please try the guest demo or come back tomorrow."
                    ),
                )
            global_count = await repo.count_recent_global(hours=24)
            if global_count >= settings.max_analyses_global_per_day:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=(
                        "Global daily analysis capacity reached. Please try the guest demo "
                        "or check back later."
                    ),
                )
        except HTTPException:
            raise
        except Exception as quota_err:
            logger.error(f"Quota check failed (failing closed): {quota_err}")
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Service temporarily unavailable. Please try again shortly.",
            ) from quota_err

        # Count analysis when it STARTS by inserting a "pending" record
        if repo is not None:
            try:
                pending_draft = AnalysisRecord(
                    user_id=UUID(user.id),
                    repo_url=request.repo_url,
                    repo_name=f"{owner}/{repo_slug}",
                    model_used="pending",
                    tech_stack=TechStackInfo(),
                    technical_summary="",
                    executive_summary="",
                    status="pending",
                )
                pending_record = await repo.create(pending_draft)
            except Exception as pending_err:
                logger.warning(f"Failed to create pending analysis record: {pending_err}")

        logger.info(f"Received analysis request for {request.repo_url}")

        # Create orchestrator with optional token
        orchestrator = AnalysisOrchestrator(
            github_token=request.access_token,
        )

        raw_timeout = getattr(settings, "analysis_timeout_seconds", 900)
        timeout_seconds = (
            raw_timeout if isinstance(raw_timeout, (int, float)) and raw_timeout > 0 else 900
        )

        async def _mark_pending(status_value: str, summary: str) -> None:
            if repo is not None and pending_record is not None and pending_record.id is not None:
                try:
                    pending_record.status = status_value
                    pending_record.technical_summary = summary
                    await repo.update(pending_record.id, pending_record)
                except Exception as update_err:
                    logger.warning(f"Failed to mark pending record as {status_value}: {update_err}")

        # Run analysis within wall-clock budget
        try:
            result = await asyncio.wait_for(
                orchestrator.analyze(request.repo_url),
                timeout=timeout_seconds,
            )
        except asyncio.CancelledError:
            with suppress(BaseException):
                await asyncio.shield(
                    _mark_pending("failed_provider", "Analysis cancelled.")
                )
            raise
        except TimeoutError:
            await _mark_pending(
                "failed_provider",
                f"Analysis exceeded the {timeout_seconds}s wall-clock budget.",
            )
            return JSONResponse(
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                content={
                    "detail": f"Analysis exceeded the {timeout_seconds}s time limit.",
                    "error_code": "analysis_timeout",
                },
            )
        except OpenRouterError as llm_err:
            await _mark_pending("failed_provider", f"LLM provider error: {llm_err}")
            raise
        except Exception as run_err:
            await _mark_pending("failed", f"Analysis failed: {run_err}")
            raise

        # Link to authenticated user and mark completed
        result.user_id = UUID(user.id)
        result.status = "completed"
        logger.info(f"Linking analysis {result.repo_name} to user {user.id}")

        # Persist completed analysis (update pending row if created, else insert)
        analysis_id = pending_record.id if pending_record else None
        if repo is not None:
            try:
                if pending_record is not None and pending_record.id is not None:
                    saved = await repo.update(pending_record.id, result)
                else:
                    saved = await repo.create(result)
                analysis_id = saved.id
            except Exception as db_error:
                logger.warning(f"Failed to save to database: {db_error}")
                analysis_id = None

        # Extract per-call timings from timeline
        api_timings = []
        if result.timeline:
            for phase_data in result.timeline.get("phases", {}).values():
                api_timings.extend(phase_data.get("api_calls", []))

        return AnalysisResponse(
            success=True,
            analysis_id=analysis_id,
            message="Analysis completed successfully",
            technical_summary=result.technical_summary,
            executive_summary=result.executive_summary,
            executive_stats=result.executive_stats,
            repo_url=result.repo_url,
            model_used=result.model_used,
            timeline=result.timeline,
            api_call_timings=api_timings or None,
            trend_data=result.trend_data,
        )

    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        ) from e
    except GitHubError as e:
        http_status = e.status_code or status.HTTP_502_BAD_GATEWAY
        raise HTTPException(
            status_code=http_status,
            detail=str(e),
        ) from e
    except OpenRouterError as e:
        http_status = getattr(e, "status_code", status.HTTP_502_BAD_GATEWAY) or status.HTTP_502_BAD_GATEWAY
        error_code = getattr(e, "error_code", "provider_unavailable")
        return JSONResponse(
            status_code=http_status,
            content={
                "detail": str(e),
                "error_code": error_code,
            },
        )
    except Exception as e:
        logger.exception("Analysis failed with traceback")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Analysis failed: {str(e) or 'Unknown error'}",
        ) from e
    finally:
        _in_flight_users.discard(user.id)
        _in_flight_global = max(0, _in_flight_global - 1)


@app.get(
    "/analysis/{analysis_id}",
    response_model=AnalysisRecord,
    tags=["Analysis"],
)
async def get_analysis(analysis_id: UUID) -> AnalysisRecord:
    """Retrieve a stored analysis by ID."""
    try:
        client = get_supabase_client()
        repo = AnalysisRepository(client)
        result = await repo.get_by_id(analysis_id)

        if not result:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Analysis {analysis_id} not found",
            )

        return result

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to fetch analysis: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to fetch analysis: {str(e)}",
        ) from e


def _is_missing_table_error(exc: Exception) -> bool:
    """Return True if the Supabase/PostgREST error indicates a missing table."""
    error_str = str(exc).lower()
    return (
        ("relation" in error_str and "does not exist" in error_str)
        or "pgrst205" in error_str
        or "could not find the table" in error_str
    )


class AnalysisListResponse(BaseModel):
    """Response for listing analyses."""

    analyses: list[AnalysisRecord]
    count: int


@app.get(
    "/analyses",
    response_model=AnalysisListResponse,
    tags=["Analysis"],
)
async def list_analyses(limit: int = 20) -> AnalysisListResponse:
    """List recent analyses."""
    try:
        client = get_supabase_client()
        repo = AnalysisRepository(client)
        results = await repo.list_recent(limit=limit)

        return AnalysisListResponse(
            analyses=results,
            count=len(results),
        )

    except Exception as e:
        # Handle missing table gracefully - return empty list
        if _is_missing_table_error(e):
            logger.warning("Database table not found - returning empty list")
            return AnalysisListResponse(analyses=[], count=0)

        logger.error(f"Failed to list analyses: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to list analyses: {str(e)}",
        ) from e


# ──────────────────────────────────────────────
# User-authenticated endpoints
# ──────────────────────────────────────────────

class UserHistoryResponse(BaseModel):
    """Response for user analysis history."""

    analyses: list[AnalysisRecord]
    count: int


@app.get(
    "/user/history",
    response_model=UserHistoryResponse,
    tags=["User"],
)
async def get_user_history(
    user: AuthenticatedUser = Depends(get_current_user),
    limit: int = 50,
) -> UserHistoryResponse:
    """Fetch all analysis records for the authenticated user."""
    try:
        client = get_supabase_client()
        repo = AnalysisRepository(client)
        results = await repo.get_by_user_id(UUID(user.id), limit=limit)

        return UserHistoryResponse(
            analyses=results,
            count=len(results),
        )

    except HTTPException:
        raise
    except Exception as e:
        if _is_missing_table_error(e):
            logger.warning("Database table not found - returning empty history")
            return UserHistoryResponse(analyses=[], count=0)

        logger.error(f"Failed to fetch user history: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to fetch user history: {str(e)}",
        ) from e


class GitHubRepoItem(BaseModel):
    """Simplified GitHub repository info."""

    id: int
    name: str
    full_name: str
    html_url: str
    description: str | None = None
    language: str | None = None
    stargazers_count: int = 0
    updated_at: str | None = None
    private: bool = False


class GitHubReposResponse(BaseModel):
    """Response for listing user GitHub repos."""

    repos: list[GitHubRepoItem]
    count: int


@app.get(
    "/user/github/repos",
    response_model=GitHubReposResponse,
    tags=["User"],
)
async def get_user_github_repos(
    user: AuthenticatedUser = Depends(get_current_user),
    x_github_token: Annotated[str | None, Header()] = None,
    page: int = 1,
    per_page: int = 30,
) -> GitHubReposResponse:
    """Fetch the authenticated user's GitHub repositories.

    Uses the GitHub provider token. Prioritizes the X-GitHub-Token header
    (passed from frontend session), then falls back to Supabase identities.
    """
    try:
        github_token = x_github_token

        # If not provided in header, try to fetch from Supabase
        if not github_token:
            # try to find it in the user identities if needed, but header is preferred
            # (skipping complex Supabase admin logic for now as header is more reliable)
            pass

        if not github_token:
            # One last try: check if we can get it from Supabase /user endpoint
            # This is a fallback
            try:
                settings = get_settings()
                async with httpx.AsyncClient() as http_client:
                    resp = await http_client.get(
                        f"{settings.supabase_url}/auth/v1/user",
                        headers={
                            "Authorization": f"Bearer {user.access_token}",
                            "apikey": settings.supabase_service_role_key,
                        },
                    )
                    if resp.status_code == 200:
                        user_data = resp.json()
                        for identity in user_data.get("identities", []):
                            if identity.get("provider") == "github":
                                github_token = identity.get("access_token")
                                break
            except Exception as e:
                logger.warning(f"Failed to fetch GitHub token from Supabase: {e}")

        if not github_token:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="GitHub provider token not found. Please sign in with GitHub.",
            )

        # Fetch repos from GitHub API
        async with httpx.AsyncClient() as http_client:
            resp = await http_client.get(
                "https://api.github.com/user/repos",
                headers={
                    "Authorization": f"Bearer {github_token}",
                    "Accept": "application/vnd.github.v3+json",
                },
                params={
                    "sort": "updated",
                    "direction": "desc",
                    "per_page": per_page,
                    "page": page,
                    "type": "owner",
                },
            )

            if resp.status_code != 200:
                logger.error(f"GitHub API Error: {resp.status_code} {resp.text}")
                msg = "Failed to fetch repositories from GitHub."
                if resp.status_code == 401:
                    msg = "GitHub token expired or invalid. Please sign out and sign in again."
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail=msg,
                )

            repos_data = resp.json()
            repos = [
                GitHubRepoItem(
                    id=r["id"],
                    name=r["name"],
                    full_name=r["full_name"],
                    html_url=r["html_url"],
                    description=r.get("description"),
                    language=r.get("language"),
                    stargazers_count=r.get("stargazers_count", 0),
                    updated_at=r.get("updated_at"),
                    private=r.get("private", False),
                )
                for r in repos_data
            ]

            return GitHubReposResponse(repos=repos, count=len(repos))

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to fetch user repos: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to fetch user repos: {str(e)}",
        ) from e


# Report endpoints
class ReportRequest(BaseModel):
    """Request for report generation."""

    format: str = Field(
        default="technical",
        description="Report format: 'technical' or 'executive'",
    )


class ReportPdfRequest(BaseModel):
    """Request body for generating a PDF report from content."""

    report_type: str = Field(
        ...,
        description="Report type: 'technical' or 'executive'",
    )
    repo_url: str = Field(..., description="Repository URL for the report header")
    content: str = Field(..., description="Report body in markdown")
    model_used: str | None = Field(default=None, description="Model name for the header")


@app.post(
    "/report/pdf",
    tags=["Reports"],
    responses={200: {"content": {"application/pdf": {}}, "description": "PDF file"}},
)
async def create_report_pdf(request: ReportPdfRequest) -> Response:
    """Generate a PDF report from markdown content.

    Accepts report type, repo URL, and markdown content; returns a PDF file.
    Used by the frontend after analysis to download technical or executive reports.
    """
    if request.report_type not in ("technical", "executive"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="report_type must be 'technical' or 'executive'",
        )
    try:
        pdf_bytes = await asyncio.to_thread(
            generate_pdf,
            report_type=request.report_type,
            repo_url=request.repo_url,
            content_markdown=request.content,
            model_used=request.model_used,
        )
    except Exception as e:
        logger.exception("PDF generation failed")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"PDF generation failed: {str(e)}",
        ) from e
    filename = f"{request.report_type}_report.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
        },
    )


@app.post(
    "/analysis/{analysis_id}/report",
    tags=["Reports"],
)
async def generate_report(analysis_id: UUID, request: ReportRequest):
    """Generate PDF report for an analysis.

    Reports are generated on-demand from stored analysis data.
    """
    # TODO: Implement PDF generation from stored analysis
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail="PDF generation not yet implemented",
    )


# Entry point for uvicorn
def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    return app


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "advisor.api.endpoints:app",
        host="0.0.0.0",
        port=8000,
        reload=True,
    )
