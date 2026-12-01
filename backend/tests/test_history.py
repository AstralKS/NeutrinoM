"""Regression tests for AnalysisRepository pending -> completed lifecycle and history filtering."""

from copy import deepcopy
from unittest.mock import MagicMock
from uuid import UUID, uuid4

from advisor.database.models import AnalysisRecord, TechStackInfo
from advisor.database.repository import AnalysisRepository


class _InMemoryTable:
    """Minimal in-memory Supabase table stub simulating insert/update/select."""

    def __init__(self) -> None:
        self.rows: list[dict] = []
        self._op: str | None = None
        self._payload: dict | None = None
        self._filters: list[tuple[str, str]] = []

    def insert(self, data: dict):
        self._op = "insert"
        self._payload = deepcopy(data)
        return self

    def update(self, data: dict):
        self._op = "update"
        self._payload = deepcopy(data)
        return self

    def select(self, *_args, **_kwargs):
        self._op = "select"
        self._filters = []
        return self

    def eq(self, col: str, val: str):
        self._filters.append((col, val))
        return self

    def order(self, *_args, **_kwargs):
        return self

    def limit(self, *_args, **_kwargs):
        return self

    def execute(self):
        resp = MagicMock()
        if self._op == "insert":
            row = deepcopy(self._payload)
            row.setdefault("id", str(uuid4()))
            self.rows.append(row)
            resp.data = [deepcopy(row)]
            return resp

        if self._op == "update":
            updated = []
            for row in self.rows:
                if all(str(row.get(col)) == str(val) for col, val in self._filters):
                    row.update(deepcopy(self._payload))
                    updated.append(deepcopy(row))
            resp.data = updated
            return resp

        if self._op == "select":
            matched = [
                deepcopy(row)
                for row in self.rows
                if all(str(row.get(col)) == str(val) for col, val in self._filters)
            ]
            resp.data = matched
            return resp

        resp.data = []
        return resp


def _make_repo() -> tuple[AnalysisRepository, _InMemoryTable]:
    table = _InMemoryTable()
    client = MagicMock()
    client.table.return_value = table
    return AnalysisRepository(client), table


class TestHistoryLifecycle:
    """Verify pending -> update(completed) -> get_by_user_id and legacy rows."""

    async def test_pending_completed_via_update_appears_in_user_history(self):
        repo, table = _make_repo()
        uid = UUID("00000000-0000-0000-0000-000000000001")

        pending = AnalysisRecord(
            user_id=uid,
            repo_url="https://github.com/example/repo",
            repo_name="example/repo",
            model_used="pending",
            tech_stack=TechStackInfo(),
            technical_summary="",
            executive_summary="",
            status="pending",
        )
        created = await repo.create(pending)
        assert created.id is not None
        assert created.status == "pending"

        # Pending row must NOT appear in history yet
        assert await repo.get_by_user_id(uid) == []

        # Complete via update()
        completed = AnalysisRecord(
            id=created.id,
            user_id=uid,
            repo_url="https://github.com/example/repo",
            repo_name="example/repo",
            model_used="openrouter/free",
            tech_stack=TechStackInfo(languages=["Python"]),
            technical_summary="Technical report body",
            executive_summary="Executive report body",
            status="completed",
        )
        updated = await repo.update(created.id, completed)
        assert updated.status == "completed"

        # Verify raw DB row stores status="completed" inside __META__
        assert len(table.rows) == 1
        assert '"status": "completed"' in table.rows[0]["executive_summary"]

        # get_by_user_id must now return the completed record
        history = await repo.get_by_user_id(uid)
        assert len(history) == 1
        assert history[0].id == created.id
        assert history[0].status == "completed"
        assert history[0].technical_summary == "Technical report body"

    async def test_legacy_row_without_status_appears_in_history(self):
        repo, table = _make_repo()
        uid = UUID("00000000-0000-0000-0000-000000000002")

        # Simulate legacy row with no status key in __META__ and no status column
        table.rows.append(
            {
                "id": str(uuid4()),
                "user_id": str(uid),
                "repo_url": "https://github.com/legacy/repo",
                "repo_name": "legacy/repo",
                "model_used": "gpt-4o-mini",
                "tech_stack": {"languages": ["TypeScript"]},
                "technical_summary": "Legacy tech",
                "executive_summary": 'Legacy exec\n\n<!-- __META__:{"executive_stats": null} -->',
            }
        )

        history = await repo.get_by_user_id(uid)
        assert len(history) == 1
        assert history[0].status == "completed"
        assert history[0].repo_name == "legacy/repo"
