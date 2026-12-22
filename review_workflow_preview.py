"""Local, unapplied previews for selected review invoices."""

from hashlib import sha256

import streamlit as st

from dashboard_display import money, reason_label
from scripts.collection_eligibility import STATUS_BY_REASON


def _legal_draft(fields):
    lines = [
        f"- {item['Invoice']} | {item['Customer']} | {item['Receivables outstanding']} | "
        f"{item['Primary reason']} | Additional reasons: {item['Additional reasons']}"
        for item in fields
    ]
    return "\n".join(
        [
            "Hello Legal team,",
            "",
            "Please review the following invoices and advise whether escalation is appropriate.",
            "",
            *lines,
            "",
            "Please confirm the appropriate next step for each invoice.",
        ]
    )


def _reminder_blockers(current):
    if current is None:
        return ["Current eligibility is unavailable"]
    reasons = [
        reason_label(code)
        for code in (current["primary_reason"], *current["secondary_reasons"])
        if STATUS_BY_REASON.get(code) in {"hold", "data_review", "human_review"}
    ]
    if current["stage_91_plus"] and "HUMAN_REVIEW_91_PLUS" not in (
        current["primary_reason"],
        *current["secondary_reasons"],
    ):
        reasons.append(reason_label("HUMAN_REVIEW_91_PLUS"))
    if not reasons and current["eligibility_status"] != "candidate":
        reasons.append(reason_label(current["primary_reason"]))
    return reasons


def _resume_preview(rows, eligibility, key, details):
    eligible = []
    blocked = []
    legal_review = []
    for row in rows:
        invoice_id = row["invoice_id"]
        current = eligibility.get((invoice_id, row["customer_id"]))
        reasons = _reminder_blockers(current)
        if current and current["stage_91_plus"]:
            legal_review.append(invoice_id)
        if reasons:
            blocked.append(
                {"Invoice": invoice_id, "Why reminders are blocked": "; ".join(reasons)}
            )
        else:
            eligible.append(invoice_id)
    preview = st.popover(
        "Resume reminders",
        key=f"{key}-resume",
        on_change="rerun",
        disabled=not eligible,
        help="Preview only. Available when current eligibility permits ordinary reminders.",
    )
    if preview.open and eligible:
        preview.write(
            f"Local preview only. No reminders have started for {', '.join(eligible)}."
        )
    if blocked:
        details.table(blocked, hide_index=True)
    if rows and not eligible:
        details.caption(
            "None of the selected invoices is currently eligible for ordinary reminders."
        )
    if legal_review:
        details.info(
            f"Internal legal review required for {', '.join(legal_review)}. "
            "Existing holds still apply. No review or escalation was initiated."
        )


def _data_preview(fields, key, details):
    action = st.segmented_control(
        "Preview action",
        ("Resolve issue", "Send to On Hold"),
        disabled=not fields,
        key=f"{key}-action",
    )
    if action is None or not fields:
        return
    with details:
        st.caption("Local preview only. No changes have been applied.")
        st.table(
            [
                {
                    label: item[label]
                    for label in (
                        "Invoice",
                        "Evidence issue",
                        "Affected record IDs",
                        "Review required",
                    )
                }
                for item in fields
            ],
            hide_index=True,
        )
        if action == "Send to On Hold":
            reason = st.text_input("Proposed hold reason", key=f"{key}-reason")
            confirmed = st.checkbox(
                "Confirm this reason for the preview only",
                key=f"{key}-confirm",
                disabled=not reason.strip(),
            )
            if reason.strip() and confirmed:
                st.info(
                    "Hold reason confirmed for the local preview. The selected invoices remain in Data Review."
                )
            else:
                st.caption("Enter and confirm a hold reason to complete the preview.")


def render_selection(status, currency, rows, fields, eligibility, table_key, details):
    amounts = [row["verified_outstanding_cents"] for row in rows]
    total = sum(amount for amount in amounts if amount is not None)
    unavailable = amounts.count(None)
    st.write(
        f"Selected invoices **{len(rows):,}** · Receivables outstanding **{money(total, currency)}**"
    )
    if unavailable:
        st.caption(
            f"{unavailable:,} selected balance(s) unavailable or provisional and excluded from this total."
        )
    selection = sha256(
        repr(tuple(row["invoice_id"] for row in rows)).encode()
    ).hexdigest()[:20]
    key = f"{table_key}-{selection}"
    if status == "human_review":
        preview = st.popover(
            "Send",
            key=f"{key}-legal",
            on_change="rerun",
            disabled=not fields,
            help="Opens an editable local legal draft. No email is sent.",
        )
        st.caption("Send opens a local legal draft for review.")
        if preview.open and fields:
            preview.caption(
                "Editable local draft preview for Legal. Nothing has been sent."
            )
            preview.text_input(
                "Recipients",
                placeholder="No recipients configured",
                disabled=True,
                key=f"{key}-recipients",
            )
            preview.text_area(
                "Draft", value=_legal_draft(fields), height=240, key=f"{key}-draft"
            )
    elif status == "hold":
        _resume_preview(rows, eligibility, key, details)
    else:
        _data_preview(fields, key, details)
