"""Finance examples use integer cents, with no external services or database."""

from dataclasses import replace
from datetime import date

import pytest

from scripts.invoice_balances import (
    Credit,
    Dispute,
    Invoice,
    Ledger,
    Payment,
    Promise,
    calculate,
)

START = date(2026, 6, 1)
CREATED = date(2026, 6, 28)
CUTOFF = date(2026, 6, 30)
LATER = date(2026, 7, 3)
INV = Invoice("I1", "C1", "EUR", START, 100_000)
PAY = Payment("P1", "I1", "C1", "EUR", CREATED, 40_000, CUTOFF)
CN = Credit("N1", "I1", "C1", "EUR", CREATED, 20_000, "Approved", CUTOFF)


def one(as_of=CUTOFF, **kwargs):
    return calculate(Ledger((INV,), **kwargs), as_of)["invoices"][0]


@pytest.mark.parametrize(
    "paid,outstanding,excess",
    [(0, 100_000, 0), (40_000, 60_000, 0), (100_000, 0, 0), (120_000, 0, 20_000)],
    ids=["T01", "T02", "T03", "T04"],
)
def test_payment_positions(paid, outstanding, excess):
    row = one(payments=(replace(PAY, amount_cents=paid),) if paid else ())
    assert row["applied_cents"] == paid
    assert row["outstanding_cents"] == outstanding
    assert row["excess_cents"] == excess
    assert row["net_cents"] == outstanding - excess
    assert row["balance_status"] == "verified"


def test_T05_later_application():
    row = one(payments=(replace(PAY, application_date=LATER),))
    assert row["outstanding_cents"] == 100_000
    assert row["payments"][0]["recognition"] == "future_application"


def test_T06_exclude_future_invoice():
    assert calculate(Ledger((replace(INV, issued=LATER),)), CUTOFF)["invoices"] == []


@pytest.mark.parametrize(
    "status,approved,cutoff,expected",
    [
        ("Approved", CREATED, CUTOFF, 80_000),
        ("Pending", None, CUTOFF, 100_000),
        ("Rejected", None, CUTOFF, 100_000),
        ("Approved", LATER, CUTOFF, 100_000),
        ("Approved", LATER, LATER, 80_000),
    ],
    ids=["T07", "T08", "T09", "T10", "T11"],
)
def test_actual_approval_date(status, approved, cutoff, expected):
    row = one(
        cutoff, credits=(replace(CN, approval_status=status, approval_date=approved),)
    )
    assert row["outstanding_cents"] == expected
    assert row["approved_cents"] == 100_000 - expected
    assert row["credits"][0]["credit_note_id"] == "N1"


def test_T12_missing_approval_date_is_not_zero_or_definitive():
    row = one(credits=(replace(CN, approval_date=None),), payments=(PAY,))
    assert row["known_components_net_cents"] == 60_000
    assert row["approved_cents"] == 0 and row["unresolved_credit_cents"] == 20_000
    assert row["balance_status"] == "provisional"
    assert row["outstanding_cents"] is row["net_cents"] is None
    assert row["outstanding_bounds_cents"] == (40_000, 60_000)
    assert row["exceptions"] == ["missing_approval_date"]


def test_T13_effective_on_cutoff():
    row = one(credits=(CN,), payments=(PAY,))
    assert row["outstanding_cents"] == 40_000
    assert row["payments"][0]["payment_id"] == "P1"


def test_T14_explicit_unallocated_receipts_stay_separate():
    receipt = replace(PAY, invoice_id=None, application_date=None)
    future = replace(receipt, payment_id="P2", posted=LATER)
    report = calculate(Ledger((INV,), (receipt, future)), CUTOFF)
    assert report["invoices"][0]["outstanding_cents"] == 100_000
    assert report["by_currency"]["EUR"]["unallocated_cents"] == 40_000
    assert [r["payment_id"] for r in report["unallocated_payments"]] == ["P1"]


@pytest.mark.parametrize("amount", [100_000, 10_000], ids=["T15", "T16"])
def test_dispute_never_offsets_receivables(amount):
    case = Dispute("D1", "I1", "C1", CREATED, amount)
    row = one(disputes=(case,))
    assert row["disputes"][0]["status_as_of"] == "open"
    assert row["open_disputed_cents"] == amount
    assert row["outstanding_cents"] == 100_000


