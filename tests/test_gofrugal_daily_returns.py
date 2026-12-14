from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest

from closing_stock_validation import header
from gofrugal_daily_returns import FIELDS, read_range, report_rows


class GoFrugalDailyReturnsTests(unittest.TestCase):
    def test_verified_empty_and_unit_dates(self):
        first, last = date(2026, 12, 1), date(2026, 12, 13)
        fields = {header(field): index for index, field in enumerate(FIELDS)}
        scope = "DATE: from 01-12-2026 13-12-2026; Shop Name: All Shop Name"
        self.assertEqual(report_rows(("3126", scope, fields, [], 0), first, last), [])
        rows = [
            ["Sanchu Madurai", "13-12-2026", "11-12-2026", 123.0, "22.50"],
            ["Sanchu Coimbatore", "12-12-2026", "11-12-2026", "C-1", "9"],
        ]
        parsed = report_rows(("3126", scope, fields, rows, 0), first, last)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "returns.json"
            path.write_text(json.dumps({"report": "3126", "first": str(first), "last": str(last), "rows": parsed}))
            madurai = read_range(path, first, last, "Sanchu Madurai")
            self.assertEqual([(day, sold_day, bill, str(amount)) for day, sold_day, bill, amount in madurai],
                             [(last, date(2026, 12, 11), "123", "22.50")])
            with self.assertRaises(ValueError):
                read_range(path, first, first, "Sanchu Madurai")

    def test_missing_scope_and_negative_amount_are_rejected(self):
        day = date(2026, 12, 13)
        fields = {header(field): index for index, field in enumerate(FIELDS)}
        with self.assertRaises(ValueError):
            report_rows(("3126", "", fields, [], 0), day, day)
        rows = [["Sanchu Madurai", "13-12-2026", "11-12-2026", "123", "-22.50"]]
        scope = "DATE: from 13-12-2026 to 13-12-2026; Shop Name: All Shop Name"
        with self.assertRaisesRegex(ValueError, "unexpected sign"):
            report_rows(("3126", scope, fields, rows, 0), day, day)
