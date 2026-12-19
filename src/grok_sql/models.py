"""Core data models for schema introspection, SQL generation, safety validation, and execution."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

Dialect = Literal["sqlite", "postgres"]


def _quote_ident(name: str) -> str:
    """Safely double-quote a SQL identifier."""
    escaped = name.replace('"', '""')
    return f'"{escaped}"'


@dataclass(frozen=True)
class ColumnSchema:
    """Metadata for a single column (strictly structural, never row data)."""

    name: str
    data_type: str
    nullable: bool = True
    primary_key: bool = False


@dataclass(frozen=True)
class ForeignKeySchema:
    """Metadata for a foreign key relationship."""

    column: str
    ref_table: str
    ref_column: str
    ref_schema: str | None = None


@dataclass(frozen=True)
class TableSchema:
    """Metadata for a single database table or view."""

    name: str
    columns: list[ColumnSchema]
    foreign_keys: list[ForeignKeySchema] = field(default_factory=list)
    schema_name: str | None = None
    table_type: Literal["table", "view"] = "table"

    @property
    def qualified_name(self) -> str:
        """Return schema-qualified name when schema_name is present and non-default."""
        if self.schema_name and self.schema_name != "public":
            return f"{_quote_ident(self.schema_name)}.{_quote_ident(self.name)}"
        return _quote_ident(self.name)

    def to_ddl(self) -> str:
        """Render clean DDL containing strictly schema metadata (zero row values)."""
        kind = "VIEW" if self.table_type == "view" else "TABLE"
        lines: list[str] = []
        pk_cols = [col.name for col in self.columns if col.primary_key]

        for col in self.columns:
            parts = [f"  {_quote_ident(col.name)}", col.data_type or "TEXT"]
            if not col.nullable and not col.primary_key:
                parts.append("NOT NULL")
            if col.primary_key and len(pk_cols) == 1:
                parts.append("PRIMARY KEY")
            lines.append(" ".join(parts))

        if len(pk_cols) > 1:
            joined_pk = ", ".join(_quote_ident(c) for c in pk_cols)
            lines.append(f"  PRIMARY KEY ({joined_pk})")

        for fk in self.foreign_keys:
            ref_target = (
                f"{_quote_ident(fk.ref_schema)}.{_quote_ident(fk.ref_table)}"
                if fk.ref_schema and fk.ref_schema != "public"
                else _quote_ident(fk.ref_table)
            )
            lines.append(
                f"  FOREIGN KEY ({_quote_ident(fk.column)}) "
                f"REFERENCES {ref_target} ({_quote_ident(fk.ref_column)})"
            )

        body = ",\n".join(lines)
        return f"CREATE {kind} {self.qualified_name} (\n{body}\n);"


@dataclass(frozen=True)
class DatabaseSchema:
    """Introspected database schema containing only table/view metadata."""

    dialect: Dialect
    database_name: str
    tables: list[TableSchema]

    def table_names(self) -> list[str]:
        """Return list of introspected table/view names."""
        return [t.name for t in self.tables]

    def to_ddl(self) -> str:
        """Render the complete database schema as clean DDL."""
        if not self.tables:
            return f"-- Empty {self.dialect} schema ({self.database_name})"
        header = f"-- Dialect: {self.dialect} | Database: {self.database_name}\n"
        return header + "\n\n".join(table.to_ddl() for table in self.tables)


@dataclass(frozen=True)
class GeneratedQuery:
    """Structured parameterized query produced by the LLM."""

    sql: str
    params: dict[str, Any]
    explanation: str
    dialect: Dialect
    model: str | None = None


@dataclass(frozen=True)
class GuardResult:
    """Verification output from the AST + regex SQL safety guard."""

    sql: str
    dialect: Dialect
    placeholders: list[str]
    ast_node_count: int


@dataclass(frozen=True)
class QueryResult:
    """Read-only SQL execution result."""

    columns: list[str]
    rows: list[tuple[Any, ...]]
    row_count: int
    truncated: bool
    sql: str
    params: dict[str, Any]
    elapsed_ms: float
    dialect: Dialect
