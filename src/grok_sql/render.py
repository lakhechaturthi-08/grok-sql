"""Rich terminal rendering and JSON/CSV formatters for grok-sql."""

from __future__ import annotations

import csv
import datetime as dt
import decimal
import io
import json
from typing import Any

from rich import box
from rich.console import Console, Group
from rich.panel import Panel
from rich.syntax import Syntax
from rich.table import Table
from rich.text import Text

from grok_sql.models import DatabaseSchema, GeneratedQuery, GuardResult, QueryResult


def _json_default(value: Any) -> Any:
    if isinstance(value, (dt.date, dt.datetime, dt.time)):
        return value.isoformat()
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, bytes):
        return value.hex()
    return str(value)


def _is_numeric(value: Any) -> bool:
    return isinstance(value, (int, float, decimal.Decimal)) and not isinstance(value, bool)


def _format_cell(value: Any) -> Text:
    if value is None:
        return Text("NULL", style="dim italic")
    if isinstance(value, bytes):
        return Text(f"<bytes len={len(value)}>", style="dim")
    if isinstance(value, bool):
        return Text("true" if value else "false", style="cyan")
    if isinstance(value, decimal.Decimal):
        return Text(f"{value:f}".rstrip("0").rstrip(".") if "." in f"{value:f}" else str(value))
    return Text(str(value))


def _build_params_table(params: dict[str, Any]) -> Table:
    table = Table(
        title="Bound Parameters",
        box=box.SIMPLE_HEAVY,
        header_style="bold magenta",
        show_edge=False,
        pad_edge=False,
    )
    table.add_column("Parameter", style="bold")
    table.add_column("Type", style="dim")
    table.add_column("Value")

    for name, val in params.items():
        table.add_row(f":{name}", type(val).__name__, _format_cell(val))
    return table


def render_schema(schema: DatabaseSchema, console: Console) -> None:
    """Render introspected schema metadata as formatted Rich panels and tables."""
    header = Text()
    header.append(f"Dialect: ", style="bold")
    header.append(f"{schema.dialect.upper()}   ", style="cyan bold")
    header.append("Database: ", style="bold")
    header.append(f"{schema.database_name}   ", style="green")
    header.append("Objects: ", style="bold")
    header.append(f"{len(schema.tables)}\n", style="yellow")
    header.append(
        "Privacy guarantee: metadata only (zero row data read or transmitted).",
        style="dim",
    )
    console.print(Panel(header, title="Introspected Database Schema", border_style="cyan"))

    table = Table(
        box=box.ROUNDED,
        header_style="bold cyan",
        border_style="bright_black",
        show_lines=True,
    )
    table.add_column("Table / View", style="bold green", no_wrap=True)
    table.add_column("Kind", style="dim", no_wrap=True)
    table.add_column("Columns")
    table.add_column("Foreign Keys", style="yellow")

    for tbl in schema.tables:
        col_lines = []
        for col in tbl.columns:
            badges = []
            if col.primary_key:
                badges.append("PK")
            if not col.nullable and not col.primary_key:
                badges.append("NOT NULL")
            badge_str = f" [{', '.join(badges)}]" if badges else ""
            col_lines.append(f"{col.name}: {col.data_type}{badge_str}")

        fk_lines = [
            f"{fk.column} -> {fk.ref_table}.{fk.ref_column}"
            for fk in tbl.foreign_keys
        ]
        display_name = (
            f"{tbl.schema_name}.{tbl.name}"
            if tbl.schema_name and tbl.schema_name != "public"
            else tbl.name
        )
        table.add_row(
            Text(display_name),
            Text(tbl.table_type),
            Text("\n".join(col_lines) if col_lines else "(none)"),
            Text("\n".join(fk_lines) if fk_lines else "-"),
        )

    console.print(table)


