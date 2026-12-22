"""Explain reasons already matched by collection eligibility."""

CONDITIONS = {
    "SETTLED": "The invoice has no remaining receivables outstanding.",
    "BELOW_THRESHOLD": "The outstanding amount is below the collection threshold.",
    "PROVISIONAL_BALANCE": "Payment or credit timing prevents verification of a single outstanding amount.",
    "UNCLASSIFIED_DUE_DATE": "The report lacks a reliable due date and cannot assign a collection stage.",
    "AMBIGUOUS_EVIDENCE": "The report identified an uncertain dispute status or an unconfirmed payment-promise signal.",
    "UNSUPPORTED_CURRENCY_THRESHOLD": "The collection rules have no approved threshold for this currency.",
    "OPEN_DISPUTE": "At least one dispute was open on the reporting date. The rule holds the full invoice.",
    "ACTIVE_PAYMENT_PROMISE": "A confirmed promise was still within its deadline on the reporting date.",
    "CURRENT_NO_ACTION": "The invoice was current and outside the pre-due candidate window.",
    "PRE_DUE_7_DAYS": "The reporting date falls seven days before the due date.",
    "OVERDUE_1_30": "The invoice falls in the 1–30 days past due stage.",
    "OVERDUE_31_60": "The invoice falls in the 31–60 days past due stage.",
    "OVERDUE_61_90": "The invoice falls in the 61–90 days past due stage.",
    "HUMAN_REVIEW_91_PLUS": "The invoice falls in the 91+ days past due stage, which calls for human review if no preceding rule takes priority.",
    "PAYMENT_PROMISE_EXPIRED": "A confirmed promise deadline had passed by the reporting date.",
}

TIMING_REASONS = {
    "UNCLASSIFIED_DUE_DATE",
    "CURRENT_NO_ACTION",
    "PRE_DUE_7_DAYS",
    "OVERDUE_1_30",
    "OVERDUE_31_60",
    "OVERDUE_61_90",
    "HUMAN_REVIEW_91_PLUS",
}

REVIEW_REQUIRED = {
    "PROVISIONAL_BALANCE": "Check the payment application date or credit approval date against the source transaction.",
    "UNCLASSIFIED_DUE_DATE": "Check the recorded due date against the invoice and payment terms.",
    "UNSUPPORTED_CURRENCY_THRESHOLD": "Confirm the approved collection threshold for this currency before proceeding.",
}


def _review_issue(row, reason, unknown_ids, unverified_ids):
    if reason == "PROVISIONAL_BALANCE":
        missing = [
            f"{item[key]} · {item['recognition'].removeprefix('missing_').replace('_', ' ')} missing"
            for field, key in (
                ("payments", "payment_id"),
                ("credits", "credit_note_id"),
            )
            for item in row[field]
            if item["recognition"]
            in {"missing_application_date", "missing_approval_date"}
        ]
        return "; ".join(missing), REVIEW_REQUIRED[reason]
    if reason == "UNCLASSIFIED_DUE_DATE":
        issue = next(
            (
                label
                for code, label in (
                    ("missing_due_date", "Missing due date"),
                    ("invalid_due_date", "Invalid due date"),
                )
                if code in row["exceptions"]
            ),
            "Evidence detail unavailable",
        )
        return (
            f"{row['invoice_id']} · {issue} · {row['due_date'] or 'Unavailable'}",
            REVIEW_REQUIRED[reason],
        )
    if reason == "UNSUPPORTED_CURRENCY_THRESHOLD":
        return (
            f"{row['currency']} · approved collection threshold unavailable",
            REVIEW_REQUIRED[reason],
        )
    if reason == "AMBIGUOUS_EVIDENCE":
        issues = [f"{value} · dispute status uncertain" for value in unknown_ids]
        for item in row["promises"]:
            key = item["promise_id"]
            if key not in unverified_ids:
                continue
            if item.get("email_excerpt"):
                deadline = item["deadline"] or "unavailable"
                status = item["email_date_status"].lower()
                payments = item["payment_ids_at_report"]
                payment_evidence = (
                    f"recorded payments {', '.join(payments)}"
                    if payments
                    else "no payment row by the reporting date"
                )
                issues.append(
                    f"{key} · scheduled transfer {deadline} · {status} · "
                    f"{payment_evidence} · finance confirmation not recorded"
                )
            else:
                issues.append(f"{key} · payment promise signal unconfirmed")
        checks = []
        if unknown_ids:
            checks.append("Confirm the dispute status and resolution date.")
        candidates = [
            item for item in row["promises"] if item["promise_id"] in unverified_ids
        ]
        if any(item.get("email_date_status") == "Expired" for item in candidates):
            checks.append(
                "Check bank receipts and unapplied cash for the scheduled transfer, "
                "then review the invoice at its current collection stage."
            )
        if any(item.get("email_date_status") != "Expired" for item in candidates):
            checks.append(
                "Check for documented promise confirmation and the agreed deadline."
            )
        return "; ".join(issues), " ".join(checks)
    return None, None


