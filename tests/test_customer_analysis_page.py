"""Customer selection, report fidelity and invoice drill-down checks."""

from datetime import date

from streamlit.testing.v1 import AppTest

from dashboard_display import DEFAULT_REPORTING_DATE as AS_OF
from scripts import balance_report, dashboard_data
from scripts.invoice_balances import Customer, Dispute, Invoice, Ledger, Payment

ISSUED = date(2026, 8, 1)


def open_page(monkeypatch, ledger):
    monkeypatch.setattr(
        balance_report, "read_snapshot", lambda _: balance_report.LedgerSnapshot(ledger)
    )
    app = AppTest.from_string(
        "from customer_analysis_page import render\nfrom dashboard_display import DEFAULT_REPORTING_DATE\nrender(DEFAULT_REPORTING_DATE)"
    ).run()
    assert not app.exception
    assert app.caption[0].value == "Reporting date · 17 December 2026"
    return app


def test_select_by_id_and_preserve_invoice_decisions(monkeypatch):
    ledger = Ledger(
        (
            Invoice("A-01", "A", "EUR", ISSUED, 50001, date(2026, 12, 31)),
            Invoice("A-02", "A", "EUR", ISSUED, 29999, date(2026, 11, 25)),
            Invoice("A-03", "A", "USD", ISSUED, 100034, date(2026, 9, 2)),
            Invoice("B-01", "B", "EUR", ISSUED, 8000, date(2026, 9, 2)),
        ),
        disputes=(Dispute("D1", "A-02", "A", ISSUED, 10000),),
        customers=(Customer("A", "Same Name"), Customer("B", "Same Name")),
    )
    app = open_page(monkeypatch, ledger)
    assert app.selectbox[0].options == ["Same Name · A", "Same Name · B"]
    assert app.selectbox[0].value == "A" and app.metric

    app.selectbox[0].select("A").run()
    assert not app.exception
    assert [element.value for element in app.metric] == [
        "EUR 800.00",
        "EUR 500.01",
        "EUR 299.99",
        "N/A",
        "USD 1,000.34",
        "USD 0.00",
        "USD 1,000.34",
        "N/A",
    ]
    assert [element.value for element in app.header[:2]] == ["EUR", "USD"]
    shares = [
        item.value for item in app.markdown if item.value.startswith("Overdue share")
    ]
    assert "37.50%" in shares[0]
    assert "100.00%" in shares[1]
    report = dashboard_data.load_reports(as_of=AS_OF)
    group = report.customer_analysis["customer_currency_groups"][0]
    buckets = app.table[0].value.to_dict("records")
    assert [row["Invoices"] for row in buckets] == [
        item["count"] for item in group["verified_aging"]["buckets"].values()
    ]
    assert [row["Outstanding"] for row in buckets] == [
        "EUR 500.01",
        "EUR 299.99",
        "EUR 0.00",
        "EUR 0.00",
        "EUR 0.00",
    ]
    assert app.table[1].value["Amount"].tolist() == ["EUR 299.99", "EUR 100.00"]
    assert any("Do not add them together." in note.value for note in app.caption)

    (overdue,) = app.dataframe[0].value.to_dict("records")
    assert overdue == {
        "Invoice": "A-02",
        "Due date": date(2026, 11, 25),
        "Days past due": 22,
        "Aging bucket": "1–30",
        "Receivables outstanding": "EUR 299.99",
        "Collection reason": "Open dispute · hold",
    }
    assert app.selectbox[1].options == ["A-01", "A-02"]
    assert app.selectbox[2].options == ["A-03"]
    app.selectbox[1].select("A-02").run()
    assert not app.exception
    assert any("Open dispute references · D1" in note.value for note in app.caption)
    assert any("Friendly collection candidate" in note.value for note in app.caption)

    app.selectbox[0].select("B").run()
    assert not app.exception
    assert app.selectbox[1].value is None
    assert app.selectbox[1].options == ["B-01"]
    assert app.dataframe[0].value["Invoice"].tolist() == ["B-01"]


def test_settled_currencyless_and_empty_customers(monkeypatch):
    app = open_page(
        monkeypatch,
        Ledger(
            (Invoice("I", "A", "EUR", ISSUED, 5000, AS_OF),),
            payments=(Payment("P", "I", "A", "EUR", ISSUED, 5000, AS_OF),),
            customers=(Customer("A", "Settled"), Customer("B", "No invoices")),
        ),
    )
    app.selectbox[0].select("A").run()
    assert [item.value for item in app.metric] == ["EUR 0.00"] * 3 + ["138.0 days"]
    assert any(
        "Qualifying paid invoices in snapshot · 1" in item.value for item in app.caption
    )
    assert any(item.value.startswith("Overdue share **N/A**") for item in app.markdown)
    assert not app.dataframe
    app.selectbox[0].select("B").run()
    assert not app.metric
    assert "No invoice or payment currency" in app.info[0].value

    empty = open_page(monkeypatch, Ledger(()))
    assert not empty.selectbox
    assert "No customers are available" in empty.info[0].value


def test_multiple_disputes_do_not_double_count_and_unknown_figures_are_labeled(
    monkeypatch,
):
    app = open_page(
        monkeypatch,
        Ledger(
            (
                Invoice("I", "C", "EUR", ISSUED, 90000, date(2026, 8, 25)),
                Invoice("PENDING", "C", "EUR", ISSUED, 80000, date(2026, 8, 25)),
            ),
            payments=(Payment("P", "PENDING", "C", "EUR", ISSUED, 20000),),
            disputes=(
                Dispute("D1", "I", "C", ISSUED, 40000),
                Dispute("D2", "I", "C", ISSUED, 15000),
            ),
            customers=(Customer("C", "Example"),),
        ),
    )
    app.selectbox[0].select("C").run()
    assert app.table[1].value["Amount"].tolist() == ["EUR 900.00", "EUR 0.00"]
    assert any("possible overlaps" in note.value for note in app.caption)
    assert "Provisional invoices · 1" in app.warning[0].value
    assert app.dataframe[0].value["Invoice"].tolist() == ["I"]

    app.selectbox[1].select("PENDING").run()
    assert not app.exception
    assert any("EUR 600.00 to EUR 800.00" in item.value for item in app.warning)
    assert "Unavailable" in app.table[2].value["Receivables outstanding"].tolist()


def test_database_error_is_displayed(monkeypatch, tmp_path):
    load = dashboard_data.load_reports
    monkeypatch.setattr(
        dashboard_data,
        "load_reports",
        lambda *, as_of: load(as_of=as_of, database=tmp_path / "missing.sqlite3"),
    )
    app = AppTest.from_string(
        "from customer_analysis_page import render\nfrom dashboard_display import DEFAULT_REPORTING_DATE\nrender(DEFAULT_REPORTING_DATE)"
    ).run()
    assert not app.exception
    assert "Cannot open the local receivables database." in app.error[0].value
