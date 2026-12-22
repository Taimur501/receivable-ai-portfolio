"""Verify ranking and reconciliation using synthetic invoices and temporary SQLite."""

import json
from copy import deepcopy
from datetime import date, timedelta

import pytest

from scripts import (
    balance_report,
    check_sheets,
    collection_eligibility,
    sqlite_etl,
)
from scripts import collection_prioritization as priority
from scripts.invoice_balances import Dispute, Invoice, Ledger, Payment, Promise

AS_OF = date(2026, 12, 17)
DAY = timedelta(days=1)
ISSUED = date(2026, 1, 1)


def invoice(key, days, cents=10_000, customer="A", currency="EUR"):
    return Invoice(key, customer, currency, ISSUED, cents, AS_OF - days * DAY)


def queue(report):
    return [row for row in report["invoices"] if row["priority_position"] is not None]


def test_stage_amount_days_customer_and_invoice_are_applied_in_order():
    invoices = (
        invoice("pre", -7, 1_000_000),
        invoice("friendly", 14, 500_000),
        invoice("firm", 40, 20_000),
        invoice("urgent-high", 61, 10_001),
        invoice("urgent-earlier", 64),
        invoice("urgent-a1", 65),
        invoice("urgent-a2", 65),
        invoice("urgent-0-b", 65, customer="B"),
    )
    report = priority.calculate(Ledger(invoices), AS_OF)
    assert report == priority.calculate(Ledger(invoices[::-1]), AS_OF)
    ranked = queue(report)
    assert [row["invoice_id"] for row in ranked] == [
        "urgent-high",
        "urgent-a1",
        "urgent-a2",
        "urgent-0-b",
        "urgent-earlier",
        "firm",
        "friendly",
        "pre",
    ]
    assert [row["priority_position"] for row in ranked] == list(range(1, 9))
    first = ranked[0]
    assert first["ranking_factors"] == {
        "stage_order_position": 1,
        "outstanding_cents": 10_001,
        "days_past_due": 61,
        "customer_id": "A",
        "invoice_id": "urgent-high",
    }
    assert "100.01 EUR" in first["priority_explanation"]


def test_configuration_changes_order_without_changing_eligibility():
    ledger = Ledger((invoice("U", 61), invoice("F", 28)))
    eligibility = collection_eligibility.calculate(ledger, AS_OF)
    control = deepcopy(eligibility)
    policy = priority.RankingPolicy(
        "friendly-first-test", ("friendly", "urgent", "firmer", "pre_due")
    )
    report = priority.rank_eligible_invoices(eligibility, policy)
    assert [row["invoice_id"] for row in queue(report)] == ["F", "U"]
    assert report["ranking_policy"]["version"] == "friendly-first-test"
    for row in report["invoices"]:
        assert row["ranking_policy_version"] == "friendly-first-test"
        original = next(
            item
            for item in control["invoices"]
            if item["invoice_id"] == row["invoice_id"]
        )
        assert {k: row[k] for k in original} == original
    assert eligibility == control


def test_non_candidate_populations_and_reconciliation():
    invoices = (
        invoice("human", 92),
        invoice("dispute", 93, 900_000),
        invoice("promise", 89, 800_000),
        invoice("expired", 85),
        invoice("below", 45, 4999),
        invoice("threshold", 45, 5000),
        invoice("provisional", 88),
        invoice("unclear", 88),
        invoice("unsupported", 88, currency="USD"),
        invoice("current", -2),
    )
    ledger = Ledger(
        invoices,
        disputes=(Dispute("D", "dispute", "A", AS_OF - DAY, 5000),),
        promises=(
            Promise("M1", "promise", "A", AS_OF - DAY, AS_OF),
            Promise("M2", "expired", "A", AS_OF - 2 * DAY, AS_OF - DAY),
            Promise("M3", "unclear", "A", AS_OF - DAY, None, confirmed=False),
        ),
        payments=(Payment("P", "provisional", "A", "EUR", AS_OF - DAY, 5000),),
    )
    report = priority.calculate(ledger, AS_OF)
    rows = {row["invoice_id"]: row for row in report["invoices"]}
    expected = {
        "human": ("human_review", "HUMAN_REVIEW_91_PLUS"),
        "dispute": ("hold", "OPEN_DISPUTE"),
        "promise": ("hold", "ACTIVE_PAYMENT_PROMISE"),
        "expired": ("standard_collection", "OVERDUE_61_90"),
        "below": ("excluded", "BELOW_THRESHOLD"),
        "threshold": ("standard_collection", "OVERDUE_31_60"),
        "provisional": ("data_review", "PROVISIONAL_BALANCE"),
        "unclear": ("data_review", "AMBIGUOUS_EVIDENCE"),
        "unsupported": ("data_review", "UNSUPPORTED_CURRENCY_THRESHOLD"),
        "current": ("no_action", "CURRENT_NO_ACTION"),
    }
    assert {
        key: (row["queue_classification"], row["primary_reason"])
        for key, row in rows.items()
    } == expected
    assert rows["dispute"]["stage_91_plus"]
    assert "HUMAN_REVIEW_91_PLUS" in rows["dispute"]["secondary_reasons"]
    assert "PAYMENT_PROMISE_EXPIRED" in rows["expired"]["secondary_reasons"]
    assert [row["invoice_id"] for row in queue(report)] == ["expired", "threshold"]
    for row in rows.values():
        if row["queue_classification"] != "standard_collection":
            assert row["priority_position"] is row["ranking_factors"] is None
    eur = report["by_currency"]["EUR"]
    populations = eur["by_population"].values()
    assert sum(p["invoice_count"] for p in populations) == eur["invoice_count"] == 9
    assert (
        sum(p["verified_outstanding_cents"] for p in populations)
        == eur["verified_outstanding_cents"]
        == 1_749_999
    )
    assert eur["by_population"]["data_review"]["provisional_bounds_cents"] == (
        5000,
        10000,
    )
    assert all(
        c["reconciliation_difference_cents"] == 0
        for c in report["by_currency"].values()
    )