def _context(row, match, references, minimum_cents):
    facts = {}
    if match in TIMING_REASONS:
        facts = {"Due date": row["due_date"], "Days past due": row["days_past_due"]}
        if match == "UNCLASSIFIED_DUE_DATE":
            facts["Due date issue"] = (
                ", ".join(
                    value.replace("_", " ")
                    for value in row["exceptions"]
                    if value in ("missing_due_date", "invalid_due_date")
                )
                or None
            )
    if match == "AMBIGUOUS_EVIDENCE":
        facts = {
            f"Email {item['promise_id']}": (
                f"Invoice {item['invoice_id']} · Customer {item['customer_id']} · "
                f"Received {item['made']} · {item['email_excerpt']}"
            )
            for item in row["promises"]
            if item["promise_id"] in references and item.get("email_excerpt")
        }
    if match == "PROVISIONAL_BALANCE":
        facts = {
            "Unresolved payments (cents)": row["unresolved_payment_cents"],
            "Unresolved credits (cents)": row["unresolved_credit_cents"],
        }
    if match in {"OPEN_DISPUTE", "BELOW_THRESHOLD", "SETTLED"}:
        facts["Receivables outstanding (cents)"] = row["outstanding_cents"]
    if match == "BELOW_THRESHOLD":
        facts["Collection threshold (cents)"] = minimum_cents
    if match == "UNSUPPORTED_CURRENCY_THRESHOLD":
        facts = {"Currency": row["currency"], "Approved threshold": None}
    if match in {"ACTIVE_PAYMENT_PROMISE", "PAYMENT_PROMISE_EXPIRED"}:
        facts["Promise deadline"] = (
            ", ".join(
                str(item["deadline"])
                for item in row["promises"]
                if item["promise_id"] in references
            )
            or None
        )
    return facts


def matched_rule_evidence(
    row, reasons, open_ids, unknown_ids, promise_ids, minimum_cents
):
    missing_ids = [
        item[key]
        for field, key in (("payments", "payment_id"), ("credits", "credit_note_id"))
        for item in row[field]
        if item["recognition"] in {"missing_application_date", "missing_approval_date"}
    ]
    reference_sets = {
        "PROVISIONAL_BALANCE": missing_ids,
        "OPEN_DISPUTE": open_ids,
        "AMBIGUOUS_EVIDENCE": [*unknown_ids, *promise_ids["unverified"]],
        "ACTIVE_PAYMENT_PROMISE": promise_ids["within_deadline"],
        "PAYMENT_PROMISE_EXPIRED": promise_ids["deadline_passed"],
    }
    traces = {}
    for reason in reasons:
        issue, review = _review_issue(
            row, reason, unknown_ids, promise_ids["unverified"]
        )
        traces[reason] = {
            "condition": issue
            if reason == "AMBIGUOUS_EVIDENCE" and issue
            else CONDITIONS[reason],
            "record_ids": reference_sets.get(reason, []),
            "facts": _context(
                row, reason, reference_sets.get(reason, []), minimum_cents
            ),
            "evidence_issue": issue,
            "review_required": review,
        }
    return traces
