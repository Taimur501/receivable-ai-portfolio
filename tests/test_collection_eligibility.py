"""Collection policy boundaries and reconciliation with isolated source data."""

import json
from dataclasses import replace
from datetime import date, timedelta

import pytest

from scripts import balance_report, check_sheets, collection_eligibility, sqlite_etl
from scripts.invoice_balances import Dispute, Invoice, Ledger, Payment, Promise

AS_OF = date(2026, 12, 17)
DAY = timedelta(days=1)
ISSUED = date(2026, 1, 1)
INVOICE = Invoice("I", "C", "EUR", ISSUED, 5000, AS_OF - DAY)
PAYMENT = Payment("P", "I", "C", "EUR", AS_OF - DAY, 5000, AS_OF)
DISPUTE = Dispute("D", "I", "C", AS_OF - DAY, 1000)
PROMISE = Promise("M", "I", "C", AS_OF - DAY, AS_OF)


def decision(invoice=INVOICE, **kwargs):
    (row,) = collection_eligibility.calculate(Ledger((invoice,), **kwargs), AS_OF)[
        "invoices"
    ]
    return row


@pytest.mark.parametrize(
    "days,reason,status",
    [
        (-8, "CURRENT_NO_ACTION", "no_action"),
        (-7, "PRE_DUE_7_DAYS", "candidate"),
        (-6, "CURRENT_NO_ACTION", "no_action"),
        (0, "CURRENT_NO_ACTION", "no_action"),
        (1, "OVERDUE_1_30", "candidate"),
        (30, "OVERDUE_1_30", "candidate"),
        (31, "OVERDUE_31_60", "candidate"),
        (60, "OVERDUE_31_60", "candidate"),
        (61, "OVERDUE_61_90", "candidate"),
        (90, "OVERDUE_61_90", "candidate"),
        (91, "HUMAN_REVIEW_91_PLUS", "human_review"),
    ],
)
def test_stage_at_threshold(days, reason, status):
    row = decision(replace(INVOICE, due_date=AS_OF - days * DAY))
    assert (row["primary_reason"], row["eligibility_status"]) == (reason, status)
    assert row["verified_outstanding_cents"] == 5000
    assert row["stage_91_plus"] == (days >= 91)


@pytest.mark.parametrize("paid,reason", [(5000, "SETTLED"), (1, "BELOW_THRESHOLD")])
def test_below_threshold_uses_remaining_invoice_balance(paid, reason):
    row = decision(
        payments=(replace(PAYMENT, amount_cents=paid),),
        disputes=(DISPUTE,),
        promises=(PROMISE,),
    )
    assert row["eligibility_status"] == "excluded"
    assert row["primary_reason"] == reason
    assert row["verified_outstanding_cents"] == 5000 - paid
    assert {"OPEN_DISPUTE", "ACTIVE_PAYMENT_PROMISE"} <= set(row["secondary_reasons"])


def test_partial_and_multiple_disputes_hold_whole_invoice_once():
    ledger = Ledger((INVOICE,), disputes=(DISPUTE, replace(DISPUTE, dispute_id="D2")))
    report = collection_eligibility.calculate(ledger, AS_OF)
    (row,) = report["invoices"]
    assert row["primary_reason"] == "OPEN_DISPUTE"
    assert row["evidence"]["open_dispute_ids"] == ["D", "D2"]
    assert row["evidence"]["dispute_exceptions"] == ["possible_overlap"]
    hold = report["by_currency"]["EUR"]["by_decision"]["hold"]
    assert (hold["invoice_count"], hold["verified_outstanding_cents"]) == (1, 5000)


def test_promise_inclusive_then_expires():
    ledger = Ledger((INVOICE,), promises=(PROMISE,))
    (held,) = collection_eligibility.calculate(ledger, AS_OF)["invoices"]
    (expired,) = collection_eligibility.calculate(ledger, AS_OF + DAY)["invoices"]
    assert held["primary_reason"] == "ACTIVE_PAYMENT_PROMISE"
    assert expired["primary_reason"] == "OVERDUE_1_30"
    assert "PAYMENT_PROMISE_EXPIRED" in expired["secondary_reasons"]


@pytest.mark.parametrize("open_dispute", [False, True])
def test_held_91_plus_retains_indicators(open_dispute):
    row = decision(
        replace(INVOICE, due_date=AS_OF - DAY * 91),
        disputes=(DISPUTE,) if open_dispute else (),
        promises=(PROMISE,),
    )
    assert row["primary_reason"] == (
        "OPEN_DISPUTE" if open_dispute else "ACTIVE_PAYMENT_PROMISE"
    )
    assert row["stage_91_plus"] and row["eligibility_status"] == "hold"
    assert "HUMAN_REVIEW_91_PLUS" in row["secondary_reasons"]
    assert ("ACTIVE_PAYMENT_PROMISE" in row["secondary_reasons"]) == open_dispute


def test_unconfirmed_signal_and_unknown_dispute_route_to_review():
    row = decision(
        promises=(replace(PROMISE, confirmed=False),),
        disputes=(replace(DISPUTE, current_status="Resolved"),),
    )
    assert row["primary_reason"] == "AMBIGUOUS_EVIDENCE"
    assert row["eligibility_status"] == "data_review"
    assert row["evidence"]["unverified_promise_ids"] == ["M"]
    assert row["evidence"]["unknown_dispute_ids"] == ["D"]
    assert "ACTIVE_PAYMENT_PROMISE" not in row["secondary_reasons"]


