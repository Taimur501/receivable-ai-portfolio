from datetime import date, timedelta
from decimal import Decimal

from scripts import customer_ar
from scripts.invoice_balances import Credit, Invoice, Ledger, Payment
from scripts.receivables_metrics import average_payment_days, sales_days

DAY = timedelta(days=1)
AS_OF = date(2026, 12, 17)
HISTORY = (AS_OF - 500 * DAY, AS_OF)


def inv(key, days, cents, *, customer="A", currency="EUR", due=None):
    issued = AS_OF - days * DAY
    return Invoice(key, customer, currency, issued, cents, due or AS_OF)


def report(ledger, as_of=AS_OF):
    return customer_ar.calculate(ledger, as_of)


def test_invoice_based_dso_ddso_include_boundaries_and_same_scope():
    ledger = Ledger(
        (
            inv("start", 89, 100000, due=AS_OF - DAY),
            inv("end", 0, 100000),
            inv("old", 90, 20000, due=AS_OF - DAY),
            inv("other", 10, 800000, customer="B", due=AS_OF - DAY),
            inv("usd", 10, 700000, currency="USD"),
            inv("future", -1, 200000, due=AS_OF + DAY),
        ),
        credits=(
            Credit("C1", "start", "A", "EUR", AS_OF - DAY, 20000, "Approved", AS_OF),
            Credit("C2", "start", "A", "EUR", AS_OF, 30000, "Approved", AS_OF + DAY),
            Credit("C3", "old", "A", "EUR", AS_OF, 10000, "Approved", AS_OF),
        ),
    )
    output = report(ledger)
    summary = next(
        group
        for group in output["customer_currency_groups"]
        if group["customer_id"] == "A" and group["currency"] == "EUR"
    )
    scope = [
        row
        for row in output["invoices"]
        if row["customer_id"] == "A" and row["currency"] == "EUR"
    ]
    result = sales_days(scope, summary, AS_OF, HISTORY)
    assert result.net_sales_cents == 180000
    assert result.dso == Decimal("95.0")  # (80k + 100k + 10k) / 180k * 90
    assert result.ddso == Decimal("45.0")  # (80k + 10k) / 180k * 90


def test_sales_days_refuses_incomplete_provisional_unclassified_and_nonpositive():
    output = report(Ledger((inv("old", 90, 5000),)))
    summary = output["by_currency"]["EUR"]
    for updates, bounds, expected in (
        ({}, None, "Insufficient"),
        ({}, (AS_OF - 88 * DAY, AS_OF), "Insufficient"),
        ({"provisional_count": 1}, HISTORY, "Provisional"),
        ({"unclassified_count": 1}, HISTORY, "unclassified"),
        ({}, HISTORY, "zero or negative"),
    ):
        result = sales_days(output["invoices"], {**summary, **updates}, AS_OF, bounds)
        assert result.dso is None and result.ddso is None
        assert expected in result.limitation

    negative = report(
        Ledger(
            (inv("returned", 1, 1000),),
            credits=(
                Credit("R", "returned", "A", "EUR", AS_OF, 1200, "Approved", AS_OF),
            ),
        )
    )
    result = sales_days(
        negative["invoices"], negative["by_currency"]["EUR"], AS_OF, HISTORY
    )
    assert result.net_sales_cents == -200
    assert result.dso is None


def test_average_uses_first_cash_settlement_and_excludes_late_credit_closure():
    ledger = Ledger(
        tuple(
            inv(key, age, 10000)
            for key, age in (
                ("boundary", 374),
                ("outside", 375),
                ("partial", 40),
                ("credit_only", 20),
                ("late_credit", 20),
                ("missing", 30),
                ("open", 20),
                ("future_cash", 20),
            )
        ),
        payments=(
            Payment(
                "PB",
                "boundary",
                "A",
                "EUR",
                AS_OF - 365 * DAY,
                10000,
                AS_OF - 364 * DAY,
            ),
            Payment(
                "PO", "outside", "A", "EUR", AS_OF - 366 * DAY, 10000, AS_OF - 365 * DAY
            ),
            Payment(
                "P1", "partial", "A", "EUR", AS_OF - 30 * DAY, 4000, AS_OF - 25 * DAY
            ),
            Payment("P2", "partial", "A", "EUR", AS_OF - 10 * DAY, 4000, AS_OF),
            Payment("P3", "late_credit", "A", "EUR", AS_OF - DAY, 6000, AS_OF - DAY),
            Payment("PM", "missing", "A", "EUR", AS_OF, 10000),
            Payment("PN", "open", "A", "EUR", AS_OF, 4000, AS_OF),
            Payment("PF", "future_cash", "A", "EUR", AS_OF, 10000, AS_OF + DAY),
        ),
        credits=(
            Credit("C1", "partial", "A", "EUR", AS_OF - DAY, 2000, "Approved", AS_OF),
            Credit("C2", "credit_only", "A", "EUR", AS_OF, 10000, "Approved", AS_OF),
            Credit("C3", "late_credit", "A", "EUR", AS_OF, 4000, "Approved", AS_OF),
        ),
    )
    rows = report(ledger)["invoices"]
    result = average_payment_days(rows, AS_OF)
    assert result.invoice_count == 3 and result.average == Decimal("20.0")
    assert result.excluded_dates == 1
    before_last_payment = average_payment_days(
        report(ledger, AS_OF - DAY)["invoices"], AS_OF - DAY
    )
    assert before_last_payment.invoice_count == 2
    assert before_last_payment.average == Decimal("10.0")


def test_average_counts_each_paid_invoice_once_without_a_history_requirement():
    issued = AS_OF - 40 * DAY
    invoices = tuple(inv(key, 40, 10000) for key in ("ten", "twenty", "thirty"))
    payments = (
        Payment("P1", "ten", "A", "EUR", issued, 10000, issued + 10 * DAY),
        Payment("P2", "twenty", "A", "EUR", issued, 10000, issued + 20 * DAY),
        Payment("P3", "thirty", "A", "EUR", issued, 5000, issued + 5 * DAY),
        Payment("P4", "thirty", "A", "EUR", issued, 5000, issued + 30 * DAY),
    )
    paid = average_payment_days(
        report(Ledger(invoices, payments=payments))["invoices"], AS_OF
    )
    assert (paid.average, paid.invoice_count) == (Decimal("20.0"), 3)
    unpaid = average_payment_days(report(Ledger(invoices))["invoices"], AS_OF)
    assert (unpaid.average, unpaid.invoice_count) == (None, 0)
