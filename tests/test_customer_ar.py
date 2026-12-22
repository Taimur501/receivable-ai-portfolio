"""Customer reporting controls with synthetic data and temporary databases."""

import json
import sys
from dataclasses import replace
from datetime import date, timedelta

import pytest

from scripts import (
    ar_aging,
    balance_report,
    check_sheets,
    customer_ar,
    customer_report,
    sqlite_etl,
)
from scripts.invoice_balances import (
    Credit,
    Customer,
    Dispute,
    Invoice,
    Ledger,
    Payment,
    Promise,
)

AS_OF = date(2026, 12, 17)
DAY = timedelta(days=1)
START = date(2026, 1, 1)
A = Customer("A", "Example Buyer")
B = Customer("B", "Example Buyer")
INV = Invoice("I1", "A", "EUR", START, 100_000, AS_OF - 30 * DAY)
PAY = Payment("P", "I1", "A", "EUR", AS_OF - DAY, 40_000, AS_OF)


def run(invoices=(INV,), customers=(A,), as_of=AS_OF, **kwargs):
    return customer_ar.calculate(Ledger(invoices, customers=customers, **kwargs), as_of)


def one(*args, **kwargs):
    (group,) = run(*args, **kwargs)["customer_currency_groups"]
    return group


def test_T01_single():
    result = one()
    assert result["customer_id"] == "A" and result["customer_name"] == A.customer_name
    assert result["invoice_ids"] == ["I1"]
    assert result["verified_outstanding_cents"] == 100_000
    assert result["oldest_overdue_days"] == 30
    assert result["earliest_overdue_due_date"] == INV.due_date


def test_T02_T03_T04_all_buckets():
    invoices = tuple(
        replace(
            INV, invoice_id=str(i), gross_cents=100 + i, due_date=AS_OF - days * DAY
        )
        for i, days in enumerate([0, 5, 45, 75, 92])
    )
    result = one(invoices)
    assert (result["verified_outstanding_cents"], result["outstanding_count"]) == (
        510,
        5,
    )
    assert (result["current_cents"], result["current_count"]) == (100, 1)
    assert (result["overdue_cents"], result["overdue_count"]) == (410, 4)
    assert result["oldest_overdue_days"] == 92
    assert result["verified_aging"]["buckets"] == {
        key: {"count": 1, "outstanding_cents": 100 + i}
        for i, key in enumerate(ar_aging.BUCKETS)
    }


def test_T07_current_only():
    group = one((replace(INV, due_date=AS_OF),))
    assert group["overdue_cents"] == group["overdue_count"] == 0
    assert group["oldest_overdue_days"] is group["earliest_overdue_due_date"] is None


@pytest.mark.parametrize(
    "paid,ar,count,excess",
    [(40_000, 60_000, 1, 0), (100_000, 0, 0, 0), (125_000, 0, 0, 25_000)],
    ids=["T08", "T09", "T10"],
)
def test_payment_effects(paid, ar, count, excess):
    group = one(
        (INV, replace(INV, invoice_id="I2", gross_cents=300)),
        payments=(replace(PAY, amount_cents=paid),),
    )
    assert (group["verified_outstanding_cents"], group["outstanding_count"]) == (
        ar + 300,
        count + 1,
    )
    assert group["verified_excess_cents"] == excess


def test_T11_T12_T33_names_and_currencies():
    invoices = (
        INV,
        replace(INV, invoice_id="I2", customer_id="B", gross_cents=99),
        replace(INV, invoice_id="I3", currency="USD", gross_cents=2000),
    )
    report = run(invoices, (A, B))
    assert [
        (g["customer_id"], g["currency"], g["verified_outstanding_cents"])
        for g in report["customer_currency_groups"]
    ] == [("A", "EUR", 100000), ("A", "USD", 2000), ("B", "EUR", 99)]
    assert {
        c: t["verified_outstanding_cents"] for c, t in report["by_currency"].items()
    } == {"EUR": 100099, "USD": 2000}
    assert all(
        t["reconciliation_difference_cents"] == 0
        for t in report["by_currency"].values()
    )


def test_T19_promise():
    result = run(promises=(Promise("P", "I1", "A", START, AS_OF + DAY),))
    group = result["customer_currency_groups"][0]
    assert group["promise_invoice_ids"] == ["I1"]
    assert result["invoices"][0]["promises"][0]["deadline_state"] == "within_deadline"
    assert group["overdue_cents"] == 100000


def test_T20_unresolved_evidence():
    group = one(
        (INV, replace(INV, invoice_id="I2")),
        payments=(replace(PAY, application_date=None),),
    )
    assert group["provisional_count"] == 1 and group["verified_count"] == 1
    assert group["verified_outstanding_cents"] == 100000
    assert group["unresolved_payment_cents"] == 40000
    assert group["provisional_known_net_cents"] == 100000
    assert group["provisional_outstanding_bounds_cents"] == (60000, 100000)
    assert group["provisional_aging"]["buckets"]["1–30"]["count"] == 1


