"""Shared Streamlit reporting-date control and report load status."""

from datetime import date, datetime
from zoneinfo import ZoneInfo

import streamlit as st

from dashboard_display import DEFAULT_REPORTING_DATE
from dashboard_refresh import dismiss_refresh_success, refresh_result
from scripts import dashboard_data

REPORTING_DATE_KEY = "dashboard-reporting-date"


def select_reporting_date(today: date) -> date | None:
    as_of = st.date_input(
        "Reporting date",
        value=min(today, DEFAULT_REPORTING_DATE),
        min_value=date.min,
        max_value=today,
        key=REPORTING_DATE_KEY,
        format="YYYY-MM-DD",
        help="Choose the date to report on. The dashboard reads from the latest local import.",
    )
    if type(as_of) is not date or as_of > today:
        st.error("Choose a reporting date on or before today.")
        return None
    return as_of


def _timestamp(value: datetime | None) -> str:
    return (
        value.astimezone(ZoneInfo("Europe/Berlin")).strftime("%d %B %Y %H:%M:%S %Z")
        if value is not None
        else "Unavailable"
    )


PAGE_DESCRIPTIONS = {
    "AR Overview": "Track outstanding receivables, overdue exposure, and aging.",
    "Customer Analysis": "Review customer balances, overdue invoices, and disputes.",
    "Collection Worklist": "Review eligible invoices in their established collection order.",
    "Exceptions & Review": "Inspect holds and evidence gaps before taking action.",
    "Evidence Explorer": "Search synthetic disputes, incoming emails, payments, and credit notes by record ID.",
}


def show_page_heading(title: str, as_of: date):
    st.title(title, anchor=False)
    st.markdown(PAGE_DESCRIPTIONS[title])
    with st.container(horizontal=True, gap="medium", vertical_alignment="center"):
        st.caption(f"Reporting date · {as_of:%d %B %Y}")
        return st.empty()


def load_for_display(
    title: str,
    as_of: date,
    *,
    case_invoice_ids: tuple[str, ...] = (),
    review_evidence: bool = False,
) -> dashboard_data.DashboardReports | None:
    import_status = show_page_heading(title, as_of)
    try:
        # Keep the payload local to this render. Every rerun reads the current snapshot.
        with st.spinner("Loading reports…"):
            options = {}
            if case_invoice_ids:
                options["case_invoice_ids"] = case_invoice_ids
            if review_evidence:
                options["review_evidence"] = True
            reports = dashboard_data.load_reports(as_of=as_of, **options)
    except dashboard_data.DashboardDataError as exc:
        if refresh_result() == "committed":
            st.error(
                "The import committed, but the dashboard could not reload the reports."
            )
        st.error(str(exc))
        return None
    show_import_status(reports.last_successful_import_utc, caption=import_status)
    return reports


def show_import_status(last_successful_import_utc, *, caption=st):
    caption.caption(
        f"Last successful local import · {_timestamp(last_successful_import_utc)}"
    )
    if refresh_result() == "committed":
        if last_successful_import_utc is None:
            st.warning(
                "The import returned successfully, but its committed timestamp is unavailable."
            )
        else:
            notice, action = st.columns([4, 1], vertical_alignment="center")
            notice.success(
                "Data refreshed. Reports use the latest successful local import."
            )
            action.button(
                "Dismiss",
                key="dismiss-refresh-success",
                on_click=dismiss_refresh_success,
            )