def test_independent_currency_positions_with_supported_upstream_candidates():
    # Simulate another currency already approved by eligibility. The real USD
    # threshold behavior is verified separately using the unmodified engine.
    ledger = Ledger((invoice("E1", 40, 9999), invoice("E2", 40, 9000)))
    eligibility = collection_eligibility.calculate(ledger, AS_OF)
    eligibility["by_currency"]["USD"] = deepcopy(eligibility["by_currency"]["EUR"])
    eligibility["invoices"] += [
        {**row, "invoice_id": "U" + row["invoice_id"], "currency": "USD"}
        for row in eligibility["invoices"]
    ]
    eligibility["invoice_count"] = 4
    assert [
        (row["currency"], row["priority_position"])
        for row in queue(priority.rank_eligible_invoices(eligibility))
    ] == [("EUR", 1), ("EUR", 2), ("USD", 1), ("USD", 2)]


def test_empty_queue():
    assert priority.calculate(Ledger(()), AS_OF)["invoices"] == []
    report = priority.calculate(Ledger((invoice("current", -3),)), AS_OF)
    assert queue(report) == []
    assert (
        report["by_currency"]["EUR"]["by_population"]["standard_collection"][
            "invoice_count"
        ]
        == 0
    )


@pytest.mark.parametrize(
    "problem", ["duplicate", "balance", "date", "inconsistent_status"]
)
def test_invalid_eligibility_fails_closed(problem):
    eligibility = collection_eligibility.calculate(Ledger((invoice("I", 40),)), AS_OF)
    (row,) = eligibility["invoices"]
    if problem == "duplicate":
        eligibility["invoices"].append(row)
    elif problem == "balance":
        row["verified_outstanding_cents"] += 1
    elif problem == "date":
        row["as_of"] += DAY
    else:
        row["eligibility_status"] = "human_review"
    with pytest.raises(ValueError):
        priority.rank_eligible_invoices(eligibility)


def test_imported_payment_changes_priority_and_cli_reads_result(
    client,
    tmp_path,
    monkeypatch,
    capsys,
):
    db = tmp_path / "source.sqlite3"
    monkeypatch.setattr(check_sheets, "connect", lambda: (client, "demo"))
    tabs = client.values_batch_get.return_value["valueRanges"]
    customer = tabs[0]["values"][1][0]
    for key, amount in (("I-NEW-A", "200.29"), ("I-NEW-B", "100.29")):
        tabs[1]["values"].append(
            [
                key,
                customer,
                "2026-10-01",
                "2026-12-10",
                "PO",
                "Sample",
                "EUR",
                amount,
                "0.00",
                amount,
            ]
        )

    def refresh():
        sqlite_etl.run("live", db)
        report = priority.calculate(balance_report.read_ledger(db), AS_OF)
        return [r for r in queue(report) if r["invoice_id"].startswith("I-NEW-")]

    assert [r["invoice_id"] for r in refresh()] == ["I-NEW-A", "I-NEW-B"]
    tabs[2]["values"][0].append("Application_Date")
    tabs[2]["values"].append(
        [
            "P-NEW",
            "I-NEW-A",
            customer,
            "2026-12-15",
            "120.00",
            "EUR",
            "SEPA",
            "TEST",
            "2026-12-17",
        ]
    )
    assert [(r["invoice_id"], r["verified_outstanding_cents"]) for r in refresh()] == [
        ("I-NEW-B", 10029),
        ("I-NEW-A", 8029),
    ]
    monkeypatch.setattr(
        "sys.argv",
        [
            "prioritization",
            "--database",
            str(db),
            "--as-of",
            str(AS_OF),
            "--invoice",
            "I-NEW-B",
        ],
    )
    priority.run_cli(priority.calculate, "Prioritization")
    (row,) = json.loads(capsys.readouterr().out)["invoices"]
    assert row["queue_classification"] == "standard_collection"
    assert row["priority_position"] >= 1
