"""Analysis orchestrator - main coordinator for repository analysis.

Coordinates GitHub intake, deep AI review, trend enrichment, and result aggregation.

ARCHITECTURE:
1. Fetch repo files (with timestamps)
2. Extract tech stack for trend searches
3. Check RAG cache for existing trend data
4. Launch parallel web searches for uncached technologies
5. Send files + trend context to 3 parallel AIs for deep code review
6. Aggregate into evidence-based reports with trend intelligence
"""

import asyncio
import logging
import time
from collections.abc import Callable
from typing import Any

from advisor.analysis.analyzers.architecture import ArchitectureAnalyzer
from advisor.analysis.analyzers.recommendations import RecommendationEngine
from advisor.analysis.analyzers.risk_analyzer import RiskAnalyzer
from advisor.analysis.core.deep_review import DeepReviewOrchestrator
from advisor.analysis.core.timeline import AnalysisTimeline
from advisor.analysis.detectors.feature_extractor import FeatureExtractor
from advisor.analysis.detectors.integration_inventory import IntegrationInventory
from advisor.analysis.detectors.stack_detector import StackDetector
from advisor.database.models import (
    AnalysisRecord,
    TechStackInfo,
)
from advisor.github.client import GitHubClient
from advisor.github.parser import RepositoryParser, RepositoryStructure
from advisor.github.strategic_fetcher import StrategicFetcher
from advisor.reports.sanitizer import sanitize_analysis_record

logger = logging.getLogger(__name__)

# Max age for cached trend data before re-fetching
TREND_CACHE_MAX_DAYS = 7


