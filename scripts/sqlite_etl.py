"""Load a complete verified ERP snapshot. Run with --offline or --live."""

import argparse
import json
import sqlite3
from contextlib import contextmanager
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

from . import check_sheets
from .generate_synthetic_data import ROOT, SCHEMA
from .sheet_access import SourceError

DATABASE = ROOT / "local" / "receivable.sqlite3"
# Fixed acceptance counts for the current Phase 1 fixture only.
COUNTS = {
    "Customers": 200,
    "Invoices": 1000,
    "Payments": 524,
    "Credit Notes": 155,
    "Disputes": 72,
    "Collection History": 1790,
    "Customer Emails": 702,
    "Collection Rules": 6,
}
TABLES = {name: name.lower().replace(" ", "_") for name in SCHEMA}
# Keep the original generator and CSV schema unchanged.
LOAD_FIELDS = {
    name: fields
    + (
        [check_sheets.EFFECTIVE_DATES[name]]
        if name in check_sheets.EFFECTIVE_DATES
        else []
    )
    for name, fields in SCHEMA.items()
}
MONEY = {
    "Customers": ("Credit_Limit",),
    "Invoices": ("Net_Amount", "Tax_Amount", "Gross_Amount"),
    "Payments": ("Payment_Amount",),
    "Credit Notes": ("Credit_Note_Amount",),
    "Disputes": ("Disputed_Amount",),
}


class ImportFailure(Exception):
    """A safe message for the operator, without source records or credentials."""


@contextmanager
def database(path):
    path = Path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink() or path.parent.is_symlink():
        raise ImportFailure("Refusing a linked database path.")
    if not path.exists():
        path.touch(mode=0o600, exist_ok=False)
    db = sqlite3.connect(path, isolation_level=None)
    try:
        db.execute("PRAGMA foreign_keys = ON")
        if db.execute("PRAGMA foreign_keys").fetchone() != (1,):
            raise ImportFailure("Foreign key enforcement unavailable.")
        if path.stat().st_size == 0:
            db.executescript(
                Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")
            )
        app = db.execute("PRAGMA application_id").fetchone()[0]
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if (app, version) != (1380008241, 1):
            raise ImportFailure(
                "Unrecognized database or schema version. No refresh performed."
            )
        yield db
    finally:
        db.close()


def column(field):
    return field.lower() + (
        "_cents" if field.endswith("_Amount") or field == "Credit_Limit" else ""
    )


def encode(field, value):
    if value == "" and field in {
        "Resolution_Notes",
        *check_sheets.EFFECTIVE_DATES.values(),
        "Resolution_Date",
        "Maximum_Days_Overdue",
    }:
        return None
    if field.endswith("_Date") or field == "Customer_Since":
        if type(value) is not date:
            raise ImportFailure("Invalid date.")
        return value.isoformat()
    if field in check_sheets.FLAGS:
        if type(value) is not bool:
            raise ImportFailure("Invalid flag.")
        return int(value)
    if field in check_sheets.INTEGERS or column(field).endswith("_cents"):
        if (
            not isinstance(value, Decimal)
            or not value.is_finite()
            or abs(value) > 2**63
        ):
            raise ImportFailure("Invalid numeric value.")
        scaled = value if field in check_sheets.INTEGERS else value * 100
        if scaled != int(scaled) or not -(2**63) <= scaled < 2**63:
            raise ImportFailure("Invalid numeric precision or range.")
        return int(scaled)
    if not isinstance(value, str) or not value.strip():
        raise ImportFailure("Missing required text.")
    return value


def transform(source, *, fixed_baseline=False):
    if set(source) != set(SCHEMA):
        raise ImportFailure("Unexpected worksheet set.")
    prepared = {}
    for name, fields in LOAD_FIELDS.items():
        if fixed_baseline and len(source[name]) != COUNTS[name]:
            raise ImportFailure(f"{name} count differs from Phase 1.")
        rows = []
        for line, (key, record) in enumerate(source[name].items(), 2):
            if record.keys() != set(fields) or record[fields[0]] != key:
                raise ImportFailure(f"{name} row {line} has inconsistent fields or ID.")
            effective = check_sheets.EFFECTIVE_DATES.get(name)
            if effective and record[effective]:
                invoice = source["Invoices"].get(record["Invoice_ID"])
                event_date = record[
                    "Payment_Date" if name == "Payments" else "Credit_Note_Date"
                ]
                if (
                    not invoice
                    or type(record[effective]) is not date
                    or record[effective] < max(event_date, invoice["Invoice_Date"])
                    or (
                        name == "Credit Notes"
                        and record["Approval_Status"] != "Approved"
                    )
                ):
                    raise ImportFailure(
                        f"{name} row {line} has inconsistent {effective}."
                    )
            try:
                rows.append(tuple(encode(field, record[field]) for field in fields))
            except ImportFailure:
                raise ImportFailure(
                    f"{name} row {line} has an invalid value."
                ) from None
        prepared[name] = rows
    return prepared


