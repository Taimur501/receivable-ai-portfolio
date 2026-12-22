"""Display the existing matched collection rules for a source record."""

import streamlit as st

from dashboard_display import money, reason_label


def _text(value):
    return str(value) if value is not None and value != "" else "Unavailable"


def render_rule_explanation(row):
    currency = row["currency"]
    for code in (row["primary_reason"], *row["secondary_reasons"]):
        trace = row["rule_evidence"].get(code)
        if trace is None:
            st.caption(f"{reason_label(code)} ({code}) · Evaluated facts unavailable.")
            continue
        st.write(f"**{reason_label(code)} ({code})** · {trace['condition']}")
        facts = []
        for label, value in trace["facts"].items():
            if label.endswith(" (cents)"):
                facts.append(
                    f"{label.removesuffix(' (cents)')} · {money(value, currency)}"
                )
            else:
                facts.append(f"{label} · {_text(value)}")
        if trace["record_ids"]:
            facts.append(f"Source references · {', '.join(trace['record_ids'])}")
        if facts:
            st.caption(" · ".join(facts))
        if trace.get("review_required"):
            st.caption("Review required · " + trace["review_required"])
