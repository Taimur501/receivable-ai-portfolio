"""Integration with isolated imports only. No live credentials or operational writes."""

import json
import sqlite3
import sys
from datetime import date

import pytest

from scripts import balance_report, check_sheets, sqlite_etl
from scripts.invoice_balances import calculate

AS_OF = date(2026, 12, 17)


@pytest.fixture
def baseline(tmp_path):
    path = tmp_path / "baseline.sqlite3"
    sqlite_etl.run("offline", path)
    return path


def test_T26_original_snapshot_independent_control(baseline):
    before = baseline.read_bytes()
    ledger = balance_report.read_ledger(baseline)
    report = calculate(ledger, AS_OF)
    total = report["by_currency"]["EUR"]
    assert total["invoices"] == 1000
    assert total["gross_cents"] == 1_285_859_409
    assert total["verified_invoices"] == 550
    assert total["provisional_invoices"] == 450
    assert total["verified_outstanding_cents"] == 656_432_483
    assert total["outstanding_cents"] is None
    assert total["unallocated_cents"] is None and not report["unallocated_supported"]
    assert total["outstanding_bounds_cents"] == (686_174_415, 1_285_859_409)
    assert total["approved_cents"] == total["applied_cents"] == 0
    assert total["open_disputed_cents"] == 29_555_756
    assert len(ledger.promises) == 99
    assert all(not p.confirmed for p in ledger.promises)
    assert all(
        p["deadline_state"] == "unverified"
        for r in report["invoices"]
        for p in r["promises"]
    )
    # Independent Phase 3 calculation. Group each transaction type before joining.
    with sqlite_etl.database(baseline) as db:
        control = db.execute(
            """
        WITH receipts AS (
            SELECT invoice_id, count(*) n, sum(payment_amount_cents) paid
            FROM payments WHERE payment_date <= ? GROUP BY invoice_id
        ), approved AS (
            SELECT invoice_id, count(*) n, sum(credit_note_amount_cents) credit
            FROM credit_notes WHERE credit_note_date <= ? AND approval_status='Approved' GROUP BY invoice_id
        )
        SELECT sum(gross_amount_cents), sum(gross_amount_cents-coalesce(paid,0)-coalesce(credit,0)),
               sum(receipts.n),count(paid),sum(paid),sum(gross_amount_cents) FILTER (WHERE paid IS NOT NULL),
               sum(approved.n),count(credit),sum(credit),sum(gross_amount_cents) FILTER (WHERE credit IS NOT NULL),
               count(*) FILTER (WHERE credit IS NOT NULL AND paid IS NOT NULL)
        FROM invoices LEFT JOIN receipts USING(invoice_id) LEFT JOIN approved USING(invoice_id)
        WHERE invoice_date<=?
        """,
            (AS_OF.isoformat(),) * 3,
        ).fetchone()
    assert control == (
        1_285_859_409,
        686_174_415,
        524,
        450,
        595_054_289,
        629_426_926,
        31,
        31,
        4_630_705,
        46_028_665,
        31,
    )
    for i, kind in [(2, "payment"), (6, "credit")]:
        assert control[i : i + 4] == (
            total[f"unresolved_{kind}_count"],
            total[f"{kind}_affected_invoices"],
            total[f"unresolved_{kind}_cents"],
            total[f"{kind}_affected_gross_cents"],
        )
    assert baseline.read_bytes() == before


def test_T23_dynamic_import_then_optional_dated_evidence(client, tmp_path, monkeypatch):
    path = tmp_path / "changed.sqlite3"
    monkeypatch.setattr(check_sheets, "connect", lambda: (client, "demo"))
    sqlite_etl.run("live", path)
    tabs = {
        name: batch["values"]
        for name, batch in zip(
            check_sheets.SCHEMA,
            client.values_batch_get.return_value["valueRanges"],
            strict=True,
        )
    }
    buyer = tabs["Customers"][1][0]
    tabs["Invoices"].append(
        [
            "I-NEW",
            buyer,
            "2026-06-01",
            "2026-07-01",
            "PO",
            "Sample",
            "EUR",
            "1000.00",
            "0.00",
            "1000.00",
        ]
    )
    tabs["Payments"].append(
        ["P-NEW", "I-NEW", buyer, "2026-06-15", "400.00", "EUR", "SEPA", "TEST"]
    )
    tabs["Credit Notes"].append(
        ["C-NEW", "I-NEW", buyer, "2026-06-28", "200.00", "EUR", "Return", "Approved"]
    )
    sqlite_etl.run("live", path)

    def new_invoice(day):
        report = calculate(balance_report.read_ledger(path), date.fromisoformat(day))
        return next(r for r in report["invoices"] if r["invoice_id"] == "I-NEW")

    row = new_invoice("2026-06-30")
    assert row["unresolved_payment_cents"] == 40_000
    assert row["unresolved_credit_cents"] == 20_000
    assert row["outstanding_bounds_cents"] == (40_000, 100_000)
    # Pass dates through the source and ETL, leaving legacy rows blank.
    tabs["Payments"][0].append("Application_Date")
    tabs["Payments"][-1].append("2026-06-20")
    tabs["Credit Notes"][0].append("Approval_Date")
    tabs["Credit Notes"][-1].append("2026-07-03")
    sqlite_etl.run("live", path)
    assert new_invoice("2026-06-19")["outstanding_cents"] == 100_000
    assert new_invoice("2026-06-20")["outstanding_cents"] == 60_000
    assert new_invoice("2026-06-30")["outstanding_cents"] == 60_000
    assert new_invoice("2026-07-03")["outstanding_cents"] == 40_000


