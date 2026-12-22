"""Streamlit presentation for the read-only AR overview."""

from datetime import date

import streamlit as st

from dashboard_customer_scope import (
    BREAKDOWNS,
    aging_breakdown,
    breakdown_label,
    currency_groups,
    customer_groups,
    overview_totals,
)
from dashboard_display import money
from dashboard_filters import select_customers
from dashboard_layout import financial_table, metric_cards
from dashboard_view import REPORTING_DATE_KEY, load_for_display
from scripts.receivables_metrics import sales_days

# Colors use the full customer master order, so filtering never recolors categories.
AGING_COLORS = (
    "#267469",
    "#477DAF",
    "#AB6B42",
    "#9B7FD2",
    "#B3852F",
    "#2D91AD",
    "#9B5473",
    "#5E8544",
    "#A45C52",
    "#66749D",
    "#427F76",
    "#936796",
)


def _stacked_aging(currency, rows, dimension, labels, buckets):
    breakdown = aging_breakdown(rows, dimension)
    # Retain exact cents in the companion table. Only chart coordinates use major units.
    records = [
        {
            "Bucket": bucket,
            "Group": group,
            "Invoices": value[bucket]["count"],
            "Outstanding": money(value[bucket]["outstanding_cents"], currency),
            "Amount": value[bucket]["outstanding_cents"] / 100,
        }
        for bucket in buckets
        for group, value in breakdown.items()
    ]
    if not records:
        st.info("No receivables aging groups are available for this scope.")
        return
    st.vega_lite_chart(
        records,
        {
            "mark": {"type": "bar", "cornerRadiusEnd": 3},
            "params": [
                {
                    "name": "hover_group",
                    "select": {
                        "type": "point",
                        "fields": ["Group"],
                        "on": "pointerover",
                        "clear": "pointerout",
                        "toggle": False,
                    },
                }
            ],
            "encoding": {
                "x": {
                    "field": "Amount",
                    "type": "quantitative",
                    "stack": "zero",
                    "title": f"Outstanding ({currency})",
                },
                "y": {
                    "field": "Bucket",
                    "type": "ordinal",
                    "sort": list(buckets),
                    "title": "Aging bucket",
                },
                "color": {
                    "field": "Group",
                    "type": "nominal",
                    "title": BREAKDOWNS[dimension],
                    "scale": {
                        "domain": labels,
                        "range": [
                            AGING_COLORS[i % len(AGING_COLORS)]
                            for i in range(len(labels))
                        ],
                    },
                    "legend": {"values": list(breakdown), "orient": "bottom"},
                },
                "opacity": {
                    "condition": {"param": "hover_group", "value": 1},
                    "value": 0.62,
                },
                "tooltip": [
                    {"field": field, "type": kind}
                    for field, kind in (
                        ("Bucket", "nominal"),
                        ("Group", "nominal"),
                        ("Outstanding", "nominal"),
                        ("Invoices", "quantitative"),
                    )
                ],
            },
        },
        alt=f"Receivables aging in {currency}, stacked by {BREAKDOWNS[dimension].lower()}.",
    )
    financial_table(
        [
            {key: value for key, value in row.items() if key != "Amount"}
            for row in records
        ],
        key=f"overview-stacked-{currency}",
        height=270,
    )


