"""Strict AST + regex SQL safety guard enforcing read-only parameterized SELECTs."""

from __future__ import annotations

import re
from typing import Any

import sqlglot
from sqlglot import TokenType, exp
from sqlglot.errors import ParseError, TokenError

from grok_sql.models import Dialect, GuardResult


class UnsafeSQLError(ValueError):
    """Raised when a SQL query violates read-only AST, regex, or parameter guards."""

    def __init__(self, message: str, category: str = "guard_violation") -> None:
        super().__init__(message)
        self.category = category


_FORBIDDEN_KEYWORDS_RE = re.compile(
    r"\b("
    r"INSERT|UPDATE|DELETE|DROP|ALTER|TRUNCATE|CREATE|MERGE|"
    r"ATTACH|DETACH|PRAGMA|VACUUM|REINDEX|GRANT|REVOKE|COPY|"
    r"CALL|EXECUTE|EXEC|BEGIN|COMMIT|ROLLBACK|SAVEPOINT|PERFORM|"
    r"LOCK|EXPLAIN|ANALYZE"
    r")\b",
    re.IGNORECASE,
)

_FORBIDDEN_PHRASES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bREPLACE\s+INTO\b", re.IGNORECASE), "REPLACE INTO"),
    (re.compile(r"\bSELECT\b[\s\S]*?\bINTO\b", re.IGNORECASE), "SELECT ... INTO"),
    (
        re.compile(r"\bFOR\s+(?:NO\s+KEY\s+|KEY\s+)?(?:UPDATE|SHARE)\b", re.IGNORECASE),
        "FOR UPDATE / FOR SHARE",
    ),
    (re.compile(r"\bINTO\s+(?:OUTFILE|DUMPFILE)\b", re.IGNORECASE), "INTO OUTFILE/DUMPFILE"),
    (re.compile(r"\bCOMMENT\s+ON\b", re.IGNORECASE), "COMMENT ON"),
    (re.compile(r"\bDO\s+\$", re.IGNORECASE), "DO block"),
]

_LEADING_QUERY_RE = re.compile(r"^[\s(]*(SELECT|WITH)\b", re.IGNORECASE)
_DOLLAR_TAG_RE = re.compile(r"^\$[A-Za-z_0-9]*\$")
_PARAM_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

_ALLOWED_ROOT_TYPES = (
    exp.Select,
    exp.Union,
    exp.Intersect,
    exp.Except,
    exp.Subquery,
)

_ALLOWED_QUERY_TYPES = (
    exp.Select,
    exp.Union,
    exp.Intersect,
    exp.Except,
    exp.Subquery,
    exp.Values,
)

_FORBIDDEN_AST_NAMES = (
    "Insert",
    "Update",
    "Delete",
    "Drop",
    "Create",
    "Alter",
    "Merge",
    "TruncateTable",
    "Command",
    "Set",
    "Pragma",
    "Attach",
    "Detach",
    "Copy",
    "Grant",
    "Revoke",
    "Transaction",
    "Commit",
    "Rollback",
    "Into",
    "Lock",
    "Returning",
    "LoadData",
    "Analyze",
    "Kill",
    "Use",
    "Cache",
    "Uncache",
    "Refresh",
)

_FORBIDDEN_AST_TYPES: tuple[type[exp.Expression], ...] = tuple(
    getattr(exp, name) for name in _FORBIDDEN_AST_NAMES if hasattr(exp, name)
)

_FORBIDDEN_FUNCTIONS = frozenset(
    {
        # SQLite side-effect / filesystem / extension functions
        "load_extension",
        "fts3_tokenizer",
        "edit",
        "writefile",
        "readfile",
        # PostgreSQL filesystem / large-object / remote / state-mutating functions
        "lo_import",
        "lo_export",
        "lo_unlink",
        "lo_create",
        "lo_put",
        "lo_from_bytea",
        "pg_read_file",
        "pg_read_binary_file",
        "pg_ls_dir",
        "pg_stat_file",
        "pg_ls_logdir",
        "pg_ls_waldir",
        "pg_ls_tmpdir",
        "pg_ls_archive_statusdir",
        "dblink",
        "dblink_exec",
        "dblink_connect",
        "dblink_send_query",
        "pg_terminate_backend",
        "pg_cancel_backend",
        "pg_reload_conf",
        "pg_rotate_logfile",
        "pg_sleep",
        "setval",
        "nextval",
        "currval",
        "set_config",
        "query_to_xml",
        "brin_summarize_new_values",
        "gin_clean_pending_list",
    }
)


