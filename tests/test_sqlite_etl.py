"""Offline SQLite controls. Live Google reads are separate operator checks."""

import json
import sqlite3
from decimal import Decimal
from unittest.mock import Mock

import pytest

from scripts import sqlite_etl as etl


@pytest.fixture(autouse=True)
def no_google(monkeypatch):
    def blocked():
        pytest.fail("No network in ETL tests")

    monkeypatch.setattr(etl.check_sheets, "connect", blocked)


@pytest.fixture
def path(tmp_path):
    return tmp_path / "local" / "test.sqlite3"


@pytest.fixture
def loaded(path):
    etl.run("offline", path)
    return path


def rows(db):
    return {
        table: db.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall()
        for table in etl.TABLES.values()
    }


def test_initialize_and_reopen(path):
    for _ in range(2):
        with etl.database(path) as db:
            assert db.execute("PRAGMA foreign_keys").fetchone() == (1,)
            assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
            assert set(
                r[0]
                for r in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")
            ) == set(etl.TABLES.values()) | {"import_log"}
    assert path.stat().st_mode & 0o077 == 0


def test_foreign_database_is_untouched(path):
    path.parent.mkdir()
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE unrelated (id INTEGER)")
    db.close()
    before = path.read_bytes()
    with pytest.raises(etl.ImportFailure, match="Unrecognized"):
        etl.run("offline", path)
    assert path.read_bytes() == before


def test_exact_reconciliation_and_log(path):
    counts, totals = etl.run("offline", path)
    assert counts == etl.COUNTS and sum(counts.values()) == 4449
    assert totals == {
        "Credit_Limit": 2872000000,
        "Net_Amount": 1192184278,
        "Tax_Amount": 93675131,
        "Gross_Amount": 1285859409,
        "Payment_Amount": 595054289,
        "Credit_Note_Amount": 18814385,
        "Disputed_Amount": 43550773,
        "Approved_Credits": 4630705,
        "Outstanding": 686174415,
    }
    source = etl.check_sheets.offline()
    with etl.database(path) as db:
        assert etl.verify(db, source) == (counts, totals)
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
        for table in ("invoices", "payments", "credit_notes"):
            assert db.execute(f"SELECT DISTINCT currency FROM {table}").fetchall() == [
                ("EUR",)
            ]
        for key, amount, issued in db.execute(
            "SELECT invoice_id,gross_amount_cents,invoice_date FROM invoices"
        ):
            assert type(amount) is int
            assert Decimal(amount) / 100 == source["Invoices"][key]["Gross_Amount"]
            assert issued == source["Invoices"][key]["Invoice_Date"].isoformat()
        assert db.execute(
            "SELECT count(*) FROM disputes WHERE resolution_date IS NULL AND resolution_notes IS NULL"
        ).fetchone() == (50,)
        assert db.execute(
            "SELECT count(*) FROM collection_rules WHERE maximum_days_overdue IS NULL"
        ).fetchone() == (1,)
        log = db.execute(
            "SELECT source,status,row_counts,totals_cents FROM import_log"
        ).fetchone()
        assert log[:2] == ("offline", "success")
        assert json.loads(log[2]) == counts and json.loads(log[3]) == totals


def test_repeat_refresh_does_not_accumulate(loaded):
    with etl.database(loaded) as db:
        original = rows(db)
    etl.run("offline", loaded)
    with etl.database(loaded) as db:
        assert rows(db) == original
        assert db.execute(
            "SELECT status FROM import_log ORDER BY run_id"
        ).fetchall() == [("success",), ("success",)]


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO customers SELECT * FROM customers LIMIT 1",
        "UPDATE invoices SET customer_id='no-buyer'",
        "UPDATE payments SET invoice_id='no-invoice'",
        "UPDATE payments SET customer_id=(SELECT customer_id FROM customers WHERE customer_id<>payments.customer_id LIMIT 1)",
        "UPDATE credit_notes SET currency='USD'",
        "UPDATE invoices SET gross_amount_cents=gross_amount_cents+1",
        "UPDATE disputes SET dispute_date=NULL",
        "UPDATE customer_emails SET sender_email='other@example.com'",
        "UPDATE collection_rules SET approval_required=2",
    ],
)
def test_constraints(loaded, statement):
    with etl.database(loaded) as db:
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(statement)


