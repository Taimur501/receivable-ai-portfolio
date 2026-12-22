"""Read and reconcile a complete Phase 1 snapshot without updating Google."""

import argparse
import csv
import time
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from google.auth.exceptions import GoogleAuthError
from gspread.exceptions import APIError
from gspread.utils import rowcol_to_a1
from requests.exceptions import ConnectionError, RequestException, Timeout

from .generate_synthetic_data import DATA, SCHEMA, filename
from .sheet_access import SourceError, connect

INTEGERS = {
    "Minimum_Days_Overdue",
    "Maximum_Days_Overdue",
    "Payment_Terms_Days",
    "Reminder_Level",
    "Minimum_Reminder_Interval_Days",
}
EFFECTIVE_DATES = {"Payments": "Application_Date", "Credit Notes": "Approval_Date"}
FLAGS = {"Approval_Required", "Exclude_Active_Disputes"}


def normalize(field, value):
    if value is None or value == "":
        if field in {
            "Resolution_Notes",
            "Resolution_Date",
            "Maximum_Days_Overdue",
            *EFFECTIVE_DATES.values(),
        }:
            return ""
        raise ValueError
    if field in FLAGS:
        if str(value).lower() not in ("true", "false"):
            raise ValueError
        return str(value).lower() == "true"
    if field.endswith("_Date") or field == "Customer_Since":
        if type(value) in (float, int) and int(value) == value:
            return date(1899, 12, 30) + timedelta(days=int(value))
        parsed = date.fromisoformat(value)
        if parsed.isoformat() != value:
            raise ValueError
        return parsed
    if field in INTEGERS or field.endswith("_Amount") or field == "Credit_Limit":
        number = Decimal(str(value))
        if not number.is_finite() or number != number.quantize(
            Decimal(1 if field in INTEGERS else "0.01")
        ):
            raise ValueError
        return number
    if (
        not isinstance(value, str)
        or not value.strip()
        or (field == "Currency" and value != "EUR")
    ):
        raise ValueError
    return value


def parse_table(name, rows):
    fields = SCHEMA[name]
    optional = EFFECTIVE_DATES.get(name)
    if (
        not isinstance(rows, list)
        or not rows
        or not isinstance(rows[0], list)
        or not all(isinstance(x, str) for x in rows[0])
        or (
            sorted(rows[0]) != sorted(fields)
            and (not optional or sorted(rows[0]) != sorted([*fields, optional]))
        )
    ):
        raise SourceError(f"{name} has missing data or incorrect headers.")
    width = len(rows[0])
    records = {}
    for line, row in enumerate(rows[1:], 2):
        if not isinstance(row, list) or len(row) > width:
            raise SourceError(f"{name} row {line} has an invalid width.")
        record = {}
        for field, value in zip(
            rows[0], row + [None] * (width - len(row)), strict=True
        ):
            try:
                record[field] = normalize(field, value)
            except (ValueError, TypeError, OverflowError, InvalidOperation):
                raise SourceError(f"{name} row {line} has invalid {field}.") from None
        if optional:
            record.setdefault(optional, "")
        key = record[fields[0]]
        if key in records:
            raise SourceError(f"{name} row {line} repeats an ID.")
        records[key] = record
    return records


def offline():
    tables = {}
    for name in SCHEMA:
        with (DATA / filename(name)).open(encoding="utf-8", newline="") as stream:
            tables[name] = parse_table(name, list(csv.reader(stream)))
    return tables


def reconcile(tables, reference):
    for name in SCHEMA:
        actual = tables[name]
        expected = reference[name]
        if actual.keys() != expected.keys():
            raise SourceError(f"{name} record IDs differ from Phase 1.")
        for line, (key, row) in enumerate(actual.items(), 2):
            for field in SCHEMA[name]:
                if row[field] != expected[key][field]:
                    raise SourceError(f"{name} row {line} differs in {field}.")


