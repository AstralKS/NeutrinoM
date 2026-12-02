"""Repository pattern for analysis CRUD operations."""

import json
import re
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from supabase import Client

from advisor.database.models import AnalysisRecord

TABLE_NAME = "analysis_records"
_META_RE = re.compile(r"\n\n<!-- __META__:(.*) -->$")


def _extract_row_status(row: dict[str, Any]) -> str:
    """Extract logical status from row or packed __META__ block."""
    if row.get("status"):
        return str(row["status"])
    exec_sum = row.get("executive_summary") or ""
    match = _META_RE.search(exec_sum)
    if match:
        try:
            meta = json.loads(match.group(1))
            if meta.get("status"):
                return str(meta["status"])
        except json.JSONDecodeError:
            pass
    return "completed"


class AnalysisRepository:
    """Repository for analysis record CRUD operations.

    Provides a clean interface for database operations,
    hiding Supabase-specific implementation details.
    """

    def __init__(self, client: Client) -> None:
        """Initialize repository with Supabase client.

        Args:
            client: Configured Supabase client instance.
        """
        self._client = client
        self._table = client.table(TABLE_NAME)

    async def create(self, record: AnalysisRecord) -> AnalysisRecord:
        """Create a new analysis record.

        Args:
            record: Analysis record to insert.

        Returns:
            Created record with generated ID.
        """
        data = record.to_db_dict()
        result = self._table.insert(data).execute()

        if result.data:
            return AnalysisRecord.from_db_row(result.data[0])
        raise ValueError("Failed to create analysis record")

    async def update(self, analysis_id: UUID, record: AnalysisRecord) -> AnalysisRecord:
        """Update an existing analysis record by ID."""
        data = record.to_db_dict()
        data.pop("id", None)
        result = (
            self._table
            .update(data)
            .eq("id", str(analysis_id))
            .execute()
        )
        if result.data:
            return AnalysisRecord.from_db_row(result.data[0])
        return record

    async def get_by_id(self, analysis_id: UUID) -> AnalysisRecord | None:
        """Get analysis record by ID.

        Args:
            analysis_id: UUID of the analysis record.

        Returns:
            Analysis record if found, None otherwise.
        """
        result = (
            self._table
            .select("*")
            .eq("id", str(analysis_id))
            .execute()
        )

        if result.data:
            return AnalysisRecord.from_db_row(result.data[0])
        return None

    async def get_by_repo_url(self, repo_url: str) -> list[AnalysisRecord]:
        """Get all analyses for a repository.

        Args:
            repo_url: GitHub repository URL.

        Returns:
            List of analysis records, newest first.
        """
        result = (
            self._table
            .select("*")
            .eq("repo_url", repo_url)
            .order("created_at", desc=True)
            .execute()
        )

        return [AnalysisRecord.from_db_row(row) for row in result.data]

    async def get_by_user_id(self, user_id: UUID, limit: int = 50) -> list[AnalysisRecord]:
        """Get all analyses belonging to a specific user.

        Args:
            user_id: UUID of the authenticated user.
            limit: Maximum number of records to return.

        Returns:
            List of analysis records for the user, newest first.
        """
        result = (
            self._table
            .select("*")
            .eq("user_id", str(user_id))
            .order("created_at", desc=True)
            .limit(limit)
            .execute()
        )

        records = [AnalysisRecord.from_db_row(row) for row in result.data]
        return [r for r in records if r.status == "completed"]

    async def list_recent(self, limit: int = 20) -> list[AnalysisRecord]:
        """List recent analysis records.

        Args:
            limit: Maximum number of records to return.

        Returns:
            List of analysis records, newest first.
        """
        result = (
            self._table
            .select("*")
            .order("created_at", desc=True)
            .limit(limit)
            .execute()
        )

        records = [AnalysisRecord.from_db_row(row) for row in result.data]
        return [r for r in records if r.status == "completed"]

    async def count_recent_by_user(self, user_id: UUID, hours: int = 24) -> int:
        """Count quota-eligible analyses created by a user within ``hours`` hours."""
        cutoff = (datetime.now(UTC) - timedelta(hours=hours)).isoformat()
        result = (
            self._table
            .select("id, executive_summary")
            .eq("user_id", str(user_id))
            .gte("created_at", cutoff)
            .execute()
        )
        rows = result.data or []
        return sum(1 for row in rows if _extract_row_status(row) != "failed_provider")

    async def count_recent_global(self, hours: int = 24) -> int:
        """Count quota-eligible analyses across all users within ``hours`` hours."""
        cutoff = (datetime.now(UTC) - timedelta(hours=hours)).isoformat()
        result = (
            self._table
            .select("id, executive_summary")
            .gte("created_at", cutoff)
            .execute()
        )
        rows = result.data or []
        return sum(1 for row in rows if _extract_row_status(row) != "failed_provider")

    async def delete(self, analysis_id: UUID) -> bool:
        """Delete an analysis record.

        Args:
            analysis_id: UUID of the record to delete.

        Returns:
            True if deleted, False if not found.
        """
        result = (
            self._table
            .delete()
            .eq("id", str(analysis_id))
            .execute()
        )

        return len(result.data) > 0