@pytest.mark.parametrize(
    "value",
    [
        Decimal("1.001"),
        Decimal("Infinity"),
        Decimal("NaN"),
        Decimal("1e22"),
        0.1,
        None,
        "",
    ],
)
def test_invalid_money(value):
    with pytest.raises(etl.ImportFailure):
        etl.encode("Net_Amount", value)


def test_cent_precision():
    assert etl.encode("Net_Amount", Decimal("0.29")) == 29
    assert etl.encode("Net_Amount", Decimal("90071992547409.93")) == 9007199254740993


@pytest.mark.parametrize(
    "issue,stage",
    [
        ("missing field", "validation"),
        ("missing tab", "validation"),
        ("partial", "validation"),
        ("blank", "validation"),
        ("bad date", "validation"),
        ("bad reference", "load"),
        ("currency", "load"),
        ("duplicate", "extraction"),
        ("source outage", "extraction"),
        ("late corruption", "reconciliation"),
        ("missing destination row", "reconciliation"),
        ("success log error", "commit"),
    ],
)
def test_failure_preserves_every_previous_row(loaded, monkeypatch, issue, stage):
    source = etl.check_sheets.offline()
    fetch = Mock(return_value=source)
    monkeypatch.setattr(etl.check_sheets, "offline", fetch)
    invoice = next(iter(source["Invoices"].values()))
    # Give a partial load an observable difference even when reloading the same source.
    next(iter(source["Customers"].values()))["City"] = "changed"
    with etl.database(loaded) as db:
        before = rows(db)
        if issue == "missing field":
            del invoice["Currency"]
        elif issue == "missing tab":
            del source["Payments"]
        elif issue == "partial":
            source["Payments"].popitem()
        elif issue == "blank":
            invoice["Invoice_Description"] = " "
        elif issue == "bad date":
            invoice["Invoice_Date"] = "2026-02-31"
        elif issue == "bad reference":
            next(iter(source["Customer Emails"].values()))["Invoice_ID"] = "missing"
        elif issue == "currency":
            invoice["Currency"] = "USD"
        elif issue == "duplicate":

            def duplicate():
                name = "Invoices"
                fields = etl.SCHEMA[name]
                record = [str(invoice[f]) for f in fields]
                etl.check_sheets.parse_table(name, [fields, record, record])

            fetch.side_effect = duplicate
        elif issue == "source outage":
            fetch.side_effect = RuntimeError("private marker")
        elif issue == "late corruption":
            db.execute("""CREATE TRIGGER damage AFTER INSERT ON collection_rules
                BEGIN UPDATE payments SET payment_amount_cents=payment_amount_cents+1; END""")
        elif issue == "missing destination row":
            db.execute("""CREATE TRIGGER drop_row AFTER INSERT ON collection_rules
                BEGIN DELETE FROM payments WHERE rowid=1; END""")
        elif issue == "success log error":
            db.execute("""CREATE TRIGGER reject_success BEFORE INSERT ON import_log WHEN NEW.status='success'
                BEGIN SELECT RAISE(ABORT,'private marker'); END""")
    with pytest.raises(etl.ImportFailure, match=f"Failed at {stage}") as failure:
        etl.run("offline", loaded)
    assert "private marker" not in str(failure.value)
    if issue == "duplicate":
        assert "repeats an ID" in str(failure.value)
    with etl.database(loaded) as db:
        assert rows(db) == before
        assert db.execute(
            "SELECT status,stage FROM import_log ORDER BY run_id"
        ).fetchall() == [("success", "commit"), ("failed", stage)]
        assert db.execute(
            "SELECT row_counts, totals_cents FROM import_log WHERE status='failed'"
        ).fetchone() == (None, None)


def test_live_mode_reuses_connector_and_rejects_inconsistent_gross(loaded, monkeypatch):
    monkeypatch.setattr(etl.check_sheets, "connect", lambda: ("mock", "test"))
    source = etl.check_sheets.offline()
    next(iter(source["Invoices"].values()))["Gross_Amount"] += Decimal("0.01")
    read = Mock(return_value=source)
    monkeypatch.setattr(etl.check_sheets, "read_google", read)
    with pytest.raises(etl.ImportFailure, match="Failed at load"):
        etl.run("live", loaded)
    read.assert_called_once_with("mock", "test")
    with etl.database(loaded) as db:
        assert db.execute(
            "SELECT source,status FROM import_log ORDER BY run_id DESC LIMIT 1"
        ).fetchone() == ("live", "failed")
        etl.verify(db, etl.check_sheets.offline())
