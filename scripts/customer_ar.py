"""Consolidate one Phase 4.2 aging report by stable customer ID and currency."""

from collections import defaultdict
from dataclasses import asdict
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from . import ar_aging
from .invoice_balances import Ledger


def _check(actual, expected, label):
    if actual != expected:
        raise ValueError(f"Customer reconciliation failed for {label}")


def _index(ledger, report, as_of):
    """Match the report to the same ledger, including invoice identity and terms."""
    _check(report["as_of"], as_of, "report date")
    master = {}
    for customer in ledger.customers or ():
        key = customer.customer_id
        if not isinstance(key, str) or not key.strip() or key in master:
            raise ValueError("Invalid or duplicate customer ID")
        master[key] = customer
    expected = {inv.invoice_id: inv for inv in ledger.invoices if inv.issued <= as_of}
    invoices = defaultdict(list)
    for row in report["invoices"]:
        _check(row["as_of"], as_of, "invoice date of report")
        original = expected.pop(row["invoice_id"], None)
        if original is None or any(row[k] != v for k, v in asdict(original).items()):
            raise ValueError("Invoice does not match the source snapshot")
        customer = row["customer_id"]
        if (
            not isinstance(customer, str)
            or not customer.strip()
            or (ledger.customers is not None and customer not in master)
        ):
            raise ValueError("Unknown invoice customer")
        invoices[customer, row["currency"]].append(row)
    if expected:
        raise ValueError("Missing invoices from source snapshot")
    receipts = defaultdict(list)
    exceptions = defaultdict(list)
    for payment in report["unallocated_payments"]:
        customer = payment["customer_id"]
        currency = payment["currency"]
        if (
            not isinstance(customer, str)
            or not customer.strip()
            or (ledger.customers is not None and customer not in master)
        ):
            exceptions[currency].append(payment)
        else:
            receipts[customer, currency].append(payment)
    return master, invoices, receipts, exceptions


def _bounds(rows, field):
    return tuple(sum(r[field][i] for r in rows) for i in (0, 1))


def overdue_percentage(overdue, total):
    if not total:
        return None
    return str(
        (Decimal(overdue * 100) / total).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
    )


def _dispute_evidence(row):
    """Treat the invoice exposure and the originally documented portion as overlapping."""
    cases = row["disputes"]
    opened = [case for case in cases if case["status_as_of"] == "open"]
    unknown = any(case["status_as_of"] == "unknown" for case in cases)
    issues = []
    if unknown:
        issues.append("unknown_dispute_status")
    if len(opened) > 1:
        issues.append("possible_overlap")
    if opened and row["balance_status"] == "provisional":
        issues.append("provisional_dispute_exposure")
    if opened and (row["applied_cents"] or row["approved_cents"]):
        issues.append("remaining_disputed_amount_unverified")
    original = opened[0]["amount_cents"] if len(opened) == 1 and not unknown else None
    if original is not None and original > row["gross_cents"]:
        issues.append("dispute_exceeds_gross")
        original = None
    return {
        "invoice_id": row["invoice_id"],
        "open_case_ids": [c["dispute_id"] for c in opened],
        "confirmed_exposure_cents": row["outstanding_cents"] if opened else None,
        "unknown_exposure": (
            (unknown and not opened)
            or (bool(opened) and row["balance_status"] == "provisional")
        )
        and row["outstanding_bounds_cents"][1] > 0,
        "original_disputed_cents": original,
        "exceptions": issues,
    }


def _disputes(rows):
    evidence = [r["dispute_evidence"] for r in rows if r["disputes"]]
    exposed = [e for e in evidence if e["confirmed_exposure_cents"]]
    unknown = [e for e in evidence if e["unknown_exposure"]]
    originals = [e for e in evidence if e["original_disputed_cents"] is not None]
    confirmed = sum(e["confirmed_exposure_cents"] for e in exposed)
    return {
        "open_dispute_invoice_count": len(exposed),
        "confirmed_open_exposure_cents": confirmed,
        "open_dispute_exposure_cents": None if unknown else confirmed,
        "unknown_dispute_exposure_ids": [e["invoice_id"] for e in unknown],
        "documented_original_disputed_cents": sum(
            e["original_disputed_cents"] for e in originals
        ),
        "documented_dispute_ids": [e["open_case_ids"][0] for e in originals],
        "dispute_exceptions": [e for e in evidence if e["exceptions"]],
    }


