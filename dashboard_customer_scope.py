"""Customer filters and presentation totals from reconciled report groups."""

from collections import defaultdict

from scripts.ar_aging import BUCKETS
from scripts.customer_ar import overdue_percentage

UNCLASSIFIED = "Unclassified"

DIMENSIONS = {
    "industry": "Industry",
    "segment": "Customer segment",
}


def dimensions(row):
    return {
        "industry": ((row["industry"] or "").strip() or UNCLASSIFIED,),
        "segment": ((row["segment"] or "").strip() or UNCLASSIFIED,),
    }


def customer_groups(report):
    grouped = defaultdict(list)
    for row in (
        report["customer_currency_groups"] + report["customers_without_currency"]
    ):
        grouped[row["customer_id"]].append(row)
    return dict(grouped)


def filter_options(groups):
    options = {name: set() for name in DIMENSIONS}
    for rows in groups.values():
        for name, labels in dimensions(rows[0]).items():
            options[name].update(labels)
    return {name: sorted(values, key=str.casefold) for name, values in options.items()}


def matching_customer_ids(groups, selection):
    matches = set()
    for customer_id, rows in groups.items():
        labels = dimensions(rows[0])
        if all(
            not values or set(values).intersection(labels[name])
            for name, values in selection.items()
        ):
            matches.add(customer_id)
    return matches


def currency_groups(groups, customer_ids):
    currencies = defaultdict(list)
    for customer_id, rows in groups.items():
        if customer_id in customer_ids:
            for row in rows:
                if row["currency"] is not None:
                    currencies[row["currency"]].append(row)
    return dict(sorted(currencies.items()))


def overview_totals(rows):
    """Sum existing customer-currency totals and the existing aging buckets."""
    totals = {
        field: sum(row[field] for row in rows)
        for field in (
            "verified_outstanding_cents",
            "overdue_cents",
            "provisional_count",
            "unclassified_count",
            "unclassified_cents",
            "invoice_count",
        )
    }
    totals["overdue_percentage"] = overdue_percentage(
        totals["overdue_cents"], totals["verified_outstanding_cents"]
    )
    totals["verified_aging"] = {
        "buckets": {
            bucket: {
                field: sum(
                    row["verified_aging"]["buckets"][bucket][field] for row in rows
                )
                for field in ("count", "outstanding_cents")
            }
            for bucket in BUCKETS
        }
    }
    return totals


def top_10(rows):
    verified = [row for row in rows if row["verified_outstanding_cents"] > 0]
    return sorted(
        verified,
        key=lambda row: (-row["verified_outstanding_cents"], row["customer_id"]),
    )[:10]


BREAKDOWNS = {"segment": DIMENSIONS["segment"], "industry": DIMENSIONS["industry"]}


def breakdown_label(row, dimension):
    return dimensions(row)[dimension][0]


def aging_breakdown(rows, dimension):
    """Aggregate authoritative buckets into mutually exclusive categories."""
    groups = defaultdict(list)
    for row in rows:
        category = breakdown_label(row, dimension)
        groups[category].append(row)
    summaries = {
        category: overview_totals(members)["verified_aging"]["buckets"]
        for category, members in sorted(groups.items())
    }
    return summaries


def suggested_customer(rows):
    ranked = top_10(rows)
    return ranked[0]["customer_id"] if ranked else None