def strip_comments_and_mask_literals(sql: str, dialect: Dialect) -> str:
    """Strip SQL comments and replace string/identifier literals with safe placeholders.

    Prevents false positives on column names or string literals while exposing
    every unquoted SQL keyword, semicolon, and command outside comments/literals.
    """
    out: list[str] = []
    n = len(sql)
    i = 0

    while i < n:
        ch = sql[i]

        # Line comment: -- ...
        if ch == "-" and i + 1 < n and sql[i + 1] == "-":
            i += 2
            while i < n and sql[i] != "\n":
                i += 1
            out.append(" ")
            continue

        # Block comment: /* ... */ (supports nested comments for PostgreSQL)
        if ch == "/" and i + 1 < n and sql[i + 1] == "*":
            depth = 1
            i += 2
            while i < n and depth > 0:
                if sql[i] == "/" and i + 1 < n and sql[i + 1] == "*":
                    depth += 1
                    i += 2
                elif sql[i] == "*" and i + 1 < n and sql[i + 1] == "/":
                    depth -= 1
                    i += 2
                else:
                    i += 1
            if depth > 0:
                raise UnsafeSQLError(
                    "Unclosed SQL block comment detected.", category="regex_guard"
                )
            out.append(" ")
            continue

        # PostgreSQL E'...' backslash-escaped string literal
        if (
            dialect == "postgres"
            and ch in ("e", "E")
            and i + 1 < n
            and sql[i + 1] == "'"
            and (i == 0 or not (sql[i - 1].isalnum() or sql[i - 1] == "_"))
        ):
            i += 2
            closed = False
            while i < n:
                if sql[i] == "\\":
                    i += 2
                elif sql[i] == "'":
                    if i + 1 < n and sql[i + 1] == "'":
                        i += 2
                    else:
                        i += 1
                        closed = True
                        break
                else:
                    i += 1
            if not closed:
                raise UnsafeSQLError(
                    "Unclosed escaped SQL string literal.", category="regex_guard"
                )
            out.append(" '_' ")
            continue

        # Standard single-quoted string literal
        if ch == "'":
            i += 1
            closed = False
            while i < n:
                if sql[i] == "'":
                    if i + 1 < n and sql[i + 1] == "'":
                        i += 2
                    else:
                        i += 1
                        closed = True
                        break
                else:
                    i += 1
            if not closed:
                raise UnsafeSQLError(
                    "Unclosed SQL string literal.", category="regex_guard"
                )
            out.append(" '_' ")
            continue

        # Double-quoted identifier
        if ch == '"':
            i += 1
            closed = False
            while i < n:
                if sql[i] == '"':
                    if i + 1 < n and sql[i + 1] == '"':
                        i += 2
                    else:
                        i += 1
                        closed = True
                        break
                else:
                    i += 1
            if not closed:
                raise UnsafeSQLError(
                    "Unclosed double-quoted SQL identifier.", category="regex_guard"
                )
            out.append(' "_" ')
            continue

        # Backtick identifier
        if ch == "`":
            i += 1
            closed = False
            while i < n:
                if sql[i] == "`":
                    if i + 1 < n and sql[i + 1] == "`":
                        i += 2
                    else:
                        i += 1
                        closed = True
                        break
                else:
                    i += 1
            if not closed:
                raise UnsafeSQLError(
                    "Unclosed backtick SQL identifier.", category="regex_guard"
                )
            out.append(" `_` ")
            continue

        # SQLite bracket-quoted identifier: [Order Details]
        if dialect == "sqlite" and ch == "[":
            end_bracket = sql.find("]", i + 1)
            if end_bracket == -1:
                raise UnsafeSQLError(
                    "Unclosed bracket-quoted SQL identifier.", category="regex_guard"
                )
            i = end_bracket + 1
            out.append(" [_] ")
            continue

        # PostgreSQL dollar-quoted string literal: $$...$$ or $tag$...$tag$
        if dialect == "postgres" and ch == "$":
            tag_match = _DOLLAR_TAG_RE.match(sql[i:])
            if tag_match:
                tag = tag_match.group(0)
                end_pos = sql.find(tag, i + len(tag))
                if end_pos == -1:
                    raise UnsafeSQLError(
                        "Unclosed dollar-quoted SQL string.", category="regex_guard"
                    )
                i = end_pos + len(tag)
                out.append(" '_' ")
                continue

        out.append(ch)
        i += 1

    return "".join(out)


