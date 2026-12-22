"""Refresh tests use a fake Sheets client and a disposable SQLite database."""

from datetime import date
from pathlib import Path
from unittest.mock import Mock, call

import pytest
from streamlit.testing.v1 import AppTest

from dashboard_display import money
from dashboard_refresh import _IMPORT_LOCK, REFRESH_BUTTON_KEY
from scripts import balance_report, check_sheets, dashboard_data, sqlite_etl

APP = Path(__file__).resolve().parents[1] / "app.py"
AS_OF = date(2026, 12, 10)
PREVIOUS_IMPORT = "Last successful local import · 01 December 2026 11:00:00 CET"


@pytest.fixture
def local_copy(tmp_path, monkeypatch, client):
    database = tmp_path / "dashboard-refresh.sqlite3"
    import_run = sqlite_etl.run
    import_run("offline", database)
    with sqlite_etl.database(database) as db:
        db.execute("UPDATE import_log SET finished_utc = '2026-12-01T10:00:00+00:00'")

    fake_connect = Mock(return_value=(client, "demo"))
    monkeypatch.setattr(check_sheets, "connect", fake_connect)
    call_import = Mock(side_effect=lambda mode: import_run(mode, database))
    monkeypatch.setattr(sqlite_etl, "run", call_import)
    load = dashboard_data.load_reports
    monkeypatch.setattr(
        dashboard_data, "load_reports", lambda **kw: load(database=database, **kw)
    )

    batches = client.values_batch_get.return_value["valueRanges"]
    customer = batches[0]["values"][1][0]
    batches[1]["values"].append(
        [
            "I-REFRESH",
            customer,
            "2026-12-01",
            "2026-12-31",
            "PO-REFRESH",
            "New synthetic invoice",
            "EUR",
            "100.29",
            "0.00",
            "100.29",
        ]
    )
    return database, customer, call_import, fake_connect


def _app():
    app = AppTest.from_file(str(APP)).run()
    assert not app.exception
    return app


def test_opening_and_navigating_never_starts_an_import(local_copy):
    database, _, importer, fake_connect = local_copy
    original = database.read_bytes()
    app = _app()
    for path in (
        "customer_analysis_page.py",
        "collection_worklist_page.py",
        "exceptions_review_page.py",
        "ar_overview_page.py",
    ):
        app.switch_page(path).run()
        assert not app.exception
        assert app.button(key=REFRESH_BUTTON_KEY).label == "Refresh data"
        assert not any("Source last modified" in row.value for row in app.caption)
        assert any(row.value == PREVIOUS_IMPORT for row in app.caption)
    importer.assert_not_called()
    fake_connect.assert_not_called()
    assert database.read_bytes() == original


def test_click_commits_once_reloads_reports_and_preserves_filters_and_date(local_copy):
    database, customer, importer, fake_connect = local_copy
    app = _app()
    app.date_input[0].set_value(AS_OF).run()
    before = dashboard_data.load_reports(as_of=AS_OF)
    profile = next(
        row
        for row in before.customer_analysis["customer_currency_groups"]
        if row["customer_id"] == customer
    )
    industry = profile["industry"]
    app.multiselect(key="overview-filter-industry").set_value([industry]).run()
    expected = sum(
        row["verified_outstanding_cents"]
        for row in before.customer_analysis["customer_currency_groups"]
        if row["currency"] == "EUR" and row["industry"] == industry
    )
    assert app.metric[0].value == money(expected, "EUR")
    importer.assert_not_called()

    app.button(key=REFRESH_BUTTON_KEY).click().run()
    assert not app.exception
    assert app.date_input[0].value == AS_OF
    assert app.multiselect(key="overview-filter-industry").value == [industry]
    assert app.metric[0].value == money(expected + 10029, "EUR")
    assert app.success[0].value.startswith("Data refreshed.")
    assert not any(row.value == PREVIOUS_IMPORT for row in app.caption)
    assert app.button(key=REFRESH_BUTTON_KEY).disabled is False
    current = balance_report.read_snapshot(database)
    assert any(invoice.invoice_id == "I-REFRESH" for invoice in current.ledger.invoices)
    assert current.last_successful_import_utc > before.last_successful_import_utc
    with sqlite_etl.database(database) as db:
        assert db.execute(
            "SELECT source,status,stage FROM import_log ORDER BY run_id DESC LIMIT 1"
        ).fetchone() == ("live", "success", "commit")

    app.button(key="dismiss-refresh-success").click().run()
    assert not app.success
    assert app.multiselect(key="overview-filter-industry").value == [industry]
    assert (
        balance_report.read_snapshot(database).last_successful_import_utc
        == current.last_successful_import_utc
    )
    app.run().switch_page("collection_worklist_page.py").run()
    assert app.date_input[0].value == AS_OF
    assert not app.success and not _app().success
    assert importer.call_args_list == [call("live")]
    fake_connect.assert_called_once_with()
    app.button(key=REFRESH_BUTTON_KEY).click().run()
    assert app.success
    assert importer.call_args_list == [call("live"), call("live")]


