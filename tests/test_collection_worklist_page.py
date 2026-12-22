"""Verify the collection worklist presents the authoritative priority report."""

from datetime import date, timedelta

from streamlit.testing.v1 import AppTest

from dashboard_display import DEFAULT_REPORTING_DATE as AS_OF
from scripts import balance_report, dashboard_data
from scripts.invoice_balances import (
    Customer,
    Dispute,
    Invoice,
    Ledger,
    Payment,
    Promise,
)

ISSUED = date(2026, 8, 1)
DAY = timedelta(days=1)


def invoice(key, days, cents, currency="EUR"):
    return Invoice(key, "C", currency, ISSUED, cents, AS_OF - days * DAY)


def open_page(monkeypatch, ledger):
    monkeypatch.setattr(
        balance_report, "read_snapshot", lambda _: balance_report.LedgerSnapshot(ledger)
    )
    app = AppTest.from_string(
        "from collection_worklist_page import render\nfrom dashboard_display import DEFAULT_REPORTING_DATE\nrender(DEFAULT_REPORTING_DATE)"
    ).run()
    assert not app.exception
    assert app.title[0].value == "Collection Worklist"
    assert app.caption[0].value == "Reporting date · 17 December 2026"
    return app


def test_rank_order_balances_and_explanations_come_from_report(monkeypatch):
    app = open_page(
        monkeypatch,
        Ledger(
            (
                invoice("A-FRIENDLY", 20, 900_000),
                invoice("Y-URGENT", 77, 5000),
                invoice("Z-URGENT", 67, 5001),
                invoice("B-PRE", -7, 100000),
            ),
            customers=(Customer("C", "Example"),),
        ),
    )
    report = dashboard_data.load_reports(as_of=AS_OF).prioritization
    candidates = [
        row
        for row in report["invoices"]
        if row["queue_classification"] == "standard_collection"
    ]
    table = app.dataframe[0].value
    assert table["Invoice"].tolist() == [row["invoice_id"] for row in candidates]
    assert table["Rank"].tolist() == [1, 2, 3, 4]
    assert table["Receivables outstanding"].tolist() == [
        "EUR 50.01",
        "EUR 50.00",
        "EUR 9,000.00",
        "EUR 1,000.00",
    ]
    assert table["Customer"].tolist() == ["Example · C"] * 4
    assert table["Days past due"].tolist() == [67, 77, 20, -7]
    assert table["Aging bucket"].tolist() == ["61–90", "61–90", "1–30", "Current"]
    assert table["Stage"].tolist() == ["Urgent", "Urgent", "Friendly", "Pre-due"]
    assert table["Eligibility reason"].tolist() == [
        "Urgent collection candidate",
        "Urgent collection candidate",
        "Friendly collection candidate",
        "Pre-due candidate",
    ]
    assert candidates[0]["priority_explanation"] in [
        item.value for item in app.markdown
    ]
    app.selectbox[0].select("B-PRE").run()
    assert not app.exception
    assert candidates[-1]["priority_explanation"] in [
        item.value for item in app.markdown
    ]


def test_review_and_holds_are_separate_and_unranked_in_each_currency(monkeypatch):
    app = open_page(
        monkeypatch,
        Ledger(
            (
                invoice("RANKED", 68, 5000),
                invoice("HUMAN", 95, 50100),
                invoice("HELD-91", 94, 70100),
                invoice("PROMISE", 25, 10000),
                invoice("PROVISIONAL", 16, 20000),
                invoice("USD", 20, 12345, "USD"),
                invoice("EXCLUDED", 50, 4999),
                invoice("CURRENT", 0, 10000),
            ),
            disputes=(Dispute("D", "HELD-91", "C", ISSUED, 5000),),
            promises=(Promise("M", "PROMISE", "C", ISSUED, AS_OF),),
            payments=(Payment("P", "PROVISIONAL", "C", "EUR", ISSUED, 5000),),
        ),
    )
    assert [element.value for element in app.header] == ["EUR"]
    assert not app.expander[1:]
    assert len(app.dataframe) == 1
    assert app.dataframe[0].value["Invoice"].tolist() == ["RANKED"]


