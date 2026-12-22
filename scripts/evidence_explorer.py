"""Read-only search of synthetic source records."""

import sqlite3
from dataclasses import dataclass
from datetime import date

SOURCES = {
    "Disputes": ("disputes", "dispute_id", "dispute_date"),
    "Emails": ("customer_emails", "email_id", "received_date"),
    "Payments": ("payments", "payment_id", "payment_date"),
    "Credit notes": ("credit_notes", "credit_note_id", "credit_note_date"),
}


@dataclass(frozen=True)
class EvidenceQuery:
    kind: str
    search: str
    selected: str | None = None


@dataclass(frozen=True)
class EvidenceSearch:
    matches: tuple[dict, ...] = ()
    detail: dict | None = None
    related_email_ids: tuple[str, ...] = ()


def _records(cursor):
    columns = [column[0] for column in cursor.description]
    return tuple(dict(zip(columns, row, strict=True)) for row in cursor)


def search_evidence(db: sqlite3.Connection, query: EvidenceQuery, as_of: date):
    """Match literal IDs. Fetch full content only for the selected in-scope search hit."""
    if not query.search.strip():
        return EvidenceSearch()
    table, record_id, record_date = SOURCES[query.kind]
    search = query.search.strip()
    matches = _records(
        db.execute(
            f"""SELECT rec.{record_id} AS record_id, rec.customer_id, c.customer_name,
                   rec.invoice_id, rec.{record_date} AS record_date
            FROM {table} AS rec
            LEFT JOIN customers AS c ON c.customer_id = rec.customer_id
            WHERE instr(lower(rec.{record_id}), lower(?)) > 0
            ORDER BY (lower(rec.{record_id}) = lower(?)) DESC, rec.{record_id}""",
            (search, search),
        )
    )
    selected = query.selected
    if len(matches) == 1:
        selected = matches[0]["record_id"]
    if selected is None or not any(hit["record_id"] == selected for hit in matches):
        return EvidenceSearch(matches)
    (detail,) = _records(
        db.execute(
            f"""SELECT rec.*, c.customer_name, i.currency AS invoice_currency,
                   c.customer_id IS NOT NULL AS customer_linked,
                   i.invoice_id IS NOT NULL AS invoice_linked
            FROM {table} AS rec
            LEFT JOIN customers AS c ON c.customer_id = rec.customer_id
            LEFT JOIN invoices AS i
                ON i.invoice_id = rec.invoice_id AND i.customer_id = rec.customer_id
            WHERE rec.{record_id} = ?""",
            (selected,),
        )
    )
    detail.setdefault("currency", detail.pop("invoice_currency"))
    related = ()
    if (
        query.kind == "Disputes"
        and detail["customer_linked"]
        and detail["invoice_linked"]
    ):
        related = tuple(
            row[0]
            for row in db.execute(
                """SELECT email_id FROM customer_emails
               WHERE invoice_id = ? AND customer_id = ? AND received_date <= ?
               ORDER BY received_date, email_id""",
                (detail["invoice_id"], detail["customer_id"], as_of.isoformat()),
            )
        )
    return EvidenceSearch(matches, detail, related)
