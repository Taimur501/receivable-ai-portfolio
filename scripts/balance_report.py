"""Read-only SQLite adapter and invoice inspection command. All amounts are cents."""

import argparse
import json
import re
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from .case_evidence import CaseEvidence, read_case_evidence
from .evidence_explorer import EvidenceQuery, EvidenceSearch, search_evidence
from .invoice_balances import (
    Credit,
    Customer,
    Dispute,
    Invoice,
    Ledger,
    Payment,
    Promise,
    calculate,
)
from .sqlite_etl import DATABASE


def _optional_date(value):
    return date.fromisoformat(value) if value else None


def _promise_signals(db):
    # Extract the explicit synthetic template commitment as evidence only.
    for email, invoice, customer, received, body in db.execute(
        """SELECT e.email_id,e.invoice_id,e.customer_id,e.received_date,e.email_body
        FROM customer_emails AS e JOIN invoices AS i
        ON i.invoice_id=e.invoice_id AND i.customer_id=e.customer_id ORDER BY e.email_id"""
    ):
        matches = list(
            re.finditer(
                r"\bWe have scheduled the transfer for (\d{4}-\d{2}-\d{2})\.",
                body or "",
                re.IGNORECASE,
            )
        )
        if matches:
            made = date.fromisoformat(received)
            try:
                dates = {date.fromisoformat(match[1]) for match in matches}
                deadline = next(iter(dates)) if len(dates) == 1 else None
            except ValueError:
                deadline = None
            yield Promise(
                email,
                invoice,
                customer,
                made,
                deadline if deadline and deadline >= made else None,
                confirmed=False,
                email_excerpt=" ".join(dict.fromkeys(match[0] for match in matches)),
            )


@dataclass(frozen=True)
class LedgerSnapshot:
    ledger: Ledger
    last_successful_import_utc: datetime | None = None
    case_evidence: dict[tuple[str, str], CaseEvidence] = field(default_factory=dict)
    evidence_search: EvidenceSearch | None = None
    dispute_descriptions: dict[tuple[str, str, str], str] = field(default_factory=dict)


def _last_successful_import(db):
    columns = {row[1] for row in db.execute("PRAGMA table_info(import_log)")}
    if not {"run_id", "finished_utc", "status", "stage"} <= columns:
        return None
    result = db.execute(
        """SELECT finished_utc FROM import_log
        WHERE status = 'success' AND stage = 'commit'
        ORDER BY run_id DESC LIMIT 1"""
    ).fetchone()
    if result is None:
        return None
    try:
        finished = datetime.fromisoformat(result[0])
    except (ValueError, TypeError):
        return None
    return finished if finished.utcoffset() == timedelta(0) else None


@contextmanager
def _read_transaction(path):
    uri = Path(path).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        yield db


def read_source_evidence(query: EvidenceQuery, as_of: date, path=DATABASE):
    """Keep source evidence available when inconsistent links block financial reports."""
    with _read_transaction(path) as db:
        return search_evidence(db, query, as_of)