def _run_regex_guard(sql: str, dialect: Dialect) -> None:
    """Enforce lexical/regex guard on comment-stripped and literal-masked SQL."""
    masked = strip_comments_and_mask_literals(sql, dialect).strip()
    if not masked:
        raise UnsafeSQLError("SQL query is empty.", category="regex_guard")

    # Allow at most one optional trailing semicolon.
    without_trailing_semi = re.sub(r";\s*$", "", masked, count=1)
    if ";" in without_trailing_semi:
        raise UnsafeSQLError(
            "Multiple SQL statements or embedded semicolons are blocked.",
            category="multi_statement",
        )

    if not _LEADING_QUERY_RE.match(without_trailing_semi):
        raise UnsafeSQLError(
            "Only SELECT (or WITH ... SELECT) queries are permitted.",
            category="regex_guard",
        )

    kw_match = _FORBIDDEN_KEYWORDS_RE.search(without_trailing_semi)
    if kw_match:
        keyword = kw_match.group(1).upper()
        raise UnsafeSQLError(
            f"Blocked forbidden SQL keyword '{keyword}' by regex guard.",
            category="regex_guard",
        )

    for pattern, label in _FORBIDDEN_PHRASES:
        if pattern.search(without_trailing_semi):
            raise UnsafeSQLError(
                f"Blocked forbidden SQL construct '{label}' by regex guard.",
                category="regex_guard",
            )


def _validate_param_value(name: str, value: Any) -> None:
    """Ensure bound parameter values are safe scalar primitives (or scalar lists)."""
    scalar_types = (str, int, float, bool, bytes, type(None))
    if isinstance(value, scalar_types):
        return
    if isinstance(value, (list, tuple)) and all(isinstance(v, scalar_types) for v in value):
        return
    raise UnsafeSQLError(
        f"Unsupported parameter value type for ':{name}': {type(value).__name__}",
        category="parameter_error",
    )


def _extract_func_name(node: exp.Func) -> str:
    if isinstance(node, exp.Anonymous):
        return (node.name or "").lower()
    return (node.sql_name() or "").lower()


