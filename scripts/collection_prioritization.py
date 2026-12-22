"""Rank Phase 4.4 collection candidates within each currency."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date

from . import collection_eligibility
from .balance_report import run_cli
from .invoice_balances import Ledger

COLLECTION_STAGES = {
    "OVERDUE_61_90": "urgent",
    "OVERDUE_31_60": "firmer",
    "OVERDUE_1_30": "friendly",
    "PRE_DUE_7_DAYS": "pre_due",
}


@dataclass(frozen=True)
class RankingPolicy:
    version: str = "urgency-first-v1"
    stage_order: tuple[str, ...] = ("urgent", "firmer", "friendly", "pre_due")

    def __post_init__(self):
        if (
            not self.version.strip()
            or len(self.stage_order) != len(COLLECTION_STAGES)
            or set(self.stage_order) != set(COLLECTION_STAGES.values())
        ):
            raise ValueError("A ranking policy needs a version and each stage once")

    def key(self, row):
        return (
            self.stage_order.index(row["collection_stage"]),
            -row["verified_outstanding_cents"],
            -row["days_past_due"],
            row["customer_id"],
            row["invoice_id"],
        )


DEFAULT_POLICY = RankingPolicy()


def _prepare(row, policy):
    status = row["eligibility_status"]
    reason = row["primary_reason"]
    if collection_eligibility.STATUS_BY_REASON.get(reason) != status:
        raise ValueError("Inconsistent eligibility decision")
    stage = COLLECTION_STAGES.get(reason)
    if status == "candidate" and (
        stage is None
        or row["balance_status"] != "verified"
        or row["verified_outstanding_cents"] is None
        or row["verified_outstanding_cents"] <= 0
        or row["stage_91_plus"]
        or row["days_past_due"] is None
    ):
        raise ValueError("Invalid collection candidate")
    return {
        **row,
        "queue_classification": "standard_collection"
        if status == "candidate"
        else status,
        "collection_stage": stage,
        "priority_position": None,
        "ranking_factors": None,
        "ranking_policy_version": policy.version,
        "priority_explanation": None,
    }


def _rank_candidates(candidates, policy):
    ordered = sorted(candidates, key=policy.key)
    for position, row in enumerate(ordered, start=1):
        stage_rank, _, _, customer_id, invoice_id = policy.key(row)
        cents = row["verified_outstanding_cents"]
        days = row["days_past_due"]
        stage = row["collection_stage"]
        timing = f"{days} days past due" if days >= 0 else f"{-days} days until due"
        row.update(
            priority_position=position,
            ranking_factors={
                "stage_order_position": stage_rank + 1,
                "outstanding_cents": cents,
                "days_past_due": days,
                "customer_id": customer_id,
                "invoice_id": invoice_id,
            },
            priority_explanation=(
                f"Position {position} in {row['currency']}. "
                f"Stage {stage.replace('_', ' ')} is {stage_rank + 1} of "
                f"{len(policy.stage_order)} in this policy. "
                f"The invoice has {cents // 100:,}.{cents % 100:02d} "
                f"{row['currency']} outstanding and {timing}. "
                f"Matching amounts and days within a stage are ordered by "
                f"customer ID ({customer_id}) and invoice ID ({invoice_id})."
            ),
        )
    return ordered


def rank_eligible_invoices(eligibility, policy: RankingPolicy = DEFAULT_POLICY):
    """Rank one Phase 4.4 report without changing its decisions or evidence."""
    as_of = eligibility["as_of"]
    controls = eligibility["by_currency"]
    groups = {currency: defaultdict(list) for currency in controls}
    seen = set()
    for row in eligibility["invoices"]:
        key, currency = row["invoice_id"], row["currency"]
        if key in seen or currency not in groups or row["as_of"] != as_of:
            raise ValueError("Duplicate invoice, unknown currency or mismatched date")
        seen.add(key)
        groups[currency][row["eligibility_status"]].append(_prepare(row, policy))
    if len(seen) != eligibility["invoice_count"]:
        raise ValueError("Invoice count differs from the eligibility report")

    invoices = []
    summaries = {}
    totals = collection_eligibility.summarize_population
    for currency, populations in sorted(groups.items()):
        control = controls[currency]
        candidates = _rank_candidates(populations.pop("candidate", []), policy)
        currency_rows = list(candidates)
        for _, rows in sorted(populations.items()):
            currency_rows.extend(sorted(rows, key=lambda row: row["invoice_id"]))
        status_totals = {status: totals(rows) for status, rows in populations.items()}
        if candidates:
            status_totals["candidate"] = totals(candidates)
        summary = totals(currency_rows)
        if status_totals != control["by_decision"] or any(
            control[key] != value for key, value in summary.items()
        ):
            raise ValueError("Priority populations do not reconcile to eligibility")
        invoices.extend(currency_rows)
        summaries[currency] = {
            **summary,
            "by_population": {
                "standard_collection": totals(candidates),
                **{
                    status: stats
                    for status, stats in sorted(status_totals.items())
                    if status != "candidate"
                },
            },
            "reconciliation_difference_cents": (
                summary["verified_outstanding_cents"]
                - control["verified_outstanding_cents"]
            ),
        }
    return {
        "as_of": as_of,
        "invoice_count": len(invoices),
        "limitations": eligibility["limitations"],
        "ranking_policy": {
            "version": policy.version,
            "stage_order": policy.stage_order,
            "tie_breakers": (
                "outstanding_cents_desc",
                "days_past_due_desc",
                "customer_id_asc",
                "invoice_id_asc",
            ),
        },
        "by_currency": summaries,
        "invoices": invoices,
    }


def calculate(ledger: Ledger, as_of: date, policy: RankingPolicy = DEFAULT_POLICY):
    return rank_eligible_invoices(
        collection_eligibility.calculate(ledger, as_of), policy
    )


if __name__ == "__main__":
    run_cli(calculate, __doc__)