def _metrics(rows, receipts, supported):
    verified = [r for r in rows if r["balance_status"] == "verified"]
    provisional = [r for r in rows if r["balance_status"] == "provisional"]
    aging = ar_aging.summarize_population(verified, False)
    pending = ar_aging.summarize_population(provisional, True)
    outstanding = [r for r in verified if r["outstanding_cents"] > 0]
    overdue = [r for r in outstanding if r["aging_bucket"] in ar_aging.BUCKETS[1:]]
    oldest = max(overdue, key=lambda r: r["days_past_due"], default=None)
    total = sum(r["outstanding_cents"] for r in outstanding)
    current = aging["buckets"]["Current"]
    late = sum(r["outstanding_cents"] for r in overdue)
    unknown = aging["unclassified"]
    _check(
        total,
        current["outstanding_cents"] + late + unknown["outstanding_cents"],
        "balance",
    )
    _check(
        late,
        sum(aging["buckets"][b]["outstanding_cents"] for b in ar_aging.BUCKETS[1:]),
        "overdue",
    )
    _check(
        len(outstanding),
        current["count"] + len(overdue) + unknown["count"],
        "positive invoices",
    )
    _check(
        len(overdue),
        sum(aging["buckets"][b]["count"] for b in ar_aging.BUCKETS[1:]),
        "overdue count",
    )
    return {
        **_disputes(rows),
        "invoice_ids": [r["invoice_id"] for r in rows],
        "overdue_percentage": overdue_percentage(late, total),
        "known_overdue_only": bool(unknown["count"]),
        "invoice_count": len(rows),
        "verified_count": len(verified),
        "verified_outstanding_cents": total,
        "outstanding_count": len(outstanding),
        "current_cents": current["outstanding_cents"],
        "current_count": current["count"],
        "overdue_cents": late,
        "overdue_count": len(overdue),
        "unclassified_cents": unknown["outstanding_cents"],
        "unclassified_count": unknown["count"],
        "oldest_overdue_days": oldest["days_past_due"] if oldest else None,
        "earliest_overdue_due_date": oldest["due_date"] if oldest else None,
        "verified_aging": aging,
        "verified_excess_cents": sum(r["excess_cents"] for r in verified),
        "unallocated_count": len(receipts) if supported else None,
        "unallocated_cents": sum(p["amount_cents"] for p in receipts)
        if supported
        else None,
        "unallocated_payment_ids": [p["payment_id"] for p in receipts],
        "provisional_count": len(provisional),
        "provisional_invoice_ids": [r["invoice_id"] for r in provisional],
        "provisional_aging": pending,
        "provisional_outstanding_bounds_cents": _bounds(
            provisional, "outstanding_bounds_cents"
        ),
        "provisional_excess_bounds_cents": _bounds(provisional, "excess_bounds_cents"),
        "provisional_known_net_cents": sum(
            r["known_components_net_cents"] for r in provisional
        ),
        "unresolved_payment_cents": sum(
            r["unresolved_payment_cents"] for r in provisional
        ),
        "unresolved_credit_cents": sum(
            r["unresolved_credit_cents"] for r in provisional
        ),
        "promise_invoice_ids": [r["invoice_id"] for r in rows if r["promises"]],
        "exception_invoice_ids": [r["invoice_id"] for r in rows if r["exceptions"]],
    }


def _section(data, label):
    return data["buckets"][label] if label else data["unclassified"]


def _reconcile(groups, control, portfolio, unattributed):
    """Check customer totals against the independent Phase 4.1 and 4.2 controls."""
    for field in (
        "verified_outstanding_cents",
        "verified_excess_cents",
        "unresolved_payment_cents",
        "unresolved_credit_cents",
    ):
        _check(sum(g[field] for g in groups), control[field], field)
    for field in (
        "invoice_count",
        "verified_count",
        "outstanding_count",
        "current_cents",
        "current_count",
        "overdue_cents",
        "overdue_count",
        "unclassified_cents",
        "unclassified_count",
        "provisional_count",
        "provisional_known_net_cents",
        "open_dispute_invoice_count",
        "confirmed_open_exposure_cents",
        "documented_original_disputed_cents",
    ):
        _check(sum(g[field] for g in groups), portfolio[field], field)
    for field in (
        "invoice_ids",
        "documented_dispute_ids",
        "unknown_dispute_exposure_ids",
    ):
        _check(
            sorted(k for g in groups for k in g[field]), sorted(portfolio[field]), field
        )
    for population in ("verified_aging", "provisional_aging"):
        for label in (*ar_aging.BUCKETS, None):
            parts = [_section(g[population], label) for g in groups]
            expected = _section(control[population], label)
            _check(sum(p["count"] for p in parts), expected["count"], "bucket count")
            if population == "verified_aging":
                _check(
                    sum(p["outstanding_cents"] for p in parts),
                    expected["outstanding_cents"],
                    "bucket amount",
                )
            else:
                _check(
                    _bounds(parts, "outstanding_bounds_cents"),
                    expected["outstanding_bounds_cents"],
                    "provisional bucket",
                )
    _check(
        _bounds(groups, "provisional_outstanding_bounds_cents"),
        control["provisional_aging"]["total_bounds_cents"],
        "provisional AR",
    )
    _check(
        _bounds(groups, "provisional_excess_bounds_cents"),
        tuple(
            x - control["verified_excess_cents"] for x in control["excess_bounds_cents"]
        ),
        "provisional excess",
    )
    if control["unallocated_count"] is not None:
        _check(
            sum(g["unallocated_count"] for g in groups) + len(unattributed),
            control["unallocated_count"],
            "unallocated receipt count",
        )
        _check(
            sum(g["unallocated_cents"] for g in groups)
            + sum(p["amount_cents"] for p in unattributed),
            control["unallocated_cents"],
            "unallocated receipts",
        )
    return control["verified_outstanding_cents"] - sum(
        g["verified_outstanding_cents"] for g in groups
    )


