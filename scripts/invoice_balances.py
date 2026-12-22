"""Pure as-of calculations. All amounts are integer cents in the invoice currency."""

from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import date


@dataclass(frozen=True)
class Invoice:
    invoice_id: str
    customer_id: str
    currency: str
    issued: date
    gross_cents: int
    due_date: date | str | None = None


@dataclass(frozen=True)
class Payment:
    payment_id: str
    invoice_id: str | None
    customer_id: str | None
    currency: str
    posted: date
    amount_cents: int
    application_date: date | None = None


@dataclass(frozen=True)
class Credit:
    credit_note_id: str
    invoice_id: str
    customer_id: str
    currency: str
    created: date
    amount_cents: int
    approval_status: str
    approval_date: date | None = None


@dataclass(frozen=True)
class Dispute:
    dispute_id: str
    invoice_id: str
    customer_id: str
    opened: date
    amount_cents: int
    resolution_date: date | None = None
    current_status: str = "Open"


@dataclass(frozen=True)
class Promise:
    promise_id: str
    invoice_id: str
    customer_id: str
    made: date
    deadline: date | None
    # A message reference is a lead for review, not a confirmed commitment.
    confirmed: bool = True
    email_excerpt: str | None = None


@dataclass(frozen=True)
class Customer:
    customer_id: str
    customer_name: str
    country: str | None = None
    segment: str | None = None
    industry: str | None = None


@dataclass(frozen=True)
class Ledger:
    invoices: tuple[Invoice, ...]
    payments: tuple[Payment, ...] = ()
    credits: tuple[Credit, ...] = ()
    disputes: tuple[Dispute, ...] = ()
    promises: tuple[Promise, ...] = ()
    limitations: tuple[str, ...] = ()
    unallocated_supported: bool = True
    customers: tuple[Customer, ...] | None = None


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _unique(items, key):
    indexed = {}
    for item in items:
        identifier = getattr(item, key)
        _require(
            isinstance(identifier, str)
            and identifier.strip()
            and identifier not in indexed,
            f"Missing or duplicate {key}",
        )
        indexed[identifier] = item
    return indexed


def _money(amount):
    _require(type(amount) is int and amount > 0, "Expected positive integer cents")


def _check_link(row, invoices):
    invoice = invoices.get(row.invoice_id)
    _require(
        invoice is not None and row.customer_id == invoice.customer_id,
        "Invalid invoice or customer reference",
    )
    if isinstance(row, (Credit, Payment)):
        _require(row.currency == invoice.currency, "Currency mismatch")
    return invoice


def _classify(row, as_of):
    if isinstance(row, Payment):
        if row.posted > as_of:
            return "future_posting"
        if row.application_date is None:
            return "missing_application_date"
        return "eligible" if row.application_date <= as_of else "future_application"
    if row.created > as_of:
        return "future_creation"
    if row.approval_status != "Approved":
        return "not_approved"
    if row.approval_date is None:
        return "missing_approval_date"
    return "eligible" if row.approval_date <= as_of else "future_approval"


def _components(records, as_of):
    return [
        dict(asdict(record), recognition=_classify(record, as_of)) for record in records
    ]


def _sum(rows, reason):
    return sum(r["amount_cents"] for r in rows if r["recognition"] == reason)


def _balance(invoice, as_of, payments, credits, disputes, promises):
    payments = _components(payments, as_of)
    credits = _components(credits, as_of)
    paid = _sum(payments, "eligible")
    credited = _sum(credits, "eligible")
    missing_payment = _sum(payments, "missing_application_date")
    missing_credit = _sum(credits, "missing_approval_date")
    known = invoice.gross_cents - paid - credited
    low = known - missing_payment - missing_credit
    issues = []
    if missing_payment:
        issues.append("missing_application_date")
    if missing_credit:
        issues.append("missing_approval_date")
    cases = []
    for case in disputes:
        if case.opened > as_of:
            continue
        if case.resolution_date:
            state = "resolved" if case.resolution_date <= as_of else "open"
        elif case.current_status == "Open":
            state = "open"
        else:
            state = "unknown"
            issues.append("missing_resolution_date")
        cases.append(dict(asdict(case), status_as_of=state))
    commitments = []
    for promise in promises:
        if promise.made > as_of:
            continue
        if not promise.confirmed or promise.deadline is None:
            state = "unverified"
            issues.append("unverified_promise")
        else:
            state = "deadline_passed" if promise.deadline < as_of else "within_deadline"
        commitment = dict(asdict(promise), deadline_state=state)
        if promise.email_excerpt is not None:
            commitment["email_date_status"] = (
                "Unclear date"
                if promise.deadline is None
                else "Expired"
                if promise.deadline < as_of
                else "Date not passed"
            )
            commitment["payment_ids_at_report"] = [
                item["payment_id"] for item in payments if item["posted"] <= as_of
            ]
        commitments.append(commitment)
    # Bounds are per invoice. Never net one buyer's excess against another invoice.
    return dict(
        asdict(invoice),
        as_of=as_of,
        payments=payments,
        credits=credits,
        applied_cents=paid,
        approved_cents=credited,
        unresolved_payment_cents=missing_payment,
        unresolved_credit_cents=missing_credit,
        known_components_net_cents=known,
        balance_status="verified" if low == known else "provisional",
        net_cents=known if known == low else None,
        outstanding_cents=max(known, 0) if known == low else None,
        excess_cents=max(-known, 0) if known == low else None,
        outstanding_bounds_cents=(max(low, 0), max(known, 0)),
        excess_bounds_cents=(max(-known, 0), max(-low, 0)),
        disputes=cases,
        open_disputed_cents=sum(
            c["amount_cents"] for c in cases if c["status_as_of"] == "open"
        ),
        promises=commitments,
        exceptions=sorted(set(issues)),
    )


