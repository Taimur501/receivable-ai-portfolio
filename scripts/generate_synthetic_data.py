"""Generate fictional ABC Manufacturing GmbH receivables."""

import argparse
import csv
import random
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
BOOK = "receivable_ai_erp_database.xlsx"
DEFAULT = date(2026, 12, 17)
DAY = timedelta(days=1)
SCHEMA = {
    "Customers": "Customer_ID Customer_Name Country City Industry Customer_Segment Contact_Name Contact_Email Payment_Terms_Days Credit_Limit Customer_Since Customer_Status".split(),
    "Invoices": "Invoice_ID Customer_ID Invoice_Date Due_Date Purchase_Order_Number Invoice_Description Currency Net_Amount Tax_Amount Gross_Amount".split(),
    "Payments": "Payment_ID Invoice_ID Customer_ID Payment_Date Payment_Amount Currency Payment_Method Payment_Reference".split(),
    "Credit Notes": "Credit_Note_ID Invoice_ID Customer_ID Credit_Note_Date Credit_Note_Amount Currency Credit_Note_Reason Approval_Status".split(),
    "Disputes": "Dispute_ID Invoice_ID Customer_ID Dispute_Date Disputed_Amount Dispute_Category Dispute_Description Dispute_Status Resolution_Date Resolution_Notes".split(),
    "Collection History": "Activity_ID Invoice_ID Customer_ID Activity_Date Activity_Type Communication_Channel Activity_Status Reminder_Level Activity_Notes".split(),
    "Customer Emails": "Email_ID Thread_ID Customer_ID Invoice_ID Received_Date Sender_Email Email_Subject Email_Body Expected_Response_Category".split(),
    "Collection Rules": "Rule_ID Rule_Name Minimum_Days_Overdue Maximum_Days_Overdue Action_Type Reminder_Level Approval_Required Exclude_Active_Disputes Minimum_Reminder_Interval_Days Rule_Status".split(),
}

RULES = [
    (-7, -7, "Courtesy reminder"),
    (1, 14, "First reminder"),
    (15, 30, "Second reminder"),
    (31, 60, "Formal collection reminder"),
    (61, 90, "Final reminder"),
    (91, None, "Recommend external collection"),
]
ISSUES = {
    "Pricing error": "The unit price differs from our signed quotation.",
    "Missing purchase order": "Our purchasing team cannot locate the PO on this bill.",
    "Delivery issue": "The second pallet has not reached our warehouse.",
    "Incorrect invoice details": "The billing address still shows our former office.",
    "Product quality": "Several components failed incoming inspection.",
}
MARKETS = [
    ("Germany", "Hamburg Munich Dresden Bremen Essen Stuttgart", "GmbH"),
    ("France", "Lyon Lille Nantes", "SAS"),
    ("Italy", "Turin Milan Bologna", "Srl"),
    ("Spain", "Bilbao Valencia Madrid", "SL"),
    ("Poland", "Gdańsk Poznań Łódź", "Sp. z o.o."),
    ("Netherlands", "Eindhoven Breda Rotterdam", "BV"),
    ("Austria", "Graz Linz Vienna", "GmbH"),
    ("Belgium", "Ghent Antwerp Bruges", "NV"),
    ("Sweden", "Malmö Gothenburg Stockholm", "AB"),
]
LABELS = [
    "Promise to pay",
    "Payment confirmation",
    "Invoice copy request",
    "Invoice dispute",
    "Payment extension request",
    "Partial payment notification",
    "Incorrect invoice information",
    "Ambiguous",
]


def money(cents):
    return Decimal(cents).scaleb(-2)


def filename(name):
    return name.lower().replace(" ", "_") + ".csv"


