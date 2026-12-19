"""Read-only database query execution for SQLite and PostgreSQL."""

from __future__ import annotations

import contextlib
import sqlite3
import time
from typing import Any

from grok_sql.guard import rewrite_placeholders_for_postgres, validate_read_only_sql
from grok_sql.introspect import (
    DatabaseConnectionError,
    resolve_target,
    sqlite_readonly_uri,
)
from grok_sql.models import QueryResult

_SQLITE_ALLOWED_ACTIONS: set[int] = {
    sqlite3.SQLITE_SELECT,
    sqlite3.SQLITE_READ,
    sqlite3.SQLITE_FUNCTION,
}
if hasattr(sqlite3, "SQLITE_RECURSIVE"):
    _SQLITE_ALLOWED_ACTIONS.add(sqlite3.SQLITE_RECURSIVE)

_SQLITE_BLOCKED_FUNCTIONS = frozenset(
    {
        "load_extension",
        "fts3_tokenizer",
        "edit",
        "writefile",
        "readfile",
    }
)


class QueryExecutionError(RuntimeError):
    """Raised when a validated read-only SQL query fails at execution time."""


def _fetch_rows(cur: Any, max_rows: int) -> tuple[list[tuple[Any, ...]], bool]:
    if max_rows > 0:
        fetched = cur.fetchmany(max_rows + 1)
        truncated = len(fetched) > max_rows
        return [tuple(r) for r in fetched[:max_rows]], truncated
    return [tuple(r) for r in cur.fetchall()], False


def _sqlite_read_only_authorizer(
    action: int,
    arg1: str | None,
    arg2: str | None,
    db_name: str | None,
    trigger_name: str | None,
) -> int:
    """SQLite engine-level authorizer allowing strictly read-only SELECT actions."""
    if action == sqlite3.SQLITE_FUNCTION and arg2 and arg2.lower() in _SQLITE_BLOCKED_FUNCTIONS:
        return sqlite3.SQLITE_DENY
    if action in _SQLITE_ALLOWED_ACTIONS:
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def execute_sqlite_query(
    db_path: str,
    sql: str,
    params: dict[str, Any] | None = None,
    *,
    max_rows: int = 100,
    timeout_seconds: float = 30.0,
) -> QueryResult:
    """Validate and execute a parameterized read-only SELECT query on SQLite."""
    normalized_params = {k.lstrip(":"): v for k, v in (params or {}).items()}
    guard = validate_read_only_sql(sql, dialect="sqlite", params=normalized_params)

    uri = sqlite_readonly_uri(db_path)
    start = time.perf_counter()
    deadline = start + max(0.1, timeout_seconds)

    with contextlib.closing(sqlite3.connect(uri, uri=True, timeout=timeout_seconds)) as conn:
        conn.execute("PRAGMA query_only = ON")
        conn.set_authorizer(_sqlite_read_only_authorizer)
        conn.set_progress_handler(
            lambda: 1 if time.perf_counter() > deadline else 0,
            10_000,
        )

        cur = conn.cursor()
        try:
            cur.execute(guard.sql, normalized_params)
        except sqlite3.Error as exc:
            raise QueryExecutionError(f"SQLite query execution failed: {exc}") from exc
        columns = [desc[0] for desc in (cur.description or [])]
        rows, truncated = _fetch_rows(cur, max_rows)

    elapsed_ms = (time.perf_counter() - start) * 1000.0
    return QueryResult(
        columns=columns,
        rows=rows,
        row_count=len(rows),
        truncated=truncated,
        sql=guard.sql,
        params=normalized_params,
        elapsed_ms=elapsed_ms,
        dialect="sqlite",
    )


def execute_postgres_connection(
    conn: Any,
    sql: str,
    params: dict[str, Any] | None = None,
    *,
    max_rows: int = 100,
    timeout_seconds: float = 30.0,
) -> QueryResult:
    """Validate and execute a parameterized read-only SELECT query on an open psycopg connection."""
    normalized_params = {k.lstrip(":"): v for k, v in (params or {}).items()}
    guard = validate_read_only_sql(sql, dialect="postgres", params=normalized_params)
    pg_sql = rewrite_placeholders_for_postgres(guard.sql, set(guard.placeholders))

    start = time.perf_counter()
    timeout_ms = max(1, int(timeout_seconds * 1000))

    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute("SET LOCAL TRANSACTION READ ONLY")
            cur.execute(f"SET LOCAL statement_timeout = {timeout_ms}")
            cur.execute(pg_sql, normalized_params)
            columns = [desc[0] for desc in (cur.description or [])]
            rows, truncated = _fetch_rows(cur, max_rows)

    elapsed_ms = (time.perf_counter() - start) * 1000.0
    return QueryResult(
        columns=columns,
        rows=rows,
        row_count=len(rows),
        truncated=truncated,
        sql=guard.sql,
        params=normalized_params,
        elapsed_ms=elapsed_ms,
        dialect="postgres",
    )


def execute_postgres_query(
    dsn: str,
    sql: str,
    params: dict[str, Any] | None = None,
    *,
    max_rows: int = 100,
    timeout_seconds: float = 30.0,
) -> QueryResult:
    """Connect to PostgreSQL in read-only mode and execute a guarded parameterized SELECT."""
    # Validate AST/regex BEFORE attempting any network/database connection.
    normalized_params = {k.lstrip(":"): v for k, v in (params or {}).items()}
    validate_read_only_sql(sql, dialect="postgres", params=normalized_params)

    try:
        import psycopg
    except ImportError as exc:  # pragma: no cover
        raise DatabaseConnectionError("psycopg is required for PostgreSQL support.") from exc

    try:
        with psycopg.connect(dsn, connect_timeout=10) as conn:
            if hasattr(conn, "set_read_only"):
                try:
                    conn.set_read_only(True)
                except Exception:
                    pass
            return execute_postgres_connection(
                conn,
                sql,
                normalized_params,
                max_rows=max_rows,
                timeout_seconds=timeout_seconds,
            )
    except DatabaseConnectionError:
        raise
    except Exception as exc:
        raise DatabaseConnectionError(f"PostgreSQL query execution failed: {exc}") from exc


def execute_query(
    target: str,
    sql: str,
    params: dict[str, Any] | None = None,
    *,
    max_rows: int = 100,
    timeout_seconds: float = 30.0,
) -> QueryResult:
    """Resolve target database and execute a guarded read-only SELECT query."""
    dialect, resolved = resolve_target(target)
    if dialect == "sqlite":
        return execute_sqlite_query(
            resolved,
            sql,
            params,
            max_rows=max_rows,
            timeout_seconds=timeout_seconds,
        )
    return execute_postgres_query(
        resolved,
        sql,
        params,
        max_rows=max_rows,
        timeout_seconds=timeout_seconds,
    )
