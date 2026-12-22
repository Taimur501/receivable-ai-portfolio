"""Calendar boundaries and independently worked financial examples in cents."""

import json
import subprocess
import sys
from dataclasses import replace
from datetime import date, timedelta

import pytest

from scripts import ar_aging, balance_report, check_sheets, invoice_balances, sqlite_etl
from scripts.invoice_balances import Credit, Dispute, Invoice, Ledger, Payment, Promise

DAY = timedelta(days=1)
AS_OF = date(2026, 12, 17)
ISSUED = date(2025, 1, 1)
INV = Invoice("A", "Buyer", "EUR", ISSUED, 100_000, AS_OF - 30 * DAY)
PAY = Payment("P", "A", "Buyer", "EUR", AS_OF - DAY, 40_000, AS_OF)
CN = Credit("C", "A", "Buyer", "EUR", AS_OF - DAY, 20_000, "Approved", AS_OF)


def report(inv=INV, as_of=AS_OF, **kwargs):
    return ar_aging.calculate(Ledger((inv,), **kwargs), as_of)


@pytest.mark.parametrize(
    "days,expected",
    [
        (-30, "Current"),
        (-1, "Current"),
        (0, "Current"),
        (1, "1–30"),
        (30, "1–30"),
        (31, "31–60"),
        (60, "31–60"),
        (61, "61–90"),
        (90, "61–90"),
        (91, "91+"),
        (365, "91+"),
    ],
    ids=[f"T{n:02}" for n in range(1, 12)],
)
def test_boundaries(days, expected):
    result = report(replace(INV, due_date=AS_OF - days * DAY))
    (row,) = result["invoices"]
    assert row["days_past_due"] == days
    assert row["aging_bucket"] == expected
    summary = result["by_currency"]["EUR"]["verified_aging"]
    assert summary["buckets"][expected] == {"count": 1, "outstanding_cents": 100_000}
    assert summary["classified_count"] == 1


@pytest.mark.parametrize(
    "paid,aged,excess",
    [(40_000, 60_000, 0), (100_000, 0, 0), (120_000, 0, 20_000)],
    ids=["T12", "T13", "T14"],
)
def test_age_remaining_only(paid, aged, excess):
    result = report(payments=(replace(PAY, amount_cents=paid),))
    eur = result["by_currency"]["EUR"]
    v = eur["verified_aging"]
    assert v["buckets"]["1–30"]["outstanding_cents"] == aged
    assert v["classified_count"] == int(aged > 0)
    assert v["zero_count"] == int(aged == 0)
    assert eur["verified_excess_cents"] == excess
    assert result["invoices"][0]["aging_bucket"] == ("1–30" if aged else None)


def test_T15_future_invoice_excluded():
    assert not report(replace(INV, issued=AS_OF + DAY, due_date=AS_OF + DAY))[
        "invoices"
    ]


@pytest.mark.parametrize(
    "payment_date,approval_date,amount",
    [
        (AS_OF + DAY, AS_OF, 80_000),
        (AS_OF, AS_OF + DAY, 60_000),
        (AS_OF, AS_OF, 40_000),
    ],
    ids=["T16", "T17", "both_on_cutoff"],
)
def test_effective_dates(payment_date, approval_date, amount):
    result = report(
        payments=(replace(PAY, application_date=payment_date),),
        credits=(replace(CN, approval_date=approval_date),),
    )
    assert result["by_currency"]["EUR"]["verified_aging"]["classified_cents"] == amount


def test_T18_partial_dispute():
    case = Dispute("D", "A", "Buyer", AS_OF, 10_000)
    row = report(disputes=(case,))["invoices"][0]
    assert row["open_disputed_cents"] == 10_000
    assert row["disputes"][0]["status_as_of"] == "open"
    assert (row["aging_bucket"], row["outstanding_cents"]) == ("1–30", 100_000)


def test_T19_active_promise():
    result = report(promises=(Promise("R", "A", "Buyer", AS_OF, AS_OF + DAY),))
    row = result["invoices"][0]
    assert row["promises"][0]["deadline_state"] == "within_deadline"
    assert (row["aging_bucket"], row["outstanding_cents"]) == ("1–30", 100_000)