def _render_currency(currency, summary, rows, dimension, labels, sales):
    st.header(currency)
    percentage = summary["overdue_percentage"]
    dso = f"{sales.dso} days" if sales.dso is not None else "N/A"
    ddso = f"{sales.ddso} days" if sales.ddso is not None else "N/A"
    metric_cards(
        f"overview-{currency}",
        (
            (
                "Receivables outstanding",
                money(summary["verified_outstanding_cents"], currency),
                "Outstanding amount supported by the report. Provisional balances are excluded.",
            ),
            ("Overdue receivables", money(summary["overdue_cents"], currency), None),
            (
                "Overdue share",
                f"{percentage}%" if percentage is not None else "N/A",
                "Overdue receivables divided by receivables outstanding. Provisional balances are excluded.",
            ),
            ("Invoice-based DSO", dso, None),
            ("Invoice-based DDSO", ddso, None),
        ),
    )

    st.caption(
        "Both use 90 calendar days of gross credit invoices less approved credits "
        "linked to those invoices. DSO uses all outstanding receivables. DDSO uses only overdue receivables."
    )
    if sales.limitation:
        st.caption(sales.limitation)

    if summary["provisional_count"]:
        st.warning(
            f"Provisional invoices: {summary['provisional_count']:,}. "
            "Their balances are excluded from the receivables totals shown above."
        )
    if summary["unclassified_count"]:
        st.info(
            f"{summary['unclassified_count']:,} invoices with "
            f"{money(summary['unclassified_cents'], currency)} outstanding have no "
            "reliable aging classification. These balances are included in receivables outstanding but do not count as overdue."
        )

    st.subheader("Receivables aging")
    buckets = summary["verified_aging"]["buckets"]
    if dimension is not None:
        _stacked_aging(currency, rows, dimension, labels, buckets)
        return
    chart_rows = [
        {"Bucket": label, "Outstanding": values["outstanding_cents"] / 100}
        for label, values in buckets.items()
    ]
    table_rows = [
        {
            "Bucket": label,
            "Invoices": values["count"],
            "Outstanding": money(values["outstanding_cents"], currency),
        }
        for label, values in buckets.items()
    ]
    with st.container(border=True, key=f"dashboard-panel-aging-{currency}"):
        chart, table = st.columns([3, 2], vertical_alignment="center")
        with chart:
            st.bar_chart(
                chart_rows,
                x="Bucket",
                y="Outstanding",
                y_label=f"Outstanding ({currency})",
                horizontal=True,
                sort=False,
                height=270,
                alt=f"Receivables outstanding by aging bucket in {currency}.",
            )
        with table:
            financial_table(table_rows, key=f"overview-aging-{currency}")


def render(as_of: date):
    reports = load_for_display("AR Overview", as_of)
    if reports is None:
        return

    customers = reports.customer_analysis
    groups = customer_groups(customers)
    currencies = customers["by_currency"]
    customer_count = customers["customer_count"]
    invoice_count = reports.ar_overview["invoice_count"]
    scope_controls, chart_controls = st.columns([3, 2], vertical_alignment="bottom")
    with scope_controls:
        selected, filtered = select_customers(groups, page="overview")
    scoped_groups = currency_groups(groups, selected)
    if filtered:
        st.caption(
            f"Before filters · {customer_count:,} customers · {invoice_count:,} invoices"
        )
        currencies = {
            currency: overview_totals(rows) for currency, rows in scoped_groups.items()
        }
        customer_count = len(selected)
        invoice_count = sum(summary["invoice_count"] for summary in currencies.values())
    st.write(
        f"Customers in scope **{customer_count:,}** · "
        f"Invoices at the reporting date **{invoice_count:,}**"
    )

    if not currencies:
        st.info(
            "No customers match these filters."
            if groups and not customer_count
            else "No receivables are available for this reporting date and customer scope."
        )
        return
    if st.session_state.get("overview-aging-breakdown") not in (None, *BREAKDOWNS):
        st.session_state["overview-aging-breakdown"] = None
    dimension = chart_controls.selectbox(
        "Break down aging by",
        [None, *BREAKDOWNS],
        format_func=lambda value: BREAKDOWNS.get(value, "None"),
        key="overview-aging-breakdown",
        persist_state="page",
    )
    labels = (
        sorted({breakdown_label(rows[0], dimension) for rows in groups.values()})
        if dimension
        else []
    )
    invoice_rows = {}
    for row in customers["invoices"]:
        if row["customer_id"] in selected:
            invoice_rows.setdefault(row["currency"], []).append(row)
    sales = {
        currency: sales_days(
            invoice_rows.get(currency, []), summary, as_of, reports.invoice_history
        )
        for currency, summary in currencies.items()
    }
    if len(currencies) > 1:
        for currency, tab in zip(
            sorted(currencies), st.tabs(sorted(currencies)), strict=True
        ):
            with tab:
                _render_currency(
                    currency,
                    currencies[currency],
                    scoped_groups.get(currency, []),
                    dimension,
                    labels,
                    sales[currency],
                )
    else:
        (currency,) = currencies
        _render_currency(
            currency,
            currencies[currency],
            scoped_groups.get(currency, []),
            dimension,
            labels,
            sales[currency],
        )

    with st.expander("Reporting limitations"):
        for limitation in reports.ar_overview["limitations"]:
            st.write(limitation)


if __name__ == "__main__":
    render(st.session_state[REPORTING_DATE_KEY])
