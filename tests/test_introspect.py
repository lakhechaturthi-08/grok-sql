"""Tests for SQLite and PostgreSQL schema-only introspection and privacy guarantees."""

from __future__ import annotations

import contextlib
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from fixtures.build_fixtures import create_chinook_db, create_northwind_db
from grok_sql.introspect import (
    DatabaseConnectionError,
    introspect_database,
    introspect_postgres_connection,
    resolve_target,
)
from grok_sql.llm import build_messages


class TestSQLiteIntrospection:
    def test_introspect_chinook_schema_and_foreign_keys(self, tmp_path: Path) -> None:
        db_path = create_chinook_db(tmp_path / "chinook.sqlite")
        schema = introspect_database(str(db_path))

        assert schema.dialect == "sqlite"
        names = set(schema.table_names())
        assert {
            "Artist",
            "Album",
            "Track",
            "Genre",
            "MediaType",
            "Customer",
            "Employee",
            "Invoice",
            "InvoiceLine",
            "Playlist",
            "PlaylistTrack",
        }.issubset(names)

        album = next(t for t in schema.tables if t.name == "Album")
        assert any(c.name == "AlbumId" and c.primary_key for c in album.columns)
        assert any(
            fk.column == "ArtistId" and fk.ref_table == "Artist" and fk.ref_column == "ArtistId"
            for fk in album.foreign_keys
        )

        playlist_track = next(t for t in schema.tables if t.name == "PlaylistTrack")
        pk_cols = [c.name for c in playlist_track.columns if c.primary_key]
        assert pk_cols == ["PlaylistId", "TrackId"]
        assert "PRIMARY KEY" in playlist_track.to_ddl()

    def test_introspect_northwind_with_quoted_table_and_view(self, tmp_path: Path) -> None:
        db_path = create_northwind_db(tmp_path / "northwind.sqlite")
        schema = introspect_database(str(db_path))

        assert schema.dialect == "sqlite"
        names = set(schema.table_names())
        assert "Order Details" in names
        assert "ProductSalesSummary" in names

        order_details = next(t for t in schema.tables if t.name == "Order Details")
        assert order_details.table_type == "table"
        assert '"Order Details"' in order_details.to_ddl()

        view = next(t for t in schema.tables if t.name == "ProductSalesSummary")
        assert view.table_type == "view"
        assert "CREATE VIEW" in view.to_ddl()

    def test_never_sends_row_data_in_schema_or_llm_messages(self, tmp_path: Path) -> None:
        db_path = tmp_path / "canary.sqlite"
        canary_secrets = [
            "CANARY_SECRET_TOKEN_987654",
            "alice.private.ssn.000-11-2222@example.com",
            "CONFIDENTIAL_SALARY_999999",
        ]
        with contextlib.closing(sqlite3.connect(db_path)) as conn:
            conn.execute(
                "CREATE TABLE SecretEmployees ("
                "id INTEGER PRIMARY KEY, "
                "email TEXT NOT NULL, "
                "note TEXT)"
            )
            conn.execute(
                "INSERT INTO SecretEmployees (id, email, note) VALUES (1, ?, ?)",
                (canary_secrets[1], f"{canary_secrets[0]} {canary_secrets[2]}"),
            )
            conn.commit()

        schema = introspect_database(str(db_path))
        ddl = schema.to_ddl()
        messages = build_messages(schema, "How many employees are there?")
        serialized_payload = str(messages)

        assert "SecretEmployees" in ddl
        assert "email" in ddl
        for secret in canary_secrets:
            assert secret not in ddl
            assert secret not in serialized_payload

    def test_missing_sqlite_file_raises_without_creating_file(self, tmp_path: Path) -> None:
        missing = tmp_path / "does_not_exist.sqlite"
        with pytest.raises(DatabaseConnectionError, match="not found"):
            resolve_target(str(missing))
        assert not missing.exists()

    def test_repo_bundled_sqlite_fixtures_are_valid(self) -> None:
        repo_root = Path(__file__).resolve().parent.parent
        chinook_file = repo_root / "fixtures" / "chinook.sqlite"
        northwind_file = repo_root / "fixtures" / "northwind.sqlite"
        assert chinook_file.is_file()
        assert northwind_file.is_file()

        chinook_schema = introspect_database(str(chinook_file))
        northwind_schema = introspect_database(str(northwind_file))
        assert "Track" in chinook_schema.table_names()
        assert "Order Details" in northwind_schema.table_names()


class _FakePgCursor:
    def __init__(self, responses: list[list[tuple[Any, ...]]]) -> None:
        self.responses = list(responses)
        self.executed: list[str] = []
        self._current: list[tuple[Any, ...]] = []

    def __enter__(self) -> _FakePgCursor:
        return self

    def __exit__(self, *args: Any) -> None:
        return None

    def execute(self, sql: str, params: Any = None) -> None:
        self.executed.append(sql)
        if "SET TRANSACTION" in sql.upper():
            self._current = []
        elif self.responses:
            self._current = self.responses.pop(0)
        else:
            self._current = []

    def fetchall(self) -> list[tuple[Any, ...]]:
        return self._current


class _FakePgConn:
    def __init__(self, cursor: _FakePgCursor) -> None:
        self._cursor = cursor

    def cursor(self) -> _FakePgCursor:
        return self._cursor


class TestPostgresIntrospection:
    def test_introspect_postgres_metadata_only(self) -> None:
        table_rows = [
            ("public", "artists", "BASE TABLE"),
            ("public", "albums", "BASE TABLE"),
            ("analytics", "album_counts", "VIEW"),
        ]
        col_rows = [
            ("public", "artists", "id", "integer", "NO"),
            ("public", "artists", "name", "character varying", "NO"),
            ("public", "albums", "id", "integer", "NO"),
            ("public", "albums", "title", "text", "NO"),
            ("public", "albums", "artist_id", "integer", "NO"),
            ("analytics", "album_counts", "artist_name", "text", "YES"),
            ("analytics", "album_counts", "total_albums", "bigint", "YES"),
        ]
        constraint_rows = [
            ("public", "artists", "p", "id", None, None, None),
            ("public", "albums", "p", "id", None, None, None),
            ("public", "albums", "f", "artist_id", "public", "artists", "id"),
        ]

        cur = _FakePgCursor([table_rows, col_rows, constraint_rows])
        conn = _FakePgConn(cur)
        schema = introspect_postgres_connection(conn, database_name="musicdb")

        assert schema.dialect == "postgres"
        assert schema.database_name == "musicdb"
        assert schema.table_names() == ["artists", "albums", "album_counts"]
        assert any("SET TRANSACTION READ ONLY" in q for q in cur.executed)
        assert all("SELECT *" not in q for q in cur.executed)

        ddl = schema.to_ddl()
        assert 'CREATE TABLE "albums"' in ddl
        assert 'FOREIGN KEY ("artist_id") REFERENCES "artists" ("id")' in ddl
        assert 'CREATE VIEW "analytics"."album_counts"' in ddl
