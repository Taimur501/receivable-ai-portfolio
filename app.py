"""Local Streamlit navigation shell for Receivable AI."""

from datetime import date
from pathlib import Path

import streamlit as st

from dashboard_refresh import show_refresh_control
from dashboard_view import select_reporting_date


def main():
    st.set_page_config(
        page_title="Receivable AI", layout="wide", initial_sidebar_state=256
    )
    st.html(Path(__file__).with_name("dashboard_style.css"))
    assets = Path(__file__).with_name("assets")
    st.logo(
        assets / "receivable-wordmark.png",
        icon_image=assets / "receivable-mark.png",
        size="large",
    )
    page = st.navigation(
        [
            st.Page(
                "ar_overview_page.py",
                title="AR Overview",
                icon=":material/space_dashboard:",
                default=True,
            ),
            st.Page(
                "customer_analysis_page.py",
                title="Customer Analysis",
                icon=":material/groups:",
                url_path="customer-analysis",
            ),
            st.Page(
                "collection_worklist_page.py",
                title="Collection Worklist",
                icon=":material/view_list:",
                url_path="collection-worklist",
            ),
            st.Page(
                "exceptions_review_page.py",
                title="Exceptions & Review",
                icon=":material/fact_check:",
                url_path="exceptions-review",
            ),
            st.Page(
                "evidence_explorer_page.py",
                title="Evidence Explorer",
                icon=":material/search:",
                url_path="evidence-explorer",
            ),
        ]
    )
    with st.container(
        key="dashboard-panel-toolbar",
        horizontal=True,
        horizontal_alignment="distribute",
        vertical_alignment="center",
        border=True,
        gap="medium",
    ):
        with st.container(width=240, gap="small"):
            reporting_date = select_reporting_date(date.today())
        with st.container(width=240, gap="small"):
            show_refresh_control()
    if reporting_date is not None:
        page.run()


if __name__ == "__main__":
    main()
