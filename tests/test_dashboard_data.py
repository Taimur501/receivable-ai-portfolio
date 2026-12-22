"""Integration checks for dashboard reports against a disposable SQLite database."""

import sqlite3
from contextlib import closing
from datetime import date, datetime
from pathlib import Path

import pytest

from scripts import (
    ar_aging,
    balance_report,
    collection_eligibility,
    collection_prioritization,
    customer_ar,
    dashboard_data,
)

AS_OF = date(2026, 12, 17)


@pytest.fixture
def database(tmp_path):
    path = tmp_path / "dashboard.sqlite3"
    schema = (Path(__file__).resolve().parents[1] / "scripts/schema.sql").read_text(
        encoding="utf-8"
    )
    with closing(sqlite3.connect(path)) as db, db:
        # The operational import is EUR-only. This fixture verifies pass-through
        # of another currency while keeping the real read schema intact.
        db.executescript(schema.replace(" CHECK (currency = 'EUR')", ""))
        db.execute(
            """INSERT INTO customers VALUES (
                'C', 'Example', 'IE', 'Dublin', 'Retail', 'SME', 'Example',
                'buyer@example.invalid', 30, 0, '2026-01-01', 'Active'
            )"""
        )
        db.executemany(
            """INSERT INTO invoices VALUES (
                ?, 'C', '2026-09-01', ?, 'PO', 'Example', ?, ?, 0, ?
            )""",
            [
                ("I-CANDIDATE", "2026-10-12", "EUR", 10001, 10001),
                ("I-HELD", "2026-09-15", "EUR", 20000, 20000),
                ("I-PROVISIONAL", "2026-10-12", "EUR", 12000, 12000),
                ("I-USD", "2026-10-12", "USD", 10255, 10255),
            ],
        )
        db.execute(
            """INSERT INTO disputes VALUES (
                'D', 'I-HELD', 'C', '2026-10-01', 2000, 'Example',
                'Example', 'Open', NULL, NULL
            )"""
        )
        db.execute(
            """INSERT INTO payments VALUES (
                'P', 'I-PROVISIONAL', 'C', '2026-10-01', 1000, 'EUR',
                'SEPA', 'Example', NULL
            )"""
        )
    return path


def test_reports_equal_existing_engines_and_keep_currencies_separate(database):
    reports = dashboard_data.load_reports(database=database, as_of=AS_OF)
    ledger = balance_report.read_ledger(database)
    assert ledger.customers[0].industry == "Retail"
    assert all(
        group["industry"] == "Retail"
        for group in reports.customer_analysis["customer_currency_groups"]
    )
    for result, engine in (
        (reports.ar_overview, ar_aging),
        (reports.customer_analysis, customer_ar),
        (reports.eligibility, collection_eligibility),
        (reports.prioritization, collection_prioritization),
    ):
        assert result == engine.calculate(ledger, AS_OF)
        assert result["as_of"] == reports.as_of == AS_OF
        assert all(row["as_of"] == AS_OF for row in result["invoices"])
        assert result["by_currency"]["EUR"]["verified_outstanding_cents"] == 30001
        assert result["by_currency"]["USD"]["verified_outstanding_cents"] == 10255

    decisions = {r["invoice_id"]: r for r in reports.prioritization["invoices"]}
    candidate = decisions["I-CANDIDATE"]
    assert candidate["primary_reason"] == "OVERDUE_61_90"
    assert candidate["queue_classification"] == "standard_collection"
    assert candidate["priority_position"] == 1
    assert candidate["verified_outstanding_cents"] == 10001
    held = decisions["I-HELD"]
    assert held["primary_reason"] == "OPEN_DISPUTE"
    assert held["secondary_reasons"] == ["HUMAN_REVIEW_91_PLUS"]
    assert held["stage_91_plus"] and held["priority_position"] is None
    assert decisions["I-PROVISIONAL"]["primary_reason"] == "PROVISIONAL_BALANCE"
    assert decisions["I-USD"]["primary_reason"] == "UNSUPPORTED_CURRENCY_THRESHOLD"


def test_one_snapshot_read_only(database, monkeypatch):
    before = database.read_bytes()
    before_mtime = database.stat().st_mtime_ns
    connect = sqlite3.connect
    calls = []

    def inspect_connection(uri, *, uri_enabled):
        calls.append(uri)
        db = connect(uri, uri=uri_enabled)
        try:
            with pytest.raises(sqlite3.OperationalError, match="readonly"):
                db.execute("CREATE TABLE write_probe (value INT)")
        except BaseException:
            db.close()
            raise
        return db

    monkeypatch.setattr(
        sqlite3,
        "connect",
        lambda path, *, uri: inspect_connection(path, uri_enabled=uri),
    )

    dashboard_data.load_reports(database=database, as_of=AS_OF)

    assert calls == [database.resolve().as_uri() + "?mode=ro"]
    assert database.read_bytes() == before
    assert database.stat().st_mtime_ns == before_mtime
    assert list(database.parent.iterdir()) == [database]