def generate(ref=DEFAULT, seed=2026):
    rng = random.Random(seed)
    pick, integer = rng.choice, rng.randint
    tables = {name: [] for name in SCHEMA}
    customers, invoices, payments, credits, disputes, history, emails, rules = (
        tables.values()
    )
    for level, (low, high, title) in enumerate(RULES):
        rules.append(
            (
                f"R{level}",
                title,
                low,
                high,
                "Recommend escalation" if level == 5 else "Send reminder",
                level,
                level == 5,
                True,
                7,
                "Active",
            )
        )

    roots = [
        a + b
        for a in "Zev Nuv Orv Alt Kav Tiv Vel Sol Del Mer Quor Briv Xel Rav Yor".split()
        for b in "anta eron exia ioza uvia enza orix alis etra inor atrix ella ium aro entis".split()
    ]
    rng.shuffle(roots)
    for i in range(200):
        country, cities, suffix = pick(MARKETS + MARKETS[:1] * 4)
        sector = pick(
            ["Robotics", "Packaging", "Automotive", "Energy", "Machinery", "Logistics"]
        )
        contact = (
            pick("Mara Lea Hugo Jan Pia Theo Erik Eva Nina Luca Leon".split())
            + " "
            + pick(
                "Veldenau Kornelis Duvarel Fontelli Lorvik Maretto Steinwald Norell Veltin".split()
            )
        )
        tier = rng.randrange(3)
        customers.append(
            (
                f"C{i + 1:04}",
                f"{roots[i]} {sector} {suffix}",
                country,
                pick(cities.split()),
                sector,
                ["Small", "Mid-market", "Enterprise"][tier],
                contact,
                f"accounts.{roots[i].lower()}@example.com",
                pick([15, 30, 30, 30, 45, 60, 90]),
                money([3000000, 10000000, 30000000][tier]),
                ref - integer(400, 4000) * DAY,
                "Active",
            )
        )

    try:
        start = ref.replace(year=ref.year - 1) + DAY
    except ValueError:  # February 29
        start = date(ref.year - 1, 3, 1)
    groups = (
        ["paid"] * 400
        + ["future"] * 200
        + ["early"] * 150
        + ["late"] * 100
        + ["old"] * 50
    )
    groups += ["disputed"] * 50 + ["partial"] * 50
    rng.shuffle(groups)
    accounts = customers + rng.choices(customers, k=800)
    rng.shuffle(accounts)
    for i, (group, customer) in enumerate(zip(groups, accounts), 1):
        cid, _, country, _, _, segment, contact, sender, terms, *_ = customer
        iid = f"INV-{i:05}"
        max_age = (ref - start).days - terms
        limits = {
            "paid": (8, max_age),
            "future": (-terms, -1),
            "early": (1, 30),
            "late": (31, 90),
            "old": (91, max_age),
            "disputed": (-7, 120),
            "partial": (-5, 95),
        }
        age = integer(*limits[group])
        due = ref - age * DAY
        issued = due - terms * DAY
        cap = {"Small": 1600000, "Mid-market": 4500000, "Enterprise": 8400000}[segment]
        net = integer(10000, integer(10000, cap))
        tax = (net * 19 + 50) // 100 if country == "Germany" else 0
        gross = net + tax
        product = pick(
            [
                "Machined drive shafts",
                "Hydraulic valve blocks",
                "Bearing assemblies",
                "Precision gear sets",
                "Conveyor rollers",
                "Motor housings",
            ]
        )
        invoices.append(
            (
                iid,
                cid,
                issued,
                due,
                f"PO-{issued.year}-{i:06}",
                product,
                "EUR",
                money(net),
                money(tax),
                money(gross),
            )
        )

        active = group == "disputed"
        issue = (
            pick(list(ISSUES))
            if active or (group == "paid" and rng.random() < 0.08)
            else None
        )
        opened = min(due + 2 * DAY, ref) if issue else None
        if issue:
            disputes.append(
                (
                    f"D{i:05}",
                    iid,
                    cid,
                    opened,
                    money(integer(gross // 5, gross)),
                    issue,
                    ISSUES[issue],
                    "Open" if active else "Resolved",
                    None if active else due + 4 * DAY,
                    None if active else "Buyer accepted supporting documents.",
                )
            )

        balance = gross
        if rng.random() < 0.15:
            status = (
                pick(["Approved", "Approved", "Pending", "Rejected"])
                if group in ("paid", "partial")
                else pick(["Pending", "Rejected"])
            )
            credit = gross // integer(5, 20)
            credits.append(
                (
                    f"CN{i:05}",
                    iid,
                    cid,
                    min(ref, issued + 3 * DAY),
                    money(credit),
                    "EUR",
                    pick(["Volume rebate", "Returned units", "Freight adjustment"]),
                    status,
                )
            )
            if status == "Approved":
                balance -= credit

        final = first = None
        if group == "paid":
            final = due + integer(5 if issue else -4, min(age, 28)) * DAY
        if group == "partial" or (final and not issue and rng.random() < 0.2):
            first = min(ref, (final or due) - integer(1, 6) * DAY)
        for when, part in [(first, "A"), (final, "B")]:
            if when:
                amount = balance if part == "B" else balance * integer(20, 75) // 100
                balance -= amount
                payments.append(
                    (
                        f"P{i:05}{part}",
                        iid,
                        cid,
                        when,
                        money(amount),
                        "EUR",
                        pick(["SEPA transfer", "SEPA transfer", "Direct debit"]),
                        f"ABC-{i:05}-{part}",
                    )
                )

        for level, (offset, _, title) in enumerate(RULES):
            sent = due + offset * DAY
            if sent > ref or (final and sent >= final) or (opened and sent >= opened):
                break
            if level == 0 and rng.random() < 0.6:
                continue
            history.append(
                (
                    f"A{i:05}-{level}",
                    iid,
                    cid,
                    sent,
                    title,
                    "Internal" if level == 5 else "Email",
                    "Awaiting approval" if level == 5 else "Sent",
                    level,
                    "Review account before referral."
                    if level == 5
                    else f"{title} for {product.lower()}, due {due}.",
                )
            )
            reply = sent + DAY
            if level == 5 or reply > ref:
                continue
            if issue and reply == opened:
                label = 6 if issue == "Incorrect invoice details" else 3
                body = ISSUES[issue] + " Please pause reminders while we investigate."
            elif final and final <= sent + 7 * DAY and not issue:
                label, reply = 1, final
                body = f"We settled the remaining amount today under ABC-{i:05}B. Please confirm receipt."
            elif first and sent < first <= sent + 7 * DAY:
                label, reply = 5, first
                body = f"We sent the first instalment under ABC-{i:05}A today. The remainder is still in review."
            elif rng.random() < 0.28:
                label = pick([0, 2, 4, 7])
                target = reply + integer(4, 14) * DAY
                body = {
                    0: f"We have scheduled the transfer for {target}.",
                    2: "Could you resend the invoice PDF? Our portal lost the attachment.",
                    4: f"Could we move payment to {target}? Our next treasury run is then.",
                    7: pick(
                        [
                            "I'll check with my colleague and come back to you.",
                            "Thanks, this is with the team.",
                            "I thought this was sorted?",
                        ]
                    ),
                }[label]
            else:
                continue
            greeting = [
                "Hello,",
                "Hi accounts team,",
                "Good morning,",
                "Dear ABC team,",
            ][i % 4]
            closing = ["Regards,", "Many thanks,", "Best,", "Kind regards,"][i % 7 % 4]
            emails.append(
                (
                    f"E{i:05}-{level}",
                    f"T{i:05}",
                    cid,
                    iid,
                    reply,
                    sender,
                    f"Re: {iid} – {product}",
                    f"{greeting} {body} {closing} {contact}",
                    LABELS[label],
                )
            )
    for rows, column in zip(
        [invoices, payments, credits, disputes, history, emails], [2, 3, 3, 3, 3, 4]
    ):
        rows.sort(key=lambda row: (row[column], row[0]))
    return tables


def export(tables):
    DATA.mkdir(exist_ok=True)
    book = Workbook()
    book.remove(book.active)
    for index, (name, headers) in enumerate(SCHEMA.items()):
        rows = tables[name]
        with (DATA / filename(name)).open("w", newline="", encoding="utf-8") as stream:
            csv.writer(stream, lineterminator="\n").writerows([headers, *rows])
        sheet = book.create_sheet(name)
        sheet.sheet_properties.pageSetUpPr.fitToPage = True
        sheet.sheet_properties.tabColor = "137F80" if index < 4 else "355588"
        sheet.freeze_panes = "B2"
        sheet.sheet_view.showGridLines = False
        sheet.append(headers)
        sheet.row_dimensions[1].height = 26
        for cell in sheet[1]:
            cell.font = Font(name="Calibri", bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="173653")
            cell.alignment = Alignment(vertical="center")
        for j, header in enumerate(headers):
            width = max(len(header) + 5, max(len(str(row[j])) for row in rows) + 3)
            sheet.column_dimensions[get_column_letter(j + 1)].width = min(
                72, max(16, width)
            )
        for n, row in enumerate(rows, 2):
            sheet.append(row)
            height = 20
            for cell in sheet[n]:
                value = cell.value
                if isinstance(value, Decimal):
                    cell.number_format = '"€"#,##0.00'
                elif isinstance(value, date):
                    cell.number_format = "yyyy-mm-dd"
                if n % 2 == 0:
                    cell.fill = PatternFill("solid", fgColor="EAF4F6")
                wrap = len(str(value)) > 69
                if wrap:
                    height = 66
                cell.alignment = Alignment(vertical="center", wrap_text=wrap)
            sheet.row_dimensions[n].height = height
        sheet.auto_filter.ref = sheet.dimensions
    book.save(DATA / BOOK)


def arguments():
    parser = argparse.ArgumentParser()
    parser.add_argument("--reference-date", type=date.fromisoformat, default=DEFAULT)
    parser.add_argument("--seed", type=int, default=2026)
    return parser.parse_args()


if __name__ == "__main__":
    args = arguments()
    export(generate(args.reference_date, args.seed))
