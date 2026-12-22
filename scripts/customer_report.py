"""Read-only customer AR report in cents. Percentages are rounded for display."""

import argparse
import json
import sqlite3
from datetime import date
from pathlib import Path

from .balance_report import read_ledger
from .customer_ar import calculate
from .sqlite_etl import DATABASE


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--as-of", required=True, type=date.fromisoformat, metavar="YYYY-MM-DD"
    )
    parser.add_argument("--database", type=Path, default=DATABASE)
    detail = parser.add_mutually_exclusive_group()
    detail.add_argument(
        "--customer", help="Return only this customer ID with supporting invoices."
    )
    detail.add_argument(
        "--all", action="store_true", help="Include every group and supporting invoice."
    )
    args = parser.parse_args()
    try:
        report = calculate(read_ledger(args.database), args.as_of)
    except (sqlite3.Error, OSError, KeyError, ValueError, TypeError):
        parser.exit(
            1,
            "Unable to verify customer balances. Check dates, source relationships and reconciliation.\n",
        )
    groups = report["customer_currency_groups"] + report["customers_without_currency"]
    for group in [*groups, *report["by_currency"].values()]:
        if group["overdue_percentage"] is None:
            group["overdue_percentage"] = "N/A"
    if args.customer is not None:
        selected = [g for g in groups if g["customer_id"] == args.customer]
        if not selected:
            parser.exit(1, "Unknown customer at this reporting date.\n")
        report = {
            "as_of": report["as_of"],
            "limitations": report["limitations"],
            "customer": selected,
            "invoices": [
                r for r in report["invoices"] if r["customer_id"] == args.customer
            ],
            "unallocated_payments": [
                r
                for r in report["unallocated_payments"]
                if r["customer_id"] == args.customer
            ],
        }
    elif not args.all:
        for field in ("invoices", "customer_currency_groups", "unallocated_payments"):
            del report[field]
        for summary in report["by_currency"].values():
            for field in list(summary):
                if field.endswith("_ids"):
                    del summary[field]
    print(json.dumps(report, indent=2, ensure_ascii=False, default=date.isoformat))


if __name__ == "__main__":
    main()
