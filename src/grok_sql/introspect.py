"""Read-only schema introspection for SQLite and PostgreSQL.

Strictly inspects structural metadata (tables, views, columns, primary keys,
and foreign keys) and never queries user table rows.
"""

from __future__ import annotations

import contextlib
import re
import sqlite3
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from urllib.request import url2pathname

from grok_sql.models import (
    ColumnSchema,
    DatabaseSchema,
    Dialect,
    ForeignKeySchema,
    TableSchema,
)


class DatabaseConnectionError(RuntimeError):
    """Raised when the target database cannot be resolved or opened."""


def resolve_target(target: str) -> tuple[Dialect, str]:
    """Resolve a DB path, SQLite URI, or PostgreSQL DSN into (dialect, normalized_target).

    Raises DatabaseConnectionError if a SQLite database file does not exist.
    """
    stripped = target.strip()
    if not stripped:
        raise DatabaseConnectionError("Database target cannot be empty.")

    lowered = stripped.lower()
    if lowered.startswith(("postgresql://", "postgres://")):
        return "postgres", stripped

    if lowered.startswith("sqlite://"):
        if stripped in ("sqlite:///:memory:", "sqlite://:memory:"):
            raise DatabaseConnectionError(
                "In-memory SQLite URIs are unsupported via CLI path; pass a file path."
            )
        parsed = urlparse(stripped)
        raw_path = url2pathname(parsed.path or "")
        # Handle sqlite:///relative.db vs sqlite:///C:/abs.db on Windows
        if re.match(r"^/[A-Za-z]:", raw_path):
            raw_path = raw_path[1:]
        if parsed.netloc and not raw_path:
            raw_path = parsed.netloc
        path = Path(raw_path).expanduser().resolve()
    else:
        path = Path(stripped).expanduser().resolve()

    if not path.is_file():
        raise DatabaseConnectionError(f"SQLite database file not found: {path}")

    return "sqlite", str(path)