@pytest.mark.parametrize(
    "due,issue",
    [
        (None, "missing_due_date"),
        ("2026-02-29", "invalid_due_date"),
        (ISSUED - DAY, "invalid_due_date"),
    ],
    ids=["T20", "T21", "before_issue"],
)
def test_due_date_exception(due, issue):
    result = report(replace(INV, due_date=due), payments=(PAY,))
    row = result["invoices"][0]
    assert issue in row["exceptions"]
    assert row["days_past_due"] is row["aging_bucket"] is None
    v = result["by_currency"]["EUR"]["verified_aging"]
    assert v["unclassified"] == {"count": 1, "outstanding_cents": 60_000}
    assert v["classified_cents"] == v["difference_cents"] == 0


def test_T22_provisional_classified_and_unclassified():
    ledger = Ledger(
        (
            INV,
            replace(INV, invoice_id="B", due_date=None),
            replace(INV, invoice_id="C"),
        ),
        (replace(PAY, application_date=None),),
        (replace(CN, invoice_id="B", approval_date=None),),
    )
    result = ar_aging.calculate(ledger, AS_OF)
    eur = result["by_currency"]["EUR"]
    assert eur["verified_aging"]["classified_cents"] == 100_000
    assert eur["provisional_invoices"] == 2
    p = eur["provisional_aging"]
    assert p["buckets"]["1–30"] == {
        "count": 1,
        "outstanding_bounds_cents": (60_000, 100_000),
    }
    assert p["unclassified"] == {
        "count": 1,
        "outstanding_bounds_cents": (80_000, 100_000),
    }
    assert p["total_bounds_cents"] == (140_000, 200_000)
    assert p["difference_bounds_cents"] == (0, 0)
    assert (
        eur["unresolved_payment_cents"] == 40_000
        and eur["unresolved_credit_cents"] == 20_000
    )
    assert result["invoices"][0]["balance_status"] == "provisional"
    assert result["invoices"][0]["outstanding_cents"] is None


def test_T23_currencies_and_unallocated():
    free = replace(PAY, invoice_id=None, application_date=None)
    result = ar_aging.calculate(
        Ledger(
            (INV, replace(INV, invoice_id="B", currency="USD", gross_cents=1700)),
            (free,),
        ),
        AS_OF,
    )
    assert {
        k: v["verified_aging"]["classified_cents"]
        for k, v in result["by_currency"].items()
    } == {"USD": 1700, "EUR": 100_000}
    assert result["by_currency"]["EUR"]["unallocated_cents"] == 40_000
    assert result["unallocated_payments"][0]["payment_id"] == "P"


def test_T24_one_cent_still_ages():
    result = report(payments=(replace(PAY, amount_cents=99_999),))
    assert result["by_currency"]["EUR"]["verified_aging"]["classified_cents"] == 1


def test_T25_empty():
    out = ar_aging.calculate(Ledger(()), AS_OF)
    assert (
        out["invoice_count"] == 0 and out["by_currency"] == {} and out["invoices"] == []
    )


def test_T26_repeatable():
    assert report() == report()


def test_T27_reporting_date_transition():
    assert report()["invoices"][0]["aging_bucket"] == "1–30"
    assert report(as_of=AS_OF + DAY)["invoices"][0]["aging_bucket"] == "31–60"


def test_T28_import_and_read_only_command(tmp_path, client, monkeypatch):
    path = tmp_path / "test.sqlite3"
    monkeypatch.setattr(check_sheets, "connect", lambda: (client, "demo"))
    tabs = client.values_batch_get.return_value["valueRanges"]
    customer = tabs[0]["values"][1][0]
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
    sqlite_etl.run("live", path)

    def imported():
        report = ar_aging.calculate(balance_report.read_ledger(path), AS_OF)
        return next(r for r in report["invoices"] if r["invoice_id"] == "I-NEW")

    assert imported()["outstanding_cents"] == 10029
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
    sqlite_etl.run("live", path)
    before = path.read_bytes()
    row = imported()
    assert row["days_past_due"] == 31 and row["outstanding_cents"] == 8012
    assert row["aging_bucket"] == "31–60"
    out = subprocess.check_output(
        [
            sys.executable,
            "-m",
            "scripts.ar_aging",
            "--as-of",
            "2026-12-17",
            "--invoice",
            "I-NEW",
            "--database",
            str(path),
        ]
    )
    assert json.loads(out)["invoices"][0]["outstanding_cents"] == 8012
    assert path.read_bytes() == before


