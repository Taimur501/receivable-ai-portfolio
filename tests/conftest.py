"""Synthetic responses for offline connector and SQLite refresh tests."""

import csv
from unittest.mock import Mock

import pytest

from scripts.generate_synthetic_data import DATA, SCHEMA, filename


@pytest.fixture
def client():
    api = Mock(spec=["fetch_sheet_metadata", "values_batch_get"])
    api.fetch_sheet_metadata.return_value = {
        "spreadsheetId": "demo",
        "sheets": [
            {
                "properties": {
                    "title": name,
                    "gridProperties": {"rowCount": 2000, "columnCount": 26},
                }
            }
            for name in SCHEMA
        ],
    }
    ranges = []
    for name in SCHEMA:
        with (DATA / filename(name)).open(encoding="utf-8", newline="") as stream:
            rows = list(csv.reader(stream))
        ranges.append({"range": f"'{name}'!A1:Z2000", "values": rows})
    api.values_batch_get.return_value = {"spreadsheetId": "demo", "valueRanges": ranges}
    return api
