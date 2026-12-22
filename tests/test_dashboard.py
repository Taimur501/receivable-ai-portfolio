"""Verify AR Overview presentation with synthetic reporting inputs."""

import json
from datetime import date
from pathlib import Path

import pyarrow as pa
from streamlit.testing.v1 import AppTest

from dashboard_display import DEFAULT_REPORTING_DATE
from scripts import balance_report, dashboard_data
from scripts.invoice_balances import Customer, Invoice, Ledger, Payment

APP = Path(__file__).resolve().parents[1] / "app.py"
ISSUED = date(2026, 9, 1)


def open_app(monkeypatch, ledger):
    monkeypatch.setattr(
        balance_report, "read_snapshot", lambda _: balance_report.LedgerSnapshot(ledger)
    )
    app = AppTest.from_file(str(APP)).run()
    assert not app.exception
    assert [element.value for element in app.title] == ["AR Overview"]
    assert app.caption[0].value == "Reporting date · 17 December 2026"
    return app


def test_overview_displays_exact_metrics_and_separate_currency_aging(monkeypatch):
    app = open_app(
        monkeypatch,
        Ledger(
            (
                Invoice("I1", "C", "EUR", ISSUED, 50001, date(2026, 12, 31)),
                Invoice("I2", "C", "EUR", ISSUED, 29999, date(2026, 11, 25)),
                Invoice("I3", "C", "USD", ISSUED, 100034, date(2026, 9, 2)),
            ),
            customers=(Customer("C", "Example"),),
        ),
    )
    reports = dashboard_data.load_reports(as_of=DEFAULT_REPORTING_DATE)
    assert (
        next(
            item.value
            for item in app.markdown
            if item.value.startswith("Customers in scope")
        )
        == "Customers in scope **1** · Invoices at the reporting date **3**"
    )
    assert [element.value for element in app.metric] == [
        "EUR 800.00",
        "EUR 299.99",
        "37.50%",
        "N/A",
        "N/A",
        "USD 1,000.34",
        "USD 1,000.34",
        "100.00%",
        "N/A",
        "N/A",
    ]
    charts = app.get("vega_lite_chart")
    assert len(charts) == len(app.table) == 2
    for currency, chart, table in zip(("EUR", "USD"), charts, app.table, strict=True):
        buckets = reports.customer_analysis["by_currency"][currency]["verified_aging"][
            "buckets"
        ]
        rows = table.value.to_dict("records")
        assert [row["Bucket"] for row in rows] == list(buckets)
        assert [row["Invoices"] for row in rows] == [
            b["count"] for b in buckets.values()
        ]
        assert rows[-1]["Outstanding"] == (
            "EUR 0.00" if currency == "EUR" else "USD 1,000.34"
        )
        spec = json.loads(chart.proto.spec)
        assert spec["encoding"]["x"]["title"] == f"Outstanding ({currency})"
        assert spec["encoding"]["y"]["sort"] is None
        chart_rows = pa.ipc.open_stream(chart.proto.datasets[0].data.data).read_all()
        assert chart_rows["Bucket"].to_pylist() == list(buckets)
        assert chart_rows["Outstanding"].to_pylist() == [
            item["outstanding_cents"] / 100 for item in buckets.values()
        ]


def test_empty_database_has_an_explanation_and_no_financial_figures(monkeypatch):
    app = open_app(monkeypatch, Ledger(()))
    assert [element.value for element in app.info] == [
        "No receivables are available for this reporting date and customer scope."
    ]
    assert not app.metric and not app.get("vega_lite_chart")


def test_settled_invoice_has_zero_ar_and_unavailable_overdue_ratio(monkeypatch):
    app = open_app(
        monkeypatch,
        Ledger(
            (Invoice("I", "C", "EUR", ISSUED, 5000, DEFAULT_REPORTING_DATE),),
            payments=(
                Payment("P", "I", "C", "EUR", ISSUED, 5000, DEFAULT_REPORTING_DATE),
            ),
        ),
    )
    assert [element.value for element in app.metric] == [
        "EUR 0.00",
        "EUR 0.00",
        "N/A",
        "N/A",
        "N/A",
    ]


def test_unclassified_and_provisional_invoices_are_distinguished(monkeypatch):
    app = open_app(
        monkeypatch,
        Ledger(
            (
                Invoice("I1", "C", "EUR", ISSUED, 5000),
                Invoice("I2", "C", "EUR", ISSUED, 20000, DEFAULT_REPORTING_DATE),
            ),
            payments=(Payment("P", "I2", "C", "EUR", ISSUED, 5000),),
        ),
    )
    assert app.metric[0].value == "EUR 50.00"
    assert app.warning[0].value == (
        "Provisional invoices: 1. Their balances are excluded from the receivables totals shown above."
    )
    assert "EUR 50.00" in app.info[0].value


def test_missing_database_shows_a_friendly_error(tmp_path, monkeypatch):
    missing = tmp_path / "missing.sqlite3"
    load = dashboard_data.load_reports
    monkeypatch.setattr(
        dashboard_data,
        "load_reports",
        lambda *, as_of: load(as_of=as_of, database=missing),
    )
    app = AppTest.from_file(str(APP)).run()
    assert not app.exception
    assert "Cannot open the local receivables database." in app.error[0].value
    assert not missing.exists()
