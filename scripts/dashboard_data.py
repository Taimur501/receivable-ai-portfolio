"""Read the dashboard's existing report payloads for a single reporting date."""

import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from . import (
    ar_aging,
    balance_report,
    collection_eligibility,
    collection_prioritization,
    customer_ar,
)
from .case_evidence import CaseEvidence
from .evidence_explorer import EvidenceQuery, EvidenceSearch
from .sqlite_etl import DATABASE


class DashboardDataError(Exception):
    """A dashboard data problem that can be shown to the user."""


@dataclass(frozen=True)
class DashboardReports:
    """Raw engine reports, with amounts in integer cents by currency."""

    as_of: date
    ar_overview: dict
    customer_analysis: dict
    eligibility: dict
    prioritization: dict
    last_successful_import_utc: datetime | None = None
    source_modified_utc: datetime | None = None
    case_evidence: dict[tuple[str, str], CaseEvidence] = field(default_factory=dict)
    evidence_search: EvidenceSearch | None = None
    dispute_descriptions: dict[tuple[str, str, str], str] = field(default_factory=dict)
    invoice_history: tuple[date, date] | None = None


def load_reports(
    *,
    as_of: date,
    database: Path = DATABASE,
    case_invoice_ids: tuple[str, ...] = (),
    evidence_query: EvidenceQuery | None = None,
    review_evidence: bool = False,
    include_candidate_evidence: bool = False,
) -> DashboardReports:
    """Read one SQLite snapshot and pass it through the reporting engines once."""
    if type(as_of) is not date:
        raise DashboardDataError("Choose a reporting date before loading the reports.")

    try:
        # The existing adapter uses SQLite mode=ro and one read transaction.
        options = {}
        if case_invoice_ids:
            options.update(case_invoice_ids=case_invoice_ids, as_of=as_of)
        if review_evidence:
            options.update(review_evidence=True, as_of=as_of)
        if evidence_query:
            options.update(evidence_query=evidence_query, as_of=as_of)
        snapshot = balance_report.read_snapshot(database, **options)
    except OSError as exc:
        raise DashboardDataError(
            "Cannot open the local receivables database. Check that the file exists and is readable."
        ) from exc
    except sqlite3.Error as exc:
        if getattr(exc, "sqlite_errorcode", 0) & 0xFF == sqlite3.SQLITE_CANTOPEN:
            raise DashboardDataError(
                "Cannot open the local receivables database. Check that the file exists and is readable."
            ) from exc
        raise DashboardDataError(
            "Cannot read the local receivables database. Check that it is available and is a valid Receivable AI database."
        ) from exc
    except (ValueError, KeyError, TypeError) as exc:
        raise DashboardDataError(
            "The local receivables database contains inconsistent records. Check the latest import."
        ) from exc

    try:
        aging = ar_aging.calculate(snapshot.ledger, as_of)
        customers = customer_ar.summarize_aging(snapshot.ledger, aging, as_of)
        eligibility = collection_eligibility.evaluate_customer_ar(customers)
        priorities = collection_prioritization.rank_eligible_invoices(eligibility)
        if any(
            report["as_of"] != as_of
            for report in (aging, customers, eligibility, priorities)
        ):
            raise ValueError("Report dates differ")
    except (ValueError, KeyError, TypeError) as exc:
        raise DashboardDataError(
            "The reports could not be reconciled for the selected date. Check the imported records."
        ) from exc

    dates = [invoice.issued for invoice in snapshot.ledger.invoices]
    evidence_populations = {"human_review", "hold", "data_review"}
    if include_candidate_evidence:
        evidence_populations.add("standard_collection")

    # Neither the import log nor the ledger records a source modification time.
    return DashboardReports(
        as_of,
        aging,
        customers,
        eligibility,
        priorities,
        snapshot.last_successful_import_utc,
        case_evidence={
            key: snapshot.case_evidence[key]
            for row in priorities["invoices"]
            if row["queue_classification"] in evidence_populations
            and (key := (row["invoice_id"], row["customer_id"]))
            in snapshot.case_evidence
        }
        if snapshot.case_evidence
        else {},
        evidence_search=snapshot.evidence_search,
        dispute_descriptions=snapshot.dispute_descriptions,
        invoice_history=(min(dates), max(dates)) if dates else None,
    )


def load_source_evidence(
    *, as_of: date, query: EvidenceQuery, database: Path = DATABASE
):
    """Read the source record alone when the financial report is unavailable."""
    try:
        return balance_report.read_source_evidence(query, as_of, database)
    except (OSError, sqlite3.Error, ValueError, KeyError) as exc:
        raise DashboardDataError(
            "Cannot read evidence from the local database."
        ) from exc
