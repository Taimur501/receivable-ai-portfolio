"""Simulate changing Sheets in memory. All imports use temporary SQLite files."""

import json

import pytest

from scripts import check_sheets
from scripts import sqlite_etl as etl


@pytest.fixture
def live(tmp_path, client, monkeypatch):
    path = tmp_path / "dynamic.sqlite3"
    monkeypatch.setattr(check_sheets, "connect", lambda: (client, "demo"))
    monkeypatch.setattr(
        check_sheets, "offline", lambda: pytest.fail("Unexpected CSV comparison")
    )
    batches = client.values_batch_get.return_value["valueRanges"]
    tabs = {
        name: batch["values"] for name, batch in zip(etl.SCHEMA, batches, strict=True)
    }
    return path, tabs


def add_pair(tabs):
    customer = tabs["Customers"][1][0]
    tabs["Invoices"].append(
        [
            "INV-NEW",
            customer,
            "2026-12-01",
            "2026-12-31",
            "PO-NEW",
            "Synthetic order",
            "EUR",
            "100.29",
            "0.00",
            "100.29",
        ]
    )
    tabs["Payments"].append(
        [
            "PAY-NEW",
            "INV-NEW",
            customer,
            "2026-12-03",
            "20.17",
            "EUR",
            "SEPA",
            "TEST-NEW",
        ]
    )


def snapshot(path):
    with etl.database(path) as db:
        return {
            name: db.execute(f"SELECT * FROM {name} ORDER BY 1").fetchall()
            for name in etl.TABLES.values()
        }


def test_add_edit_and_repeat(live):
    path, tabs = live
    initial, base = etl.run("live", path)
    add_pair(tabs)
    counts, totals = etl.run("live", path)
    assert counts == {**initial, "Invoices": 1001, "Payments": 525}
    assert totals["Gross_Amount"] == base["Gross_Amount"] + 10029
    assert totals["Payment_Amount"] == base["Payment_Amount"] + 2017
    assert totals["Outstanding"] == base["Outstanding"] + 8012
    tabs["Invoices"][-1][-3:] = ["110.12", "0.00", "110.12"]
    tabs["Payments"][-1][4] = "40.01"
    tabs["Customers"][1][1] = "Updated synthetic buyer"
    changed = etl.run("live", path)
    assert changed[0] == counts
    assert changed[1]["Outstanding"] == base["Outstanding"] + 7011
    before = snapshot(path)
    assert etl.run("live", path) == changed
    assert snapshot(path) == before
    with etl.database(path) as db:
        assert db.execute(
            "SELECT gross_amount_cents FROM invoices WHERE invoice_id='INV-NEW'"
        ).fetchall() == [(11012,)]
        assert db.execute(
            "SELECT payment_amount_cents FROM payments WHERE payment_id='PAY-NEW'"
        ).fetchall() == [(4001,)]
        assert db.execute(
            "SELECT customer_name FROM customers WHERE customer_id=?",
            (tabs["Customers"][1][0],),
        ).fetchone() == ("Updated synthetic buyer",)
        log = db.execute(
            "SELECT row_counts, totals_cents FROM import_log WHERE status='success' ORDER BY run_id DESC LIMIT 1"
        ).fetchone()
        assert tuple(map(json.loads, log)) == changed


def test_removed_invoice_must_have_no_remaining_payment(live):
    path, tabs = live
    add_pair(tabs)
    etl.run("live", path)
    before = snapshot(path)
    tabs["Invoices"].pop()
    with pytest.raises(etl.ImportFailure, match="Failed at load"):
        etl.run("live", path)
    assert snapshot(path) == before
    tabs["Payments"].pop()
    assert etl.run("live", path)[0] == etl.COUNTS
    with etl.database(path) as db:
        assert (
            db.execute("SELECT 1 FROM invoices WHERE invoice_id='INV-NEW'").fetchone()
            is None
        )
        assert (
            db.execute("SELECT 1 FROM payments WHERE payment_id='PAY-NEW'").fetchone()
            is None
        )
        assert db.execute(
            "SELECT status FROM import_log ORDER BY run_id"
        ).fetchall() == [("success",), ("failed",), ("success",)]


def test_removing_existing_payment_and_header_only_tables(live):
    path, tabs = live
    _, base = etl.run("live", path)
    removed = tabs["Payments"].pop()
    counts, _ = etl.run("live", path)
    assert counts["Payments"] == 523
    with etl.database(path) as db:
        assert (
            db.execute(
                "SELECT 1 FROM payments WHERE payment_id=?", (removed[0],)
            ).fetchone()
            is None
        )
    del tabs["Payments"][1:]
    counts, totals = etl.run("live", path)
    assert counts["Payments"] == 0 and totals["Payment_Amount"] == 0
    assert totals["Outstanding"] == base["Outstanding"] + base["Payment_Amount"]
    for rows in tabs.values():
        del rows[1:]
    counts, totals = etl.run("live", path)
    assert counts == dict.fromkeys(etl.SCHEMA, 0)
    assert set(totals.values()) == {0}
    assert not any(snapshot(path).values())


@pytest.mark.parametrize(
    "issue",
    [
        "missing tab",
        "missing range",
        "short range",
        "missing values",
        "missing header",
        "wrong header",
        "short row",
        "duplicate",
        "currency",
        "precision",
        "columns",
        "grid",
    ],
)
def test_invalid_or_incomplete_read_rolls_back(live, client, issue):
    path, tabs = live
    etl.run("live", path)
    before = snapshot(path)
    tabs["Customers"][1][1] = "Must not persist"
    meta = client.fetch_sheet_metadata.return_value["sheets"]
    batches = client.values_batch_get.return_value["valueRanges"]
    payments = tabs["Payments"]
    if issue == "missing tab":
        meta.pop()
    elif issue == "missing range":
        batches.pop()
    elif issue == "short range":
        batches[2]["range"] = "Payments!A1:H2"
    elif issue == "missing values":
        del batches[2]["values"]
    elif issue == "missing header":
        payments.clear()
    elif issue == "wrong header":
        payments[0][0] = "Other"
    elif issue == "short row":
        payments[-1].pop()
    elif issue == "duplicate":
        payments.append(payments[1])
    elif issue == "currency":
        payments[-1][5] = "USD"
    elif issue == "precision":
        payments[-1][4] = "1.001"
    elif issue == "columns":
        batches[2]["majorDimension"] = "COLUMNS"
    elif issue == "grid":
        del meta[2]["properties"]["gridProperties"]
    with pytest.raises(etl.ImportFailure, match="Failed at extraction"):
        etl.run("live", path)
    assert snapshot(path) == before
    with etl.database(path) as db:
        assert db.execute(
            "SELECT source, status, stage FROM import_log ORDER BY run_id DESC LIMIT 1"
        ).fetchone() == ("live", "failed", "extraction")