def test_reports_stay_on_snapshot_if_database_changes_after_read(database, monkeypatch):
    calculate = ar_aging.calculate
    original = dashboard_data.load_reports(database=database, as_of=AS_OF)

    def update_fixture_after_read(ledger, as_of):
        with closing(sqlite3.connect(database)) as db, db:
            db.execute(
                """INSERT INTO payments VALUES (
                    'P-LATER', 'I-CANDIDATE', 'C', '2026-12-17', 10001, 'EUR',
                    'SEPA', 'Example', '2026-12-17'
                )"""
            )
        return calculate(ledger, as_of)

    with monkeypatch.context() as context:
        context.setattr(ar_aging, "calculate", update_fixture_after_read)
        assert dashboard_data.load_reports(database=database, as_of=AS_OF) == original

    updated = dashboard_data.load_reports(database=database, as_of=AS_OF)
    assert (
        updated.ar_overview["by_currency"]["EUR"]["verified_outstanding_cents"] == 20000
    )
    assert (
        updated.prioritization["by_currency"]["EUR"]["by_population"][
            "standard_collection"
        ]["invoice_count"]
        == 0
    )


@pytest.mark.parametrize("as_of", [None, "2026-12-17", datetime(2026, 12, 17)])
def test_reporting_date_must_be_explicit_date(as_of, tmp_path):
    with pytest.raises(
        dashboard_data.DashboardDataError, match="Choose a reporting date"
    ):
        dashboard_data.load_reports(database=tmp_path / "missing.sqlite3", as_of=as_of)


@pytest.mark.parametrize("invalid", [False, True])
def test_unavailable_database_is_reported_without_creating_or_modifying_it(
    tmp_path, invalid
):
    path = tmp_path / "unavailable.sqlite3"
    if invalid:
        path.write_bytes(b"not a database")
    with pytest.raises(
        dashboard_data.DashboardDataError, match="local receivables database"
    ):
        dashboard_data.load_reports(database=path, as_of=AS_OF)
    if invalid:
        assert path.read_bytes() == b"not a database"
    else:
        assert not path.exists()


def test_inconsistent_invoice_data_yields_controlled_error(database):
    with closing(sqlite3.connect(database)) as db, db:
        db.execute(
            "UPDATE payments SET application_date = '2026-09-30', payment_date = '2026-09-01'"
        )
        db.execute(
            "UPDATE invoices SET invoice_date = '2026-10-01' WHERE invoice_id = 'I-PROVISIONAL'"
        )
    before = database.read_bytes()
    with pytest.raises(
        dashboard_data.DashboardDataError, match="could not be reconciled"
    ):
        dashboard_data.load_reports(database=database, as_of=AS_OF)
    assert database.read_bytes() == before


def test_mismatched_report_date_yields_controlled_error(database, monkeypatch):
    rank = collection_prioritization.rank_eligible_invoices
    monkeypatch.setattr(
        collection_prioritization,
        "rank_eligible_invoices",
        lambda eligibility: {**rank(eligibility), "as_of": date(2026, 12, 16)},
    )
    with pytest.raises(dashboard_data.DashboardDataError, match="selected date"):
        dashboard_data.load_reports(database=database, as_of=AS_OF)


def test_latest_successful_import_metadata_excludes_failed_run(database):
    with closing(sqlite3.connect(database)) as db, db:
        db.executemany(
            """INSERT INTO import_log (started_utc,finished_utc,source,status,stage)
            VALUES (?, ?, 'live', ?, ?)""",
            [
                (
                    "2026-12-17T14:00:00+00:00",
                    "2026-12-17T14:02:13+00:00",
                    "success",
                    "commit",
                ),
                (
                    "2026-12-17T15:00:00+00:00",
                    "2026-12-17T15:01:00+00:00",
                    "failed",
                    "load",
                ),
            ],
        )
    before = database.read_bytes()
    result = dashboard_data.load_reports(database=database, as_of=AS_OF)
    assert result.last_successful_import_utc.isoformat() == "2026-12-17T14:02:13+00:00"
    assert result.source_modified_utc is None
    assert database.read_bytes() == before


@pytest.mark.parametrize("finished", [None, "2026-12-17T14:02:13", "invalid"])
def test_missing_or_unreliable_import_metadata_is_unavailable(database, finished):
    with closing(sqlite3.connect(database)) as db, db:
        if finished is None:
            db.execute("DROP TABLE import_log")
        else:
            db.execute(
                """INSERT INTO import_log (started_utc,finished_utc,source,status,stage)
                VALUES ('2026-12-17T14:00:00+00:00', ?, 'live', 'success', 'commit')""",
                (finished,),
            )
    result = dashboard_data.load_reports(database=database, as_of=AS_OF)
    assert result.last_successful_import_utc is None
    assert result.source_modified_utc is None
    assert result.ar_overview["invoice_count"] == 4