@pytest.mark.parametrize("due", [None, "2026-02-29"])
def test_T21_unclassified(due):
    group = one((replace(INV, due_date=due),))
    assert group["unclassified_cents"] == group["verified_outstanding_cents"] == 100000
    assert group["unclassified_count"] == 1
    assert group["current_cents"] == group["overdue_cents"] == 0


def test_T23_T24_unallocated():
    free = replace(PAY, invoice_id=None, application_date=None)
    report = run(
        payments=(
            free,
            replace(free, payment_id="U", customer_id=None),
            replace(free, payment_id="V", customer_id="unknown"),
        )
    )
    group = report["customer_currency_groups"][0]
    assert group["unallocated_cents"] == 40000
    assert group["verified_outstanding_cents"] == 100000
    summary = report["by_currency"]["EUR"]
    assert summary["unallocated_cents"] == 120000
    assert summary["unattributed_unallocated_cents"] == 80000
    assert [p["payment_id"] for p in summary["unattributed_unallocated_payments"]] == [
        "U",
        "V",
    ]


@pytest.mark.parametrize("customer", ["Z", "", None])
def test_T25_invalid_reference(customer):
    with pytest.raises(ValueError):
        run((replace(INV, customer_id=customer),))


def test_T26_cents():
    group = one(payments=(replace(PAY, amount_cents=99_999),))
    assert group["verified_outstanding_cents"] == group["overdue_cents"] == 1


def test_T27_empty():
    result = run((), ())
    assert result["customer_currency_groups"] == [] and result["by_currency"] == {}


def test_T28_stable_order():
    inv2 = replace(INV, customer_id="B", invoice_id="I2")
    assert run((INV, inv2), (B, A)) == run((inv2, INV), (A, B))


def test_T29_import(client, tmp_path, monkeypatch):
    path = tmp_path / "test.sqlite3"
    monkeypatch.setattr(check_sheets, "connect", lambda: (client, "demo"))
    tabs = client.values_batch_get.return_value["valueRanges"]
    customer = tabs[0]["values"][1][0]

    def refresh():
        sqlite_etl.run("live", path)
        result = customer_ar.calculate(balance_report.read_ledger(path), AS_OF)
        return next(
            g
            for g in result["customer_currency_groups"]
            if g["customer_id"] == customer
        )

    before = refresh()
    tabs[1]["values"].append(
        [
            "I-NEW",
            customer,
            "2026-10-01",
            "2026-11-16",
            "PO",
            "Sample",
            "EUR",
            "100.29",
            "0.00",
            "100.29",
        ]
    )
    added = refresh()
    assert added["overdue_cents"] == before["overdue_cents"] + 10029
    tabs[2]["values"][0].append("Application_Date")
    tabs[2]["values"].append(
        [
            "P-NEW",
            "I-NEW",
            customer,
            "2026-12-15",
            "20.17",
            "EUR",
            "SEPA",
            "TEST",
            "2026-12-17",
        ]
    )
    assert refresh()["overdue_cents"] == before["overdue_cents"] + 8012


def test_T30_historical():
    assert one(payments=(PAY,), as_of=AS_OF - DAY)["overdue_cents"] == 100000
    assert one(payments=(PAY,))["overdue_cents"] == 60000


@pytest.mark.parametrize(
    "problem", ["date", "terms", "duplicate", "missing", "customer", "control"]
)
def test_T31_mismatch(problem, monkeypatch):
    aged = ar_aging.calculate(Ledger((INV,)), AS_OF)
    if problem == "date":
        aged["as_of"] = AS_OF + DAY
    elif problem == "terms":
        aged["invoices"][0]["due_date"] = START
    elif problem == "duplicate":
        aged["invoices"] *= 2
    elif problem == "missing":
        aged["invoices"].clear()
    elif problem == "customer":
        aged["invoices"][0]["customer_id"] = "B"
    else:
        aged["by_currency"]["EUR"]["verified_outstanding_cents"] += 1
    monkeypatch.setattr(ar_aging, "calculate", lambda *args: aged)
    with pytest.raises(ValueError):
        run()


def test_T34_settled_invoice_not_oldest():
    recent = replace(INV, invoice_id="I2", due_date=AS_OF - DAY)
    group = one((INV, recent), payments=(replace(PAY, amount_cents=100000),))
    assert (
        group["oldest_overdue_days"] == 1
        and group["earliest_overdue_due_date"] == recent.due_date
    )


def test_T05_percentage_is_based_on_verified_amount():
    group = one(
        (
            replace(INV, gross_cents=60_000),
            replace(INV, invoice_id="I2", gross_cents=40_000, due_date=AS_OF),
        )
    )
    assert group["overdue_percentage"] == "60.00" and not group["known_overdue_only"]
    round_test = one(
        (
            replace(INV, gross_cents=1),
            replace(INV, invoice_id="I2", gross_cents=31, due_date=AS_OF),
        )
    )
    assert round_test["overdue_percentage"] == "3.13"


