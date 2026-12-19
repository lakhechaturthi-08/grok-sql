"""Tests for xAI OpenAI-compatible client integration and read-only execution."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx2
from openai import BadRequestError
import pytest

from fixtures.build_fixtures import create_chinook_db, create_northwind_db
from grok_sql.executor import (
    _sqlite_read_only_authorizer,
    execute_postgres_connection,
    execute_query,
)
from grok_sql.guard import UnsafeSQLError
from grok_sql.introspect import introspect_database
from grok_sql.llm import QueryGenerationError, generate_select_query


class _FakeCompletions:
    def __init__(self, contents: list[str], fail_json_schema_once: bool = False) -> None:
        self._contents = list(contents)
        self.fail_json_schema_once = fail_json_schema_once
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if (
            self.fail_json_schema_once
            and kwargs.get("response_format", {}).get("type") == "json_schema"
        ):
            self.fail_json_schema_once = False
            req = httpx2.Request("POST", "https://api.x.ai/v1/chat/completions")
            resp = httpx2.Response(400, request=req, json={"error": {"message": "json_schema unsupported"}})
            raise BadRequestError("json_schema unsupported in response_format", response=resp, body=None)

        content = self._contents.pop(0)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=content))]
        )


class _FakeOpenAIClient:
    def __init__(self, contents: list[str], fail_json_schema_once: bool = False) -> None:
        self.completions = _FakeCompletions(contents, fail_json_schema_once=fail_json_schema_once)
        self.chat = SimpleNamespace(completions=self.completions)


class TestXaiClient:
    def test_generates_parameterized_sql_without_row_data(self, tmp_path: Path) -> None:
        db_path = create_chinook_db(tmp_path / "chinook.sqlite")
        schema = introspect_database(str(db_path))

        payload = (
            '{"sql": "SELECT t.Name, t.UnitPrice FROM Track t '
            'JOIN Album al ON al.AlbumId = t.AlbumId '
            'JOIN Artist ar ON ar.ArtistId = al.ArtistId '
            'WHERE ar.Name = :artist_name ORDER BY t.TrackId LIMIT :limit", '
            '"params": [{"name": "artist_name", "value": "AC/DC"}, {"name": "limit", "value": 10}], '
            '"explanation": "Lists tracks by the requested artist."}'
        )
        fake_client = _FakeOpenAIClient([payload])
        generated = generate_select_query(
            schema,
            "Show up to 10 tracks by AC/DC",
            model="grok-4.3",
            client=fake_client,
        )

        assert generated.params == {"artist_name": "AC/DC", "limit": 10}
        assert ":artist_name" in generated.sql
        assert len(fake_client.completions.calls) == 1

        sent_messages = str(fake_client.completions.calls[0]["messages"])
        # Row values like track names or customer emails must never be sent to xAI.
        assert "Whole Lotta Rosie" not in sent_messages
        assert "leonekohler@surfeu.de" not in sent_messages

    def test_falls_back_to_json_object_when_json_schema_rejected(self, tmp_path: Path) -> None:
        db_path = create_chinook_db(tmp_path / "chinook.sqlite")
        schema = introspect_database(str(db_path))

        payload = '```json\n{"sql": "SELECT COUNT(*) AS n FROM Artist", "params": [], "explanation": "Count artists."}\n```'
        fake_client = _FakeOpenAIClient([payload], fail_json_schema_once=True)

        generated = generate_select_query(schema, "Count artists", client=fake_client)
        assert generated.sql == "SELECT COUNT(*) AS n FROM Artist"
        assert len(fake_client.completions.calls) == 2
        assert fake_client.completions.calls[0]["response_format"]["type"] == "json_schema"
        assert fake_client.completions.calls[1]["response_format"]["type"] == "json_object"

    def test_empty_sql_raises_generation_error(self, tmp_path: Path) -> None:
        db_path = create_chinook_db(tmp_path / "chinook.sqlite")
        schema = introspect_database(str(db_path))

        payload = '{"sql": "", "params": [], "explanation": "Write operations are blocked."}'
        fake_client = _FakeOpenAIClient([payload])

        with pytest.raises(QueryGenerationError, match="Write operations are blocked"):
            generate_select_query(schema, "Delete all artists", client=fake_client)


class TestReadOnlyExecution:
    def test_chinook_parameterized_join_and_recursive_cte(self, tmp_path: Path) -> None:
        db_path = create_chinook_db(tmp_path / "chinook.sqlite")

        res = execute_query(
            str(db_path),
            "SELECT ar.Name AS Artist, COUNT(t.TrackId) AS TrackCount "
            "FROM Artist ar "
            "JOIN Album al ON al.ArtistId = ar.ArtistId "
            "JOIN Track t ON t.AlbumId = al.AlbumId "
            "WHERE ar.Name = :artist "
            "GROUP BY ar.Name",
            {"artist": "AC/DC"},
        )
        assert res.columns == ["Artist", "TrackCount"]
        assert res.rows == [("AC/DC", 4)]
        assert not res.truncated

        # Recursive CTE over Employee.ReportsTo hierarchy
        org_res = execute_query(
            str(db_path),
            "WITH RECURSIVE Org AS ("
            "  SELECT EmployeeId, FirstName, LastName, 0 AS depth FROM Employee WHERE ReportsTo IS NULL "
            "  UNION ALL "
            "  SELECT e.EmployeeId, e.FirstName, e.LastName, o.depth + 1 "
            "  FROM Employee e JOIN Org o ON e.ReportsTo = o.EmployeeId"
            ") "
            "SELECT FirstName, depth FROM Org ORDER BY depth, EmployeeId",
            {},
        )
        assert org_res.row_count == 5
        assert org_res.rows[0] == ("Andrew", 0)

    def test_northwind_quoted_order_details_and_truncation(self, tmp_path: Path) -> None:
        db_path = create_northwind_db(tmp_path / "northwind.sqlite")
        res = execute_query(
            str(db_path),
            'SELECT od.OrderID, p.ProductName, od.Quantity '
            'FROM "Order Details" od '
            'JOIN Products p ON p.ProductID = od.ProductID '
            'WHERE od.Quantity >= :min_qty '
            'ORDER BY od.Quantity DESC',
            {"min_qty": 10},
            max_rows=3,
        )
        assert res.row_count == 3
        assert res.truncated is True

    def test_sqlite_authorizer_denies_write_actions_even_at_engine_layer(self) -> None:
        assert _sqlite_read_only_authorizer(sqlite3.SQLITE_SELECT, None, None, None, None) == sqlite3.SQLITE_OK
        assert _sqlite_read_only_authorizer(sqlite3.SQLITE_DELETE, "Artist", None, "main", None) == sqlite3.SQLITE_DENY
        assert _sqlite_read_only_authorizer(sqlite3.SQLITE_INSERT, "Artist", None, "main", None) == sqlite3.SQLITE_DENY
        assert _sqlite_read_only_authorizer(sqlite3.SQLITE_UPDATE, "Artist", "Name", "main", None) == sqlite3.SQLITE_DENY
        assert _sqlite_read_only_authorizer(sqlite3.SQLITE_DROP_TABLE, "Artist", None, "main", None) == sqlite3.SQLITE_DENY
        assert _sqlite_read_only_authorizer(sqlite3.SQLITE_PRAGMA, "query_only", "OFF", None, None) == sqlite3.SQLITE_DENY
        assert (
            _sqlite_read_only_authorizer(sqlite3.SQLITE_FUNCTION, None, "load_extension", None, None)
            == sqlite3.SQLITE_DENY
        )

    def test_execute_query_blocks_drop_before_touching_db(self, tmp_path: Path) -> None:
        db_path = create_chinook_db(tmp_path / "chinook.sqlite")
        with pytest.raises(UnsafeSQLError):
            execute_query(str(db_path), "DROP TABLE Artist", {})

    def test_postgres_execution_sets_readonly_transaction_and_rewrites_params(self) -> None:
        recorded_sql: list[tuple[str, Any]] = []

        class _Tx:
            def __enter__(self) -> None:
                return None

            def __exit__(self, *args: Any) -> None:
                return None

        class _Cur:
            description = [("id",), ("name",)]

            def __enter__(self) -> _Cur:
                return self

            def __exit__(self, *args: Any) -> None:
                return None

            def execute(self, sql: str, params: Any = None) -> None:
                recorded_sql.append((sql, params))

            def fetchmany(self, n: int) -> list[tuple[Any, ...]]:
                return [(1, "AC/DC")]

        class _Conn:
            def transaction(self) -> _Tx:
                return _Tx()

            def cursor(self) -> _Cur:
                return _Cur()

        result = execute_postgres_connection(
            _Conn(),
            "SELECT id, name FROM artists WHERE name = :artist_name",
            {"artist_name": "AC/DC"},
            timeout_seconds=12.5,
        )
        assert result.rows == [(1, "AC/DC")]
        assert recorded_sql[0][0] == "SET LOCAL TRANSACTION READ ONLY"
        assert recorded_sql[1][0] == "SET LOCAL statement_timeout = 12500"
        assert recorded_sql[2][0] == "SELECT id, name FROM artists WHERE name = %(artist_name)s"
        assert recorded_sql[2][1] == {"artist_name": "AC/DC"}