def test_failed_refresh_rolls_back_and_never_renders_import_error_details(
    local_copy, monkeypatch
):
    database, _, importer, _ = local_copy
    secret = "PRIVATE-TEST-CREDENTIAL"
    before = balance_report.read_snapshot(database)
    app = _app()
    app.date_input[0].set_value(AS_OF).run()
    app.multiselect(key="overview-filter-industry").set_value(["Machinery"]).run()
    filtered_amount = app.metric[0].value

    def fail_reconciliation(*_):
        raise sqlite_etl.ImportFailure(secret)

    monkeypatch.setattr(sqlite_etl, "verify", fail_reconciliation)
    app.button(key=REFRESH_BUTTON_KEY).click().run()
    assert not app.exception and not app.success
    assert app.error[0].value.startswith("Data refresh failed.")
    assert secret not in str(app)
    assert any(row.value == PREVIOUS_IMPORT for row in app.caption)
    assert app.metric[0].value == filtered_amount
    assert app.date_input[0].value == AS_OF
    assert app.multiselect(key="overview-filter-industry").value == ["Machinery"]
    assert balance_report.read_snapshot(database) == before
    with sqlite_etl.database(database) as db:
        assert db.execute(
            "SELECT status,stage FROM import_log ORDER BY run_id DESC LIMIT 1"
        ).fetchone() == ("failed", "reconciliation")
    importer.assert_called_once_with("live")


def test_missing_consent_provides_the_existing_authorization_command(local_copy):
    _, _, importer, fake_connect = local_copy
    fake_connect.side_effect = check_sheets.SourceError(
        "Google consent needed. Run python -m scripts.check_sheets --authorize"
    )
    app = _app()
    app.button(key=REFRESH_BUTTON_KEY).click().run()
    assert not app.success
    assert "Google Sheets authorization is required." in app.error[0].value
    assert app.code[0].value == ".venv/bin/python -m scripts.check_sheets --authorize"
    assert any(row.value == PREVIOUS_IMPORT for row in app.caption)
    importer.assert_called_once_with("live")
    fake_connect.assert_called_once_with()


def test_reload_failure_is_distinct_from_failed_import(local_copy, monkeypatch):
    _, _, importer, _ = local_copy
    app = _app()
    app.multiselect(key="overview-filter-industry").set_value(["Machinery"]).run()
    load = dashboard_data.load_reports

    def cannot_reload(**kwargs):
        raise dashboard_data.DashboardDataError(
            "Cannot read the local receivables database."
        )

    monkeypatch.setattr(dashboard_data, "load_reports", cannot_reload)
    app.button(key=REFRESH_BUTTON_KEY).click().run()
    assert not app.exception and not app.metric and not app.success
    assert [error.value for error in app.error] == [
        "The import committed, but the dashboard could not reload the reports.",
        "Cannot read the local receivables database.",
    ]
    importer.assert_called_once_with("live")
    monkeypatch.setattr(dashboard_data, "load_reports", load)
    app.run()
    assert app.multiselect(key="overview-filter-industry").value == ["Machinery"]
    assert app.success


def test_concurrent_click_does_not_start_a_duplicate_import(local_copy):
    _, _, importer, _ = local_copy
    app = _app()
    with _IMPORT_LOCK:
        app.button(key=REFRESH_BUTTON_KEY).click().run()
    importer.assert_not_called()
    assert "A data refresh is already in progress." in [item.value for item in app.info]
    assert any(row.value == PREVIOUS_IMPORT for row in app.caption)


def test_refresh_keeps_a_selected_industry_with_no_remaining_customers(
    local_copy, client
):
    _, customer, importer, _ = local_copy
    app = _app()
    customers = client.values_batch_get.return_value["valueRanges"][0]["values"]
    industry_column = customers[0].index("Industry")
    industry = next(row[industry_column] for row in customers[1:] if row[0] == customer)
    app.multiselect(key="overview-filter-industry").set_value([industry]).run()
    assert app.metric
    for row in customers[1:]:
        if row[industry_column] == industry:
            row[industry_column] = "New synthetic industry"

    app.button(key=REFRESH_BUTTON_KEY).click().run()
    assert not app.exception
    assert app.success
    assert app.multiselect(key="overview-filter-industry").value == [industry]
    assert not app.metric
    assert "No customers match these filters." in [item.value for item in app.info]
    importer.assert_called_once_with("live")