def read_snapshot(
    path=DATABASE,
    *,
    case_invoice_ids=(),
    as_of=None,
    evidence_query=None,
    review_evidence=False,
):
    """Use one consistent read transaction. Never initialize or migrate the source."""
    with _read_transaction(path) as db:
        if db.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("Broken source relationships")
        payment_columns = {
            r[1].lower(): r for r in db.execute("PRAGMA table_info(payments)")
        }
        credit_columns = {
            r[1].lower() for r in db.execute("PRAGMA table_info(credit_notes)")
        }
        application = (
            "application_date" if "application_date" in payment_columns else "NULL"
        )
        approval = "approval_date" if "approval_date" in credit_columns else "NULL"
        limitations = [
            "Current snapshot only. No amendment, deletion, reversal or status history. Results assume unchanged source terms.",
            "Dispute intervals use opening and resolution dates. Reopenings are not recorded.",
            "Template email dates are unconfirmed signals. There is no structured promise history.",
        ]
        if payment_columns["invoice_id"][3]:
            limitations.append(
                "All payment rows require an invoice. Unallocated receipts are not observable."
            )
        if application == "NULL":
            limitations.append(
                "Payment posting dates do not establish application dates."
            )
        if approval == "NULL":
            limitations.append("Credit creation dates do not establish approval dates.")
        invoices = tuple(
            Invoice(i, c, ccy, date.fromisoformat(d), gross, due)
            for i, c, ccy, d, gross, due in db.execute(
                "SELECT invoice_id, customer_id, currency, invoice_date, gross_amount_cents, due_date FROM invoices ORDER BY invoice_id"
            )
        )
        payments = tuple(
            Payment(
                p, i, c, ccy, date.fromisoformat(d), amount, _optional_date(applied)
            )
            for p, i, c, ccy, d, amount, applied in db.execute(
                f"""SELECT payment_id,invoice_id,customer_id,currency,payment_date,payment_amount_cents,{application}
            FROM payments ORDER BY payment_id"""
            )
        )
        credits = tuple(
            Credit(
                k,
                i,
                c,
                ccy,
                date.fromisoformat(d),
                amount,
                status,
                _optional_date(approved),
            )
            for k, i, c, ccy, d, amount, status, approved in db.execute(
                f"""SELECT credit_note_id,invoice_id,customer_id,currency,credit_note_date,credit_note_amount_cents,approval_status,{approval}
            FROM credit_notes ORDER BY credit_note_id"""
            )
        )
        disputes = tuple(
            Dispute(
                k,
                i,
                c,
                date.fromisoformat(d),
                amount,
                _optional_date(resolution),
                status,
            )
            for k, i, c, d, amount, resolution, status in db.execute(
                """SELECT dispute_id,invoice_id,customer_id,dispute_date,disputed_amount_cents,resolution_date,dispute_status
            FROM disputes ORDER BY dispute_id"""
            )
        )
        customers = tuple(
            Customer(*row)
            for row in db.execute(
                "SELECT customer_id,customer_name,country,customer_segment,industry FROM customers ORDER BY customer_id"
            )
        )
        ledger = Ledger(
            invoices,
            payments,
            credits,
            disputes,
            tuple(_promise_signals(db)),
            tuple(limitations),
            unallocated_supported=not bool(payment_columns["invoice_id"][3]),
            customers=customers,
        )
        cases = {}
        if case_invoice_ids and as_of is not None:
            requested = set(case_invoice_ids)
            for invoice in invoices:
                if invoice.invoice_id in requested and invoice.issued <= as_of:
                    key = (invoice.invoice_id, invoice.customer_id)
                    cases[key] = read_case_evidence(db, *key, as_of)
        search = search_evidence(db, evidence_query, as_of) if evidence_query else None
        descriptions = {}
        if review_evidence and as_of is not None:
            descriptions = {
                (invoice_id, customer_id, dispute_id): description
                for invoice_id, customer_id, dispute_id, description in db.execute(
                    """SELECT invoice_id, customer_id, dispute_id, dispute_description
                    FROM disputes WHERE dispute_date <= ? AND dispute_description IS NOT NULL""",
                    (as_of.isoformat(),),
                )
            }
        return LedgerSnapshot(
            ledger, _last_successful_import(db), cases, search, descriptions
        )


def read_ledger(path=DATABASE):
    """Return the ledger used by existing command-line reports."""
    return read_snapshot(path).ledger


def run_cli(report_function, description):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument(
        "--as-of", required=True, type=date.fromisoformat, metavar="YYYY-MM-DD"
    )
    parser.add_argument("--database", type=Path, default=DATABASE)
    detail = parser.add_mutually_exclusive_group()
    detail.add_argument(
        "--invoice", help="Include the selected invoice alongside portfolio totals."
    )
    detail.add_argument(
        "--all", action="store_true", help="Include all invoice-level evidence."
    )
    args = parser.parse_args()
    try:
        report = report_function(read_ledger(args.database), args.as_of)
    except (sqlite3.Error, ValueError, TypeError, KeyError, OSError):
        parser.exit(
            1,
            "Cannot verify the input. Check the database, dates and source relationships.\n",
        )
    if args.invoice is not None:
        report["invoices"] = [
            r for r in report["invoices"] if r["invoice_id"] == args.invoice
        ]
        if not report["invoices"]:
            parser.exit(1, "Invoice not present at this reporting date.\n")
    elif not args.all:
        del report["invoices"]
    print(json.dumps(report, indent=2, default=date.isoformat, ensure_ascii=False))


def main():
    run_cli(calculate, __doc__)


if __name__ == "__main__":
    main()
