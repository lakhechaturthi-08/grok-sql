"""CLI entrypoint for grok-sql."""

from __future__ import annotations

import json
import sys
from typing import Any

import click
from rich.console import Console

from grok_sql import __version__
from grok_sql.executor import QueryExecutionError, execute_query
from grok_sql.guard import UnsafeSQLError, validate_read_only_sql
from grok_sql.introspect import (
    DatabaseConnectionError,
    introspect_database,
    resolve_target,
)
from grok_sql.llm import (
    DEFAULT_XAI_BASE_URL,
    DEFAULT_XAI_MODEL,
    QueryGenerationError,
    generate_select_query,
)
from grok_sql.models import GeneratedQuery
from grok_sql.render import (
    render_dry_run,
    render_error,
    render_query_result,
    render_schema,
)


def _parse_cli_params(raw_params: str) -> dict[str, Any]:
    try:
        loaded = json.loads(raw_params)
    except json.JSONDecodeError as exc:
        raise click.BadParameter(f"Invalid JSON for --params: {exc}") from exc
    if not isinstance(loaded, dict):
        raise click.BadParameter("--params must be a JSON object mapping parameter names to values.")
    return {str(k).lstrip(":"): v for k, v in loaded.items()}


def run_grok_sql(
    *,
    db_target: str,
    question: str | None = None,
    raw_sql: str | None = None,
    params: dict[str, Any] | None = None,
    dry_run: bool = False,
    show_schema: bool = False,
    model: str = DEFAULT_XAI_MODEL,
    base_url: str = DEFAULT_XAI_BASE_URL,
    api_key: str | None = None,
    max_rows: int = 100,
    timeout: float = 30.0,
    output_format: str = "table",
    show_sql: bool = True,
    console: Console | None = None,
    err_console: Console | None = None,
    llm_client: Any | None = None,
) -> int:
    """Execute the grok-sql pipeline and return an integer process exit code."""
    out = console or Console()
    err = err_console or Console(stderr=True)

    try:
        dialect, _resolved = resolve_target(db_target)

        if show_schema:
            schema = introspect_database(db_target)
            render_schema(schema, out)
            if not question and not raw_sql:
                return 0
        else:
            schema = None

        if raw_sql is not None:
            generated = GeneratedQuery(
                sql=raw_sql,
                params=params or {},
                explanation="Direct SQL query supplied via --sql.",
                dialect=dialect,
                model=None,
            )
        else:
            if not question or not question.strip():
                render_error(
                    "Missing Input",
                    "Provide a natural-language QUESTION, --sql, or --show-schema.",
                    err,
                )
                return 2

            if schema is None:
                schema = introspect_database(db_target)

            generated = generate_select_query(
                schema,
                question,
                api_key=api_key,
                base_url=base_url,
                model=model,
                client=llm_client,
            )

        guard = validate_read_only_sql(
            generated.sql,
            dialect=dialect,
            params=generated.params,
        )

        if dry_run:
            render_dry_run(generated, guard, out, output_format=output_format)
            return 0

        result = execute_query(
            db_target,
            guard.sql,
            generated.params,
            max_rows=max_rows,
            timeout_seconds=timeout,
        )
        render_query_result(
            result,
            out,
            explanation=generated.explanation,
            show_sql=show_sql,
            output_format=output_format,
        )
        return 0

    except UnsafeSQLError as exc:
        render_error("Blocked by Read-Only SQL Guard", f"[{exc.category}] {exc}", err)
        return 1
    except DatabaseConnectionError as exc:
        render_error("Database Connection Error", str(exc), err)
        return 1
    except QueryGenerationError as exc:
        render_error("xAI Query Generation Error", str(exc), err)
        return 1
    except QueryExecutionError as exc:
        render_error("Query Execution Error", str(exc), err)
        return 1


@click.command(context_settings={"help_option_names": ["-h", "--help"]})
@click.argument("question", required=False)
@click.option(
    "--db",
    "--dsn",
    "db_target",
    envvar=["GROK_SQL_DB", "DATABASE_URL"],
    help="Path to SQLite file, sqlite:/// URI, or postgresql:// DSN.",
)
@click.option(
    "--dry-run",
    is_flag=True,
    help="Generate and validate the parameterized SELECT query without executing it.",
)
@click.option(
    "--show-schema",
    is_flag=True,
    help="Display introspected database schema metadata (zero row data).",
)
@click.option(
    "--sql",
    "raw_sql",
    default=None,
    help="Run or validate a direct SQL query through the strict read-only guard (skips LLM).",
)
@click.option(
    "--params",
    "raw_params",
    default="{}",
    show_default=True,
    help="JSON object of named parameters when using --sql.",
)
@click.option(
    "--model",
    envvar=["XAI_MODEL", "GROK_SQL_MODEL"],
    default=DEFAULT_XAI_MODEL,
    show_default=True,
    help="xAI Grok model ID.",
)
@click.option(
    "--base-url",
    envvar="XAI_BASE_URL",
    default=DEFAULT_XAI_BASE_URL,
    show_default=True,
    help="OpenAI-compatible API base URL.",
)
@click.option(
    "--api-key",
    envvar=["XAI_API_KEY", "GROK_API_KEY"],
    default=None,
    help="xAI API key (defaults to XAI_API_KEY env var).",
)
@click.option(
    "--max-rows",
    type=int,
    default=100,
    show_default=True,
    help="Maximum rows to fetch and display (0 for unlimited).",
)
@click.option(
    "--timeout",
    type=float,
    default=30.0,
    show_default=True,
    help="Read-only query timeout in seconds.",
)
@click.option(
    "--format",
    "output_format",
    type=click.Choice(["table", "json", "csv"], case_sensitive=False),
    default="table",
    show_default=True,
    help="Output format.",
)
@click.option(
    "--no-sql",
    is_flag=True,
    help="Hide the generated SQL panel when printing table results.",
)
@click.version_option(version=__version__, prog_name="grok-sql")
def main(
    question: str | None,
    db_target: str | None,
    dry_run: bool,
    show_schema: bool,
    raw_sql: str | None,
    raw_params: str,
    model: str,
    base_url: str,
    api_key: str | None,
    max_rows: int,
    timeout: float,
    output_format: str,
    no_sql: bool,
) -> None:
    """Ask natural-language questions against SQLite or PostgreSQL in strict read-only mode."""
    if not db_target:
        render_error(
            "Missing Database Target",
            "Specify --db / --dsn or set GROK_SQL_DB / DATABASE_URL.",
            Console(stderr=True),
        )
        sys.exit(2)

    if question and raw_sql is not None:
        render_error(
            "Conflicting Options",
            "Pass either a natural-language QUESTION or --sql, not both.",
            Console(stderr=True),
        )
        sys.exit(2)

    parsed_params = _parse_cli_params(raw_params) if raw_sql is not None else {}

    exit_code = run_grok_sql(
        db_target=db_target,
        question=question,
        raw_sql=raw_sql,
        params=parsed_params,
        dry_run=dry_run,
        show_schema=show_schema,
        model=model,
        base_url=base_url,
        api_key=api_key,
        max_rows=max_rows,
        timeout=timeout,
        output_format=output_format.lower(),
        show_sql=not no_sql,
    )
    if exit_code != 0:
        sys.exit(exit_code)


if __name__ == "__main__":  # pragma: no cover
    main()
