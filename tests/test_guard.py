"""Comprehensive tests for the strict AST + regex read-only SQL guard."""

from __future__ import annotations

import pytest

from grok_sql.guard import (
    UnsafeSQLError,
    rewrite_placeholders_for_postgres,
    validate_read_only_sql,
)


class TestAllowedSelectQueries:
    def test_simple_parameterized_select_sqlite(self) -> None:
        sql = "SELECT ArtistId, Name FROM Artist WHERE Name = :artist_name LIMIT :lim"
        res = validate_read_only_sql(sql, "sqlite", {"artist_name": "AC/DC", "lim": 5})
        assert set(res.placeholders) == {"artist_name", "lim"}
        assert res.ast_node_count > 0

    def test_simple_parameterized_select_postgres(self) -> None:
        sql = "SELECT id::text, name FROM artists WHERE name ILIKE :pat AND active = :active"
        res = validate_read_only_sql(sql, "postgres", {"pat": "%rock%", "active": True})
        assert set(res.placeholders) == {"pat", "active"}

    def test_cte_and_window_function_allowed(self) -> None:
        sql = """
        WITH RankedTracks AS (
            SELECT
                t.Name,
                g.Name AS GenreName,
                ROW_NUMBER() OVER (PARTITION BY g.GenreId ORDER BY t.UnitPrice DESC) AS rn
            FROM Track t
            JOIN Genre g ON g.GenreId = t.GenreId
            WHERE t.UnitPrice >= :min_price
        )
        SELECT Name, GenreName FROM RankedTracks WHERE rn <= :top_n
        """
        res = validate_read_only_sql(sql, "sqlite", {"min_price": 0.99, "top_n": 3})
        assert set(res.placeholders) == {"min_price", "top_n"}

    def test_union_intersect_except_allowed(self) -> None:
        for op in ("UNION", "UNION ALL", "INTERSECT", "EXCEPT"):
            sql = f"SELECT Country FROM Customer {op} SELECT BillingCountry FROM Invoice"
            res = validate_read_only_sql(sql, "sqlite", {})
            assert res.placeholders == []

    def test_trailing_semicolon_allowed(self) -> None:
        res = validate_read_only_sql("SELECT COUNT(*) FROM Artist;", "sqlite", {})
        assert res.placeholders == []

    def test_replace_string_function_not_false_positived(self) -> None:
        sql = "SELECT REPLACE(Name, '-', ' ') AS CleanName FROM Artist WHERE Name LIKE :pat"
        res = validate_read_only_sql(sql, "sqlite", {"pat": "%AC%"})
        assert res.placeholders == ["pat"]

    def test_keywords_inside_literals_comments_and_identifiers_allowed(self) -> None:
        sql = """
        -- Safe comment mentioning DROP TABLE Artist and DELETE FROM Track
        SELECT
            'DROP TABLE users; DELETE FROM orders' AS harmless_text,
            "update" AS quoted_col,
            updated_at,
            deleted_flag,
            drop_reason
        FROM audit_log
        WHERE status != 'DELETED'
        /* another comment with INSERT UPDATE */
        """
        res = validate_read_only_sql(sql, "sqlite", {})
        assert res.placeholders == []

    def test_postgres_dollar_quoted_string_literal_allowed(self) -> None:
        sql = "SELECT $$DROP TABLE artists; DELETE FROM tracks$$ AS safe_literal FROM artists"
        res = validate_read_only_sql(sql, "postgres", {})
        assert res.placeholders == []

    def test_sqlite_bracket_identifier_with_spaces_allowed(self) -> None:
        sql = "SELECT OrderID, SUM(UnitPrice * Quantity) FROM [Order Details] GROUP BY OrderID"
        res = validate_read_only_sql(sql, "sqlite", {})
        assert res.placeholders == []


