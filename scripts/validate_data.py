"""Reconcile exported ledgers independently of generator group assignments."""

import csv
import re
from collections import Counter
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal

from generate_synthetic_data import (
    BOOK,
    DATA,
    DAY,
    DEFAULT,
    LABELS,
    ROOT,
    RULES,
    SCHEMA,
    arguments,
    filename,
)
from openpyxl import load_workbook

BUCKETS = ["Not due", "Due today", "1–30 days", "31–90 days", "Over 90 days"]
TARGET = dict(
    zip(
        [
            "Settled",
            "Unpaid not due",
            "Unpaid 1–30",
            "Unpaid 31–90",
            "Unpaid over 90",
            "Active dispute",
            "Partial without dispute",
        ],
        [400, 200, 150, 100, 50, 50, 50],
    )
)


def check(ok, context):
    if not ok:
        raise ValueError(f"Integrity failure: {context}")


def read_data():
    tables = {}
    for name, headers in SCHEMA.items():
        with (DATA / filename(name)).open(encoding="utf-8", newline="") as stream:
            reader = csv.DictReader(stream)
            check(reader.fieldnames == headers, name)
            tables[name] = list(reader)
    return tables


def compare_book(tables):
    book = load_workbook(DATA / BOOK, read_only=True)
    try:
        check(book.sheetnames == list(SCHEMA), "worksheet names")
        for name, rows in tables.items():
            sheet = book[name]
            values = sheet.values
            check(list(next(values)) == SCHEMA[name], name)
            for record, cells in zip(rows, values, strict=True):
                for expected, value in zip(record.values(), cells, strict=True):
                    if isinstance(value, datetime):
                        value = value.date()
                    if type(value) in (float, int) and "." in expected:
                        value = f"{value:.2f}"
                    check(expected == ("" if value is None else str(value)), name)
    finally:
        book.close()


