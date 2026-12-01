"""Repository pattern for analysis CRUD operations."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from supabase import Client

from advisor.database.models import AnalysisRecord

TABLE_NAME = "analysis_records"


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
        """Count analyses created by a user within the last ``hours`` hours."""
        cutoff = (datetime.now(UTC) - timedelta(hours=hours)).isoformat()
        result = (
            self._table
            .select("id", count="exact")
            .eq("user_id", str(user_id))
            .gte("created_at", cutoff)
            .execute()
        )
        return result.count if result.count is not None else len(result.data or [])

    async def count_recent_global(self, hours: int = 24) -> int:
        """Count total analyses created across all users within the last ``hours`` hours."""
        cutoff = (datetime.now(UTC) - timedelta(hours=hours)).isoformat()
        result = (
            self._table
            .select("id", count="exact")
            .gte("created_at", cutoff)
            .execute()
        )
        return result.count if result.count is not None else len(result.data or [])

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
