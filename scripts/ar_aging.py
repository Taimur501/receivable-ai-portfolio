"""Report invoice aging by currency at one reporting date. All amounts are cents."""

from bisect import bisect_left
from collections import defaultdict
from datetime import date

from . import invoice_balances

BUCKETS = ("Current", "1–30", "31–60", "61–90", "91+")


def bucket(days):
    return BUCKETS[bisect_left((0, 30, 60, 90), days)]


def _due_date(raw, issued):
    if raw is None or raw == "":
        return None, "missing_due_date"
    if isinstance(raw, str):
        try:
            parsed = date.fromisoformat(raw)
        except ValueError:
            return None, "invalid_due_date"
        if parsed.isoformat() != raw:
            return None, "invalid_due_date"
    else:
        parsed = raw
    if type(parsed) is not date or parsed < issued:
        return None, "invalid_due_date"
    return parsed, None


def _classify(row, as_of):
    if row["as_of"] != as_of or row["issued"] > as_of:
        raise ValueError("Inconsistent invoice reporting date")
    due, issue = _due_date(row.get("due_date"), row["issued"])
    days = (as_of - due).days if due else None
    status = row["balance_status"]
    if status not in ("verified", "provisional"):
        raise ValueError("Unknown verification status")
    upper = row["outstanding_bounds_cents"][1]
    if (
        status == "verified"
        and row["outstanding_bounds_cents"] != (row["outstanding_cents"],) * 2
    ):
        raise ValueError("Inconsistent verified outstanding balance")
    label = bucket(days) if upper > 0 and days is not None else None
    return {
        **row,
        "days_past_due": days,
        "aging_bucket": label,
        "exceptions": row["exceptions"] + ([issue] if issue else []),
    }


def _group(rows, provisional):
    if provisional:
        return {
            "count": len(rows),
            "outstanding_bounds_cents": tuple(
                sum(row["outstanding_bounds_cents"][i] for row in rows) for i in (0, 1)
            ),
        }
    return {
        "count": len(rows),
        "outstanding_cents": sum(row["outstanding_cents"] for row in rows),
    }


def summarize_population(rows, provisional):
    # A zero upper bound cannot contribute AR even when the excess is uncertain.
    groups = defaultdict(list)
    zero = 0
    for row in rows:
        if row["outstanding_bounds_cents"][1] == 0:
            zero += 1
        else:
            groups[row["aging_bucket"]].append(row)
    buckets = {label: _group(groups[label], provisional) for label in BUCKETS}
    unclassified = _group(groups[None], provisional)
    classified_count = sum(b["count"] for b in buckets.values())
    if classified_count + unclassified["count"] + zero != len(rows):
        raise ValueError("Invoice counts do not reconcile")
    return {
        "buckets": buckets,
        "classified_count": classified_count,
        "unclassified": unclassified,
        "zero_count": zero,
    }


def _summary(rows, control):
    verified = [r for r in rows if r["balance_status"] == "verified"]
    provisional = [r for r in rows if r["balance_status"] == "provisional"]
    if (
        len(rows) != control["invoices"]
        or len(verified) != control["verified_invoices"]
        or len(provisional) != control["provisional_invoices"]
    ):
        raise ValueError("Aging population differs from balance engine")
    verified_groups = summarize_population(verified, False)
    provisional_groups = summarize_population(provisional, True)
    classified = sum(
        b["outstanding_cents"] for b in verified_groups["buckets"].values()
    )
    verified_total = control["verified_outstanding_cents"]
    difference = (
        verified_total
        - classified
        - verified_groups["unclassified"]["outstanding_cents"]
    )
    # Phase 4.1 portfolio bounds contain the exact verified amount in both endpoints.
    expected = tuple(
        bound - verified_total for bound in control["outstanding_bounds_cents"]
    )
    classified_bounds = tuple(
        sum(
            b["outstanding_bounds_cents"][i]
            for b in provisional_groups["buckets"].values()
        )
        for i in (0, 1)
    )
    gaps = tuple(
        expected[i]
        - classified_bounds[i]
        - provisional_groups["unclassified"]["outstanding_bounds_cents"][i]
        for i in (0, 1)
    )
    if difference or any(gaps):
        raise ValueError("Aging amounts differ from balance engine")
    return {
        **control,
        "verified_aging": {
            **verified_groups,
            "classified_cents": classified,
            "difference_cents": difference,
        },
        "provisional_aging": {
            **provisional_groups,
            "classified_bounds_cents": classified_bounds,
            "total_bounds_cents": expected,
            "difference_bounds_cents": gaps,
        },
        "verified_excess_cents": sum(r["excess_cents"] for r in verified),
    }


def age_balances(report, as_of: date):
    """Classify a Phase 4.1 report without recomputing its balances or changing it."""
    if type(as_of) is not date or report["as_of"] != as_of:
        raise ValueError("Aging and balance reporting dates must match")
    seen = set()
    by_currency = defaultdict(list)
    invoices = []
    for source in report["invoices"]:
        key = source["invoice_id"]
        if key in seen or source["currency"] not in report["by_currency"]:
            raise ValueError("Duplicate invoice or unknown currency")
        seen.add(key)
        row = _classify(source, as_of)
        invoices.append(row)
        by_currency[row["currency"]].append(row)
    return {
        **report,
        "invoices": invoices,
        "invoice_count": len(invoices),
        "limitations": (
            *report["limitations"],
            "Aging uses the recorded due date. Prior amendments to due dates cannot be reconstructed from a snapshot.",
        ),
        "by_currency": {
            currency: _summary(by_currency[currency], control)
            for currency, control in report["by_currency"].items()
        },
    }


def calculate(ledger: invoice_balances.Ledger, as_of: date):
    return age_balances(invoice_balances.calculate(ledger, as_of), as_of)


if __name__ == "__main__":
    from .balance_report import run_cli

    run_cli(calculate, __doc__)
