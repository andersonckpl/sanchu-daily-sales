import io
import os
from datetime import date, datetime, time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from cryptography.fernet import Fernet, InvalidToken

import prepared_whatsapp as reports


class PreparedWhatsAppTests(TestCase):
    def test_only_a_matching_report_and_day_can_open_the_encrypted_bundle(self):
        day = date(2026, 12, 11)
        with TemporaryDirectory() as folder, patch.dict(
            os.environ, {"SANCHU_CLOUD_MASTER_KEY": Fernet.generate_key().decode()}
        ):
            root = Path(folder)
            names = reports.file_names("no-show", day)
            for name in names:
                (root / name).write_bytes(name.encode())
            reports.pack("no-show", day, root, root / "prepared.fernet")
            download = io.BytesIO()
            with ZipFile(download, "w") as package:
                package.write(root / "prepared.fernet", "prepared.fernet")
            output = root / "restored"
            output.mkdir()
            reports.restore("no-show", day, download.getvalue(), output)
            self.assertEqual(sorted(p.name for p in output.iterdir()), sorted(names))
            with self.assertRaises(InvalidToken):
                reports.restore("no-show", date(2026, 12, 10), download.getvalue(), output)
            with self.assertRaises(InvalidToken):
                reports.restore("coimbatore-runo", day, download.getvalue(), output)

    def test_wait_ends_at_the_report_due_time_and_refuses_next_day(self):
        delivery_day = date(2026, 12, 12)
        early = datetime.combine(delivery_day, time(5, 12, 45), reports.IST)
        due = datetime.combine(delivery_day, time(5, 13), reports.IST)
        with patch.object(reports, "india_now", side_effect=[early, due]),              patch.object(reports, "sleep") as wait:
            reports.wait_for_send(delivery_day, time(5, 13))
            wait.assert_called_once_with(15)
        with patch.object(reports, "india_now", return_value=early), self.assertRaisesRegex(
            ValueError, "delivery date changed"
        ):
            reports.wait_for_send(date(2026, 12, 11), time(5, 13))

    def test_artifact_lookup_skips_sender_runs_and_unrelated_workflows(self):
        day = date(2026, 12, 11)
        name = reports.artifact_name("coimbatore-runo", day)
        source = {"head_branch": "main", "conclusion": "success",
                  "path": ".github/workflows/runo-coimbatore-whatsapp.yml"}
        responses = [
            {"workflow_runs": [{**source, "id": 3, "path": "other"}, {**source, "id": 2}, {**source, "id": 1}]},
            {"artifacts": []},
            {"artifacts": [{"id": 10, "name": name, "expired": False,
                            "created_at": "2026-12-11T23:10:00Z", "size_in_bytes": 50}]},
            b"the verified artifact",
        ]
        with patch("github_scorecard.request", side_effect=responses) as request:
            self.assertEqual(reports.fetch("coimbatore-runo", day, "fake"), (responses[-1], 1))
        self.assertEqual([x.args[0] for x in request.call_args_list[1:]],
                         ["/actions/runs/2/artifacts", "/actions/runs/1/artifacts", "/actions/artifacts/10/zip"])