def test_filters_combine_without_changing_original_ranks(monkeypatch):
    app = open_page(
        monkeypatch,
        Ledger(
            (
                invoice("A-FRIENDLY", 20, 900_000),
                invoice("Y-URGENT", 77, 5000),
                invoice("Z-URGENT", 67, 5001),
                invoice("B-PRE", -7, 100000),
            ),
            customers=(Customer("C", "Example"),),
        ),
    )
    app.text_input(key="worklist-filter-customer").set_value("EXAMP").run()
    app.multiselect(key="worklist-filter-stage").set_value(["urgent"]).run()
    app.multiselect(key="worklist-filter-bucket").set_value(["61–90"]).run()
    app.multiselect(key="worklist-filter-reason").set_value(["OVERDUE_61_90"]).run()
    app.multiselect(key="worklist-filter-currency").set_value(["EUR"]).run()
    app.number_input(key="worklist-filter-Receivables outstanding-Max").set_value(
        50.0
    ).run()
    app.number_input(key="worklist-filter-Days past due-Min").set_value(75).run()
    app.number_input(key="worklist-filter-Priority rank-Min").set_value(2).run()
    app.text_input(key="worklist-filter-invoice").set_value("y-ur").run()
    assert app.dataframe[0].value["Invoice"].tolist() == ["Y-URGENT"]
    assert app.dataframe[0].value["Rank"].tolist() == [2]
    assert any("Visible invoices **1 of 4**" in item.value for item in app.markdown)
    assert any(
        "Receivables outstanding shown **EUR 50.00**" in item.value
        for item in app.markdown
    )
    app.number_input(key="worklist-filter-Priority rank-Max").set_value(1).run()
    assert not app.dataframe and app.warning
    app.button(key="worklist-clear-filters").click().run()
    assert not app.exception
    assert app.dataframe[0].value["Rank"].tolist() == [1, 2, 3, 4]


def test_empty_worklist(monkeypatch):
    app = open_page(monkeypatch, Ledger(()))
    assert [item.value for item in app.info] == [
        "No eligible invoices are available for this reporting date."
    ]
    assert not app.dataframe and not app.selectbox


def test_unavailable_database_message(monkeypatch, tmp_path):
    load = dashboard_data.load_reports
    monkeypatch.setattr(
        dashboard_data,
        "load_reports",
        lambda *, as_of: load(as_of=as_of, database=tmp_path / "missing.sqlite3"),
    )
    app = AppTest.from_string(
        "from collection_worklist_page import render\nfrom dashboard_display import DEFAULT_REPORTING_DATE\nrender(DEFAULT_REPORTING_DATE)"
    ).run()
    assert not app.exception
    assert "Cannot open the local receivables database." in app.error[0].value
    assert not app.dataframe


def test_ai_brief_requires_click_and_current_selection(monkeypatch):
    from datetime import UTC, datetime
    from unittest.mock import Mock

    from scripts import gemini_case_brief

    ledger = Ledger(
        (
            invoice("READY1", 10, 5000),
            invoice("READY2", 16, 7200),
            invoice("HELD", 20, 8000),
        ),
        disputes=(Dispute("D", "HELD", "C", ISSUED, 5000),),
    )
    imported = datetime(2026, 12, 18, tzinfo=UTC)
    reads = []

    def snapshot(*args, **kwargs):
        reads.append(kwargs)
        return balance_report.LedgerSnapshot(ledger, imported)

    provider = Mock(
        return_value=gemini_case_brief.CaseBrief(
            "Fixture summary",
            ("READY1 · Invoice",),
            "No email",
            gemini_case_brief.CHECKS[0],
        )
    )
    monkeypatch.setattr(balance_report, "read_snapshot", snapshot)
    monkeypatch.setattr(gemini_case_brief, "generate", provider)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    app = AppTest.from_string(
        "from datetime import date\nimport streamlit as st\nfrom collection_worklist_page import render\n"
        "render(st.date_input('Date', value=date(2026, 12, 17)))"
    ).run()
    selection = app.selectbox(key="worklist-ai-invoice")
    assert set(selection.options) == {"READY1", "READY2"}
    assert next(
        item for item in app.button if item.label == "Generate AI case brief"
    ).disabled
    assert any("Gemini setup needed" in msg.value for msg in app.info)
    provider.assert_not_called()

    monkeypatch.setenv("GEMINI_API_KEY", "mock-test-key")
    selection.select("READY1").run()
    app.checkbox[0].check().run()
    provider.assert_not_called()
    original = app.dataframe[0].value.copy()
    next(
        item for item in app.button if item.label == "Generate AI case brief"
    ).click().run()
    assert not app.exception
    assert any(item.value == "Fixture summary" for item in app.text)
    provider.assert_called_once()
    assert provider.call_args.args[0]["invoice_id"] == "READY1"
    assert reads[-1]["case_invoice_ids"] == ("READY1",)
    assert app.dataframe[0].value.equals(original)
    imported = datetime(2026, 12, 19, tzinfo=UTC)
    app.run()
    assert not app.text
    provider.assert_called_once()
    app.selectbox(key="worklist-ai-invoice").select("READY2").run()
    assert not app.text and not app.checkbox[0].value
