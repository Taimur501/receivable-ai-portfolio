"""Read-only view of the existing ranked collection candidates."""

from collections import defaultdict
from datetime import date
from decimal import Decimal

import streamlit as st

from dashboard_display import invoice_fields, money, reason_label
from dashboard_filters import filter_multiselect
from dashboard_view import REPORTING_DATE_KEY, load_for_display
from worklist_case_brief import BRIEF_KEY, show_case_brief

STAGE_LABELS = {
    "urgent": "Urgent",
    "firmer": "Firmer",
    "friendly": "Friendly",
    "pre_due": "Pre-due",
}
FILTER_PREFIX = "worklist-filter"
RANGES = ("Receivables outstanding", "Days past due", "Priority rank")


def _clear_filters():
    for key in list(st.session_state):
        if key.startswith(FILTER_PREFIX + "-"):
            del st.session_state[key]


def _range(container, label, *, step, minimum=None):
    container.caption(label)
    return tuple(
        container.number_input(
            f"{side} {label.lower()}",
            min_value=minimum,
            value=None,
            step=step,
            key=f"{FILTER_PREFIX}-{label}-{side}",
            persist_state="page",
        )
        for side in ("Min", "Max")
    )


def _within(value, bounds):
    low, high = bounds
    return (low is None or value >= low) and (high is None or value <= high)


def _filtered_groups(groups, names):
    candidates = [row for rows in groups.values() for row in rows]
    stages = {row["collection_stage"] for row in candidates}
    buckets = sorted({row["aging_stage"] for row in candidates})
    reasons = sorted({row["primary_reason"] for row in candidates})
    active = any(
        key.startswith(FILTER_PREFIX + "-") and value not in (None, "", [])
        for key, value in st.session_state.items()
    )
    label = "Worklist column filters · active" if active else "Worklist column filters"
    with st.expander(label, key="worklist-column-filters"):
        invoice_col, customer_col, currency_col = st.columns(3)
        invoice = (
            invoice_col.text_input(
                "Invoice ID", key=f"{FILTER_PREFIX}-invoice", persist_state="page"
            )
            .strip()
            .casefold()
        )
        customer = (
            customer_col.text_input(
                "Customer name or ID",
                key=f"{FILTER_PREFIX}-customer",
                persist_state="page",
            )
            .strip()
            .casefold()
        )
        selected_currencies = filter_multiselect(
            currency_col, "Currency", list(groups), key=f"{FILTER_PREFIX}-currency"
        )
        bucket_col, stage_col, reason_col = st.columns(3)
        selected_buckets = filter_multiselect(
            bucket_col, "Aging bucket", buckets, key=f"{FILTER_PREFIX}-bucket"
        )
        selected_stages = filter_multiselect(
            stage_col,
            "Collection stage",
            options=[stage for stage in STAGE_LABELS if stage in stages],
            format_func=STAGE_LABELS.__getitem__,
            key=f"{FILTER_PREFIX}-stage",
        )
        selected_reasons = filter_multiselect(
            reason_col,
            "Eligibility reason",
            reasons,
            format_func=reason_label,
            key=f"{FILTER_PREFIX}-reason",
        )
        rank_col, amount_col, days_col = st.columns(3)
        rank = _range(rank_col, RANGES[2], step=1, minimum=1)
        amount = _range(amount_col, RANGES[0], step=0.01, minimum=0.0)
        days = _range(days_col, RANGES[1], step=1)
        st.button(
            "Clear filters", on_click=_clear_filters, key="worklist-clear-filters"
        )
        if (
            any(value is not None for value in amount)
            and len(selected_currencies or groups) > 1
        ):
            st.caption("Amount limits apply in each invoice’s own currency.")

    visible = {
        currency: []
        for currency in groups
        if not selected_currencies or currency in selected_currencies
    }
    invalid = [
        label
        for label, (low, high) in zip(RANGES, (amount, days, rank), strict=True)
        if low is not None and high is not None and low > high
    ]
    if invalid:
        st.warning(
            f"Check these ranges. The minimum must be at most the maximum · {', '.join(invalid)}."
        )
        return visible

    amount_cents = tuple(
        Decimal(str(value)) * 100 if value is not None else None for value in amount
    )
    for currency in visible:
        visible[currency] = [
            row
            for row in groups[currency]
            if (
                (
                    customer in row["customer_id"].casefold()
                    or customer in (names.get(row["customer_id"]) or "").casefold()
                )
                and invoice in row["invoice_id"].casefold()
                and (not selected_stages or row["collection_stage"] in selected_stages)
                and (not selected_buckets or row["aging_stage"] in selected_buckets)
                and (not selected_reasons or row["primary_reason"] in selected_reasons)
                and _within(row["verified_outstanding_cents"], amount_cents)
                and _within(row["days_past_due"], days)
                and _within(row["priority_position"], rank)
            )
        ]
    return visible