def validate_read_only_sql(
    sql: str,
    dialect: Dialect,
    params: dict[str, Any] | None = None,
) -> GuardResult:
    """Validate that SQL is a single safe, parameterized read-only SELECT statement.

    Combines:
      1. Null-byte / empty check
      2. Comment-stripped, literal-masked regex & multi-statement guard
      3. Full sqlglot AST parsing and recursive tree traversal
      4. Placeholder & parameter consistency validation
    """
    if not isinstance(sql, str) or not sql.strip():
        raise UnsafeSQLError("SQL query must be a non-empty string.", category="parse_error")

    if "\x00" in sql:
        raise UnsafeSQLError("Null bytes are not permitted in SQL.", category="regex_guard")

    # Layer 1: Lexical / regex guard
    _run_regex_guard(sql, dialect)

    # Layer 2: AST parsing and recursive traversal
    try:
        parsed_statements = sqlglot.parse(sql, read=dialect)
    except (ParseError, TokenError) as exc:
        raise UnsafeSQLError(
            f"SQL failed AST parsing for dialect '{dialect}': {exc}",
            category="parse_error",
        ) from exc

    statements = [stmt for stmt in parsed_statements if stmt is not None]
    if len(statements) != 1:
        raise UnsafeSQLError(
            f"Expected exactly 1 SQL statement, found {len(statements)}.",
            category="multi_statement",
        )

    root = statements[0]
    if not isinstance(root, _ALLOWED_ROOT_TYPES):
        raise UnsafeSQLError(
            f"Blocked non-SELECT statement of AST type '{type(root).__name__}'.",
            category="ast_guard",
        )

    seen_placeholders: set[str] = set()
    ast_node_count = 0

    for node in root.walk():
        ast_node_count += 1

        if isinstance(node, _FORBIDDEN_AST_TYPES):
            raise UnsafeSQLError(
                f"Blocked forbidden SQL construct '{type(node).__name__}' in AST.",
                category="ast_guard",
            )

        if isinstance(node, exp.Query) and not isinstance(node, _ALLOWED_QUERY_TYPES):
            raise UnsafeSQLError(
                f"Blocked disallowed query AST node '{type(node).__name__}'.",
                category="ast_guard",
            )

        if isinstance(node, exp.Func):
            func_name = _extract_func_name(node)
            if func_name in _FORBIDDEN_FUNCTIONS:
                raise UnsafeSQLError(
                    f"Blocked potentially side-effecting SQL function '{func_name}'.",
                    category="dangerous_function",
                )

        if isinstance(node, exp.Parameter):
            raise UnsafeSQLError(
                "Positional '$N' parameters are not permitted; use named ':param' placeholders.",
                category="parameter_error",
            )

        if isinstance(node, exp.Placeholder):
            name = node.name
            if not name:
                raise UnsafeSQLError(
                    "Anonymous '?' placeholders are not permitted; use named ':param' placeholders.",
                    category="parameter_error",
                )
            if not _PARAM_NAME_RE.match(name):
                raise UnsafeSQLError(
                    f"Invalid parameter placeholder name ':{name}'.",
                    category="parameter_error",
                )
            seen_placeholders.add(name)

    sorted_placeholders = sorted(seen_placeholders)

    # Layer 3: Parameter binding consistency check
    if params is not None:
        normalized_params = {k.lstrip(":"): v for k, v in params.items()}
        missing = [p for p in sorted_placeholders if p not in normalized_params]
        if missing:
            raise UnsafeSQLError(
                f"Missing bound parameter value(s) for: {', '.join(':' + m for m in missing)}",
                category="parameter_error",
            )
        extra = [k for k in normalized_params if k not in seen_placeholders]
        if extra:
            raise UnsafeSQLError(
                f"Unexpected unused parameter(s): {', '.join(extra)}",
                category="parameter_error",
            )
        for p_name, p_val in normalized_params.items():
            _validate_param_value(p_name, p_val)

    return GuardResult(
        sql=sql.strip(),
        dialect=dialect,
        placeholders=sorted_placeholders,
        ast_node_count=ast_node_count,
    )


def rewrite_placeholders_for_postgres(sql: str, placeholder_names: set[str]) -> str:
    """Convert AST-validated ':name' placeholders to psycopg '%(name)s' placeholders.

    Uses sqlglot's tokenizer so string literals, comments, and '::type' casts
    are untouched.
    """
    if not placeholder_names:
        return sql

    tokens = sqlglot.tokenize(sql, read="postgres")
    spans_to_replace: list[tuple[int, int, str]] = []

    i = 0
    while i + 1 < len(tokens):
        curr = tokens[i]
        nxt = tokens[i + 1]
        if (
            curr.token_type == TokenType.COLON
            and nxt.start == curr.end + 1
            and nxt.text in placeholder_names
            and _PARAM_NAME_RE.match(nxt.text)
        ):
            spans_to_replace.append((curr.start, nxt.end + 1, f"%({nxt.text})s"))
            i += 2
            continue
        i += 1

    if not spans_to_replace:
        return sql

    parts: list[str] = []
    last_idx = 0
    for start, end, replacement in spans_to_replace:
        parts.append(sql[last_idx:start])
        parts.append(replacement)
        last_idx = end
    parts.append(sql[last_idx:])
    return "".join(parts)
