"""Verify the customer dimension filters against existing report outputs."""

from datetime import date
from pathlib import Path

from streamlit.testing.v1 import AppTest

from dashboard_customer_scope import (
    BREAKDOWNS,
    aging_breakdown,
    currency_groups,
    customer_groups,
    filter_options,
    matching_customer_ids,
    overview_totals,
)
from dashboard_display import DEFAULT_REPORTING_DATE as AS_OF
from scripts import balance_report, dashboard_data
from scripts.invoice_balances import Customer, Invoice, Ledger, Payment

APP = Path(__file__).resolve().parents[1] / "app.py"
ISSUED = date(2026, 8, 1)


def invoice(
    key, customer, cents, currency="EUR", *, issued=ISSUED, due=date(2026, 11, 25)
):
    return Invoice(key, customer, currency, issued, cents, due)


def use_ledger(monkeypatch, ledger):
    monkeypatch.setattr(
        balance_report, "read_snapshot", lambda _: balance_report.LedgerSnapshot(ledger)
    )


def test_industry_and_segment_dimension_intersection(monkeypatch):
    customers = (
        Customer("A", "A", "Germany", "Small", "Retail"),
        Customer("B", "B", "Austria", "Large", "Manufacturing"),
        Customer("C", "C", "France", "Small", "Retail"),
        Customer("D", "D", "Canada", "Small"),
        Customer("E", "E", None),
    )
    use_ledger(monkeypatch, Ledger((), customers=customers))
    groups = customer_groups(dashboard_data.load_reports(as_of=AS_OF).customer_analysis)
    options = filter_options(groups)
    assert set(options) == {"industry", "segment"}
    assert set(options["industry"]) == {"Retail", "Manufacturing", "Unclassified"}
    assert matching_customer_ids(
        groups,
        {
            "industry": ["Retail", "Manufacturing"],
            "segment": ["Small"],
        },
    ) == {"A", "C"}
    assert matching_customer_ids(
        groups, {"industry": ["Unclassified"], "segment": ["Small"]}
    ) == {"D"}


def test_overview_filters_reconcile_and_honor_reporting_date(monkeypatch):
    use_ledger(
        monkeypatch,
        Ledger(
            (
                invoice("A1", "A", 50001, due=date(2026, 12, 31)),
                invoice("A2", "A", 29999),
                invoice("A3", "A", 11000, "USD"),
                invoice(
                    "AF", "A", 5000, issued=date(2026, 12, 17), due=date(2026, 12, 31)
                ),
                invoice("B1", "B", 90000),
            ),
            customers=(
                Customer("A", "Alpha", "Germany", "Small", "Retail"),
                Customer("B", "Beta", "France", "Large", "Wholesale"),
            ),
        ),
    )
    historical = date(2026, 12, 16)
    app = AppTest.from_file(str(APP)).run()
    app.session_state["overview-aging-breakdown"] = "region"
    app.date_input[0].set_value(historical).run()
    assert [widget.label for widget in app.multiselect] == [
        "Industry",
        "Customer segment",
    ]
    breakdown = app.selectbox(key="overview-aging-breakdown")
    assert breakdown.options == ["None", "Customer segment", "Industry"]
    assert breakdown.value is None
    app.multiselect(key="overview-filter-industry").set_value(["Retail"]).run()
    assert app.date_input[0].value == historical
    assert [metric.value for metric in app.metric] == [
        "EUR 800.00",
        "EUR 299.99",
        "37.50%",
        "N/A",
        "N/A",
        "USD 110.00",
        "USD 110.00",
        "100.00%",
        "N/A",
        "N/A",
    ]
    assert (
        next(
            item.value
            for item in app.markdown
            if item.value.startswith("Customers in scope")
        )
        == "Customers in scope **1** · Invoices at the reporting date **3**"
    )
    assert any(
        "Before filters · 2 customers · 4 invoices" in item.value
        for item in app.caption
    )
    eur = app.table[0].value.to_dict("records")
    assert [row["Invoices"] for row in eur] == [1, 1, 0, 0, 0]
    assert [row["Outstanding"] for row in eur] == [
        "EUR 500.01",
        "EUR 299.99",
        "EUR 0.00",
        "EUR 0.00",
        "EUR 0.00",
    ]
    assert len(app.get("vega_lite_chart")) == 2

    app.multiselect(key="overview-filter-segment").set_value(["Large"]).run()
    assert "No customers match these filters." in [item.value for item in app.info]
    assert not app.metric and not app.get("vega_lite_chart")
    app.button(key="overview-clear-filters").click().run()
    assert [item.value for item in app.multiselect] == [[], []]
    assert app.date_input[0].value == historical
    assert app.metric[0].value == "EUR 1,700.00"

    report = dashboard_data.load_reports(as_of=historical).customer_analysis
    groups = customer_groups(report)
    for currency, rows in currency_groups(groups, set(groups)).items():
        totals = overview_totals(rows)
        expected = report["by_currency"][currency]
        for field in totals.keys() - {"verified_aging"}:
            assert totals[field] == expected[field]
        assert (
            totals["verified_aging"]["buckets"] == expected["verified_aging"]["buckets"]
        )


