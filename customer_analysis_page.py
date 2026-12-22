"""Customer balances and supporting invoices from one dashboard snapshot."""

from datetime import date

import streamlit as st

from dashboard_customer_scope import (
    currency_groups,
    customer_groups,
    dimensions,
    suggested_customer,
    top_10,
)
from dashboard_display import money, reason_label
from dashboard_filters import select_customers
from dashboard_layout import financial_table, metric_cards
from dashboard_view import REPORTING_DATE_KEY, load_for_display
from scripts.receivables_metrics import average_payment_days


def _invoice_row(invoice, decision):
    return {
        "Invoice": invoice["invoice_id"],
        "Due date": invoice["due_date"] or "Unavailable",
        "Days past due": invoice["days_past_due"],
        "Aging bucket": invoice["aging_bucket"] or "—",
        "Receivables outstanding": money(
            invoice["outstanding_cents"], invoice["currency"]
        ),
        "Collection reason": reason_label(decision["primary_reason"])
        if decision
        else "Unavailable",
    }


def _invoice_details(invoice, decision):
    currency = invoice["currency"]
    st.table(
        [_invoice_row(invoice, decision)],
        hide_index=True,
        border="horizontal",
    )
    financial_table(
        [
            {"Measure": label, "Amount": money(invoice[field], currency)}
            for label, field in (
                ("Gross invoice", "gross_cents"),
                ("Eligible applied payments", "applied_cents"),
                ("Eligible approved credits", "approved_cents"),
                ("Verified excess credit", "excess_cents"),
            )
        ],
        key=f"customer-invoice-{currency}",
    )
    if invoice["balance_status"] == "provisional":
        low, high = invoice["outstanding_bounds_cents"]
        st.warning(
            f"Provisional outstanding range · {money(low, currency)} to {money(high, currency)}."
        )
    for label, values in (
        ("Open dispute references", invoice["dispute_evidence"]["open_case_ids"]),
        (
            "Additional collection reasons",
            [reason_label(code) for code in decision["secondary_reasons"]]
            if decision
            else [],
        ),
    ):
        if values:
            st.caption(f"{label} · {', '.join(values)}")


def _disputes(summary, currency):
    st.subheader("Open disputes")
    financial_table(
        [
            {
                "Measure": "Full open-dispute invoice exposure",
                "Amount": money(summary["open_dispute_exposure_cents"], currency),
            },
            {
                "Measure": "Documented original disputed amounts",
                "Amount": money(
                    summary["documented_original_disputed_cents"], currency
                ),
            },
        ],
        key=f"customer-disputes-{currency}",
    )
    st.caption(
        "These measures overlap. Do not add them together. Original disputed amounts describe the amounts recorded when cases were opened."
    )
    if summary["unknown_dispute_exposure_ids"]:
        st.info(
            f"Some dispute exposure is uncertain. Confirmed invoice exposure · "
            f"{money(summary['confirmed_open_exposure_cents'], currency)}."
        )
    if summary["dispute_exceptions"]:
        st.caption(
            "Dispute records have reporting limitations, including possible overlaps or incomplete evidence. "
            "Documented amounts include only cases supported by the report."
        )


def _render_currency(summary, invoices, eligibility, payment_days):
    currency = summary["currency"]
    st.header(currency)
    average = (
        f"{payment_days.average} days" if payment_days.average is not None else "N/A"
    )
    metric_cards(
        f"customer-{currency}",
        [
            (
                label,
                money(summary[field], currency),
                "Provisional balances are excluded.",
            )
            for label, field in (
                ("Receivables outstanding", "verified_outstanding_cents"),
                ("Current receivables", "current_cents"),
                ("Overdue receivables", "overdue_cents"),
            )
        ]
        + [("Average days to pay", average, None)],
    )

    percent = summary["overdue_percentage"]
    overdue_share = f"{percent}%" if percent is not None else "N/A"
    st.write(
        f"Overdue share **{overdue_share}** · Overdue invoices **{summary['overdue_count']:,}** · "
        f"Invoices with receivables outstanding **{summary['outstanding_count']:,}** · "
        f"Invoices at the reporting date **{summary['invoice_count']:,}**"
    )
    if summary["outstanding_count"] == 0:
        st.info("No confirmed receivables outstanding in this currency.")
    if summary["provisional_count"]:
        st.warning(
            f"Provisional invoices · {summary['provisional_count']:,}. "
            "Their balances are excluded from the receivables totals shown above."
        )
    if summary["unclassified_count"]:
        st.info(
            f"Receivables outstanding without a reliable aging bucket · "
            f"{money(summary['unclassified_cents'], currency)} on {summary['unclassified_count']:,} invoices. "
            "These balances are included in receivables outstanding but do not count as overdue."
        )

    st.caption(f"Qualifying paid invoices in snapshot · {payment_days.invoice_count:,}")
    st.caption(
        "Average from invoice date to the applied payment that settled the balance, "
        "using qualifying invoices in the available snapshot through the reporting date."
    )
    if payment_days.excluded_dates:
        st.caption(
            f"{payment_days.excluded_dates:,} invoice(s) excluded because a payment application or credit approval date is missing."
        )
    if payment_days.limitation:
        st.caption(payment_days.limitation)

    st.subheader("Receivables aging")
    financial_table(
        [
            {
                "Bucket": label,
                "Invoices": item["count"],
                "Outstanding": money(item["outstanding_cents"], currency),
            }
            for label, item in summary["verified_aging"]["buckets"].items()
        ],
        key=f"customer-aging-{currency}",
    )
    _disputes(summary, currency)

    overdue = [
        invoice
        for invoice in invoices.values()
        if invoice["outstanding_cents"] and (invoice["days_past_due"] or 0) > 0
    ]
    st.subheader("Overdue invoices")
    if overdue:
        overdue.sort(key=lambda row: (-row["days_past_due"], row["invoice_id"]))
        st.dataframe(
            [
                _invoice_row(invoice, eligibility.get(invoice["invoice_id"]))
                for invoice in overdue
            ],
            hide_index=True,
            column_config={
                "Receivables outstanding": st.column_config.TextColumn(
                    alignment="right"
                )
            },
        )
    else:
        st.write("No overdue invoices with a confirmed balance in this currency.")

    if invoices:
        invoice_id = st.selectbox(
            f"Invoice details · {currency}",
            options=list(invoices),
            index=None,
            placeholder="Search invoice ID",
            key=f"customer-invoice-{summary['customer_id']}-{currency}",
        )
        if invoice_id is not None:
            _invoice_details(invoices[invoice_id], eligibility.get(invoice_id))


