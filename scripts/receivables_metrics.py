"""Read-only metrics over the authoritative as-of invoice report."""

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal


@dataclass(frozen=True)
class SalesDays:
    dso: Decimal | None
    ddso: Decimal | None
    net_sales_cents: int | None
    limitation: str | None


@dataclass(frozen=True)
class PaymentDays:
    average: Decimal | None
    invoice_count: int
    excluded_dates: int
    limitation: str | None


def _window_start(as_of, days):
    return date.fromordinal(max(1, as_of.toordinal() - days + 1))


def _covered(history, start, end):
    return history is not None and history[0] <= start <= end <= history[1]


def _ratio(numerator, denominator):
    return (Decimal(numerator) / Decimal(denominator)).quantize(
        Decimal("0.1"), rounding=ROUND_HALF_UP
    )


def sales_days(rows, summary, as_of, history):
    """Use gross sales and approved gross credits for the same invoice cohort."""
    start = _window_start(as_of, 90)
    if not _covered(history, start, as_of):
        return SalesDays(
            None, None, None, "Insufficient 90-day sales history in this snapshot."
        )
    if summary["provisional_count"] or summary["unclassified_count"]:
        return SalesDays(
            None,
            None,
            None,
            "Provisional balances or unclassified aging prevent a reliable result.",
        )

    net = 0
    for row in rows:
        if start <= row["issued"] <= as_of:
            net += row["gross_cents"] - row["approved_cents"]
    if net <= 0:
        return SalesDays(
            None, None, net, "90-day net credit sales are zero or negative."
        )
    return SalesDays(
        _ratio(summary["verified_outstanding_cents"] * 90, net),
        _ratio(summary["overdue_cents"] * 90, net),
        net,
        None,
    )


def _cash_settlement(row):
    """Find the first day cash settles the obligation after effective credits."""
    payments = {}
    credits = {}
    for key, column, timeline in (
        ("payments", "application_date", payments),
        ("credits", "approval_date", credits),
    ):
        for item in row[key]:
            if item["recognition"] == "eligible":
                day = item[column]
                timeline[day] = timeline.get(day, 0) + item["amount_cents"]
    paid = credited = 0
    for day in sorted(payments.keys() | credits.keys()):
        credited += credits.get(day, 0)
        obligation = row["gross_cents"] - credited
        if obligation <= paid:
            return None  # Credit alone completed settlement on this day.
        paid += payments.get(day, 0)
        if paid >= obligation:
            return day
    return None


def average_payment_days(rows, as_of):
    """Count each cash-settled invoice once across the available as-of snapshot."""
    days = []
    excluded = 0
    for row in rows:
        if row["issued"] > as_of:
            continue
        if any(
            item["recognition"] in {"missing_application_date", "missing_approval_date"}
            for field in ("payments", "credits")
            for item in row[field]
        ):
            excluded += 1
            continue
        if row["outstanding_cents"] != 0:
            continue
        settled = _cash_settlement(row)
        if settled is not None and row["issued"] <= settled <= as_of:
            days.append((settled - row["issued"]).days)
    if not days:
        return PaymentDays(
            None,
            0,
            excluded,
            "No qualifying invoices reached cash settlement by the reporting date.",
        )
    return PaymentDays(_ratio(sum(days), len(days)), len(days), excluded, None)
