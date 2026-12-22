"""Explore stored synthetic evidence without altering financial decisions."""

from datetime import date
from hashlib import sha256

import streamlit as st

from dashboard_display import money
from dashboard_view import REPORTING_DATE_KEY, show_import_status, show_page_heading
from review_case_panel import render_rule_explanation
from scripts import dashboard_data
from scripts.evidence_explorer import SOURCES, EvidenceQuery

_TYPE_KEY = "evidence-explorer-kind"
_SEARCH_KEY = "evidence-explorer-search"
_SELECTED_KEY = "evidence-explorer-record"
_LINK_KEY = "evidence-explorer-link"


def _value(value):
    return value if value is not None and str(value).strip() else "Unavailable"


def _fields(items):
    st.table(
        [{"Field": name, "Stored value": _value(value)} for name, value in items],
        hide_index=True,
        border="horizontal",
    )


def _render_record(kind, result, as_of, reports):
    record = result.detail
    _, id_field, date_field = SOURCES[kind]
    st.subheader(record[id_field])
    st.caption("Provenance · Synthetic test data from the local receivables snapshot.")
    if not record[date_field]:
        st.warning("The stored date is unavailable.")
    elif record[date_field] > as_of.isoformat():
        st.warning(
            "This record is dated after the selected reporting date. It is shown for source inspection."
        )
    if not record["invoice_linked"] or not record["customer_linked"]:
        st.warning(
            "A customer or invoice link is missing or inconsistent in the source."
        )

    fields = [
        ("Record ID", record[id_field]),
        ("Customer ID", record["customer_id"]),
        ("Customer name", record["customer_name"]),
        ("Invoice ID", record["invoice_id"]),
    ]
    if kind == "Disputes":
        st.markdown("**Full stored dispute description**")
        st.text(_value(record["dispute_description"]))
        currency = record["currency"]
        fields.extend(
            [
                ("Category", record["dispute_category"]),
                ("Actual source status", record["dispute_status"]),
                (
                    "Original disputed amount",
                    money(record["disputed_amount_cents"], currency)
                    if currency
                    else f"{record['disputed_amount_cents']} cents · currency unavailable",
                ),
                ("Opened", record["dispute_date"]),
                ("Resolution date", record["resolution_date"]),
                ("Resolution notes", record["resolution_notes"]),
                ("Explicit dispute-to-email link", "Unavailable in this source"),
                (
                    "Related email IDs by invoice and customer through reporting date",
                    ", ".join(result.related_email_ids) or "None found",
                ),
            ]
        )
    elif kind == "Emails":
        st.markdown("**Full stored email body**")
        st.text(_value(record["email_body"]))
        fields.extend(
            [
                ("Thread ID", record["thread_id"]),
                ("Received", record["received_date"]),
                ("Sender", record["sender_email"]),
                ("Subject", record["email_subject"]),
                ("Stored category", record["expected_response_category"]),
                (
                    "Direction",
                    "Incoming customer sample. No separate direction field is stored.",
                ),
                ("Explicit dispute or promise link", "Unavailable in this source"),
                (
                    "Relationship",
                    "Related correspondence by invoice and customer. The record does not establish a cause for any hold.",
                ),
            ]
        )
    elif kind == "Payments":
        fields.extend(
            [
                ("Posted", record["payment_date"]),
                ("Applied", record.get("application_date")),
                ("Amount", money(record["payment_amount_cents"], record["currency"])),
                ("Payment method", record["payment_method"]),
                ("Payment reference", record["payment_reference"]),
            ]
        )
    else:
        fields.extend(
            [
                ("Created", record["credit_note_date"]),
                ("Approved", record.get("approval_date")),
                ("Approval status", record["approval_status"]),
                (
                    "Amount",
                    money(record["credit_note_amount_cents"], record["currency"]),
                ),
                ("Reason", record["credit_note_reason"]),
            ]
        )
    _fields(fields)

    position = (
        next(
            (
                row
                for row in reports.eligibility["invoices"]
                if row["invoice_id"] == record["invoice_id"]
                and row["customer_id"] == record["customer_id"]
            ),
            None,
        )
        if reports and record["invoice_linked"] and record["customer_linked"]
        else None
    )
    if position is None:
        st.write("Calculated receivables outstanding at reporting date · Unavailable")
        return
    st.write(
        f"Calculated receivables outstanding at reporting date · {money(position['verified_outstanding_cents'], position['currency'])}"
    )
    if position["provisional_bounds_cents"] is not None:
        low, high = (
            money(value, position["currency"])
            for value in position["provisional_bounds_cents"]
        )
        st.caption(f"Provisional outstanding range · {low} to {high}")
    st.markdown("**Matched collection rules at the reporting date**")
    render_rule_explanation(position)