def test_T29_bucket_population_and_exceptions():
    invoices = tuple(
        replace(
            INV,
            invoice_id=str(i),
            gross_cents=i + 1,
            due_date=AS_OF - days * DAY if days is not None else None,
        )
        for i, days in enumerate([0, 5, 45, 77, 91, None])
    )
    summary = ar_aging.calculate(Ledger(invoices), AS_OF)["by_currency"]["EUR"]
    v = summary["verified_aging"]
    assert tuple(v["buckets"]) == ("Current", "1–30", "31–60", "61–90", "91+")
    assert [b["outstanding_cents"] for b in v["buckets"].values()] == [1, 2, 3, 4, 5]
    assert v["classified_count"] == 5 and v["unclassified"]["count"] == 1
    assert summary["verified_outstanding_cents"] == 21 and v["difference_cents"] == 0


@pytest.mark.parametrize(
    "due,cutoff,days",
    [
        ("2024-02-28", "2024-03-01", 2),
        ("2025-02-28", "2025-03-01", 1),
        ("2025-12-31", "2026-01-01", 1),
        ("2026-01-31", "2026-03-03", 31),
    ],
)
def test_T30_calendar_days(due, cutoff, days):
    inv = replace(INV, issued=date(2023, 1, 1), due_date=due)
    assert (
        report(inv, date.fromisoformat(cutoff))["invoices"][0]["days_past_due"] == days
    )


def test_T31_mismatch_rejected():
    original = invoice_balances.calculate(Ledger((INV,)), AS_OF)
    with pytest.raises(ValueError, match="dates"):
        ar_aging.age_balances(original, AS_OF + DAY)
    original["invoices"][0]["as_of"] = AS_OF - DAY
    with pytest.raises(ValueError, match="reporting date"):
        ar_aging.age_balances(original, AS_OF)


@pytest.mark.parametrize("problem", ["duplicate", "missing", "amount", "provisional"])
def test_control_failures(problem):
    original = invoice_balances.calculate(Ledger((INV,)), AS_OF)
    if problem == "duplicate":
        original["invoices"] *= 2
    elif problem == "missing":
        original["invoices"].clear()
    elif problem == "amount":
        original["by_currency"]["EUR"]["verified_outstanding_cents"] += 1
    else:
        original["by_currency"]["EUR"]["outstanding_bounds_cents"] = (0, 1)
    with pytest.raises(ValueError):
        ar_aging.age_balances(original, AS_OF)


def test_legacy_fixture_reconciles_verified_and_provisional_independently(tmp_path):
    path = tmp_path / "legacy.sqlite3"
    sqlite_etl.run("offline", path)
    ledger = balance_report.read_ledger(path)
    original = invoice_balances.calculate(ledger, AS_OF)
    result = ar_aging.age_balances(original, AS_OF)
    eur = result["by_currency"]["EUR"]
    verified = eur["verified_aging"]
    provisional = eur["provisional_aging"]
    assert verified["classified_count"] == 550
    assert provisional["classified_count"] == 450
    assert verified["classified_cents"] == 656_432_483
    assert provisional["classified_bounds_cents"] == (29_741_932, 629_426_926)
    assert provisional["difference_bounds_cents"] == (0, 0)
    assert verified["difference_cents"] == 0
    assert original == invoice_balances.calculate(ledger, AS_OF)


def test_provisional_excess_without_possible_outstanding_is_not_aged():
    result = report(
        payments=(replace(PAY, amount_cents=110_000),),
        credits=(replace(CN, approval_date=None),),
    )
    eur = result["by_currency"]["EUR"]
    assert eur["provisional_aging"]["zero_count"] == 1
    assert eur["provisional_aging"]["classified_count"] == 0
    assert eur["excess_bounds_cents"] == (10_000, 30_000)
    assert result["invoices"][0]["aging_bucket"] is None
