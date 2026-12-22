"""Verify the exception page against the existing collection report."""

from datetime import date, timedelta

import streamlit as st
from streamlit.testing.v1 import AppTest

from dashboard_display import DEFAULT_REPORTING_DATE as AS_OF
from review_workflow_preview import _legal_draft, _reminder_blockers
from scripts import balance_report, dashboard_data
from scripts.invoice_balances import (
    Credit,
    Customer,
    Dispute,
    Invoice,
    Ledger,
    Payment,
    Promise,
)

ISSUED = date(2026, 8, 1)
DAY = timedelta(days=1)


def invoice(key, days, cents=10001, currency="EUR"):
    return Invoice(key, "C", currency, ISSUED, cents, AS_OF - days * DAY)


def open_page(monkeypatch, ledger, descriptions=None):
    monkeypatch.setattr(
        balance_report,
        "read_snapshot",
        lambda _, **kw: balance_report.LedgerSnapshot(
            ledger, dispute_descriptions=descriptions or {}
        ),
    )
    app = AppTest.from_string(
        "from exceptions_review_page import render\nfrom dashboard_display import DEFAULT_REPORTING_DATE\nrender(DEFAULT_REPORTING_DATE)"
    ).run()
    assert not app.exception
    assert app.title[0].value == "Exceptions & Review"
    assert app.caption[0].value == "Reporting date · 17 December 2026"
    return app


def test_separated_populations_and_evidence_from_report(monkeypatch):
    app = open_page(
        monkeypatch,
        Ledger(
            (
                invoice("HUMAN", 92),
                invoice("HOLD", 91, 15001),
                invoice("DATA", 16),
                invoice("READY", 60),
                invoice("CURRENT", 0),
                invoice("USD", 20, 100034, "USD"),
            ),
            customers=(Customer("C", "Example"),),
            disputes=(
                Dispute("D", "HOLD", "C", ISSUED, 5000),
                Dispute("SECOND", "DATA", "C", ISSUED, 5000),
            ),
            promises=(
                Promise("M1", "HOLD", "C", ISSUED, AS_OF),
                Promise("M0", "HOLD", "C", ISSUED, AS_OF - DAY),
                Promise("M2", "DATA", "C", ISSUED, None, confirmed=False),
            ),
        ),
        {
            ("HOLD", "C", "D"): "Quantity differs from purchase order.",
            ("DATA", "C", "SECOND"): "Delivery evidence under review.",
            ("DATA", "WRONG", "SECOND"): "Unrelated description",
        },
    )
    report = dashboard_data.load_reports(as_of=AS_OF).prioritization
    expected = [
        row
        for row in report["invoices"]
        if row["queue_classification"] in {"human_review", "hold", "data_review"}
    ]
    assert [row.value for row in app.header] == ["EUR", "USD"]
    assert [table.value["Invoice"].iloc[0] for table in app.dataframe] == [
        "HUMAN",
        "HOLD",
        "DATA",
        "USD",
    ]
    assert {row["invoice_id"] for row in expected} == {
        table.value["Invoice"].iloc[0] for table in app.dataframe
    }
    assert app.dataframe[0].value["Primary reason"].tolist() == [
        "91+ days · human review"
    ]
    held = app.dataframe[1].value.to_dict("records")[0]
    assert all(table.value["Select"].eq(False).all() for table in app.dataframe)
    assert held == {
        "Select": False,
        "Invoice": "HOLD",
        "Customer": "Example · C",
        "Receivables outstanding": "EUR 150.01",
        "Days past due": 91,
        "Primary reason": "Open dispute · hold",
        "Additional reasons": "Active payment promise · hold, 91+ days · human review, Payment promise expired",
        "Open dispute IDs": "D",
        "Dispute descriptions": "D · Quantity differs from purchase order.",
    }
    review = app.dataframe[2].value.iloc[0]
    assert review["Affected record IDs"] == "M2"
    assert "Open dispute · hold" in review["Additional reasons"]
    assert set(review.index).isdisjoint(
        {"Additional hold blockers", "Balance status", "Provisional outstanding range"}
    )
    assert "unconfirmed" in review["Evidence issue"]
    assert app.dataframe[3].value["Receivables outstanding"].tolist() == [
        "USD 1,000.34"
    ]
    assert app.dataframe[3].value["Primary reason"].tolist() == [
        "Currency threshold undefined · data review"
    ]
    assert all("Rank" not in table.value for table in app.dataframe)
    assert not app.button

    assert not app.selectbox
    assert not any("mock summary" in item.value.lower() for item in app.markdown)
    held_row = next(row for row in report["invoices"] if row["invoice_id"] == "HOLD")
    assert _reminder_blockers(held_row) == [
        "Open dispute · hold",
        "Active payment promise · hold",
        "91+ days · human review",
    ]


def test_provisional_bounds_and_empty_sections(monkeypatch):
    app = open_page(
        monkeypatch,
        Ledger(
            (invoice("I", 91, 80000),),
            payments=(Payment("P", "I", "C", "EUR", ISSUED, 20000),),
            credits=(Credit("N", "I", "C", "EUR", ISSUED, 10000, "Approved"),),
        ),
    )
    text = [item.value for item in app.markdown]
    assert "No invoices are assigned to human review." in text
    assert "No invoices are on hold." in text
    assert app.dataframe[0].value["Receivables outstanding"].tolist() == ["Unavailable"]
    assert app.dataframe[0].value["Primary reason"].tolist() == [
        "Provisional balance · data review"
    ]
    assert app.dataframe[0].value["Evidence issue"].tolist() == [
        "P · application date missing; N · approval date missing"
    ]
    assert (
        app.dataframe[0]
        .value["Review required"]
        .str.contains("source transaction")
        .all()
    )

    assert not app.selectbox
    assert app.dataframe[0].value["Affected record IDs"].tolist() == ["P, N"]


