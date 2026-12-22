"""On-demand local worklist UI for a single synthetic invoice brief."""

import streamlit as st

from scripts import dashboard_data, gemini_case_brief

BRIEF_KEY = "worklist-ai-brief"


def _prepare(reports, row):
    invoice_id = row["invoice_id"]
    latest = dashboard_data.load_reports(
        as_of=reports.as_of,
        case_invoice_ids=(invoice_id,),
        include_candidate_evidence=True,
    )
    case_key = (invoice_id, row["customer_id"])
    if (
        latest.last_successful_import_utc != reports.last_successful_import_utc
        or not any(
            item == row and item["queue_classification"] == "standard_collection"
            for item in latest.prioritization["invoices"]
        )
    ):
        raise gemini_case_brief.BriefError(
            "The local report changed. Reopen the case before generating a brief."
        )
    invoice = next(
        item
        for item in latest.customer_analysis["invoices"]
        if (item["invoice_id"], item["customer_id"]) == case_key
    )
    return gemini_case_brief.case_context(
        invoice, row, latest.case_evidence.get(case_key)
    )


def show_case_brief(reports, visible):
    candidates = {
        row["invoice_id"]: row
        for rows in visible.values()
        for row in rows
        if row["queue_classification"] == "standard_collection"
    }
    if not candidates:
        st.session_state.pop(BRIEF_KEY, None)
        return
    st.subheader("AI case brief")
    st.caption(
        "An on-demand Gemini brief for human review. Only structured synthetic evidence for the selected invoice is sent."
    )
    invoice_id = st.selectbox(
        "Invoice for AI case brief",
        list(candidates),
        index=None,
        key="worklist-ai-invoice",
    )
    scope = (invoice_id, reports.as_of, reports.last_successful_import_utc)
    saved_scope, brief = st.session_state.get(BRIEF_KEY, (None, None))
    if saved_scope != scope:
        st.session_state.pop(BRIEF_KEY, None)
        brief = None
    key = gemini_case_brief.configured_key()
    if not key:
        st.info("Gemini setup needed. Set GEMINI_API_KEY in the local app environment.")
    synthetic = False
    if key and invoice_id is not None:
        synthetic = st.checkbox(
            "I confirm this invoice contains synthetic test data",
            key=f"worklist-ai-synthetic-{scope}",
        )
    if st.button("Generate AI case brief", disabled=not synthetic):
        st.session_state.pop(BRIEF_KEY, None)
        brief = None
        try:
            with st.spinner("Generating a case brief…"):
                context = _prepare(reports, candidates[invoice_id])
                brief = gemini_case_brief.generate(context, key)
            st.session_state[BRIEF_KEY] = (scope, brief)
        except (dashboard_data.DashboardDataError, gemini_case_brief.BriefError) as exc:
            st.error(str(exc))
    if brief is not None and key:
        for label, content in (
            ("Case summary", brief.summary),
            ("Supporting evidence", "\n".join(brief.evidence)),
            ("Uncertainties / missing information", brief.uncertainties),
            ("Suggested next human check", brief.next_check),
        ):
            st.markdown(f"**{label}**")
            st.text(content)
