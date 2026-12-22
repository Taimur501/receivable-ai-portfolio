"""Evaluate collection eligibility using the reconciled customer AR report."""

from collections import defaultdict
from datetime import date

from . import ar_aging, customer_ar
from .balance_report import run_cli
from .decision_evidence import matched_rule_evidence
from .invoice_balances import Ledger

EUR_MINIMUM_CENTS = 5_000
STAGE_REASONS = dict(
    zip(
        ar_aging.BUCKETS,
        (
            "CURRENT_NO_ACTION",
            "OVERDUE_1_30",
            "OVERDUE_31_60",
            "OVERDUE_61_90",
            "HUMAN_REVIEW_91_PLUS",
        ),
        strict=True,
    )
)
STATUS_BY_REASON = {
    "SETTLED": "excluded",
    "BELOW_THRESHOLD": "excluded",
    "PROVISIONAL_BALANCE": "data_review",
    "UNCLASSIFIED_DUE_DATE": "data_review",
    "AMBIGUOUS_EVIDENCE": "data_review",
    "UNSUPPORTED_CURRENCY_THRESHOLD": "data_review",
    "OPEN_DISPUTE": "hold",
    "ACTIVE_PAYMENT_PROMISE": "hold",
    "CURRENT_NO_ACTION": "no_action",
    "PRE_DUE_7_DAYS": "candidate",
    "OVERDUE_1_30": "candidate",
    "OVERDUE_31_60": "candidate",
    "OVERDUE_61_90": "candidate",
    "HUMAN_REVIEW_91_PLUS": "human_review",
}


def _decision(row):
    outstanding = row["outstanding_cents"]
    days = row["days_past_due"]
    stage = ar_aging.bucket(days) if days is not None else None
    stage_reason = "PRE_DUE_7_DAYS" if days == -7 else STAGE_REASONS.get(stage)
    dispute = row["dispute_evidence"]
    open_dispute_ids = dispute["open_case_ids"]
    unknown_dispute_ids = [
        item["dispute_id"]
        for item in row["disputes"]
        if item["status_as_of"] == "unknown"
    ]
    promise_ids = defaultdict(list)
    for promise in row["promises"]:
        promise_ids[promise["deadline_state"]].append(promise["promise_id"])
    # Overlap affects disputed amounts. Any confirmed open case already holds
    # the whole invoice, so overlapping open cases do not obscure eligibility.
    ambiguous = bool(unknown_dispute_ids or promise_ids["unverified"])
    checks = (
        (outstanding == 0, "SETTLED"),
        (row["balance_status"] == "provisional", "PROVISIONAL_BALANCE"),
        (
            row["currency"] == "EUR"
            and outstanding is not None
            and 0 < outstanding < EUR_MINIMUM_CENTS,
            "BELOW_THRESHOLD",
        ),
        (days is None, "UNCLASSIFIED_DUE_DATE"),
        (ambiguous, "AMBIGUOUS_EVIDENCE"),
        (
            row["currency"] != "EUR" and outstanding != 0,
            "UNSUPPORTED_CURRENCY_THRESHOLD",
        ),
        (bool(open_dispute_ids), "OPEN_DISPUTE"),
        (bool(promise_ids["within_deadline"]), "ACTIVE_PAYMENT_PROMISE"),
        (stage_reason is not None and outstanding != 0, stage_reason),
        (bool(promise_ids["deadline_passed"]), "PAYMENT_PROMISE_EXPIRED"),
    )
    primary, *secondary = [reason for applies, reason in checks if applies]
    return {
        "invoice_id": row["invoice_id"],
        "customer_id": row["customer_id"],
        "currency": row["currency"],
        "as_of": row["as_of"],
        "balance_status": row["balance_status"],
        "verified_outstanding_cents": outstanding,
        "provisional_bounds_cents": row["outstanding_bounds_cents"]
        if outstanding is None
        else None,
        "due_date": row["due_date"],
        "days_past_due": days,
        "aging_stage": stage,
        "stage_91_plus": stage == "91+",
        "eligibility_status": STATUS_BY_REASON[primary],
        "primary_reason": primary,
        "secondary_reasons": secondary,
        "rule_evidence": matched_rule_evidence(
            row,
            [primary, *secondary],
            open_dispute_ids,
            unknown_dispute_ids,
            promise_ids,
            EUR_MINIMUM_CENTS,
        ),
        "evidence": {
            "exceptions": row["exceptions"],
            "dispute_exceptions": dispute["exceptions"],
            "open_dispute_ids": open_dispute_ids,
            "unknown_dispute_ids": unknown_dispute_ids,
            "active_promise_ids": promise_ids["within_deadline"],
            "unverified_promise_ids": promise_ids["unverified"],
            "expired_promise_ids": promise_ids["deadline_passed"],
            "payment_ids": [item["payment_id"] for item in row["payments"]],
            "credit_note_ids": [item["credit_note_id"] for item in row["credits"]],
        },
    }


def summarize_population(rows):
    provisional = [row for row in rows if row["balance_status"] == "provisional"]
    return {
        "invoice_count": len(rows),
        "verified_outstanding_cents": sum(
            row["verified_outstanding_cents"]
            for row in rows
            if row["balance_status"] == "verified"
        ),
        "provisional_count": len(provisional),
        "provisional_bounds_cents": tuple(
            sum(row["provisional_bounds_cents"][i] for row in provisional)
            for i in (0, 1)
        ),
    }


def _summary(rows, control):
    decisions = defaultdict(list)
    primary = defaultdict(list)
    secondary = defaultdict(list)
    for row in rows:
        decisions[row["eligibility_status"]].append(row)
        primary[row["primary_reason"]].append(row)
        for reason in row["secondary_reasons"]:
            secondary[reason].append(row)
    expected = {
        "invoice_count": control["invoice_count"],
        "verified_outstanding_cents": control["verified_outstanding_cents"],
        "provisional_count": control["provisional_count"],
        "provisional_bounds_cents": control["provisional_outstanding_bounds_cents"],
    }
    by_decision = {
        key: summarize_population(rows) for key, rows in sorted(decisions.items())
    }
    by_reason = {
        key: summarize_population(rows) for key, rows in sorted(primary.items())
    }
    for groups in (decisions, primary):
        if (
            summarize_population([row for group in groups.values() for row in group])
            != expected
        ):
            raise ValueError("Eligibility decisions do not reconcile to customer AR")
    return {
        **expected,
        "by_decision": by_decision,
        "by_primary_reason": by_reason,
        "by_secondary_reason": {
            key: summarize_population(rows) for key, rows in sorted(secondary.items())
        },
        "reconciliation_difference_cents": 0,
    }


def calculate(ledger: Ledger, as_of: date):
    return evaluate_customer_ar(customer_ar.calculate(ledger, as_of))


def evaluate_customer_ar(ar):
    """Apply eligibility rules to an existing reconciled customer AR report."""
    invoices = [_decision(row) for row in ar["invoices"]]
    groups = defaultdict(list)
    for row in invoices:
        groups[row["currency"]].append(row)
    return {
        "as_of": ar["as_of"],
        "invoice_count": len(invoices),
        "limitations": ar["limitations"],
        "by_currency": {
            currency: _summary(groups[currency], control)
            for currency, control in ar["by_currency"].items()
        },
        "invoices": invoices,
    }


if __name__ == "__main__":
    run_cli(calculate, __doc__)
