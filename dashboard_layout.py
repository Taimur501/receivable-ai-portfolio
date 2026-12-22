"""Small shared layout helpers for the Streamlit presentation."""

import streamlit as st


def metric_cards(key, cards):
    """Keep enough space for full amounts and wrap cards in narrow layouts."""
    with st.container(
        key=f"dashboard-cards-{key}",
        horizontal=True,
        horizontal_alignment="left",
        gap="medium",
    ):
        for index, (label, value, help_text) in enumerate(cards):
            with st.container(
                key=f"dashboard-panel-{key}-{index}", border=True, width=270
            ):
                st.metric(label, value, help=help_text)


def financial_table(rows, *, key, amount_column="last", height="content", alt=None):
    """Use a native table and align its formatted currency column."""
    with st.container(key=f"finance-{amount_column}-{key}", gap=None):
        st.table(rows, hide_index=True, border="horizontal", height=height, alt=alt)