def test_empty_review_with_eligible_invoices(monkeypatch):
    app = open_page(monkeypatch, Ledger((invoice("ELIGIBLE", 25),)))
    assert not app.dataframe and not app.selectbox
    assert "No invoices require human review" in app.info[0].value


def test_unavailable_database_message(monkeypatch, tmp_path):
    load = dashboard_data.load_reports
    monkeypatch.setattr(
        dashboard_data,
        "load_reports",
        lambda *, as_of, **kwargs: load(
            as_of=as_of, database=tmp_path / "missing.sqlite3", **kwargs
        ),
    )
    app = AppTest.from_string(
        "from exceptions_review_page import render\nfrom dashboard_display import DEFAULT_REPORTING_DATE\nrender(DEFAULT_REPORTING_DATE)"
    ).run()
    assert not app.exception
    assert "Cannot open the local receivables database." in app.error[0].value
    assert not app.dataframe


def test_preview_selection_totals_keep_queues_and_currencies_independent(monkeypatch):
    dataframe = st.data_editor
    chosen = {"EUR-human_review": [1], "EUR-hold": [0], "USD-data_review": [0]}

    def select_rows(data, **options):
        dataframe(data, **options)
        key = options["key"]
        indexes = next(
            (positions for label, positions in chosen.items() if f"-{label}-" in key),
            [],
        )
        return [{**item, "Select": index in indexes} for index, item in enumerate(data)]

    monkeypatch.setattr(st, "data_editor", select_rows)
    app = open_page(
        monkeypatch,
        Ledger(
            (
                invoice("H01", 100, 10001),
                invoice("H02", 105, 12002),
                invoice("HOLD", 20, 6000),
                invoice("USD", 20, 8012, "USD"),
            ),
            disputes=(Dispute("D01", "HOLD", "C", ISSUED, 5000),),
        ),
    )
    summary = [line.value for line in app.markdown if "Selected invoices" in line.value]
    assert summary == [
        "Selected invoices **1** · Receivables outstanding **EUR 120.02**",
        "Selected invoices **1** · Receivables outstanding **EUR 60.00**",
        "Selected invoices **1** · Receivables outstanding **USD 80.12**",
    ]
    text = _legal_draft(app.dataframe[0].value.iloc[[1]].to_dict("records"))
    assert "H02" in text and "H01" not in text and "91+ days" in text
    assert app.table[0].value["Why reminders are blocked"].tolist() == [
        "Open dispute · hold"
    ]


def test_data_review_previews_require_explicit_hold_reason(monkeypatch):
    action = "Resolve issue"
    dataframe = st.data_editor

    def choose_invoice(data, **options):
        dataframe(data, **options)
        return [{**item, "Select": index == 0} for index, item in enumerate(data)]

    monkeypatch.setattr(st, "data_editor", choose_invoice)
    monkeypatch.setattr(st, "segmented_control", lambda *args, **kwargs: action)
    app = open_page(monkeypatch, Ledger((invoice("USD-1", 10, currency="USD"),)))
    assert not app.exception
    assert (
        "USD · approved collection threshold unavailable"
        in app.table[0].value["Evidence issue"].tolist()
    )
    assert not app.checkbox
    action = "Send to On Hold"
    app.run()
    assert app.checkbox[0].disabled
    app.text_input[0].set_value("Confirm agreement with finance").run()
    assert not app.checkbox[0].disabled
    assert not any("reason confirmed" in item.value for item in app.info)
    app.checkbox[0].check().run()
    assert any("remain in Data Review" in item.value for item in app.info)
    assert app.dataframe[0].value["Invoice"].tolist() == ["USD-1"]


def test_resume_requires_current_candidate_without_any_blockers():
    current = {
        "primary_reason": "OVERDUE_1_30",
        "secondary_reasons": [],
        "stage_91_plus": False,
        "eligibility_status": "candidate",
    }
    assert not _reminder_blockers(current)
    for reason in ("OPEN_DISPUTE", "ACTIVE_PAYMENT_PROMISE", "PROVISIONAL_BALANCE"):
        assert _reminder_blockers({**current, "secondary_reasons": [reason]})
    assert _reminder_blockers({**current, "stage_91_plus": True})
    assert _reminder_blockers(None)


def test_date_or_new_import_changes_selection_identity(monkeypatch):
    from datetime import UTC, datetime

    snapshot = balance_report.LedgerSnapshot(Ledger((invoice("HUMAN", 110),)))
    keys = []
    dataframe = st.data_editor

    def capture(data, **options):
        keys.append(options["key"])
        return dataframe(data, **options)

    monkeypatch.setattr(st, "data_editor", capture)
    monkeypatch.setattr(balance_report, "read_snapshot", lambda *args, **kw: snapshot)
    # The fixture has one human review invoice on both dates.
    app = AppTest.from_string(
        "import streamlit as st\nfrom datetime import date\n"
        "from exceptions_review_page import render\n"
        "render(st.date_input('Date', value=date(2026, 12, 17)))"
    ).run()
    app.date_input[0].set_value(AS_OF - DAY).run()
    snapshot = balance_report.LedgerSnapshot(
        snapshot.ledger, datetime(2026, 12, 18, tzinfo=UTC)
    )
    app.run()
    assert not app.exception and len(set(keys)) == 3
