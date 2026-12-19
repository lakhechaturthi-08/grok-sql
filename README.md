# grok-sql

Read-only Python CLI tool that introspects local SQLite or PostgreSQL schemas, sends **only table schemas (never row data)** to xAI's OpenAI-compatible API (`https://api.x.ai/v1`), converts natural-language questions into parameterized `SELECT` queries, enforces a strict AST + regex read-only SQL guard, and formats results as Rich tables.

## Security & Read-Only Guarantees

1. **Zero Row Data Sent to xAI**: Introspection queries only `sqlite_master` / `PRAGMA` metadata (SQLite) or `information_schema` / `pg_catalog` (PostgreSQL). No user table rows are ever read during introspection or included in API prompts.
2. **Strict AST + Regex Guard (`grok_sql.guard`)**:
   - Strips comments and masks quoted literals/identifiers (including PostgreSQL `$tag$...$tag$` dollar-quoted strings and `E'...'` escapes) before scanning for stacked semicolons, non-`SELECT` leading keywords, or forbidden commands (`INSERT`, `UPDATE`, `DELETE`, `DROP`, `ALTER`, `CREATE`, `TRUNCATE`, `REPLACE INTO`, `MERGE`, `ATTACH`, `DETACH`, `PRAGMA`, `VACUUM`, `GRANT`, `REVOKE`, `COPY`, `SELECT ... INTO`, `FOR UPDATE/SHARE`, etc.).
   - Parses with `sqlglot` in the target dialect (`sqlite` / `postgres`) and recursively walks every AST node to block mutating CTEs (e.g. `WITH d AS (DELETE FROM ... RETURNING *) SELECT ...`), DDL, commands, and side-effecting functions (`load_extension`, `pg_read_file`, `dblink_exec`, `nextval`, etc.).
   - Enforces named `:param_name` parameterization and validates all bound parameters before execution.
3. **Engine-Level Read-Only Execution (`grok_sql.executor`)**:
   - **SQLite**: Opens databases with `?mode=ro`, `PRAGMA query_only = ON`, and a `sqlite3.set_authorizer` callback denying all non-`SELECT` operations.
   - **PostgreSQL**: Sets read-only mode and wraps execution inside `SET LOCAL TRANSACTION READ ONLY` with `SET LOCAL statement_timeout`.

## Installation

```bash
python -m venv .venv
.venv\Scripts\activate  # or: source .venv/bin/activate
pip install -e ".[dev]"
```

## Usage

Set your xAI API key:

```bash
export XAI_API_KEY="xai-..."   # PowerShell: $env:XAI_API_KEY = "xai-..."
```

Ask a natural-language question against a SQLite database or PostgreSQL DSN:

```bash
grok-sql --db fixtures/chinook.sqlite "Which top 5 artists have the most tracks?"
grok-sql --db fixtures/northwind.sqlite "Show total gross order value in Germany"
grok-sql --db postgresql://user:pass@localhost:5432/mydb "Top 10 customers by spend"
```

### Dry-Run Mode

Generate and validate the parameterized `SELECT` query without executing it:

```bash
grok-sql --db fixtures/chinook.sqlite --dry-run "Find all tracks by AC/DC under $1.00"
```

### Inspect Schema Only

```bash
grok-sql --db fixtures/northwind.sqlite --show-schema
```

### Direct Validated SQL Mode & Output Formats

```bash
grok-sql --db fixtures/chinook.sqlite --sql "SELECT Name, UnitPrice FROM Track WHERE UnitPrice >= :min_price" --params '{"min_price": 1.29}'
grok-sql --db fixtures/northwind.sqlite --format json --dry-run "List beverages"
```

## Sample Fixtures

Sample SQLite fixtures are provided in `fixtures/`:

- `fixtures/chinook.sqlite` — Digital media store schema (`Artist`, `Album`, `Track`, `Genre`, `MediaType`, `Customer`, `Employee`, `Invoice`, `InvoiceLine`, `Playlist`, `PlaylistTrack`)
- `fixtures/northwind.sqlite` — Orders & catalog schema (`Categories`, `Suppliers`, `Products`, `Customers`, `Employees`, `Shippers`, `Orders`, `"Order Details"`, and `ProductSalesSummary` view)

Regenerate fixtures anytime via:

```bash
python fixtures/build_fixtures.py
```

## Running Tests

```bash
pytest -v
```
