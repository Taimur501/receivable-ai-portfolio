"""Read-only case evidence and invoice/customer correspondence isolation."""

import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from dashboard_display import DEFAULT_REPORTING_DATE as AS_OF
from scripts import dashboard_data
from scripts.case_evidence import read_case_evidence

SCHEMA = Path(__file__).resolve().parents[1] / "scripts" / "schema.sql"


@pytest.fixture
def database(tmp_path):
    path = tmp_path / "cases.sqlite3"
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript(SCHEMA.read_text(encoding="utf-8"))
        db.execute("PRAGMA foreign_keys=ON")
        db.executemany(
            """INSERT INTO customers VALUES (
                ?, ?, 'IE', 'Dublin', 'Retail', 'SME', 'Example', ?, 30, 0,
                '2026-01-01', 'Active'
            )""",
            [
                ("A", "Alpha", "alpha@example.invalid"),
                ("B", "Beta", "beta@example.invalid"),
            ],
        )
        db.executemany(
            """INSERT INTO invoices VALUES (
                ?, ?, '2026-09-01', '2026-10-12', 'PO', 'Example', 'EUR', 10001, 0, 10001
            )""",
            [("A-1", "A"), ("A-2", "A"), ("B-1", "B")],
        )
        db.execute(
            """INSERT INTO disputes VALUES (
                'D01', 'A-1', 'A', '2026-11-02', 2034, 'Pricing', 'Price mismatch',
                'Resolved', '2026-12-19', 'Pricing reconciled'
            )"""
        )
        db.executemany(
            """INSERT INTO customer_emails VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'Manual Review')""",
            [
                (
                    "LATE",
                    "SHARED",
                    "A",
                    "A-1",
                    "2026-11-06",
                    "alpha@example.invalid",
                    "Follow-up",
                    "Second related message",
                ),
                (
                    "EARLY",
                    "SHARED",
                    "A",
                    "A-1",
                    "2026-11-03",
                    "alpha@example.invalid",
                    "Query",
                    "First related message",
                ),
                (
                    "OTHER",
                    "SEPARATE",
                    "A",
                    "A-1",
                    "2026-11-04",
                    "alpha@example.invalid",
                    "Other thread",
                    "Separate related thread",
                ),
                (
                    "WRONG-INVOICE",
                    "SHARED",
                    "A",
                    "A-2",
                    "2026-11-04",
                    "alpha@example.invalid",
                    "Hidden",
                    "Unrelated invoice text",
                ),
                (
                    "WRONG-CUSTOMER",
                    "SHARED",
                    "B",
                    "B-1",
                    "2026-11-04",
                    "beta@example.invalid",
                    "Hidden",
                    "Unrelated customer text",
                ),
                (
                    "FUTURE",
                    "SHARED",
                    "A",
                    "A-1",
                    "2026-12-20",
                    "alpha@example.invalid",
                    "Later",
                    "After the report date",
                ),
                (
                    "SIGNAL",
                    "SHARED",
                    "A",
                    "A-2",
                    "2026-11-07",
                    "alpha@example.invalid",
                    "Scheduled transfer",
                    "We have scheduled the transfer for 2026-11-10.",
                ),
            ],
        )
    return path