def test_cli_read_only_trace(baseline, monkeypatch, capsys):
    before = baseline.read_bytes()
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "report",
            "--database",
            str(baseline),
            "--as-of",
            "2026-12-17",
            "--invoice",
            "INV-00066",
        ],
    )
    balance_report.main()
    (invoice,) = json.loads(capsys.readouterr().out)["invoices"]
    assert invoice["invoice_id"] == "INV-00066" and invoice["customer_id"] == "C0123"
    assert invoice["gross_cents"] == 534562 and invoice["outstanding_cents"] is None
    assert invoice["unresolved_payment_cents"] == 506428
    assert invoice["credits"][0]["credit_note_id"] == "CN00066"
    assert invoice["unresolved_credit_cents"] == 28134
    assert baseline.read_bytes() == before


def test_missing_database_not_created(tmp_path):
    path = tmp_path / "missing.sqlite3"
    with pytest.raises(sqlite3.OperationalError):
        balance_report.read_ledger(path)
    assert not path.exists()


def test_legacy_database_upgrade_is_atomic(baseline, client, monkeypatch):
    monkeypatch.setattr(check_sheets, "connect", lambda: (client, "demo"))
    with sqlite_etl.database(baseline) as db:
        db.execute("ALTER TABLE payments DROP COLUMN application_date")
        db.execute("ALTER TABLE credit_notes DROP COLUMN approval_date")
        db.execute("""CREATE TRIGGER reject_refresh BEFORE INSERT ON payments
                      BEGIN SELECT RAISE(ABORT,'test rollback'); END""")
    assert balance_report.read_ledger(baseline).payments[0].application_date is None
    tabs = client.values_batch_get.return_value["valueRanges"]
    payments = tabs[2]["values"]
    payments[0].append("Application_Date")
    payments[1].append((AS_OF - date(1899, 12, 30)).days)
    with pytest.raises(sqlite_etl.ImportFailure, match="Failed at load"):
        sqlite_etl.run("live", baseline)
    with sqlite_etl.database(baseline) as db:
        assert "application_date" not in {
            r[1] for r in db.execute("PRAGMA table_info(payments)")
        }
        assert db.execute("SELECT count(*) FROM payments").fetchone() == (524,)
        db.execute("DROP TRIGGER reject_refresh")
    sqlite_etl.run("live", baseline)
    ledger = balance_report.read_ledger(baseline)
    assert [p.payment_id for p in ledger.payments if p.application_date == AS_OF] == [
        payments[1][0]
    ]
    assert all(c.approval_date is None for c in ledger.credits)


@pytest.mark.parametrize(
    "kind",
    ["early payment", "early approval", "pending", "rejected", "invalid", "duplicate"],
)
def test_invalid_effective_dates_preserve_snapshot(kind, client, monkeypatch, baseline):
    monkeypatch.setattr(check_sheets, "connect", lambda: (client, "demo"))
    tabs = client.values_batch_get.return_value["valueRanges"]
    payments, credits = tabs[2]["values"], tabs[3]["values"]
    payments[0].append("Application_Date")
    credits[0].append("Approval_Date")
    if kind == "early payment":
        payments[1].append("2020-01-01")
    elif kind == "early approval":
        next(row for row in credits if row[7] == "Approved").append("2020-01-01")
    elif kind in ("pending", "rejected"):
        next(row for row in credits if row[7] == kind.title()).append("2026-12-17")
    elif kind == "invalid":
        payments[1].append("2026-02-29")
    else:
        credits[0].append("Approval_Date")
    before = balance_report.read_ledger(baseline)
    with pytest.raises(sqlite_etl.ImportFailure):
        sqlite_etl.run("live", baseline)
    assert balance_report.read_ledger(baseline) == before
