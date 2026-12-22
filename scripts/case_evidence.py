"""Case source records read through the ledger's existing SQLite transaction."""

import sqlite3
from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class DisputeDetails:
    category: str | None
    description: str | None
    resolution_notes: str | None


@dataclass(frozen=True)
class Correspondence:
    email_id: str
    thread_id: str
    received: str
    sender: str
    subject: str
    body: str


@dataclass(frozen=True)
class CaseEvidence:
    disputes: dict[str, DisputeDetails]
    correspondence: tuple[Correspondence, ...]


def read_case_evidence(
    db: sqlite3.Connection, invoice_id: str, customer_id: str, as_of: date
) -> CaseEvidence:
    """Load case display fields using the full invoice/customer relationship."""
    disputes = {
        dispute_id: DisputeDetails(category, description, notes)
        for dispute_id, category, description, notes in db.execute(
            """SELECT dispute_id, dispute_category, dispute_description, resolution_notes
            FROM disputes
            WHERE invoice_id = ? AND customer_id = ? AND dispute_date <= ?""",
            (invoice_id, customer_id, as_of.isoformat()),
        )
    }
    correspondence = tuple(
        Correspondence(*row)
        for row in db.execute(
            """SELECT email_id, thread_id, received_date, sender_email, email_subject, email_body
            FROM customer_emails
            WHERE invoice_id = ? AND customer_id = ? AND received_date <= ?
            ORDER BY received_date, email_id""",
            (invoice_id, customer_id, as_of.isoformat()),
        )
    )
    return CaseEvidence(disputes, correspondence)