def test_source_queries_require_both_ids_and_do_not_change_database(database):
    before = database.read_bytes()
    plain = dashboard_data.load_reports(database=database, as_of=AS_OF)
    assert not plain.case_evidence
    result = dashboard_data.load_reports(
        database=database,
        as_of=AS_OF,
        case_invoice_ids=("A-1", "B-1"),
        review_evidence=True,
    )
    assert not plain.dispute_descriptions
    assert result.dispute_descriptions == {("A-1", "A", "D01"): "Price mismatch"}
    earlier = dashboard_data.load_reports(
        database=database, as_of=date(2026, 11, 1), review_evidence=True
    )
    assert not earlier.dispute_descriptions
    assert result.prioritization == plain.prioritization
    assert result.customer_analysis == plain.customer_analysis
    assert set(result.case_evidence) == {("A-1", "A")}
    related = result.case_evidence["A-1", "A"]
    assert [row.email_id for row in related.correspondence] == [
        "EARLY",
        "OTHER",
        "LATE",
    ]
    assert related.disputes["D01"].category == "Pricing"
    with closing(
        sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        mismatched = read_case_evidence(db, "A-1", "B", AS_OF)
        assert not mismatched.correspondence and not mismatched.disputes
    assert database.read_bytes() == before


def _explorer(monkeypatch, database):
    load = dashboard_data.load_reports
    source = dashboard_data.load_source_evidence
    monkeypatch.setattr(
        dashboard_data, "load_reports", lambda **kw: load(database=database, **kw)
    )
    monkeypatch.setattr(
        dashboard_data,
        "load_source_evidence",
        lambda **kw: source(database=database, **kw),
    )
    return AppTest.from_string(
        "from evidence_explorer_page import render\nfrom dashboard_display import DEFAULT_REPORTING_DATE\nrender(DEFAULT_REPORTING_DATE)"
    ).run()


def test_explorer_search_selects_exact_id_first_and_displays_description(
    database, monkeypatch
):
    from scripts.evidence_explorer import EvidenceQuery

    with closing(sqlite3.connect(database)) as db, db:
        db.execute(
            """INSERT INTO disputes VALUES (
                'A-D01-extra','A-2','A','2026-11-02',1034,'Pricing','Other dispute','Open',NULL,NULL
            )"""
        )
    before = database.read_bytes()
    matches = dashboard_data.load_reports(
        database=database, as_of=AS_OF, evidence_query=EvidenceQuery("Disputes", "d01")
    ).evidence_search.matches
    assert [row["record_id"] for row in matches] == ["D01", "A-D01-extra"]

    app = _explorer(monkeypatch, database)
    assert app.info[0].value == "Enter a record ID or part of an ID to begin."
    app.text_input[0].set_value("missing").run()
    assert app.info[0].value == "No records match that ID."
    app.text_input[0].set_value("d01").run()
    assert not app.selectbox and not app.text
    assert app.dataframe[0].value["Record ID"].tolist() == ["D01", "A-D01-extra"]
    app.text_input[0].set_value("D01-extra").run()
    assert "Other dispute" in [item.value for item in app.text]
    app.text_input[0].set_value("missing").run()
    assert not app.text
    app.session_state["evidence-explorer-record"] = "D01"
    app.session_state["evidence-search-scope"] = ("Disputes", "d01")
    app.text_input[0].set_value("d01").run()
    assert not app.exception
    values = app.table[0].value.set_index("Field")["Stored value"].to_dict()
    assert values["Customer name"] == "Alpha"
    assert values["Actual source status"] == "Resolved"
    assert values["Original disputed amount"] == "EUR 20.34"
    assert values["Resolution notes"] == "Pricing reconciled"
    assert (
        values["Related email IDs by invoice and customer through reporting date"]
        == "EARLY, OTHER, LATE"
    )
    assert "Price mismatch" in [item.value for item in app.text]
    assert any(
        "Calculated receivables outstanding at reporting date · EUR 100.01"
        in item.value
        for item in app.markdown
    )
    assert any("OPEN_DISPUTE" in item.value for item in app.markdown)
    assert database.read_bytes() == before


def test_explorer_email_keeps_body_plain_and_flags_post_report_date(
    database, monkeypatch
):
    with closing(sqlite3.connect(database)) as db, db:
        db.execute(
            "UPDATE customer_emails SET email_body = ? WHERE email_id = 'FUTURE'",
            ('<img src="https://example.invalid/x.png">',),
        )
    app = _explorer(monkeypatch, database)
    app.radio[0].set_value("Emails").run()
    app.text_input[0].set_value("fut").run()
    assert app.table[0].value["Timing"].tolist() == ["After reporting date"]
    assert not app.selectbox
    assert not app.exception
    assert '<img src="https://example.invalid/x.png">' in [
        item.value for item in app.text
    ]
    fields = app.table[1].value.set_index("Field")["Stored value"]
    assert fields["Explicit dispute or promise link"] == "Unavailable in this source"
    assert fields["Stored category"] == "Manual Review"
    assert any(
        "after the selected reporting date" in item.value for item in app.warning
    )


def test_explorer_handles_broken_links_and_missing_fields(database, monkeypatch):
    with closing(sqlite3.connect(database)) as db, db:
        db.execute(
            "UPDATE customer_emails SET invoice_id = 'MISSING', email_body = '' WHERE email_id = 'EARLY'"
        )
    app = _explorer(monkeypatch, database)
    app.radio[0].set_value("Emails").run()
    app.text_input[0].set_value("EARLY").run()
    assert not app.selectbox
    assert not app.exception
    assert "Unavailable" in [item.value for item in app.text]
    assert any("link is missing or inconsistent" in item.value for item in app.warning)
    assert any(
        "Calculated receivables outstanding at reporting date · Unavailable"
        in item.value
        for item in app.markdown
    )


def test_added_correspondence_does_not_change_existing_decisions(database):
    before = dashboard_data.load_reports(database=database, as_of=AS_OF)
    with closing(sqlite3.connect(database)) as db, db:
        db.execute(
            """INSERT INTO customer_emails VALUES (
               'EXAMPLE','SHARED','B','B-1','2026-11-08','beta@example.invalid',
               'Payment discussion','We intend to pay shortly.', 'Manual Review'
            )"""
        )
    after = dashboard_data.load_reports(database=database, as_of=AS_OF)
    assert before.eligibility == after.eligibility
    assert before.prioritization == after.prioritization


def test_explorer_opens_exact_record_via_deep_link(database, monkeypatch):
    app = _explorer(monkeypatch, database)
    app.query_params["type"] = "Emails"
    app.query_params["record"] = "EARLY"
    app.run()
    assert not app.exception
    assert app.radio[0].value == "Emails"
    assert app.table[0].value["Record ID"].tolist() == ["EARLY"]
    assert not app.selectbox
    assert "First related message" in [item.value for item in app.text]


def test_scheduled_transfer_email_remains_evidence_at_reporting_boundaries(database):
    with closing(sqlite3.connect(database)) as db, db:
        db.execute(
            """INSERT INTO customers VALUES (
              'C0098','Synthetic example','Germany','Berlin','Retail','SME','Example',
              'demo@example.invalid',30,0,'2026-01-01','Active'
            )"""
        )
        db.execute(
            """INSERT INTO invoices VALUES (
              'INV-00005','C0098','2026-11-01','2026-12-01','PO','Example','EUR',53470,0,53470
            )"""
        )
        db.execute(
            """INSERT INTO customer_emails VALUES (
              'E00005-0','T00005','C0098','INV-00005','2026-11-25','demo@example.invalid',
              'Scheduled transfer', ?, 'Promise to pay'
            )""",
            (
                "Hi accounts team, We have scheduled the transfer for 2026-12-03. Many thanks, Theo Veltin",
            ),
        )

    for day, expected in (
        (date(2026, 11, 24), None),
        (date(2026, 11, 25), "Date not passed"),
        (date(2026, 12, 3), "Date not passed"),
        (AS_OF, "Expired"),
    ):
        reports = dashboard_data.load_reports(database=database, as_of=day)
        invoice = next(
            row
            for row in reports.customer_analysis["invoices"]
            if row["invoice_id"] == "INV-00005"
        )
        eligible = next(
            row
            for row in reports.eligibility["invoices"]
            if row["invoice_id"] == "INV-00005"
        )
        assert eligible["verified_outstanding_cents"] == 53470
        assert not eligible["evidence"]["active_promise_ids"]
        if expected is None:
            assert not invoice["promises"]
            continue
        (signal,) = invoice["promises"]
        assert signal["promise_id"] == "E00005-0"
        assert signal["invoice_id"] == "INV-00005" and signal["customer_id"] == "C0098"
        assert signal["made"] == date(2026, 11, 25)
        assert signal["deadline"] == date(2026, 12, 3)
        assert (
            signal["email_excerpt"] == "We have scheduled the transfer for 2026-12-03."
        )
        assert signal["email_date_status"] == expected
        assert not signal["confirmed"] and not signal["payment_ids_at_report"]
        trace = eligible["rule_evidence"]["AMBIGUOUS_EVIDENCE"]
        assert "no payment row" in trace["evidence_issue"]
        if expected == "Expired":
            assert "expired" in trace["condition"]
            assert "Check bank receipts" in trace["review_required"]
            assert "OVERDUE_1_30" in eligible["secondary_reasons"]


def test_explorer_retains_payment_and_credit_note_evidence(database, monkeypatch):
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("""INSERT INTO payments VALUES (
            'P01','A-2','A','2026-11-10',2000,'EUR','Transfer','Synthetic payment',NULL
        )""")
        db.execute("""INSERT INTO credit_notes VALUES (
            'N01','A-2','A','2026-11-11',1500,'EUR','Synthetic credit','Approved',NULL
        )""")
    before = database.read_bytes()
    app = _explorer(monkeypatch, database)
    for kind, record, field, amount in (
        ("Payments", "P01", "Applied", "EUR 20.00"),
        ("Credit notes", "N01", "Approved", "EUR 15.00"),
    ):
        app.radio[0].set_value(kind).run()
        app.text_input[0].set_value(record).run()
        assert not app.exception
        stored = app.table[1].value.set_index("Field")["Stored value"]
        assert stored["Record ID"] == record
        assert stored["Invoice ID"] == "A-2"
        assert stored[field] == "Unavailable"
        assert stored["Amount"] == amount
    assert database.read_bytes() == before