def request(operation):
    for attempt in range(3):
        wait = 2**attempt
        try:
            return operation()
        except APIError as exc:
            code = exc.response.status_code
            if code not in {429, 500, 502, 503, 504}:
                message = {
                    401: "Google authorization expired. Authorize again.",
                    403: "Check Viewer access and Sheets API enablement.",
                    404: "Check Sheet ID and native Google format.",
                }
                raise SourceError(
                    message.get(code, "Google rejected the read request.")
                ) from None
            delay = exc.response.headers.get("Retry-After")
            if delay:
                if not delay.isdigit() or len(delay) > 2 or int(delay) > 30:
                    raise SourceError(
                        "Google requested a longer pause. Retry later."
                    ) from None
                wait = max(wait, int(delay))
        except (ConnectionError, Timeout):
            pass
        except GoogleAuthError:
            raise SourceError("Google sign-in expired. Authorize again.") from None
        except (RequestException, ValueError):
            raise SourceError("Unable to read the Google response.") from None
        if attempt < 2:
            time.sleep(wait)
    raise SourceError("Google is temporarily unavailable. Retry later.")


def read_google(client, sheet_id):
    metadata = request(
        lambda: client.fetch_sheet_metadata(
            sheet_id,
            params={
                "fields": "spreadsheetId,sheets(properties(title,gridProperties(rowCount,columnCount)))"
            },
        )
    )
    try:
        titles = [s["properties"]["title"] for s in metadata["sheets"]]
        if metadata["spreadsheetId"] != sheet_id or sorted(titles) != sorted(SCHEMA):
            raise SourceError("Check the selected spreadsheet and eight expected tabs.")
        grids = {
            s["properties"]["title"]: s["properties"]["gridProperties"]
            for s in metadata["sheets"]
        }
        result = request(
            lambda: client.values_batch_get(
                sheet_id,
                [f"'{name}'" for name in SCHEMA],
                params={
                    "valueRenderOption": "UNFORMATTED_VALUE",
                    "dateTimeRenderOption": "SERIAL_NUMBER",
                },
            )
        )
        batches = result["valueRanges"]
        if result["spreadsheetId"] != sheet_id or len(batches) != len(SCHEMA):
            raise SourceError("Incomplete spreadsheet response.")
        tables = {}
        for name, batch in zip(SCHEMA, batches, strict=True):
            # Google omits trailing blank cells. Check the requested rectangle,
            # not the number of populated rows or the previous snapshot size.
            height = grids[name]["rowCount"]
            width = grids[name]["columnCount"]
            if (
                type(height) is not int
                or type(width) is not int
                or height < 1
                or width < len(SCHEMA[name])
            ):
                raise SourceError(f"Invalid grid dimensions for {name}.")
            end = rowcol_to_a1(height, width)
            if (
                batch["range"] not in (f"{name}!A1:{end}", f"'{name}'!A1:{end}")
                or batch.get("majorDimension", "ROWS") != "ROWS"
                or len(batch["values"]) > height
            ):
                raise SourceError(f"Expected a complete row range for {name}.")
            tables[name] = parse_table(name, batch["values"])
        return tables
    except (KeyError, TypeError, AttributeError, ValueError):
        raise SourceError("Malformed or incomplete Google reply.") from None


class Snapshot:
    """Replace the last successful in-memory read only after full agreement."""

    def __init__(self):
        self.tables = None
        self.updated = None
        self.warning = None

    def refresh(self, client, sheet_id):
        try:
            candidate = read_google(client, sheet_id)
            reconcile(candidate, offline())
        except (SourceError, OSError, csv.Error, UnicodeError) as exc:
            self.warning = (
                str(exc)
                if isinstance(exc, SourceError)
                else "Cannot read reference files."
            )
            state = (
                f"Retaining snapshot from {self.updated}."
                if self.updated
                else "No live snapshot."
            )
            raise SourceError(f"{self.warning} {state}") from None
        self.tables = candidate
        self.updated = datetime.now(UTC)
        self.warning = None
        return candidate


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    for name in ("offline", "live", "authorize"):
        mode.add_argument("--" + name, action="store_true")
    args = parser.parse_args()
    try:
        if args.offline:
            tables = offline()
            print("Local Phase 1 CSVs only")
        else:
            tables = Snapshot().refresh(*connect(authorize=args.authorize))
            print("Google Sheets read-only comparison matched Phase 1")
        for name, rows in tables.items():
            print(name, len(rows))
        print("Total records", sum(map(len, tables.values())))
    except SourceError as exc:
        parser.exit(1, f"{exc}\n")
    except Exception:
        parser.exit(
            1, "Unable to verify the source. Check configuration and local files.\n"
        )


if __name__ == "__main__":
    main()
