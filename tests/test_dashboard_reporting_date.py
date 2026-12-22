"""Verify one date and a fresh snapshot through the Streamlit app."""

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from dashboard_display import DEFAULT_REPORTING_DATE
from dashboard_view import _timestamp
from scripts import balance_report, dashboard_data, sqlite_etl
from scripts.invoice_balances import Invoice, Ledger, Payment

APP = Path(__file__).resolve().parents[1] / "app.py"
PAGES = {
    "ar_overview_page.py": "AR Overview",
    "customer_analysis_page.py": "Customer Analysis",
    "collection_worklist_page.py": "Collection Worklist",
    "exceptions_review_page.py": "Exceptions & Review",
}
ISSUED = date(2026, 8, 1)
INVOICE = Invoice("I", "C", "EUR", ISSUED, 5000, date(2026, 11, 17))


def test_same_date_persists_through_all_pages_with_one_load_per_render(monkeypatch):
    load = dashboard_data.load_reports
    calls = []

    def spy(*, as_of, **options):
        calls.append(as_of)
        return load(as_of=as_of, **options)

    monkeypatch.setattr(dashboard_data, "load_reports", spy)
    monkeypatch.setattr(
        balance_report,
        "read_snapshot",
        lambda _, **options: balance_report.LedgerSnapshot(Ledger((INVOICE,))),
    )
    app = AppTest.from_file(str(APP)).run()
    assert calls == [min(date.today(), DEFAULT_REPORTING_DATE)]
    historical = date(1800, 1, 1)
    app.date_input[0].set_value(historical).run()
    assert "No receivables are available" in app.info[0].value
    for path, title in PAGES.items():
        before = len(calls)
        app.switch_page(path).run()
        assert len(app.date_input) == 1
        assert app.date_input[0].value == historical
        assert app.title[0].value == title
        assert app.caption[0].value == "Reporting date · 01 January 1800"
        assert not app.exception
        assert calls[before:] == [historical]
        assert app.caption[1].value == "Last successful local import · Unavailable"


def test_future_date_is_never_passed_to_reporting_engine(monkeypatch):
    calls = []
    load = dashboard_data.load_reports

    def spy(*, as_of):
        calls.append(as_of)
        return load(as_of=as_of)

    monkeypatch.setattr(dashboard_data, "load_reports", spy)
    monkeypatch.setattr(
        balance_report,
        "read_snapshot",
        lambda _: balance_report.LedgerSnapshot(Ledger(())),
    )
    today = date.today()
    app = AppTest.from_file(str(APP)).run()
    assert app.date_input[0].proto.max == today.isoformat()
    assert app.date_input[0].proto.min == date.min.isoformat()
    app.date_input[0].set_value(today + timedelta(days=1)).run()
    assert not app.exception
    assert all(as_of <= today for as_of in calls)


def test_default_uses_today_when_previous_default_would_be_future():
    app = AppTest.from_string(
        """from datetime import date
from dashboard_view import select_reporting_date
select_reporting_date(date(2026, 12, 1))
"""
    ).run()
    assert app.date_input[0].value == date(2026, 12, 1)


def test_new_date_load_failure_replaces_previous_results(monkeypatch, tmp_path):
    imported = tmp_path / "imported.sqlite3"
    missing = tmp_path / "missing.sqlite3"
    sqlite_etl.run("offline", imported)
    original = imported.read_bytes()
    load = dashboard_data.load_reports
    old_date = min(date.today(), DEFAULT_REPORTING_DATE)

    def use_fixture(*, as_of):
        return load(as_of=as_of, database=imported if as_of == old_date else missing)

    monkeypatch.setattr(dashboard_data, "load_reports", use_fixture)
    app = AppTest.from_file(str(APP)).run()
    assert app.metric and app.table and not app.error
    app.date_input[0].set_value(old_date - timedelta(days=1)).run()
    assert "Cannot open the local receivables database." in app.error[0].value
    assert not app.metric and not app.table
    assert not any("Last successful local import" in item.value for item in app.caption)
    assert imported.read_bytes() == original and not missing.exists()


def test_same_date_rereads_snapshot_and_verified_zero_is_a_valid_result(monkeypatch):
    finish = datetime(2026, 12, 19, 16, 1, 2, tzinfo=UTC)
    snapshots = iter(
        (
            balance_report.LedgerSnapshot(Ledger((INVOICE,)), finish),
            balance_report.LedgerSnapshot(
                Ledger(
                    (INVOICE,),
                    (Payment("P", "I", "C", "EUR", ISSUED, 5000, ISSUED),),
                )
            ),
        )
    )
    monkeypatch.setattr(balance_report, "read_snapshot", lambda _: next(snapshots))
    app = AppTest.from_file(str(APP)).run()
    assert app.metric[0].value == "EUR 50.00"
    assert app.caption[1].value == (
        "Last successful local import · 19 December 2026 17:01:02 CET"
    )
    as_of = app.date_input[0].value
    app.run()
    assert app.date_input[0].value == as_of
    assert app.metric[0].value == "EUR 0.00"
    assert app.metric[2].value == "N/A"
    assert not app.error
    assert app.caption[1].value == ("Last successful local import · Unavailable")


@pytest.mark.parametrize(
    ("timestamp", "shown"),
    [
        ("2026-03-29T00:59:59+00:00", "29 March 2026 01:59:59 CET"),
        ("2026-03-29T01:00:00+00:00", "29 March 2026 03:00:00 CEST"),
        ("2026-07-12T12:30:00+00:00", "12 July 2026 14:30:00 CEST"),
        ("2026-10-25T00:59:59+00:00", "25 October 2026 02:59:59 CEST"),
        ("2026-10-25T01:00:00+00:00", "25 October 2026 02:00:00 CET"),
    ],
)
def test_import_display_converts_aware_utc_to_berlin(timestamp, shown):
    value = datetime.fromisoformat(timestamp)
    assert _timestamp(value) == shown
    assert value.isoformat() == timestamp
