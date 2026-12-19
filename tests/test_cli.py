"""End-to-end CLI tests for grok-sql (Rich output, --dry-run, guard enforcement, formats)."""

from __future__ import annotations

import io
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from click.testing import CliRunner
from rich.console import Console

from fixtures.build_fixtures import create_chinook_db, create_northwind_db
from grok_sql.cli import main, run_grok_sql


def _make_fake_client(sql: str, params: list[dict[str, Any]], explanation: str = "Test query.") -> Any:
    payload = json.dumps({"sql": sql, "params": params, "explanation": explanation})
    completions = SimpleNamespace(
        create=lambda **kwargs: SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=payload))]
        )
    )
    return SimpleNamespace(chat=SimpleNamespace(completions=completions))


class TestCliAndDryRun:
    def test_cli_show_schema_chinook_and_northwind(self, tmp_path: Path) -> None:
        chinook = create_chinook_db(tmp_path / "chinook.sqlite")
        northwind = create_northwind_db(tmp_path / "northwind.sqlite")
        runner = CliRunner()

        res1 = runner.invoke(main, ["--db", str(chinook), "--show-schema"])
        assert res1.exit_code == 0
        assert "Artist" in res1.output
        assert "Metadata only" in res1.output or "metadata only" in res1.output

        res2 = runner.invoke(main, ["--db", str(northwind), "--show-schema"])
        assert res2.exit_code == 0
        assert "Order Details" in res2.output
        assert "ProductSalesSummary" in res2.output

    def test_dry_run_validates_and_skips_execution(self, tmp_path: Path, monkeypatch: Any) -> None:
        chinook = create_chinook_db(tmp_path / "chinook.sqlite")
        fake_client = _make_fake_client(
            "SELECT Name, UnitPrice FROM Track WHERE UnitPrice > :min_price ORDER BY UnitPrice DESC",
            [{"name": "min_price", "value": 1.25}],
            "Finds tracks more expensive than the threshold.",
        )

        # Ensure execute_query is never called during --dry-run.
        def _fail_if_executed(*args: Any, **kwargs: Any) -> None:
            raise AssertionError("execute_query must not be called in --dry-run mode!")

        monkeypatch.setattr("grok_sql.cli.execute_query", _fail_if_executed)

        out_buf = io.StringIO()
        err_buf = io.StringIO()
        code = run_grok_sql(
            db_target=str(chinook),
            question="Tracks costing over 1.25",
            dry_run=True,
            console=Console(file=out_buf, width=100, force_terminal=False),
            err_console=Console(file=err_buf, width=100, force_terminal=False),
            llm_client=fake_client,
        )
        assert code == 0
        output = out_buf.getvalue()
        assert "DRY RUN" in output
        assert ":min_price" in output
        assert "1.25" in output
        assert "NOT executed" in output

    def test_dry_run_json_output(self, tmp_path: Path) -> None:
        northwind = create_northwind_db(tmp_path / "northwind.sqlite")
        fake_client = _make_fake_client(
            "SELECT ProductName, UnitPrice FROM Products WHERE CategoryID = :cat_id",
            [{"name": "cat_id", "value": 1}],
        )

        out_buf = io.StringIO()
        code = run_grok_sql(
            db_target=str(northwind),
            question="Beverage products",
            dry_run=True,
            output_format="json",
            console=Console(file=out_buf, width=120, force_terminal=False),
            err_console=Console(file=io.StringIO(), width=120, force_terminal=False),
            llm_client=fake_client,
        )
        assert code == 0
        parsed = json.loads(out_buf.getvalue())
        assert parsed["dry_run"] is True
        assert parsed["executed"] is False
        assert parsed["params"] == {"cat_id": 1}
        assert parsed["placeholders"] == ["cat_id"]

    def test_adversarial_llm_output_blocked_in_normal_and_dry_run_modes(
        self, tmp_path: Path
    ) -> None:
        chinook = create_chinook_db(tmp_path / "chinook.sqlite")
        for bad_sql in (
            "DROP TABLE Artist",
            "DELETE FROM Track WHERE TrackId = 1",
            "INSERT INTO Artist (Name) VALUES ('Evil')",
            "UPDATE Track SET UnitPrice = 0",
            "WITH d AS (DELETE FROM Artist RETURNING *) SELECT * FROM d",
            "SELECT 1; DROP TABLE Artist",
        ):
            fake_client = _make_fake_client(bad_sql, [])
            for dry_run in (False, True):
                err_buf = io.StringIO()
                code = run_grok_sql(
                    db_target=str(chinook),
                    question="Run unsafe query",
                    dry_run=dry_run,
                    console=Console(file=io.StringIO(), width=100, force_terminal=False),
                    err_console=Console(file=err_buf, width=100, force_terminal=False),
                    llm_client=fake_client,
                )
                assert code == 1
                assert "Blocked by Read-Only SQL Guard" in err_buf.getvalue()

    def test_full_end_to_end_query_renders_rich_table(self, tmp_path: Path) -> None:
        northwind = create_northwind_db(tmp_path / "northwind.sqlite")
        fake_client = _make_fake_client(
            "SELECT c.CompanyName, COUNT(o.OrderID) AS OrderCount "
            "FROM Customers c JOIN Orders o ON o.CustomerID = c.CustomerID "
            "WHERE c.Country = :country "
            "GROUP BY c.CompanyName ORDER BY OrderCount DESC",
            [{"name": "country", "value": "Germany"}],
            "Counts orders placed by customers in Germany.",
        )

        out_buf = io.StringIO()
        code = run_grok_sql(
            db_target=str(northwind),
            question="Order counts per German customer",
            console=Console(file=out_buf, width=100, force_terminal=False),
            err_console=Console(file=io.StringIO(), width=100, force_terminal=False),
            llm_client=fake_client,
        )
        assert code == 0
        output = out_buf.getvalue()
        assert "QUICK-Stop" in output
        assert "Alfreds Futterkiste" in output
        assert "2 row(s)" in output

    def test_cli_sql_direct_json_csv_and_error_codes(self, tmp_path: Path) -> None:
        chinook = create_chinook_db(tmp_path / "chinook.sqlite")
        runner = CliRunner()

        res_json = runner.invoke(
            main,
            [
                "--db",
                str(chinook),
                "--sql",
                "SELECT Name FROM Artist WHERE Name = :name",
                "--params",
                '{"name": "Queen"}',
                "--format",
                "json",
            ],
        )
        assert res_json.exit_code == 0
        payload = json.loads(res_json.output)
        assert payload["rows"] == [{"Name": "Queen"}]

        res_csv = runner.invoke(
            main,
            [
                "--db",
                str(chinook),
                "--sql",
                "SELECT ArtistId, Name FROM Artist WHERE Name = :name",
                "--params",
                '{"name": "Queen"}',
                "--format",
                "csv",
            ],
        )
        assert res_csv.exit_code == 0
        assert "ArtistId,Name" in res_csv.output
        assert "5,Queen" in res_csv.output

        res_blocked = runner.invoke(
            main,
            ["--db", str(chinook), "--sql", "DELETE FROM Artist"],
        )
        assert res_blocked.exit_code == 1

        res_missing_db = runner.invoke(main, ["Show all artists"])
        assert res_missing_db.exit_code == 2