def _quote_sqlite_ident(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def sqlite_readonly_uri(db_path: str | Path) -> str:
    """Build a SQLite read-only file URI for an existing database path."""
    path = Path(db_path).resolve()
    if not path.is_file():
        raise DatabaseConnectionError(f"SQLite database file not found: {path}")
    return f"{path.as_uri()}?mode=ro"


def introspect_sqlite(db_path: str | Path) -> DatabaseSchema:
    """Introspect schema metadata from a local SQLite database without reading row data."""
    path = Path(db_path).resolve()
    uri = sqlite_readonly_uri(path)

    with contextlib.closing(sqlite3.connect(uri, uri=True)) as conn:
        conn.execute("PRAGMA query_only = ON")
        return introspect_sqlite_connection(conn, database_name=path.name)


def introspect_sqlite_connection(
    conn: sqlite3.Connection,
    database_name: str = "sqlite",
) -> DatabaseSchema:
    """Introspect schema metadata from an open SQLite connection (metadata queries only)."""
    cur = conn.cursor()
    cur.execute(
        "SELECT name, type FROM sqlite_master "
        "WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite_%' "
        "ORDER BY CASE WHEN type = 'table' THEN 0 ELSE 1 END, name"
    )
    objects: list[tuple[str, str]] = cur.fetchall()

    # Collect PK columns first so implicit FK targets can be resolved cleanly.
    raw_columns: dict[str, list[tuple[int, str, str, int, Any, int]]] = {}
    pk_lookup: dict[str, list[str]] = {}
    for obj_name, _obj_type in objects:
        quoted = _quote_sqlite_ident(obj_name)
        cur.execute(f"PRAGMA table_info({quoted})")
        rows = cur.fetchall()
        raw_columns[obj_name] = rows
        pk_rows = sorted((r for r in rows if r[5]), key=lambda r: int(r[5]))
        pk_lookup[obj_name] = [str(r[1]) for r in pk_rows]

    tables: list[TableSchema] = []
    for obj_name, obj_type in objects:
        quoted = _quote_sqlite_ident(obj_name)
        cols = [
            ColumnSchema(
                name=str(row[1]),
                data_type=str(row[2] or "ANY"),
                nullable=not bool(row[3]) and not bool(row[5]),
                primary_key=bool(row[5]),
            )
            for row in raw_columns[obj_name]
        ]

        fks: list[ForeignKeySchema] = []
        if obj_type == "table":
            cur.execute(f"PRAGMA foreign_key_list({quoted})")
            for fk_row in cur.fetchall():
                ref_table = str(fk_row[2])
                from_col = str(fk_row[3])
                to_col = fk_row[4]
                if to_col is None:
                    ref_pks = pk_lookup.get(ref_table, [])
                    seq = int(fk_row[1]) if fk_row[1] is not None else 0
                    to_col = ref_pks[seq] if seq < len(ref_pks) else "id"
                fks.append(
                    ForeignKeySchema(
                        column=from_col,
                        ref_table=ref_table,
                        ref_column=str(to_col),
                    )
                )

        tables.append(
            TableSchema(
                name=obj_name,
                columns=cols,
                foreign_keys=fks,
                table_type="view" if obj_type == "view" else "table",
            )
        )

    return DatabaseSchema(
        dialect="sqlite",
        database_name=database_name,
        tables=tables,
    )


def _postgres_db_name_from_dsn(dsn: str) -> str:
    parsed = urlparse(dsn)
    name = (parsed.path or "").lstrip("/")
    return name or (parsed.hostname or "postgres")


def introspect_postgres(dsn: str, connect_timeout: int = 10) -> DatabaseSchema:
    """Introspect schema metadata from PostgreSQL via system catalogs only."""
    try:
        import psycopg
    except ImportError as exc:  # pragma: no cover - psycopg is in core dependencies
        raise DatabaseConnectionError(
            "psycopg is required for PostgreSQL support."
        ) from exc

    try:
        with psycopg.connect(dsn, connect_timeout=connect_timeout) as conn:
            if hasattr(conn, "set_read_only"):
                try:
                    conn.set_read_only(True)
                except Exception:
                    pass
            return introspect_postgres_connection(
                conn, database_name=_postgres_db_name_from_dsn(dsn)
            )
    except DatabaseConnectionError:
        raise
    except Exception as exc:
        raise DatabaseConnectionError(f"Failed to connect to PostgreSQL: {exc}") from exc


def introspect_postgres_connection(
    conn: Any,
    database_name: str = "postgres",
) -> DatabaseSchema:
    """Introspect PostgreSQL schema metadata from an open psycopg-compatible connection."""
    with conn.cursor() as cur:
        cur.execute("SET TRANSACTION READ ONLY")

        cur.execute(
            """
            SELECT table_schema, table_name, table_type
            FROM information_schema.tables
            WHERE table_schema NOT IN ('pg_catalog', 'information_schema')
              AND table_type IN ('BASE TABLE', 'VIEW')
            ORDER BY table_schema, table_type, table_name
            """
        )
        table_rows = cur.fetchall()

        cur.execute(
            """
            SELECT
                table_schema,
                table_name,
                column_name,
                CASE
                    WHEN data_type = 'USER-DEFINED' THEN udt_name
                    WHEN data_type = 'ARRAY' THEN udt_name
                    ELSE data_type
                END AS resolved_type,
                is_nullable
            FROM information_schema.columns
            WHERE table_schema NOT IN ('pg_catalog', 'information_schema')
            ORDER BY table_schema, table_name, ordinal_position
            """
        )
        col_rows = cur.fetchall()

        cur.execute(
            """
            SELECT
                ns.nspname AS table_schema,
                cls.relname AS table_name,
                con.contype AS constraint_type,
                src_att.attname AS column_name,
                ref_ns.nspname AS ref_schema,
                ref_cls.relname AS ref_table,
                ref_att.attname AS ref_column
            FROM pg_catalog.pg_constraint con
            JOIN pg_catalog.pg_class cls ON cls.oid = con.conrelid
            JOIN pg_catalog.pg_namespace ns ON ns.oid = cls.relnamespace
            CROSS JOIN LATERAL unnest(con.conkey) WITH ORDINALITY AS ord(attnum, pos)
            JOIN pg_catalog.pg_attribute src_att
                ON src_att.attrelid = con.conrelid AND src_att.attnum = ord.attnum
            LEFT JOIN pg_catalog.pg_class ref_cls ON ref_cls.oid = con.confrelid
            LEFT JOIN pg_catalog.pg_namespace ref_ns ON ref_ns.oid = ref_cls.relnamespace
            LEFT JOIN LATERAL (
                SELECT con.confkey[ord.pos] AS ref_attnum
            ) ref_ord ON con.contype = 'f'
            LEFT JOIN pg_catalog.pg_attribute ref_att
                ON ref_att.attrelid = con.confrelid AND ref_att.attnum = ref_ord.ref_attnum
            WHERE con.contype IN ('p', 'f')
              AND ns.nspname NOT IN ('pg_catalog', 'information_schema')
            ORDER BY ns.nspname, cls.relname, con.conname, ord.pos
            """
        )
        constraint_rows = cur.fetchall()

    pk_cols_by_table: dict[tuple[str, str], set[str]] = {}
    fks_by_table: dict[tuple[str, str], list[ForeignKeySchema]] = {}
    for row in constraint_rows:
        t_schema, t_name, c_type, col_name, ref_schema, ref_table, ref_col = row
        key = (str(t_schema), str(t_name))
        if isinstance(c_type, bytes):
            c_type = c_type.decode("ascii", errors="ignore")
        if c_type == "p":
            pk_cols_by_table.setdefault(key, set()).add(str(col_name))
        elif c_type == "f" and ref_table and ref_col:
            fks_by_table.setdefault(key, []).append(
                ForeignKeySchema(
                    column=str(col_name),
                    ref_table=str(ref_table),
                    ref_column=str(ref_col),
                    ref_schema=str(ref_schema) if ref_schema else None,
                )
            )

    cols_by_table: dict[tuple[str, str], list[ColumnSchema]] = {}
    for t_schema, t_name, col_name, data_type, is_nullable in col_rows:
        key = (str(t_schema), str(t_name))
        is_pk = str(col_name) in pk_cols_by_table.get(key, set())
        nullable = str(is_nullable).upper() == "YES" and not is_pk
        cols_by_table.setdefault(key, []).append(
            ColumnSchema(
                name=str(col_name),
                data_type=str(data_type),
                nullable=nullable,
                primary_key=is_pk,
            )
        )

    tables: list[TableSchema] = []
    for t_schema, t_name, t_type in table_rows:
        key = (str(t_schema), str(t_name))
        tables.append(
            TableSchema(
                name=str(t_name),
                schema_name=str(t_schema),
                table_type="view" if str(t_type).upper() == "VIEW" else "table",
                columns=cols_by_table.get(key, []),
                foreign_keys=fks_by_table.get(key, []),
            )
        )

    return DatabaseSchema(
        dialect="postgres",
        database_name=database_name,
        tables=tables,
    )


def introspect_database(target: str) -> DatabaseSchema:
    """Resolve and introspect either a SQLite file or PostgreSQL DSN."""
    dialect, resolved = resolve_target(target)
    if dialect == "sqlite":
        return introspect_sqlite(resolved)
    return introspect_postgres(resolved)
