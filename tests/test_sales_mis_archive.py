import json
import os
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from cryptography.fernet import Fernet

import sales_mis_archive as mis


class SalesMisArchiveTests(TestCase):
    def test_yesterday_is_first_and_backfill_never_overlaps(self):
        last = date(2026, 5, 2)
        missing = list(mis.plan(last, {date(2026, 4, 1)}))
        self.assertEqual(missing, [
            (last, last), (date(2026, 4, 2), date(2026, 4, 29)),
            (date(2026, 4, 30), date(2026, 4, 30)), (date(2026, 5, 1), date(2026, 5, 1)),
        ])
        self.assertEqual(list(mis.plan(last, set(mis.days(date(2026, 4, 1), last)))), [])

    def test_retail_filter_keeps_only_the_two_outlets(self):
        rows = [["clear"], ["one", "Sanchu Madurai"], ["two", " Sanchu Coimbatore "],
                ["three", "Sanchu Adyar"], ["four", "Sanchu Coimbatore 2"]]
        self.assertEqual(mis.selected_rows(rows, 1), rows[1:3])

    def test_queries_require_complete_coverage_and_weight_by_pet_days(self):
        with TemporaryDirectory() as tmp, patch.dict(os.environ, {
            "SANCHU_CLOUD_MASTER_KEY": Fernet.generate_key().decode()
        }):
            root = Path(tmp)
            folder = root / "2026/12"
            folder.mkdir(parents=True)
            path = folder / "2026-12-09_2026-12-10.fernet"
            path.with_suffix(".vet.age").write_bytes(b"source placeholder")
            path.write_bytes(mis.index_cipher().encrypt(json.dumps({"doctor_days": [
                ["2026-12-09", "Madurai", "Dr Example", 300, 2],
                ["2026-12-10", "Madurai", "Dr Example", 600, 1],
                ["2026-12-10", "Coimbatore", "Dr Example", 500, 1],
            ], "service_lines": [
                ["2026-12-09", "Madurai", "", "", "Consultation", "Clinical", "", 2, 300, 20, False],
                ["2026-12-10", "Madurai", "", "", "Consultation", "Clinical", "", 1, 500, 30, False],
                ["2026-12-10", "Madurai", "", "", "Consultation", "Clinical", "", 1, 900, 0, True],
            ]}).encode()))
            a, b = date(2026, 12, 9), date(2026, 12, 10)
            self.assertEqual(mis.incomplete_retail(root), [(a, b)])
            row = mis.query(root, "Madurai", "example", a, b)
            self.assertEqual((row["net_before_gst"], row["eligible_pet_days"], row["abv"]), (900, 3, 300))
            self.assertEqual(mis.top_services(root, "Madurai", a, b), [
                {"service": "Consultation", "net_before_gst": 750, "source_quantity": 3},
            ])
            with self.assertRaisesRegex(ValueError, "not fully archived"):
                mis.query(root, "Madurai", "example", date(2026, 12, 8), b)

    def test_vet_index_excludes_vow_invoice_from_unit_doctor_abv(self):
        day = date(2026, 12, 1)
        columns = ["Sr No.", "Date", "Invoice #", "Client ID", "Patient", "Doctor",
                   "Services and Goods", "Qty", "Net Sales", "Net Return", "Plan Category", "Plan SubCategory"]
        source = [columns,
                  [1, "01-12-2026", "A1", "1", "Pet1", "Dr Example", "Home Visiting Charge", 1, 200, 15, "Treatment", ""],
                  [2, "01-12-2026", "A1", "1", "Pet1", "Dr Example", "Injection", 1, 100, 0, "Treatment", ""],
                  [3, "01-12-2026", "A2", "2", "Pet2", "Dr Example", "Consultation", 1, 200, 10, "Treatment", ""]]
        files = {f"VetBuddy_{unit}.xls": unit for unit in mis.UNITS}
        with patch.dict(os.environ, {"SANCHU_CLOUD_MASTER_KEY": Fernet.generate_key().decode()}), patch(
                "daily_sales_rules.excel_rows", return_value=source):
            index = mis.vet_index(files, day, day, {})
        self.assertEqual(index["doctor_days"], [
            ["2026-12-01", "Madurai", "Dr Example", 190, 1],
            ["2026-12-01", "Coimbatore", "Dr Example", 190, 1],
        ])
        self.assertEqual([row[10] for row in index["service_lines"]], [True, True, False] * 2)