def _select_record(key, record_ids):
    rows = st.session_state[key]["selection"]["rows"]
    st.session_state[_SELECTED_KEY] = record_ids[rows[0]] if rows else None


def render(as_of: date):
    import_status = show_page_heading("Evidence Explorer", as_of)
    link = (st.query_params.get("type"), st.query_params.get("record"))
    if link[0] in SOURCES and link[1] and st.session_state.get(_LINK_KEY) != link:
        (
            st.session_state[_TYPE_KEY],
            st.session_state[_SEARCH_KEY],
            st.session_state[_SELECTED_KEY],
        ) = link[0], link[1], link[1]
    st.session_state[_LINK_KEY] = link
    kind = st.radio(
        "Record type",
        list(SOURCES),
        horizontal=True,
        key=_TYPE_KEY,
        persist_state="page",
    )
    search = st.text_input(
        "Record ID",
        placeholder="Enter a complete or partial ID",
        key=_SEARCH_KEY,
        persist_state="page",
    ).strip()
    scope = (kind, search.casefold())
    if st.session_state.get("evidence-search-scope") != scope:
        st.session_state[_SELECTED_KEY] = (
            link[1]
            if link[0] == kind and link[1] and link[1].casefold() == scope[1]
            else None
        )
        st.session_state["evidence-search-scope"] = scope
    selected = st.session_state.get(_SELECTED_KEY)
    query = EvidenceQuery(kind, search, selected)
    reports = None
    try:
        reports = dashboard_data.load_reports(as_of=as_of, evidence_query=query)
        result = reports.evidence_search
        show_import_status(reports.last_successful_import_utc, caption=import_status)
    except dashboard_data.DashboardDataError:
        try:
            result = dashboard_data.load_source_evidence(as_of=as_of, query=query)
        except dashboard_data.DashboardDataError as exc:
            st.error(str(exc))
            return
        st.warning(
            "Calculated figures are unavailable. The Explorer is showing stored evidence only."
        )

    if not search:
        st.info("Enter a record ID or part of an ID to begin.")
        return
    if not result or not result.matches:
        st.info("No records match that ID.")
        return
    record_ids = tuple(row["record_id"] for row in result.matches)
    if selected is not None and selected not in record_ids:
        st.session_state[_SELECTED_KEY] = None
    rows = [
        {
            "Record ID": row["record_id"],
            "Customer": _value(row["customer_name"]),
            "Customer ID": row["customer_id"],
            "Invoice": row["invoice_id"],
            "Stored date": _value(row["record_date"]),
            "Timing": "After reporting date"
            if row["record_date"] and row["record_date"] > as_of.isoformat()
            else "—",
        }
        for row in result.matches
    ]
    if len(rows) == 1:
        st.table(rows, hide_index=True)
    else:
        key = (
            "evidence-results-" + sha256(repr((scope, record_ids)).encode()).hexdigest()
        )
        st.caption("Select a record in the results table to view its full details.")
        st.dataframe(
            rows,
            key=key,
            hide_index=True,
            on_select=lambda: _select_record(key, record_ids),
            selection_mode="single-row",
            selection_default={"selection": {"rows": [record_ids.index(selected)]}}
            if selected in record_ids
            else None,
            height=min(300, 38 + 35 * len(rows)),
        )
    if result.detail is not None:
        with st.container(border=True, key="dashboard-panel-evidence-record"):
            _render_record(kind, result, as_of, reports)


if __name__ == "__main__":
    render(st.session_state[REPORTING_DATE_KEY])
