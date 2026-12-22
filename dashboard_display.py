"""Reporting date and monetary display shared by the dashboard pages."""

from datetime import date
from decimal import Decimal

DEFAULT_REPORTING_DATE = date(2026, 12, 17)


def money(cents: int | None, currency: str) -> str:
    if cents is None:
        return "Unavailable"
    return f"{currency} {Decimal(cents).scaleb(-2):,.2f}"


REASON_LABELS = {
    "SETTLED": "Settled",
    "BELOW_THRESHOLD": "Below collection threshold",
    "CURRENT_NO_ACTION": "Current · no action",
    "PRE_DUE_7_DAYS": "Pre-due candidate",
    "OVERDUE_1_30": "Friendly collection candidate",
    "OVERDUE_31_60": "Firmer collection candidate",
    "OVERDUE_61_90": "Urgent collection candidate",
    "HUMAN_REVIEW_91_PLUS": "91+ days · human review",
    "OPEN_DISPUTE": "Open dispute · hold",
    "ACTIVE_PAYMENT_PROMISE": "Active payment promise · hold",
    "PAYMENT_PROMISE_EXPIRED": "Payment promise expired",
    "PROVISIONAL_BALANCE": "Provisional balance · data review",
    "UNCLASSIFIED_DUE_DATE": "Unreliable due date · data review",
    "AMBIGUOUS_EVIDENCE": "Uncertain evidence · data review",
    "UNSUPPORTED_CURRENCY_THRESHOLD": "Currency threshold undefined · data review",
}


def reason_label(code: str) -> str:
    return REASON_LABELS.get(code, code)


REVIEW_POPULATIONS = (
    ("human_review", "Human review"),
    ("hold", "On hold"),
    ("data_review", "Data review"),
)


def invoice_fields(row, names):
    customer_id = row["customer_id"]
    name = names.get(customer_id)
    return {
        "Invoice": row["invoice_id"],
        "Customer": f"{name} · {customer_id}" if name else customer_id,
        "Receivables outstanding": money(
            row["verified_outstanding_cents"], row["currency"]
        ),
        "Days past due": row["days_past_due"],
        "Aging bucket": row["aging_stage"] or "—",
    }


def review_reason_fields(row):
    return {
        "Primary reason": reason_label(row["primary_reason"]),
        "Additional reasons": ", ".join(
            reason_label(code) for code in row["secondary_reasons"]
        )
        or "—",
    }
