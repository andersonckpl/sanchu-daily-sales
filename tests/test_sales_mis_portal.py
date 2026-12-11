import json
import os
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from cryptography.fernet import Fernet

from sales_mis_archive import index_cipher
from sales_mis_portal import render, snapshot


class SalesMISPortalTests(TestCase):
    def test_snapshot_aggregates_vetbuddy_and_omits_all_record_identifiers(self):
        first, last = date(2026, 12, 1), date(2026, 12, 3)
        with TemporaryDirectory() as tmp, patch.dict(
            os.environ, {"SANCHU_CLOUD_MASTER_KEY": Fernet.generate_key().decode()}
        ):
            root = Path(tmp)
            interval = root / "2026/12/2026-12-01_2026-12-01.fernet"
            interval.parent.mkdir(parents=True)
            interval.with_suffix(".vet.age").write_bytes(b"Encrypted export placeholder")
            rows = {"doctor_days": [["2026-12-01", "Madurai", "Dr Sample", 100, 1]],
                    "service_lines": [
                        ["2026-12-01", "Madurai", "Dr Sample", "Doctor", "Consultation", "Clinical",
                         "", 2, 120, 20, False, "invoice-id", "pet-id", True],
                        ["2026-12-01", "Madurai", "Dr Sample", "Doctor", "Consultation", "Clinical",
                         "", 1, 500, 0, True, "vow-invoice", "pet-id", True],
                    ]}
            interval.write_bytes(index_cipher().encrypt(json.dumps(rows).encode()))
            data = snapshot(root, first, last)
            self.assertEqual(data["coverage"], ["2026-12-01"])
            self.assertEqual(data["services"], [["2026-12-01", "Madurai", "Consultation", "100", "2"]])
            self.assertEqual(data["categories"], [["2026-12-01", "Madurai", "Clinical", "100"]])
            self.assertNotIn("invoice-id", json.dumps(data))
            self.assertNotIn("pet-id", json.dumps(data))
            html = root / "portal.html"
            data["doctors"].append(["2026-12-01", "Madurai", "</script><script>probe</script>", "0", 0])
            render(data, html)
            self.assertIn(r"\u003c/script>", html.read_text())
            self.assertNotIn("</script><script>probe", html.read_text())
