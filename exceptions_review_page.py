"""Read-only review populations and supporting report evidence."""

from collections import defaultdict
from datetime import date
from hashlib import sha256

import streamlit as st

from dashboard_display import (
    REVIEW_POPULATIONS,
    invoice_fields,
    money,
    review_reason_fields,
)
from dashboard_view import REPORTING_DATE_KEY, load_for_display
from review_workflow_preview import render_selection

EMPTY_MESSAGES = {
    "human_review": "No invoices are assigned to human review.",
    "hold": "No invoices are on hold.",
    "data_review": "No invoices are assigned to data review.",
}


def _preview(value):
    text = " ".join((value or "").split())
    return f"{text[:96].rstrip()}…" if len(text) > 96 else text or "Not recorded"


def _review_fields(row, names, descriptions):
    fields = {
        **invoice_fields(row, names),
        "Due date": row["due_date"] or "Unavailable",
        **review_reason_fields(row),
    }
    status = row["queue_classification"]
    if status == "human_review":
        return fields

    del fields["Due date"], fields["Aging bucket"]
    rules = row["rule_evidence"]
    if status == "hold":
        dispute_ids = rules.get("OPEN_DISPUTE", {}).get("record_ids", ())
        scope = (row["invoice_id"], row["customer_id"])
        fields.update(
            {
                "Open dispute IDs": ", ".join(dispute_ids) or "Not recorded",
                "Dispute descriptions": "; ".join(
                    f"{key} · {_preview(descriptions.get((*scope, key)))}"
                    for key in dispute_ids
                )
                or "Not recorded",
            }
        )
    else:
        trace = rules.get(row["primary_reason"], {})
        fields.update(
            {
                "Evidence issue": trace.get("evidence_issue")
                or "Evidence detail unavailable",
                "Affected record IDs": ", ".join(trace.get("record_ids", ()))
                or "Not recorded",
                "Review required": trace.get("review_required")
                or "Review guidance unavailable",
            }
        )
    return fields


def _render_section(
    currency, label, status, rows, totals, names, descriptions, eligibility, snapshot
):
    st.subheader(label)
    if not rows:
        st.write(EMPTY_MESSAGES[status])
        return

    st.write(
        f"Invoices **{totals['invoice_count']:,}** · Receivables outstanding "
        f"**{money(totals['verified_outstanding_cents'], currency)}**"
    )
    if totals["provisional_count"]:
        st.caption(
            f"Provisional invoices · {totals['provisional_count']:,}. "
            "Their balances are excluded from the receivables total."
        )
    fields = [_review_fields(row, names, descriptions) for row in rows]
    identity = tuple((row["invoice_id"], row["customer_id"]) for row in rows)
    # Streamlit row positions refer to the current data. Never replay a position
    # against a different reporting date, import, or ordered invoice population.
    scope = sha256(repr((snapshot, identity)).encode()).hexdigest()[:20]
    key = f"review-{currency}-{status}-{scope}"
    controls = st.container(gap="small")
    edited = st.data_editor(
        [{"Select": False, **item} for item in fields],
        key=key,
        hide_index=True,
        disabled=list(fields[0]),
        column_config={
            "Select": st.column_config.CheckboxColumn(
                "Select",
                help="Check invoices to preview an action.",
                pinned=True,
            ),
            "Receivables outstanding": st.column_config.TextColumn(alignment="right"),
        },
        alt=f"{label} invoices in {currency}. Use the Select checkboxes to preview a local action.",
    )
    selected = [index for index, item in enumerate(edited) if item["Select"] is True]
    details = st.container(gap="small")
    with controls:
        render_selection(
            status,
            currency,
            [rows[i] for i in selected],
            [fields[i] for i in selected],
            eligibility,
            key,
            details,
        )


def render(as_of: date):
    reports = load_for_display("Exceptions & Review", as_of, review_evidence=True)
    if reports is None:
        return

    reviewed = dict(REVIEW_POPULATIONS)
    groups = defaultdict(lambda: defaultdict(list))
    for row in reports.prioritization["invoices"]:
        status = row["queue_classification"]
        if status in reviewed:
            groups[row["currency"]][status].append(row)

    if not groups:
        st.info(
            "No invoices require human review, a hold or data review for this reporting date."
        )
        return

    names = {
        row["customer_id"]: row["customer_name"]
        for row in reports.customer_analysis["customer_currency_groups"]
    }
    eligibility = {
        (row["invoice_id"], row["customer_id"]): row
        for row in reports.eligibility["invoices"]
    }
    snapshot = (reports.as_of, reports.last_successful_import_utc)
    for currency, sections in sorted(groups.items()):
        st.header(currency)
        populations = reports.prioritization["by_currency"][currency]["by_population"]
        for status, label in REVIEW_POPULATIONS:
            _render_section(
                currency,
                label,
                status,
                sections[status],
                populations.get(status),
                names,
                reports.dispute_descriptions,
                eligibility,
                snapshot,
            )


if __name__ == "__main__":
    render(st.session_state[REPORTING_DATE_KEY])