def render_dry_run(
    generated: GeneratedQuery,
    guard: GuardResult,
    console: Console,
    *,
    output_format: str = "table",
) -> None:
    """Render validated parameterized query and parameters without executing it."""
    if output_format == "json":
        payload = {
            "dry_run": True,
            "executed": False,
            "dialect": generated.dialect,
            "guard_passed": True,
            "ast_nodes_inspected": guard.ast_node_count,
            "placeholders": guard.placeholders,
            "sql": guard.sql,
            "params": generated.params,
            "explanation": generated.explanation,
        }
        console.file.write(json.dumps(payload, indent=2, default=_json_default) + "\n")
        console.file.flush()
        return

    renderables: list[Any] = []

    status = Text()
    status.append("Guard Status: ", style="bold")
    status.append(
        f"PASS (AST {guard.ast_node_count} nodes + regex verified, read-only SELECT)\n",
        style="bold green",
    )
    status.append("Dialect: ", style="bold")
    status.append(f"{generated.dialect.upper()}", style="cyan")
    if generated.model:
        status.append("   Model: ", style="bold")
        status.append(generated.model, style="cyan")
    renderables.append(status)

    if generated.explanation:
        renderables.append(Text(f"\nPlan: {generated.explanation}", style="italic"))

    renderables.append(Text(""))
    renderables.append(Syntax(guard.sql, "sql", theme="monokai", word_wrap=True))

    if generated.params:
        renderables.append(Text(""))
        renderables.append(_build_params_table(generated.params))
    else:
        renderables.append(Text("\nBound Parameters: (none)", style="dim"))

    renderables.append(
        Text(
            "\nDry-run mode: query was validated and NOT executed against the database.",
            style="yellow bold",
        )
    )

    console.print(
        Panel(
            Group(*renderables),
            title="[bold yellow]DRY RUN[/bold yellow] · Parameterized Read-Only Query",
            border_style="yellow",
        )
    )


def render_query_result(
    result: QueryResult,
    console: Console,
    *,
    explanation: str = "",
    show_sql: bool = True,
    output_format: str = "table",
) -> None:
    """Render query execution results as a Rich table, JSON, or CSV."""
    if output_format == "json":
        records = [dict(zip(result.columns, row)) for row in result.rows]
        payload = {
            "dialect": result.dialect,
            "sql": result.sql,
            "params": result.params,
            "row_count": result.row_count,
            "truncated": result.truncated,
            "elapsed_ms": round(result.elapsed_ms, 2),
            "rows": records,
        }
        console.file.write(json.dumps(payload, indent=2, default=_json_default) + "\n")
        console.file.flush()
        return

    if output_format == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        if result.columns:
            writer.writerow(result.columns)
        for row in result.rows:
            writer.writerow(
                ["" if v is None else _json_default(v) if not isinstance(v, (str, int, float, bool)) else v for v in row]
            )
        console.file.write(buf.getvalue())
        console.file.flush()
        return

    if show_sql:
        sql_parts: list[Any] = []
        if explanation:
            sql_parts.append(Text(explanation, style="italic"))
            sql_parts.append(Text(""))
        sql_parts.append(Syntax(result.sql, "sql", theme="monokai", word_wrap=True))
        if result.params:
            sql_parts.append(Text(""))
            sql_parts.append(_build_params_table(result.params))
        console.print(
            Panel(
                Group(*sql_parts),
                title="[bold green]Validated Read-Only SQL[/bold green]",
                border_style="green",
            )
        )

    table = Table(
        box=box.ROUNDED,
        header_style="bold cyan",
        border_style="bright_black",
    )

    numeric_cols: list[bool] = []
    for idx, col_name in enumerate(result.columns):
        is_num = any(
            idx < len(row) and row[idx] is not None and _is_numeric(row[idx])
            for row in result.rows
        )
        numeric_cols.append(is_num)
        table.add_column(
            col_name,
            justify="right" if is_num else "left",
            overflow="fold",
        )

    for row in result.rows:
        table.add_row(*(_format_cell(val) for val in row))

    console.print(table)

    summary = Text()
    summary.append(f"{result.row_count} row(s)", style="bold")
    summary.append(f" returned in {result.elapsed_ms:.1f} ms", style="dim")
    if result.truncated:
        summary.append(
            "  [truncated at --max-rows limit; pass --max-rows 0 for all rows]",
            style="yellow",
        )
    console.print(summary)


def render_error(title: str, message: str, console: Console) -> None:
    """Render an error message inside a clear red Rich panel."""
    console.print(
        Panel(
            Text(message, style="white"),
            title=f"[bold red]{title}[/bold red]",
            border_style="red",
        )
    )
