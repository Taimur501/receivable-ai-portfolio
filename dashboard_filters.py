"""Shared controls for customer scope on the overview and analysis pages."""

import streamlit as st

from dashboard_customer_scope import DIMENSIONS, filter_options, matching_customer_ids


def _clear(keys):
    for key in keys:
        st.session_state[key] = []


def filter_multiselect(container, label, options, *, key, format_func=str):
    """Keep selected values even when a refresh removes their last matching row."""
    missing = [value for value in st.session_state.get(key, []) if value not in options]
    return container.multiselect(
        label,
        [*options, *missing],
        format_func=format_func,
        key=key,
        persist_state="page",
        help=(
            "Selected values with no current matches remain active until cleared."
            if missing
            else None
        ),
    )


def select_customers(groups, *, page):
    options = filter_options(groups)
    keys = {name: f"{page}-filter-{name}" for name in DIMENSIONS}
    active_count = sum(bool(st.session_state.get(key)) for key in keys.values())
    filter_label = (
        f"Customer filters · {active_count} active"
        if active_count
        else "Customer filters"
    )
    with st.expander(filter_label, key=f"{page}-customer-filters"):
        st.caption(
            "Customers can match any choice within a filter and must match every active filter."
        )
        selections = {}
        for (name, label), column in zip(
            DIMENSIONS.items(), st.columns(len(DIMENSIONS)), strict=True
        ):
            selections[name] = filter_multiselect(
                column,
                label,
                options[name],
                key=keys[name],
            )
        active = any(selections.values())
        st.button(
            "Clear filters",
            key=f"{page}-clear-filters",
            on_click=_clear,
            args=(tuple(keys.values()),),
            disabled=not active,
        )
    return matching_customer_ids(groups, selections), active