def _render_ranked(currency, totals, rows, names):
    st.header(currency)
    full_balance = money(totals["verified_outstanding_cents"], currency)
    if len(rows) == totals["invoice_count"]:
        st.write(
            f"Eligible invoices **{len(rows):,}** · Receivables outstanding **{full_balance}**"
        )
    else:
        visible_cents = sum(row["verified_outstanding_cents"] for row in rows)
        st.write(
            f"Visible invoices **{len(rows):,} of {totals['invoice_count']:,}** · "
            f"Receivables outstanding shown **{money(visible_cents, currency)}** · "
            f"Full queue **{full_balance}**"
        )
    if not rows:
        st.info("No eligible invoices match these filters in this currency.")
        return

    st.dataframe(
        [
            {
                "Rank": row["priority_position"],
                **invoice_fields(row, names),
                "Currency": row["currency"],
                "Stage": STAGE_LABELS[row["collection_stage"]],
                "Eligibility reason": reason_label(row["primary_reason"]),
            }
            for row in rows
        ],
        hide_index=True,
        column_config={
            "Rank": st.column_config.NumberColumn(width=54),
            "Invoice": st.column_config.TextColumn(width=98),
            "Receivables outstanding": st.column_config.TextColumn(
                alignment="right", width=165
            ),
            "Days past due": st.column_config.NumberColumn(width=104),
            "Aging bucket": st.column_config.TextColumn(width=100),
        },
        column_order=(
            "Rank",
            "Invoice",
            "Customer",
            "Currency",
            "Receivables outstanding",
            "Days past due",
            "Aging bucket",
            "Stage",
            "Eligibility reason",
        ),
        height=340,
        alt=f"Ranked collection candidates in {currency}.",
    )
    candidates = {row["invoice_id"]: row for row in rows}
    invoice_id = st.selectbox(
        f"Priority explanation · {currency}",
        options=list(candidates),
        format_func=lambda key: f"#{candidates[key]['priority_position']} · {key}",
        key=f"collection-priority-explanation-{currency}",
    )
    if invoice_id is not None:
        row = candidates[invoice_id]
        with st.container(border=True, key=f"dashboard-panel-priority-{currency}"):
            st.write(row["priority_explanation"])
            if row["secondary_reasons"]:
                reasons = ", ".join(
                    reason_label(code) for code in row["secondary_reasons"]
                )
                st.caption(f"Additional eligibility reasons · {reasons}")


def render(as_of: date):
    reports = load_for_display("Collection Worklist", as_of)
    if reports is None:
        st.session_state.pop(BRIEF_KEY, None)
        return

    priority = reports.prioritization
    groups = defaultdict(list)
    for row in priority["invoices"]:
        if row["queue_classification"] == "standard_collection":
            groups[row["currency"]].append(row)
    names = {
        row["customer_id"]: row["customer_name"]
        for row in reports.customer_analysis["customer_currency_groups"]
    }
    st.caption(
        f"Ranking policy · {priority['ranking_policy']['version']}. Ranks are from the full queue."
    )
    st.subheader("Ranked candidates")
    visible = _filtered_groups(groups, names)
    if not groups:
        st.info("No eligible invoices are available for this reporting date.")
    elif not visible:
        st.info("No eligible invoices match the selected currencies.")
    for currency, rows in visible.items():
        totals = priority["by_currency"][currency]["by_population"][
            "standard_collection"
        ]
        _render_ranked(currency, totals, rows, names)
    show_case_brief(reports, visible)


if __name__ == "__main__":
    render(st.session_state[REPORTING_DATE_KEY])