def _render_top_customers(currencies, labels):
    st.header("Top 10 customers by receivables outstanding")
    st.caption(
        "Ranked by receivables outstanding within each currency. Provisional balances are excluded."
    )
    if not currencies:
        st.info("No customer balances match the current filters.")
        return
    for currency, rows in currencies.items():
        st.subheader(currency)
        provisional_count = sum(row["provisional_count"] for row in rows)
        if provisional_count:
            low, high = (
                sum(row["provisional_outstanding_bounds_cents"][i] for row in rows)
                for i in (0, 1)
            )
            st.caption(
                f"Provisional invoices in scope · {provisional_count:,}. "
                f"Outstanding range · {money(low, currency)} to {money(high, currency)}. "
                "The ranking excludes provisional balances."
            )
        ranked = top_10(rows)
        if ranked:
            with st.container(border=True, key=f"dashboard-panel-ranking-{currency}"):
                financial_table(
                    [
                        {
                            "Rank": rank,
                            "Customer": labels[row["customer_id"]],
                            "Receivables outstanding": money(
                                row["verified_outstanding_cents"], currency
                            ),
                        }
                        for rank, row in enumerate(ranked, 1)
                    ],
                    key=f"customer-ranking-{currency}",
                )
        else:
            st.info(
                "No customers have positive receivables outstanding in this currency."
            )


def render(as_of: date):
    reports = load_for_display("Customer Analysis", as_of)
    if reports is None:
        return

    report = reports.customer_analysis
    groups = customer_groups(report)
    selected, filtered = select_customers(groups, page="customer-analysis")
    if not groups:
        st.info("No customers are available for this reporting date.")
        return

    labels = {
        key: f"{rows[0]['customer_name']} · {key}" if rows[0]["customer_name"] else key
        for key, rows in groups.items()
    }
    currencies = currency_groups(groups, selected)
    if filtered:
        st.caption(
            f"Ranking scope · {len(selected):,} of {len(groups):,} customers. "
            "Customer search includes all customers."
        )
    ranking_currency = next(iter(currencies), None)
    if len(currencies) > 1:
        ranking_currency = st.radio(
            "Currency for suggested customer",
            list(currencies),
            horizontal=True,
            key="customer-suggestion-currency",
        )
    ranked_rows = currencies.get(ranking_currency, [])
    eligible = {
        row["customer_id"]
        for row in ranked_rows
        if row["verified_outstanding_cents"] > 0
    }
    scope = (as_of, ranking_currency, frozenset(selected))
    key = "customer-analysis-customer"
    previous = st.session_state.get(key)
    changed_scope = st.session_state.get("customer-analysis-scope") != scope
    if (
        key not in st.session_state
        or (previous is not None and previous not in groups)
        or (changed_scope and previous not in eligible)
    ):
        st.session_state[key] = suggested_customer(ranked_rows)
    st.session_state["customer-analysis-scope"] = scope

    customer_id = st.selectbox(
        "Customer",
        options=sorted(groups, key=lambda key: (labels[key].casefold(), key)),
        index=None,
        format_func=labels.__getitem__,
        placeholder="Search by customer name or ID",
        key=key,
        persist_state="page",
    )
    if customer_id is None:
        st.info("Choose a customer to view balances and invoices.")
        _render_top_customers(currencies, labels)
        return

    st.subheader(labels[customer_id])
    account = groups[customer_id][0]
    profile = dimensions(account)
    st.caption(
        f"Country {account['country'] or 'Unavailable'} · Industry {profile['industry'][0]} · "
        f"Segment {profile['segment'][0]}"
    )
    if customer_id not in selected:
        st.info("This customer is outside the Top 10 filter scope.")
    eligibility = {
        row["invoice_id"]: row
        for row in reports.eligibility["invoices"]
        if row["customer_id"] == customer_id
    }
    invoices = {
        row["invoice_id"]: row
        for row in report["invoices"]
        if row["customer_id"] == customer_id
    }
    for summary in groups[customer_id]:
        if summary["currency"] is None:
            st.info("No invoice or payment currency is available for this customer.")
            continue
        account_invoices = {key: invoices[key] for key in summary["invoice_ids"]}
        _render_currency(
            summary,
            account_invoices,
            eligibility,
            average_payment_days(account_invoices.values(), as_of),
        )
    _render_top_customers(currencies, labels)


if __name__ == "__main__":
    render(st.session_state[REPORTING_DATE_KEY])