class AnalysisOrchestrator:
    """Orchestrates the full repository analysis pipeline.

    Flow:
    1. Fetch repository files (up to 300 files)
    2. Extract tech stack and enrich with trend data
    3. Run deep AI review (3 parallel AI calls + trend context)
    4. Generate evidence-based reports with timestamps
    """

    def __init__(
        self,
        github_token: str | None = None,
    ) -> None:
        """Initialize orchestrator.

        Args:
            github_token: Optional GitHub token for private repos.
        """
        self._github = GitHubClient(access_token=github_token)
        self._strategic_fetcher = StrategicFetcher(self._github)
        self._deep_reviewer = DeepReviewOrchestrator()
        self._timeline = AnalysisTimeline()
        self._raw_file_tree: list[dict[str, Any]] | None = None

    async def analyze(self, repo_url: str) -> AnalysisRecord:
        """Run full analysis on a repository.

        Args:
            repo_url: GitHub repository URL.

        Returns:
            Complete analysis record with timeline and trend data.
        """
        start_time = time.time()
        self._timeline.start_phase("analysis_start")
        logger.info(f"Starting analysis of {repo_url}")

        # Parse repository URL
        owner, repo = GitHubClient.parse_repo_url(repo_url)
        repo_name = f"{owner}/{repo}"

        # Phase 1: Fetch repository data
        self._timeline.start_phase("github_fetch")
        try:
            structure, file_contents = await self._fetch_repository(owner, repo)
            self._timeline.complete_phase("github_fetch")
        except Exception as e:
            self._timeline.fail_phase("github_fetch", str(e))
            raise
        logger.info(f"Fetched {len(file_contents)} files for deep AI review")

        # Phase 2: Extract tech stack & run deterministic analyzers
        self._timeline.start_phase("tech_stack_extraction")
        if self._raw_file_tree is not None:
            file_tree = [
                item for item in self._raw_file_tree if item.get("type") == "blob"
            ]
        else:
            seen_paths: set[str] = set()
            file_tree = []
            for f in (
                structure.code_files
                + structure.config_files
                + structure.doc_files
                + structure.priority_files
            ):
                if f.path not in seen_paths:
                    seen_paths.add(f.path)
                    file_tree.append({"path": f.path, "type": "blob", "size": f.size})
        tech_stack = self._extract_tech_stack(file_contents, file_tree)
        arch_patterns = self._run_analyzer(
            "architecture",
            lambda: ArchitectureAnalyzer().analyze(file_tree, file_contents),
        )
        risks_and_gaps = self._run_analyzer(
            "risks",
            lambda: RiskAnalyzer().analyze(file_tree, file_contents, tech_stack),
        )
        recommendations = self._run_analyzer(
            "recommendations",
            lambda: RecommendationEngine().generate(
                tech_stack, arch_patterns, risks_and_gaps
            ),
        )
        extracted_features = self._run_analyzer(
            "features",
            lambda: FeatureExtractor().extract(file_contents, tech_stack),
        )
        detected_integrations = self._run_analyzer(
            "integrations",
            lambda: IntegrationInventory().scan(file_contents, tech_stack),
        )
        self._timeline.complete_phase("tech_stack_extraction")

        # Phase 3: Enrich with trend data (parallel web searches + RAG cache)
        trend_context = ""
        self._timeline.start_phase("trend_search")
        try:
            trend_context = await self._enrich_with_trends(tech_stack)
            self._timeline.complete_phase("trend_search")
        except Exception as e:
            self._timeline.fail_phase("trend_search", str(e))
            logger.warning(f"Trend enrichment failed (non-fatal): {e}")

        # Phase 4: Run deep AI review (3 parallel AI calls + trend context)
        self._timeline.start_phase("deep_review")
        try:
            # Extract tags for RAG lookup
            tech_tags = self._get_tech_tags(tech_stack)
            self._deep_reviewer._tech_tags = tech_tags
            self._deep_reviewer._trend_context = trend_context

            deep_result = await self._deep_reviewer.review(repo_name, file_contents)
            self._timeline.complete_phase("deep_review")
        except Exception as e:
            self._timeline.fail_phase("deep_review", str(e))
            raise

        logger.info(f"Deep review complete. Total tokens: {deep_result.total_tokens}")

        # Complete timeline
        self._timeline.complete_phase("analysis_start")
        duration_ms = int((time.time() - start_time) * 1000)

        # Build trend_data dict for storage
        trend_data_dict = None
        if trend_context:
            trend_data_dict = {
                "context": trend_context[:5000],
                "tags_searched": self._get_tech_tags(tech_stack),
            }

        return sanitize_analysis_record(
            AnalysisRecord(
                repo_url=repo_url,
                repo_name=repo_name,
                model_used=deep_result.model_used,
                tech_stack=tech_stack,
                architecture_patterns=arch_patterns,
                risks_and_gaps=risks_and_gaps,
                recommendations=recommendations,
                features=[
                    {
                        "name": f.name,
                        "description": f.description,
                        "endpoints": f.endpoints,
                        "integrations": f.integrations,
                        "user_journey_stage": f.user_journey_stage,
                    }
                    for f in extracted_features
                ],
                business_model=None,
                integrations=[
                    {
                        "name": i.name,
                        "category": i.category,
                        "detected_from": i.detected_from,
                        "description": i.description,
                        "cost_tier": i.cost_tier,
                    }
                    for i in detected_integrations
                ],
                technical_summary=deep_result.aggregated_technical,
                executive_summary=deep_result.aggregated_executive,
                executive_stats=deep_result.executive_stats,
                analysis_duration_ms=duration_ms,
                file_count=structure.total_files,
                files_analyzed=len(file_contents),
                token_usage=(
                    {"total": deep_result.total_tokens}
                    if deep_result.total_tokens > 0
                    else {}
                ),
                timeline=self._timeline.to_dict(),
                trend_data=trend_data_dict,
            )
        )

    async def _fetch_repository(
        self,
        owner: str,
        repo: str,
    ) -> tuple[RepositoryStructure, dict[str, str]]:
        """Fetch repository structure and file contents.

        Fetches up to 300 files for comprehensive AI analysis.
        """
        # Get metadata to find default branch
        metadata = await self._github.get_repo_metadata(owner, repo)
        branch = metadata.get("default_branch", "main")

        # Get file tree
        file_tree = await self._github.get_file_tree(owner, repo, branch)

        # Parse structure for statistics
        tree_items = [
            {"path": f["path"], "type": f["type"], "size": f.get("size", 0)}
            for f in file_tree
        ]
        self._raw_file_tree = tree_items
        structure = RepositoryParser.parse_file_tree(tree_items)

        # Fetch MORE files for deep AI review (300 instead of 150)
        file_contents = await self._strategic_fetcher.fetch_strategic_files(
            owner=owner,
            repo=repo,
            branch=branch,
            max_files=300,  # Increased for deep review
            batch_size=30,
        )

        logger.info(f"Fetched {len(file_contents)} files for analysis")
        return structure, file_contents

    def _run_analyzer(self, name: str, fn: Callable[[], list[Any]]) -> list[Any]:
        """Run a deterministic analyzer safely so a failure never aborts the report."""
        try:
            return fn()
        except Exception as e:
            logger.warning(f"Analyzer {name} failed ({type(e).__name__}); continuing with empty section")
            self._timeline.fail_phase(f"analyzer_{name}", type(e).__name__)
            return []

    def _extract_tech_stack(
        self,
        file_contents: dict[str, str],
        file_tree: list[dict[str, Any]] | None = None,
    ) -> TechStackInfo:
        """Detect tech stack using manifest and config file evidence only."""
        tree = file_tree if file_tree is not None else [
            {"path": p, "type": "blob"} for p in file_contents
        ]
        return StackDetector().detect(tree, file_contents)

    def _get_tech_tags(self, tech_stack: TechStackInfo) -> list[str]:
        """Extract searchable tags from tech stack."""
        tags: list[str] = []
        tags.extend(t.lower() for t in tech_stack.languages)
        tags.extend(t.lower() for t in tech_stack.frameworks)
        tags.extend(t.lower() for t in tech_stack.databases)
        tags.extend(t.lower() for t in tech_stack.tools)
        return list(set(tags))  # Deduplicate

    async def _enrich_with_trends(
        self, tech_stack: TechStackInfo,
    ) -> str:
        """Fetch trend intelligence for detected technologies.

        Flow: RAG cache first (parallel) → miss → TrendMaster collects
        fresh data from Serper/GitHub/HN → LLM summarizes → stores in RAG.

        Returns:
            Formatted trend context string for report enrichment.
        """
        tags = self._get_tech_tags(tech_stack)
        if not tags:
            return ""

        # Optimization: Cap at top 5 tags to prevent timeout
        # Priority: Frameworks > Languages > Databases > Tools
        prioritized = []
        prioritized.extend([t for t in tech_stack.frameworks if t.lower() in tags])
        prioritized.extend([t for t in tech_stack.languages if t.lower() in tags])
        prioritized.extend([t for t in tech_stack.databases if t.lower() in tags])
        # Deduplicate while keeping order
        seen = set()
        final_tags = []
        for t in prioritized:
            if t.lower() not in seen:
                seen.add(t.lower())
                final_tags.append(t.lower())

        tags = final_tags[:7]


        logger.info(f"Searching trends for {len(tags)} technologies: {tags}")

        try:
            from advisor.trends import RAGStore as RAGManager
            from trend_engine.search.pipeline import TrendSearchPipeline as TrendMaster

            rag = RAGManager()
            trend_master = TrendMaster()

            # Step 1: Parallel RAG cache check for all tags
            cache_results = await asyncio.gather(
                *[
                    rag.get_recent_for_tag(tag, days=TREND_CACHE_MAX_DAYS)
                    for tag in tags
                ],
                return_exceptions=True,
            )

            cached_insights: list[str] = []
            uncached_tags: list[str] = []

            for tag, result in zip(tags, cache_results, strict=False):
                if isinstance(result, Exception):
                    logger.debug(f"RAG cache check failed for '{tag}': {result}")
                    uncached_tags.append(tag)
                    continue

                if result is not None:
                    # result is TrendInsight — use attribute access (not .get())
                    insight_text = self._format_insight(tag, result, "cached")
                    if insight_text:
                        cached_insights.append(insight_text)
                        logger.info(f"RAG cache hit for '{tag}'")
                        self._timeline.add_api_call(
                            "trend_search", f"rag_cache_hit:{tag}", 0,
                        )
                    else:
                        uncached_tags.append(tag)
                else:
                    uncached_tags.append(tag)

            # Step 2: Fresh search for uncached tags (parallel with semaphore)
            fresh_insights: list[str] = []
            if uncached_tags:
                logger.info(
                    f"Collecting fresh data for {len(uncached_tags)} tags: {uncached_tags}"
                )

                # Cap concurrency to 2 tags at a time to avoid rate limits
                sem = asyncio.Semaphore(2)

                async def _analyze_tag_safe(tag: str) -> str | None:
                    async with sem:
                        try:
                            t0 = time.time()
                            # Enforce strict 45s timeout per tag to ensure global responsiveness
                            result = await asyncio.wait_for(
                                trend_master.analyze_tag(tag),
                                timeout=45.0
                            )
                            ms = int((time.time() - t0) * 1000)
                            self._timeline.add_api_call(
                                "trend_search", f"fresh_collect:{tag}", ms,
                            )
                            if result:
                                return self._format_insight(tag, result, "fresh")
                        except TimeoutError:
                            logger.warning(f"Trend search timed out for '{tag}'")
                        except Exception as e:
                            logger.warning(f"Trend search failed for '{tag}': {e}")
                    return None

                # Run with global timeout for the whole batch
                try:
                    results = await asyncio.wait_for(
                        asyncio.gather(*[_analyze_tag_safe(t) for t in uncached_tags]),
                        timeout=120.0  # Global timeout for all tags
                    )
                    fresh_insights = [r for r in results if r]
                except TimeoutError:
                    logger.warning("Global trend search phase timed out")

            all_insights = cached_insights + fresh_insights
            if all_insights:
                return "\n\n".join(all_insights)
            return ""

        except ImportError:
            logger.warning("Trends module not available, skipping enrichment")
            return ""
        except Exception as e:
            logger.warning(f"Trend enrichment error (non-fatal): {e}")
            return ""

    def _format_insight(
        self, tag: str, insight: object, source_label: str,
    ) -> str:
        """Format a TrendInsight into a rich context string.

        Includes key_points, momentum, risks, opportunities, direction,
        and top sources with links for maximum report value.
        """
        points = getattr(insight, "key_points", [])
        if not points:
            return ""

        momentum = getattr(insight, "momentum", "")
        risks = getattr(insight, "risks", [])
        opps = getattr(insight, "opportunities", [])
        direction = getattr(insight, "direction", "")
        sources = getattr(insight, "sources", [])
        latest_version = getattr(insight, "latest_version", "")
        version_info = getattr(insight, "version_info", "")

        parts = [f"### {tag}"]

        meta = []
        if direction:
            meta.append(f"**Direction**: {direction}")
        if momentum:
            meta.append(f"**Momentum**: {momentum}")
        if latest_version:
            meta.append(f"**Latest Version**: `{latest_version}`")

        if meta:
            parts.append(" | ".join(meta) + "\n")

        if version_info:
            parts.append(f"> **Version Context:** {version_info}\n")

        parts.append("#### Key Insights")
        for pt in points[:10]:
            parts.append(f"- {pt}")

        if risks or opps:
            parts.append("\n#### Strategic Outlook")
            for r in risks[:5]:
                parts.append(f"- ⚠️ **Risk**: {r}")
            for o in opps[:5]:
                parts.append(f"- 💡 **Opportunity**: {o}")

        if sources:
            parts.append("\n#### Sources")
            for s in sources[:5]:
                title = getattr(s, "title", "")
                url = getattr(s, "url", "")
                if title and url:
                    parts.append(f"- [{title}]({url})")

        parts.append("\n---\n")
        return "\n".join(parts)

    def _format_tech_stack(self, tech_stack: TechStackInfo) -> str:
        """Format tech stack as a readable string."""
        parts: list[str] = []
        if tech_stack.languages:
            parts.append(f"Languages: {', '.join(tech_stack.languages)}")
        if tech_stack.frameworks:
            parts.append(f"Frameworks: {', '.join(tech_stack.frameworks)}")
        if tech_stack.databases:
            parts.append(f"Databases: {', '.join(tech_stack.databases)}")
        if tech_stack.tools:
            parts.append(f"Tools: {', '.join(tech_stack.tools)}")
        return "\n".join(parts) if parts else "Not detected"