@pytest.mark.parametrize("due", [None, "invalid", ISSUED - DAY])
def test_missing_or_unreliable_due_date_precedes_holds(due):
    row = decision(replace(INVOICE, due_date=due), disputes=(DISPUTE,))
    assert row["primary_reason"] == "UNCLASSIFIED_DUE_DATE"
    assert row["eligibility_status"] == "data_review"
    assert row["secondary_reasons"] == ["OPEN_DISPUTE"]


def test_provisional_and_currency_are_separate_from_verified_totals():
    usd = replace(INVOICE, invoice_id="USD", currency="USD", gross_cents=100)
    ledger = Ledger((INVOICE, usd), payments=(replace(PAYMENT, application_date=None),))
    report = collection_eligibility.calculate(ledger, AS_OF)
    assert report == collection_eligibility.calculate(
        replace(ledger, invoices=(usd, INVOICE)), AS_OF
    )
    eur_row, usd_row = report["invoices"]
    assert eur_row["primary_reason"] == "PROVISIONAL_BALANCE"
    assert eur_row["verified_outstanding_cents"] is None
    assert eur_row["provisional_bounds_cents"] == (0, 5000)
    assert usd_row["primary_reason"] == "UNSUPPORTED_CURRENCY_THRESHOLD"
    assert usd_row["eligibility_status"] == "data_review"
    eur, usd_total = report["by_currency"].values()
    assert eur["by_primary_reason"]["PROVISIONAL_BALANCE"][
        "provisional_bounds_cents"
    ] == (0, 5000)
    assert eur["verified_outstanding_cents"] == 0
    assert usd_total["verified_outstanding_cents"] == 100
    assert (
        eur["reconciliation_difference_cents"]
        == usd_total["reconciliation_difference_cents"]
        == 0
    )


def test_subsequent_import_settles_invoice(client, tmp_path, monkeypatch, capsys):
    db = tmp_path / "source.sqlite3"
    monkeypatch.setattr(check_sheets, "connect", lambda: (client, "demo"))
    tabs = client.values_batch_get.return_value["valueRanges"]
    customer = tabs[0]["values"][1][0]
    tabs[1]["values"].append(
        [
            "I-NEW",
            customer,
            "2026-10-01",
            "2026-12-10",
            "PO",
            "Sample",
            "EUR",
            "100.29",
            "0.00",
            "100.29",
        ]
    )

    def refresh():
        sqlite_etl.run("live", db)
        report = collection_eligibility.calculate(balance_report.read_ledger(db), AS_OF)
        return next(row for row in report["invoices"] if row["invoice_id"] == "I-NEW")

    assert refresh()["primary_reason"] == "OVERDUE_1_30"
    tabs[2]["values"][0].append("Application_Date")
    tabs[2]["values"].append(
        [
            "P-NEW",
            "I-NEW",
            customer,
            "2026-12-15",
            "100.29",
            "EUR",
            "SEPA",
            "TEST",
            "2026-12-17",
        ]
    )
    settled = refresh()
    assert settled["primary_reason"] == "SETTLED"
    assert settled["verified_outstanding_cents"] == 0
    monkeypatch.setattr(
        "sys.argv",
        [
            "eligibility",
            "--database",
            str(db),
            "--as-of",
            str(AS_OF),
            "--invoice",
            "I-NEW",
        ],
    )
    collection_eligibility.run_cli(collection_eligibility.calculate, "Eligibility")
    (row,) = json.loads(capsys.readouterr().out)["invoices"]
    assert row["primary_reason"] == "SETTLED"


def test_matched_rule_traces_use_exact_conditions_and_available_references():
    cases = (
        (decision(disputes=(DISPUTE,), promises=(PROMISE,)), "OPEN_DISPUTE", ["D"]),
        (decision(promises=(PROMISE,)), "ACTIVE_PAYMENT_PROMISE", ["M"]),
        (
            decision(payments=(replace(PAYMENT, application_date=None),)),
            "PROVISIONAL_BALANCE",
            ["P"],
        ),
        (decision(replace(INVOICE, due_date=None)), "UNCLASSIFIED_DUE_DATE", []),
        (
            decision(promises=(replace(PROMISE, confirmed=False),)),
            "AMBIGUOUS_EVIDENCE",
            ["M"],
        ),
        (
            decision(replace(INVOICE, currency="USD")),
            "UNSUPPORTED_CURRENCY_THRESHOLD",
            [],
        ),
        (
            decision(replace(INVOICE, due_date=AS_OF - 91 * DAY)),
            "HUMAN_REVIEW_91_PLUS",
            [],
        ),
    )
    for row, primary, references in cases:
        assert row["primary_reason"] == primary
        assert list(row["rule_evidence"]) == [primary, *row["secondary_reasons"]]
        trace = row["rule_evidence"][primary]
        assert trace["condition"]
        assert trace["record_ids"] == references

    held = cases[0][0]["rule_evidence"]
    assert held["OPEN_DISPUTE"]["facts"]["Receivables outstanding (cents)"] == 5000
    assert (
        held["ACTIVE_PAYMENT_PROMISE"]["facts"]["Promise deadline"] == AS_OF.isoformat()
    )
    assert (
        cases[2][0]["rule_evidence"]["PROVISIONAL_BALANCE"]["facts"][
            "Unresolved payments (cents)"
        ]
        == 5000
    )
    assert cases[3][0]["rule_evidence"]["UNCLASSIFIED_DUE_DATE"]["facts"] == {
        "Due date": None,
        "Days past due": None,
        "Due date issue": "missing due date",
    }
    assert (
        cases[5][0]["rule_evidence"]["UNSUPPORTED_CURRENCY_THRESHOLD"]["facts"][
            "Approved threshold"
        ]
        is None
    )