def ensure_date_columns(db):
    """Upgrade older snapshots within the refresh transaction, never on report reads."""
    for table, field, constraint in (
        ("payments", "application_date", "application_date >= payment_date"),
        (
            "credit_notes",
            "approval_date",
            "approval_date IS NULL OR (approval_status = 'Approved' AND approval_date >= credit_note_date)",
        ),
    ):
        if field not in {
            r[1].lower() for r in db.execute(f"PRAGMA table_info({table})")
        }:
            db.execute(
                f"ALTER TABLE {table} ADD COLUMN {field} TEXT CHECK ({constraint})"
            )


def replace_rows(db, prepared):
    # All SQL identifiers come from the fixed project schema. Values are bound separately.
    for table in reversed(TABLES.values()):
        db.execute(f"DELETE FROM {table}")
    for name, table in TABLES.items():
        columns = ", ".join(map(column, LOAD_FIELDS[name]))
        markers = ", ".join("?" for _ in LOAD_FIELDS[name])
        db.executemany(
            f"INSERT INTO {table} ({columns}) VALUES ({markers})", prepared[name]
        )


def verify(db, source):
    """Read back by field name and source ID, independently reversing cent conversion."""
    if db.execute("PRAGMA foreign_key_check").fetchone():
        raise ImportFailure("Broken database relationship.")
    counts = {}
    totals = {}
    for name, table in TABLES.items():
        fields = LOAD_FIELDS[name]
        counts[name] = db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        if counts[name] != len(source[name]):
            raise ImportFailure(f"{name} row count mismatch.")
        columns = ", ".join(map(column, fields))
        for values in db.execute(f"SELECT {columns} FROM {table}"):
            original = source[name].get(values[0])
            if original is None:
                raise ImportFailure(f"{name} unexpected ID.")
            for field, value in zip(fields, values, strict=True):
                if value is None:
                    value = ""
                elif field in MONEY.get(name, ()):
                    value = Decimal(value).scaleb(-2)
                elif field.endswith("_Date") or field == "Customer_Since":
                    value = date.fromisoformat(value)
                if value != original[field]:
                    raise ImportFailure(f"{name} differs in {field}.")
        for field in MONEY.get(name, ()):
            expected = sum(row[field] for row in source[name].values())
            actual = db.execute(
                f"SELECT coalesce(sum({column(field)}), 0) FROM {table}"
            ).fetchone()[0]
            if expected != Decimal(actual).scaleb(-2):
                raise ImportFailure(f"{name} total differs in {field}.")
            totals[field] = actual
    approved = (
        db.execute(
            "SELECT sum(credit_note_amount_cents) FROM credit_notes WHERE approval_status='Approved'"
        ).fetchone()[0]
        or 0
    )
    expected = sum(
        r["Credit_Note_Amount"]
        for r in source["Credit Notes"].values()
        if r["Approval_Status"] == "Approved"
    )
    if Decimal(approved).scaleb(-2) != expected:
        raise ImportFailure("Approved credit total differs.")
    totals["Approved_Credits"] = approved
    totals["Outstanding"] = totals["Gross_Amount"] - totals["Payment_Amount"] - approved
    return counts, totals


def log_run(db, started, mode, stage, results=None):
    counts, totals = results or (None, None)
    db.execute(
        """INSERT INTO import_log
        (started_utc,finished_utc,source,status,stage,row_counts,totals_cents)
        VALUES (?,?,?,?,?,?,?)""",
        (
            started,
            datetime.now(UTC).isoformat(),
            mode,
            "success" if results else "failed",
            stage,
            json.dumps(counts) if counts else None,
            json.dumps(totals) if totals else None,
        ),
    )


def run(mode, path=DATABASE):
    if mode not in ("live", "offline"):
        raise ValueError("Select live or offline.")
    started = datetime.now(UTC).isoformat()
    with database(path) as db:
        stage = "extraction"
        try:
            if mode == "live":
                source = check_sheets.read_google(*check_sheets.connect())
            else:
                source = check_sheets.offline()
            stage = "validation"
            prepared = transform(source, fixed_baseline=mode == "offline")
            stage = "load"
            db.execute("BEGIN IMMEDIATE")
            ensure_date_columns(db)
            replace_rows(db, prepared)
            stage = "reconciliation"
            results = verify(db, source)
            stage = "commit"
            log_run(db, started, mode, stage, results)
            db.commit()
            return results
        except Exception as exc:
            db.rollback()
            try:
                log_run(db, started, mode, stage)
            except sqlite3.Error:
                raise ImportFailure(
                    f"Failed at {stage}. Failure log unavailable."
                ) from None
            reason = (
                str(exc)
                if isinstance(exc, (ImportFailure, SourceError))
                else "Check source and database constraints."
            )
            raise ImportFailure(f"Failed at {stage}. {reason}") from None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    for mode in ("offline", "live"):
        modes.add_argument("--" + mode, action="store_const", dest="mode", const=mode)
    args = parser.parse_args()
    try:
        counts, totals = run(args.mode)
    except ImportFailure as exc:
        parser.exit(1, f"{exc}\n")
    except (OSError, sqlite3.Error):
        parser.exit(1, "Could not initialize or access the local database.\n")
    print(f"Verified {args.mode} import into {DATABASE}")
    for name, count in counts.items():
        print(name, count)
    print("Total records", sum(counts.values()))
    for field, cents in totals.items():
        print(field, "EUR", f"{Decimal(cents).scaleb(-2):,.2f}")


if __name__ == "__main__":
    main()