class TestBlockedUnsafeStatements:
    @pytest.mark.parametrize(
        "sql",
        [
            "INSERT INTO Artist (Name) VALUES ('Mallory')",
            "insert into Artist (Name) values ('Mallory')",
            "UPDATE Artist SET Name = 'Hacked' WHERE ArtistId = 1",
            "DELETE FROM Artist WHERE ArtistId = 1",
            "DROP TABLE Artist",
            "DROP VIEW IF EXISTS ProductSalesSummary",
            "ALTER TABLE Artist ADD COLUMN hacked TEXT",
            "CREATE TABLE evil (id INTEGER)",
            "TRUNCATE TABLE Artist",
            "MERGE INTO a USING b ON a.id = b.id WHEN MATCHED THEN UPDATE SET a.x = b.x",
            "ATTACH DATABASE 'evil.db' AS evil",
            "DETACH DATABASE evil",
            "PRAGMA writable_schema = ON",
            "VACUUM",
            "REINDEX",
            "GRANT ALL ON Artist TO public",
            "REVOKE ALL ON Artist FROM public",
            "BEGIN TRANSACTION",
            "COMMIT",
            "ROLLBACK",
            "EXPLAIN SELECT 1",
            "ANALYZE Artist",
        ],
    )
    @pytest.mark.parametrize("dialect", ["sqlite", "postgres"])
    def test_blocks_direct_mutating_or_ddl_statements(self, sql: str, dialect: str) -> None:
        with pytest.raises(UnsafeSQLError):
            validate_read_only_sql(sql, dialect, {})  # type: ignore[arg-type]

    @pytest.mark.parametrize(
        "sql,dialect",
        [
            ("REPLACE INTO Artist (ArtistId, Name) VALUES (1, 'Evil')", "sqlite"),
            ("COPY Artist TO '/tmp/artists.csv'", "postgres"),
            ("SELECT * INTO new_artists FROM Artist", "postgres"),
            ("SELECT * FROM Artist FOR UPDATE", "postgres"),
            ("SELECT * FROM Artist FOR SHARE", "postgres"),
            ("SELECT * FROM Artist FOR NO KEY UPDATE", "postgres"),
            ("DO $$ BEGIN DELETE FROM Artist; END $$", "postgres"),
            ("CALL my_stored_proc()", "postgres"),
            ("SET statement_timeout = 0", "postgres"),
        ],
    )
    def test_blocks_dialect_specific_unsafe_constructs(self, sql: str, dialect: str) -> None:
        with pytest.raises(UnsafeSQLError):
            validate_read_only_sql(sql, dialect, {})  # type: ignore[arg-type]

    @pytest.mark.parametrize(
        "sql",
        [
            "WITH d AS (DELETE FROM Artist RETURNING *) SELECT * FROM d",
            "WITH u AS (UPDATE Track SET UnitPrice = 0 RETURNING *) SELECT * FROM u",
            "WITH i AS (INSERT INTO Artist (Name) VALUES ('x') RETURNING *) SELECT * FROM i",
            "SELECT * FROM (DELETE FROM Artist RETURNING *) sub",
        ],
    )
    def test_blocks_write_cte_and_subquery_bypass(self, sql: str) -> None:
        with pytest.raises(UnsafeSQLError):
            validate_read_only_sql(sql, "postgres", {})

    @pytest.mark.parametrize(
        "sql",
        [
            "SELECT 1; DROP TABLE Artist",
            "SELECT 1; DELETE FROM Track;",
            "SELECT * FROM Artist; UPDATE Artist SET Name = 'x'",
            "SELECT 1; ; SELECT 2",
            "SELECT 1 -- comment\n; DROP TABLE Artist",
            "SELECT 1 /* comment */ ; DROP TABLE Artist",
        ],
    )
    def test_blocks_stacked_multi_statements(self, sql: str) -> None:
        with pytest.raises(UnsafeSQLError):
            validate_read_only_sql(sql, "sqlite", {})

    @pytest.mark.parametrize(
        "sql",
        [
            "DR/**/OP TABLE Artist",
            "DE/**/LETE FROM Artist",
            "-- harmless comment\nDROP TABLE Artist",
            "/* sneaky */ INSERT INTO Artist (Name) VALUES ('x')",
            "SELECT 1\x00; DROP TABLE Artist",
            "SELECT 'unclosed string",
            "SELECT /* unclosed comment",
            "SELECT $$unclosed dollar",
        ],
    )
    def test_blocks_obfuscated_and_malformed_sql(self, sql: str) -> None:
        with pytest.raises(UnsafeSQLError):
            validate_read_only_sql(sql, "postgres", {})

    @pytest.mark.parametrize(
        "sql,dialect",
        [
            ("SELECT load_extension('evil.so')", "sqlite"),
            ("SELECT writefile('/tmp/pwn', 'x')", "sqlite"),
            ("SELECT pg_read_file('/etc/passwd')", "postgres"),
            ("SELECT lo_export(1234, '/tmp/out')", "postgres"),
            ("SELECT dblink_exec('host=evil', 'DROP TABLE x')", "postgres"),
            ("SELECT nextval('order_seq')", "postgres"),
            ("SELECT set_config('log_statement', 'none', false)", "postgres"),
        ],
    )
    def test_blocks_dangerous_functions(self, sql: str, dialect: str) -> None:
        with pytest.raises(UnsafeSQLError):
            validate_read_only_sql(sql, dialect, {})  # type: ignore[arg-type]


class TestParameterValidationAndRewrite:
    def test_rejects_missing_parameter(self) -> None:
        with pytest.raises(UnsafeSQLError, match="Missing bound parameter"):
            validate_read_only_sql(
                "SELECT * FROM Artist WHERE Name = :artist_name",
                "sqlite",
                {},
            )

    def test_rejects_extra_unused_parameter(self) -> None:
        with pytest.raises(UnsafeSQLError, match="Unexpected unused parameter"):
            validate_read_only_sql(
                "SELECT * FROM Artist",
                "sqlite",
                {"unused": 123},
            )

    def test_rejects_positional_qmark_and_dollar_params(self) -> None:
        with pytest.raises(UnsafeSQLError):
            validate_read_only_sql("SELECT * FROM Artist WHERE Name = ?", "sqlite", {})
        with pytest.raises(UnsafeSQLError):
            validate_read_only_sql("SELECT * FROM artists WHERE name = $1", "postgres", {})

    def test_rejects_non_scalar_parameter_value(self) -> None:
        with pytest.raises(UnsafeSQLError, match="Unsupported parameter value type"):
            validate_read_only_sql(
                "SELECT * FROM Artist WHERE Name = :name",
                "sqlite",
                {"name": {"nested": "dict"}},
            )

    def test_postgres_placeholder_rewrite_preserves_casts_and_literals(self) -> None:
        sql = (
            "SELECT id::text, ':not_a_param', arr[1:3] "
            "FROM orders WHERE order_date >= :date AND status = :type LIMIT :limit"
        )
        rewritten = rewrite_placeholders_for_postgres(sql, {"date", "type", "limit"})
        assert rewritten == (
            "SELECT id::text, ':not_a_param', arr[1:3] "
            "FROM orders WHERE order_date >= %(date)s AND status = %(type)s LIMIT %(limit)s"
        )
