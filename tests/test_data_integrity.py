import sys
import unittest
from collections import Counter
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from generate_synthetic_data import ISSUES, RULES, SCHEMA, generate
from validate_data import compare_book, read_data, validate


def serialized(tables):
    return {
        name: [
            dict(
                zip(
                    SCHEMA[name],
                    ("" if v is None else str(v) for v in row),
                    strict=True,
                )
            )
            for row in rows
        ]
        for name, rows in tables.items()
    }


class Integrity(unittest.TestCase):
    def setUp(self):
        self.data = read_data()

    def test_exports(self):
        compare_book(self.data)
        validate(self.data)

    def test_reproducibility(self):
        self.assertEqual(serialized(generate()), self.data)

    def test_leap_date(self):
        ref = date(2024, 2, 29)
        validate(serialized(generate(ref, 8)), ref)

    def test_cases(self):
        self.assertEqual(
            {r["Dispute_Category"] for r in self.data["Disputes"]}, set(ISSUES)
        )
        self.assertGreater(
            max(Counter(r["Invoice_ID"] for r in self.data["Payments"]).values()), 1
        )
        self.assertEqual(
            {r["Approval_Status"] for r in self.data["Credit Notes"]},
            {"Approved", "Rejected", "Pending"},
        )

    def test_rules(self):
        for level, row in enumerate(self.data["Collection Rules"]):
            low, high, name = RULES[level]
            self.assertEqual(
                (
                    row["Minimum_Days_Overdue"],
                    row["Maximum_Days_Overdue"],
                    row["Rule_Name"],
                    row["Approval_Required"],
                ),
                (str(low), str(high or ""), name, str(level == 5)),
            )

    def test_duplicate(self):
        self.data["Customers"].append(self.data["Customers"][0])
        with self.assertRaisesRegex(ValueError, "duplicate"):
            validate(self.data)

    def test_foreign_key(self):
        self.data["Payments"][0]["Customer_ID"] = "missing"
        with self.assertRaises(ValueError):
            validate(self.data)

    def test_overpayment(self):
        self.data["Payments"][0]["Payment_Amount"] = "100001.00"
        with self.assertRaises(ValueError):
            validate(self.data)

    def test_future_credit(self):
        self.data["Credit Notes"][0]["Credit_Note_Date"] = "2026-12-18"
        with self.assertRaises(ValueError):
            validate(self.data)

    def test_unapproved_credit_ignored(self):
        report = validate(self.data)
        for row in self.data["Credit Notes"]:
            if row["Approval_Status"] != "Approved":
                row["Credit_Note_Amount"] = "1.00"
        self.assertEqual(report, validate(self.data))