def _summary(rows, unallocated, unallocated_supported):
    result = {
        "invoices": len(rows),
        "verified_invoices": sum(r["balance_status"] == "verified" for r in rows),
        "provisional_invoices": sum(r["balance_status"] == "provisional" for r in rows),
        "verified_outstanding_cents": sum(
            r["outstanding_cents"] for r in rows if r["balance_status"] == "verified"
        ),
        "unallocated_count": len(unallocated) if unallocated_supported else None,
        "unallocated_cents": sum(p.amount_cents for p in unallocated)
        if unallocated_supported
        else None,
    }
    for field in (
        "gross_cents",
        "applied_cents",
        "approved_cents",
        "unresolved_payment_cents",
        "unresolved_credit_cents",
        "open_disputed_cents",
    ):
        result[field] = sum(row[field] for row in rows)
    for kind, field, reason in (
        ("payment", "payments", "missing_application_date"),
        ("credit", "credits", "missing_approval_date"),
    ):
        affected = [r for r in rows if r[f"unresolved_{kind}_cents"]]
        result[f"{kind}_affected_invoices"] = len(affected)
        result[f"{kind}_affected_gross_cents"] = sum(r["gross_cents"] for r in affected)
        result[f"unresolved_{kind}_count"] = sum(
            t["recognition"] == reason for r in affected for t in r[field]
        )
    for field in ("outstanding", "excess"):
        result[f"{field}_bounds_cents"] = tuple(
            sum(r[f"{field}_bounds_cents"][i] for r in rows) for i in (0, 1)
        )
        result[f"{field}_cents"] = (
            sum(r[f"{field}_cents"] for r in rows)
            if result["verified_invoices"] == len(rows)
            else None
        )
    return result


def calculate(ledger: Ledger, as_of: date):
    """Report each invoice once. A missing effective date leaves the exact net unknown."""
    _require(type(as_of) is date, "Reporting date required")
    invoices = _unique(ledger.invoices, "invoice_id")
    for inv in invoices.values():
        _money(inv.gross_cents)
        _require(
            inv.customer_id and inv.currency and type(inv.issued) is date,
            "Invalid invoice",
        )
    groups = defaultdict(lambda: defaultdict(list))
    unallocated = defaultdict(list)
    for records, key, kind in (
        (ledger.payments, "payment_id", "payments"),
        (ledger.credits, "credit_note_id", "credits"),
        (ledger.disputes, "dispute_id", "disputes"),
        (ledger.promises, "promise_id", "promises"),
    ):
        for row in _unique(records, key).values():
            if not isinstance(row, Promise):
                _money(row.amount_cents)
            if isinstance(row, Payment) and row.invoice_id is None:
                _require(
                    row.currency and row.application_date is None,
                    "Invalid unallocated payment",
                )
                if row.posted <= as_of:
                    unallocated[row.currency].append(row)
                continue
            inv = _check_link(row, invoices)
            if isinstance(row, Payment) and row.application_date:
                _require(
                    row.application_date >= max(inv.issued, row.posted),
                    "Invalid application chronology",
                )
            if isinstance(row, Credit) and row.approval_date:
                _require(
                    row.approval_date >= max(inv.issued, row.created),
                    "Invalid approval chronology",
                )
            if isinstance(row, Dispute) and row.resolution_date:
                _require(
                    row.resolution_date >= row.opened, "Invalid dispute chronology"
                )
            if isinstance(row, Promise) and row.deadline:
                _require(row.deadline >= row.made, "Invalid promise chronology")
            groups[row.invoice_id][kind].append(row)
    balances = []
    by_currency = defaultdict(list)
    for inv in invoices.values():
        if inv.issued > as_of:
            continue
        g = groups[inv.invoice_id]
        row = _balance(
            inv, as_of, g["payments"], g["credits"], g["disputes"], g["promises"]
        )
        balances.append(row)
        by_currency[inv.currency].append(row)
    currencies = sorted(set(by_currency) | set(unallocated))
    return {
        "as_of": as_of,
        "limitations": ledger.limitations,
        "invoices": balances,
        "unallocated_supported": ledger.unallocated_supported,
        "unallocated_payments": [
            asdict(p) for currency in currencies for p in unallocated[currency]
        ],
        "by_currency": {
            c: _summary(by_currency[c], unallocated[c], ledger.unallocated_supported)
            for c in currencies
        },
    }