def validate(tables, ref=DEFAULT):
    parse = date.fromisoformat
    for name, rows in tables.items():
        key = SCHEMA[name][0]
        ids = set()
        for row in rows:
            pk = row[key]
            check(pk and pk not in ids, f"duplicate or missing key {pk}")
            ids.add(pk)
            for field, value in row.items():
                if field.endswith("_Amount") or field == "Credit_Limit":
                    check(
                        re.fullmatch(r"\d+\.\d{2}", value)
                        and (field == "Tax_Amount" or Decimal(value) > 0),
                        pk,
                    )
                if field.endswith("_Date") or field == "Customer_Since":
                    if field == "Resolution_Date" and not value:
                        continue
                    check(
                        parse(value).isoformat() == value
                        and (field == "Due_Date" or parse(value) <= ref),
                        pk,
                    )
            check(row.get("Currency", "EUR") == "EUR", pk)

    clients, bills, receipts, notes, cases, activities, mail, policies = tables.values()
    customers = {r["Customer_ID"]: r for r in clients}
    invoices = {r["Invoice_ID"]: r for r in bills}
    check(
        len(customers) == len({r["Customer_Name"] for r in clients}) == 200, "customers"
    )
    check(len(invoices) == 1000, "invoice count")
    check(
        {int(r["Payment_Terms_Days"]) for r in clients} == {15, 30, 45, 60, 90}, "terms"
    )
    check(
        all(r["Contact_Email"].endswith("@example.com") for r in clients),
        "email domains",
    )
    for rows, field in zip(
        [receipts, notes, cases, activities, mail],
        [
            "Payment_Date",
            "Credit_Note_Date",
            "Dispute_Date",
            "Activity_Date",
            "Received_Date",
        ],
    ):
        for r in rows:
            iid = r["Invoice_ID"]
            check(
                iid in invoices
                and invoices[iid]["Customer_ID"] == r["Customer_ID"]
                and invoices[iid]["Invoice_Date"] <= r[field],
                iid,
            )

    paid, approved, active, groups, aging = (Counter() for _ in range(5))
    closed = {}
    for r in receipts:
        paid[r["Invoice_ID"]] += Decimal(r["Payment_Amount"])
    for r in notes:
        check(
            r["Approval_Status"] in ["Approved", "Pending", "Rejected"],
            r["Credit_Note_ID"],
        )
        if r["Approval_Status"] == "Approved":
            approved[r["Invoice_ID"]] += Decimal(r["Credit_Note_Amount"])
    for r in cases:
        iid = r["Invoice_ID"]
        if r["Dispute_Status"] == "Open":
            check(not r["Resolution_Date"], iid)
            active[iid] += Decimal(r["Disputed_Amount"])
        else:
            check(
                r["Dispute_Status"] == "Resolved"
                and r["Resolution_Date"] >= r["Dispute_Date"]
                and r["Resolution_Notes"],
                iid,
            )
    total = Decimal(0)
    for iid, r in invoices.items():
        check(r["Customer_ID"] in customers, iid)
        customer = customers[r["Customer_ID"]]
        issued, due = parse(r["Invoice_Date"]), parse(r["Due_Date"])
        check(
            customer["Customer_Since"] <= r["Invoice_Date"]
            and (ref - issued).days < 366,
            iid,
        )
        check(due == issued + int(customer["Payment_Terms_Days"]) * DAY, iid)
        net, tax, gross = (Decimal(r[k + "_Amount"]) for k in ("Net", "Tax", "Gross"))
        rate = Decimal("0.19") if customer["Country"] == "Germany" else Decimal(0)
        check(
            tax == (net * rate).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
            and net + tax == gross
            and 100 <= gross <= 100000,
            iid,
        )
        total += gross
        balance = gross - paid[iid] - approved[iid]
        check(balance >= active[iid], iid)
        age = (ref - due).days
        bucket = sum(age >= limit for limit in [0, 1, 31, 91])
        if balance:
            aging[BUCKETS[bucket]] += balance
        else:
            closed[iid] = max(
                p["Payment_Date"] for p in receipts if p["Invoice_ID"] == iid
            )
        if not balance:
            group = "Settled"
        elif active[iid]:
            group = "Active dispute"
        elif balance < gross:
            group = "Partial without dispute"
        else:
            check(age != 0, iid)
            group = list(TARGET)[max(1, bucket)]
        groups[group] += 1
    check(groups == TARGET, groups)
    check(total == paid.total() + approved.total() + aging.total(), "reconciliation")

    check(len(policies) == len(RULES), "rules")
    previous, sent = {}, {}
    for r in activities:
        iid, when = r["Invoice_ID"], parse(r["Activity_Date"])
        level = int(r["Reminder_Level"])
        low, high, title = RULES[level]
        days = (when - parse(invoices[iid]["Due_Date"])).days
        check(
            low <= days
            and (high is None or days <= high)
            and title == r["Activity_Type"],
            iid,
        )
        check(iid not in previous or (when - previous[iid]).days >= 7, iid)
        check(iid not in closed or r["Activity_Date"] < closed[iid], iid)
        check(
            not any(
                c["Invoice_ID"] == iid
                and c["Dispute_Date"]
                <= r["Activity_Date"]
                < (c["Resolution_Date"] or "9999-12-31")
                for c in cases
            ),
            iid,
        )
        previous[iid] = when
        if r["Communication_Channel"] == "Email":
            sent.setdefault(iid, when)
    check(
        {r["Expected_Response_Category"] for r in mail} == set(LABELS), "email coverage"
    )
    for r in mail:
        iid = r["Invoice_ID"]
        check(
            iid in sent
            and sent[iid] <= parse(r["Received_Date"])
            and r["Sender_Email"] == customers[r["Customer_ID"]]["Contact_Email"],
            iid,
        )

    report = [
        f"# ABC Manufacturing GmbH · validation as of {ref}",
        "",
        "All eight CSV exports match the workbook. Primary keys are unique and all customer "
        "and invoice references match. Dates, terms, tax, dispute limits, reminder timing "
        "and response category coverage passed.",
        "",
    ]

    def section(title, rows):
        report.extend([f"## {title}", "", "| Measure | Result |", "|---|---:|"])
        report.extend(f"| {k} | {v:,} |" for k, v in rows)
        report.append("")

    section("Records", [(k, len(v)) for k, v in tables.items()])
    section("Primary groups", [(k, groups[k]) for k in TARGET])
    section(
        "Reconciliation in EUR",
        [
            ("Gross", total),
            ("Payments", paid.total()),
            ("Approved credits", approved.total()),
            ("Outstanding", aging.total()),
            ("Difference", total - paid.total() - approved.total() - aging.total()),
        ],
    )
    section(
        "Outstanding by due date in EUR",
        [(b, Decimal(aging[b]).quantize(Decimal(".01"))) for b in BUCKETS],
    )
    report.append(
        "Aging includes partial and disputed balances. Only approved credits count. "
        "Future due dates are contractual. VAT and collection policies are simplified "
        "as described in the README. No live ERP or Google Sheets integration was tested."
    )
    return "\n".join(report) + "\n"


if __name__ == "__main__":
    data = read_data()
    compare_book(data)
    result = validate(data, arguments().reference_date)
    (ROOT / "docs/validation_report.md").write_text(result, encoding="utf-8")
    print(result)