def test_top_10_is_currency_specific_and_search_is_independent_of_rank_and_filters(
    monkeypatch,
):
    customers = tuple(
        Customer(f"C{i:02}", f"Customer {i}", "Germany", "Small", "Retail")
        for i in range(12)
    ) + (Customer("Z", "Zero Customer", "France", "Large", "Wholesale"),)
    invoices = tuple(invoice(f"I{i:02}", f"C{i:02}", 10000) for i in range(12)) + (
        invoice("U", "C11", 30000, "USD"),
        invoice("ZERO", "Z", 5000),
        invoice("UNCERTAIN", "C11", 20000),
    )
    ledger = Ledger(
        invoices[::-1],
        payments=(
            Payment("SETTLED", "ZERO", "Z", "EUR", ISSUED, 5000, ISSUED),
            Payment("MISSING", "UNCERTAIN", "C11", "EUR", ISSUED, 10000),
        ),
        customers=customers[::-1],
    )
    use_ledger(monkeypatch, ledger)
    app = (
        AppTest.from_file(str(APP)).run().switch_page("customer_analysis_page.py").run()
    )
    assert [widget.label for widget in app.multiselect] == [
        "Industry",
        "Customer segment",
    ]
    assert any("Country Germany" in note.value for note in app.caption)
    assert not any("DACH" in note.value or "EMEA" in note.value for note in app.caption)
    assert app.selectbox[0].value == "C00"
    eur, usd = (table.value for table in app.table if "Rank" in table.value)
    assert eur["Rank"].tolist() == list(range(1, 11))
    assert eur["Customer"].tolist() == [f"Customer {i} · C{i:02}" for i in range(10)]
    assert usd["Customer"].tolist() == ["Customer 11 · C11"]
    assert usd["Receivables outstanding"].tolist() == ["USD 300.00"]
    assert any("EUR 100.00 to EUR 200.00" in item.value for item in app.caption)

    app.multiselect(key="customer-analysis-filter-industry").set_value(
        ["Wholesale"]
    ).run()
    assert len(app.selectbox[0].options) == 13
    assert not app.table
    assert "No customers have positive receivables outstanding in this currency." in [
        item.value for item in app.info
    ]
    app.selectbox[0].select("C11").run()
    assert not app.exception
    assert "This customer is outside the Top 10 filter scope." in [
        item.value for item in app.info
    ]
    assert app.metric[0].value == "EUR 100.00"
    assert "UNCERTAIN" in app.selectbox[1].options

    app.button(key="customer-analysis-clear-filters").click().run()
    assert app.multiselect(key="customer-analysis-filter-industry").value == []
    assert app.selectbox[0].value == "C11"


def test_stacks_reconcile_to_every_existing_bucket_in_each_currency(monkeypatch):
    customers = (
        Customer("A", "A", "DEU", "Small", "Retail"),
        Customer("B", "B", "France", "Large", "Services"),
        Customer("U", "U", "US", "Small", "Retail"),
        Customer("X", "X", "JPN", "Small", "Retail"),
    )
    invoices = (
        invoice("A1", "A", 50001),
        invoice("B1", "B", 40001),
        invoice("B2", "B", 11101, "USD"),
        invoice("U1", "U", 32100, "USD"),
        invoice("X1", "X", 2040, due=date(2026, 12, 31)),
    )
    use_ledger(monkeypatch, Ledger(invoices, customers=customers))
    app = AppTest.from_file(str(APP)).run()
    report = dashboard_data.load_reports(as_of=AS_OF).customer_analysis
    groups = customer_groups(report)
    grouped = currency_groups(groups, set(groups))
    for dimension in BREAKDOWNS:
        app.selectbox(key="overview-aging-breakdown").select(dimension).run()
        assert not app.exception
        assert [item.label for item in app.tabs] == ["EUR", "USD"]
        assert len(app.get("vega_lite_chart")) == 2
        for (currency, members), table in zip(grouped.items(), app.table, strict=True):
            breakdown = aging_breakdown(members, dimension)
            buckets = report["by_currency"][currency]["verified_aging"]["buckets"]
            for bucket, expected in buckets.items():
                for field in ("count", "outstanding_cents"):
                    assert (
                        sum(row[bucket][field] for row in breakdown.values())
                        == expected[field]
                    )
            assert table.value["Outstanding"].str.startswith(currency + " ").all()


def test_customer_suggestion_respects_currency_scope_and_manual_choice(monkeypatch):
    customers = (
        Customer("A", "A", "DE", "Small", "Retail"),
        Customer("B", "B", "FR", "Large", "Services"),
        Customer("C", "C", "AT", "Small", "Retail"),
    )
    use_ledger(
        monkeypatch,
        Ledger(
            (
                invoice("I1", "A", 5000),
                invoice("I2", "B", 20000, "USD"),
                invoice("I3", "C", 5000),
            ),
            customers=customers,
        ),
    )
    app = (
        AppTest.from_file(str(APP)).run().switch_page("customer_analysis_page.py").run()
    )
    assert app.selectbox[0].value == "A"
    app.radio[0].set_value("USD").run()
    assert app.selectbox[0].value == "B"
    app.selectbox[0].select("C").run()
    app.run()
    assert app.selectbox[0].value == "C"
    app.multiselect(key="customer-analysis-filter-industry").set_value(
        ["Services"]
    ).run()
    assert app.selectbox[0].value == "B"
    assert len(app.selectbox[0].options) == 3