def test_T06_T32_settled_visible():
    group = one(payments=(replace(PAY, amount_cents=100_000),))
    assert (
        group["verified_outstanding_cents"] == 0 and group["overdue_percentage"] is None
    )
    assert group["currency"] == "EUR" and group["oldest_overdue_days"] is None


def test_T35_no_transactions_or_currency():
    result = run((), (A, B))
    assert not result["by_currency"] and result["customer_count"] == 2
    assert all(
        g["currency"] is None
        and g["verified_outstanding_cents"] == 0
        and g["overdue_percentage"] is None
        for g in result["customers_without_currency"]
    )


def test_overdue_share_limitation_explains_denominator_and_unknown_aging():
    result = run((INV,), (A,))
    assert (
        "The overdue share is overdue receivables divided by receivables outstanding, "
        "excluding provisional balances. Where aging is incomplete, only amounts known "
        "to be overdue count as overdue."
    ) in result["limitations"]


def test_T22_unclassified_in_denominator():
    group = one((INV, replace(INV, invoice_id="I2", due_date=None)))
    assert group["overdue_percentage"] == "50.00" and group["known_overdue_only"]
    assert group["verified_outstanding_cents"] == 200000 and group["current_cents"] == 0
    assert group["overdue_cents"] == group["unclassified_cents"] == 100000


CASE = Dispute("D1", "I1", "A", START, 200_000)


@pytest.mark.parametrize("portion", [1_000_000, 200_000], ids=["T13", "T14"])
def test_open_dispute(portion):
    group = one(
        (replace(INV, gross_cents=1_000_000),),
        disputes=(replace(CASE, amount_cents=portion),),
    )
    assert group["overdue_cents"] == group["open_dispute_exposure_cents"] == 1_000_000
    assert group["open_dispute_invoice_count"] == 1
    assert group["documented_original_disputed_cents"] == portion
    assert group["documented_dispute_ids"] == ["D1"]


def test_T15_T16_overlap_exposed_once_and_not_summed():
    case = replace(CASE, amount_cents=40_000)
    group = one(disputes=(case, replace(case, dispute_id="D2")))
    assert group["open_dispute_invoice_count"] == 1
    assert group["open_dispute_exposure_cents"] == 100_000
    assert group["documented_dispute_ids"] == []
    (err,) = group["dispute_exceptions"]
    assert err["original_disputed_cents"] is None and err["open_case_ids"] == [
        "D1",
        "D2",
    ]
    assert "possible_overlap" in err["exceptions"]


def test_T17_historical_dispute():
    case = replace(
        CASE, amount_cents=25_000, current_status="Resolved", resolution_date=AS_OF
    )
    assert one(disputes=(case,))["open_dispute_exposure_cents"] == 0
    assert (
        one(disputes=(case,), as_of=AS_OF - DAY)["open_dispute_exposure_cents"]
        == 100_000
    )


def test_T18_historical_dispute_unknown():
    group = one(
        disputes=(replace(CASE, current_status="Resolved", amount_cents=15_000),)
    )
    assert group["unknown_dispute_exposure_ids"] == ["I1"]
    assert group["open_dispute_exposure_cents"] is None
    assert group["dispute_exceptions"][0]["exceptions"] == ["unknown_dispute_status"]


def test_T36_partial_payment_not_assigned_to_dispute():
    group = one(disputes=(replace(CASE, amount_cents=75_000),), payments=(PAY,))
    assert group["open_dispute_exposure_cents"] == 60_000
    assert group["documented_original_disputed_cents"] == 75_000
    assert group["dispute_exceptions"][0]["exceptions"] == [
        "remaining_disputed_amount_unverified"
    ]


def test_provisional_credit_does_not_inflate_exposure():
    credit = Credit("CN", "I1", "A", "EUR", START, 1000, "Approved")
    group = one(disputes=(replace(CASE, amount_cents=500),), credits=(credit,))
    assert group["open_dispute_exposure_cents"] is None
    assert group["confirmed_open_exposure_cents"] == 0
    assert group["provisional_outstanding_bounds_cents"] == (99000, 100000)
    assert group["unresolved_credit_cents"] == 1000
    assert (
        "provisional_dispute_exposure" in group["dispute_exceptions"][0]["exceptions"]
    )


def test_no_invoice_unattributed_receipt():
    result = run(
        (),
        (),
        payments=(
            replace(PAY, customer_id=None, invoice_id=None, application_date=None),
        ),
    )
    assert result["customer_count"] == 0
    assert result["by_currency"]["EUR"]["unattributed_unallocated_cents"] == 40_000


def test_customer_command_reads_one_consistent_snapshot(monkeypatch, tmp_path, capsys):
    path = tmp_path / "test.sqlite3"
    sqlite_etl.run("offline", path)
    before = path.read_bytes()
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "report",
            "--database",
            str(path),
            "--customer",
            "C0001",
            "--as-of",
            "2020-01-01",
        ],
    )
    customer_report.main()
    report = json.loads(capsys.readouterr().out)
    (group,) = report["customer"]
    assert (
        group["currency"] is None
        and group["overdue_percentage"] == "N/A"
        and not report["invoices"]
    )
    assert path.read_bytes() == before