def calculate(ledger: Ledger, as_of: date):
    """Keep the master, AR and aging together. Never accept separately sourced totals."""
    return summarize_aging(ledger, ar_aging.calculate(ledger, as_of), as_of)


def summarize_aging(ledger: Ledger, aging, as_of: date):
    """Build customer summaries from aging already calculated on this ledger."""
    aging_rows = []
    for source in sorted(aging["invoices"], key=lambda row: row["invoice_id"]):
        # Drop the raw sum: multiple open cases can describe the same disputed amount.
        row = dict(source)
        row.pop("open_disputed_cents", None)
        for field, key in (
            ("credits", "credit_note_id"),
            ("payments", "payment_id"),
            ("promises", "promise_id"),
            ("disputes", "dispute_id"),
        ):
            row[field] = sorted(row[field], key=lambda item: item[key])
        row["dispute_evidence"] = _dispute_evidence(row)
        aging_rows.append(row)
    report = {
        **aging,
        "invoices": aging_rows,
        "unallocated_payments": sorted(
            aging["unallocated_payments"], key=lambda row: row["payment_id"]
        ),
    }
    master, invoices, receipts, exceptions = _index(ledger, report, as_of)
    groups = []
    per_currency = defaultdict(list)
    for customer, currency in sorted(invoices.keys() | receipts.keys()):
        descriptor = (
            asdict(master[customer])
            if customer in master
            else {
                "customer_id": customer,
                "customer_name": None,
                "country": None,
                "segment": None,
                "industry": None,
            }
        )
        group = {
            **descriptor,
            "currency": currency,
            "as_of": as_of,
            **_metrics(
                invoices[customer, currency],
                receipts[customer, currency],
                ledger.unallocated_supported,
            ),
        }
        groups.append(group)
        per_currency[currency].append(group)
    represented = {g["customer_id"] for g in groups}
    no_currency = [
        {
            **asdict(master[key]),
            "as_of": as_of,
            "currency": None,
            **_metrics([], [], ledger.unallocated_supported),
        }
        for key in sorted(master.keys() - represented)
    ]
    totals = {}
    _check(
        set(per_currency) | set(exceptions), set(report["by_currency"]), "currencies"
    )
    for currency, control in report["by_currency"].items():
        rows = [r for r in report["invoices"] if r["currency"] == currency]
        payments = [
            p for p in report["unallocated_payments"] if p["currency"] == currency
        ]
        summary = _metrics(rows, payments, ledger.unallocated_supported)
        missing = exceptions[currency]
        difference = _reconcile(per_currency[currency], control, summary, missing)
        totals[currency] = {
            **summary,
            "customer_currency_groups": len(per_currency[currency]),
            "unattributed_verified_cents": 0,
            "overdue_difference_cents": sum(
                g["overdue_cents"] for g in per_currency[currency]
            )
            - summary["overdue_cents"],
            "unattributed_unallocated_payments": missing,
            "unattributed_unallocated_cents": sum(p["amount_cents"] for p in missing)
            if ledger.unallocated_supported
            else None,
            "reconciliation_difference_cents": difference,
        }
    return {
        "as_of": as_of,
        "limitations": (
            *report["limitations"],
            "Dispute amounts are original case amounts, not remaining disputed balances. Multiple open cases are excluded from documented totals.",
            "The overdue share is overdue receivables divided by receivables outstanding, excluding provisional balances. Where aging is incomplete, only amounts known to be overdue count as overdue.",
        ),
        "customer_count": len(represented) + len(no_currency),
        "customers_with_outstanding": len(
            {g["customer_id"] for g in groups if g["outstanding_count"]}
        ),
        "customers_with_overdue": len(
            {g["customer_id"] for g in groups if g["overdue_count"]}
        ),
        "customers_without_currency": no_currency,
        "customer_currency_groups": groups,
        "by_currency": totals,
        "invoices": report["invoices"],
        "unallocated_supported": ledger.unallocated_supported,
        "unallocated_payments": report["unallocated_payments"],
    }