def test_dispute_timeline_is_not_current_status():
    case = Dispute("D1", "I1", "C1", CREATED, 1000, LATER, "Resolved")
    assert one(START, disputes=(case,))["disputes"] == []
    assert one(disputes=(case,))["open_disputed_cents"] == 1000
    assert one(LATER, disputes=(case,))["disputes"][0]["status_as_of"] == "resolved"
    row = one(disputes=(replace(case, resolution_date=None),))
    assert row["disputes"][0]["status_as_of"] == "unknown"
    assert "missing_resolution_date" in row["exceptions"]


@pytest.mark.parametrize(
    "deadline,state",
    [(CUTOFF, "within_deadline"), (CREATED, "deadline_passed")],
    ids=["T17", "T18"],
)
def test_promise_never_reduces_balance(deadline, state):
    row = one(promises=(Promise("A", "I1", "C1", START, deadline),))
    assert row["promises"][0]["deadline_state"] == state
    assert row["outstanding_cents"] == 100_000


def test_T19_multiple_transactions_and_no_transfer_of_excess():
    ledger = Ledger(
        (INV, replace(INV, invoice_id="I2")),
        (PAY, replace(PAY, payment_id="P2", amount_cents=50_000)),
        (CN, replace(CN, credit_note_id="N2", amount_cents=5000)),
    )
    report = calculate(ledger, CUTOFF)
    row = report["invoices"][0]
    assert (row["applied_cents"], row["approved_cents"]) == (90_000, 25_000)
    assert row["excess_cents"] == 15_000
    assert [c["credit_note_id"] for c in row["credits"]] == ["N1", "N2"]
    assert report["by_currency"]["EUR"]["outstanding_cents"] == 100_000
    assert report["by_currency"]["EUR"]["excess_cents"] == 15_000


def test_T20_exact_cents():
    assert (
        one(
            payments=(replace(PAY, amount_cents=2901),),
            credits=(replace(CN, amount_cents=108),),
        )["outstanding_cents"]
        == 96_991
    )
    with pytest.raises(ValueError):
        one(payments=(replace(PAY, amount_cents=0.29),))


def test_T21_no_currency_mixing():
    report = calculate(
        Ledger(
            (INV, replace(INV, invoice_id="I2", currency="USD", gross_cents=25_000)),
            (PAY,),
        ),
        CUTOFF,
    )
    assert {k: v["outstanding_cents"] for k, v in report["by_currency"].items()} == {
        "EUR": 60_000,
        "USD": 25_000,
    }
    with pytest.raises(ValueError):
        one(credits=(replace(CN, currency="USD"),))


def test_T22_repeatable():
    ledger = Ledger((INV,), (PAY,), (CN,))
    assert calculate(ledger, CUTOFF) == calculate(ledger, CUTOFF)


@pytest.mark.parametrize(
    "bad",
    [
        {"payments": (replace(PAY, invoice_id="unknown"),)},
        {"credits": (replace(CN, customer_id="other"),)},
        {"payments": (PAY, PAY)},
        {"credits": (replace(CN, approval_date=START),)},
        {"payments": (replace(PAY, application_date=START),)},
    ],
)
def test_T24_reject_invalid_links_duplicates_or_dates(bad):
    with pytest.raises(ValueError):
        one(**bad)


def test_T25_unresolved_application_and_excess_range():
    row = one(payments=(replace(PAY, application_date=None, amount_cents=120_000),))
    assert row["applied_cents"] == 0 and row["unresolved_payment_cents"] == 120_000
    assert row["outstanding_bounds_cents"] == (0, 100_000)
    assert row["excess_bounds_cents"] == (0, 20_000)
    assert row["excess_cents"] is row["outstanding_cents"] is None
    assert "missing_application_date" in row["exceptions"]


def test_future_documents_with_missing_dates_do_not_contaminate_cutoff():
    row = one(
        START,
        payments=(replace(PAY, application_date=None),),
        credits=(replace(CN, approval_date=None),),
    )
    assert row["outstanding_cents"] == 100_000 and not row["exceptions"]
