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

    def test_arun_receives_the_encrypted_full_workbook_once(self):
        import runo_green_api as runo

        now = datetime.combine(date(2026, 12, 25), time(6, 40), reports.IST)
        day = date(2026, 12, 24)
        sent = []

        def green(url, arguments=()):
            if "getStateInstance" in url:
                return {"stateInstance": "authorized"}
            sent.append(Path(arguments[3].split("@", 1)[1].split(";")[0]).read_bytes())
            return {"idMessage": "accepted"}

        with TemporaryDirectory() as folder, patch.dict(
            os.environ, {"SANCHU_CLOUD_MASTER_KEY": Fernet.generate_key().decode(), "RUNO_CHECK_ONLY": "false"}
        ):
            root = Path(folder)
            (root / reports.file_names("madurai-runo", day)[0]).write_bytes(b"full workbook")
            reports.pack("madurai-runo", day, root, root / "prepared.fernet")
            package = io.BytesIO()
            with ZipFile(package, "w") as archive:
                archive.write(root / "prepared.fernet", "prepared.fernet")
            with patch.object(runo, "india_now", return_value=now), patch.object(runo, "pilot_verified", return_value=True), \
                 patch.object(runo, "wait_for_send"), patch.object(runo, "recipients", return_value=["a", "arun"]), \
                 patch.object(runo, "setting", side_effect=lambda name, _: "arun" if "ARUN" in name else "x"), \
                 patch.object(runo, "endpoint", return_value="https://example.invalid"), \
                 patch.object(runo, "green_request", side_effect=green), \
                 patch.object(runo, "fetch", return_value=(package.getvalue(), 7)) as find, \
                 patch.object(runo, "create_tag", side_effect=[True, False]):
                runo.main()
                runo.main()
        find.assert_called_with("madurai-runo", day, "x")
        self.assertEqual(sent, [b"full workbook"])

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

    def test_scheduled_coimbatore_sales_uses_valid_bundle_after_10_without_bypassing_claim(self):
        delivery_day = date(2026, 12, 17)
        day = date(2026, 12, 16)
        now = datetime.combine(delivery_day, time(10, 23), reports.IST)
        report = "coimbatore-sales"
        env = {"GITHUB_EVENT_NAME": "schedule", "GH_TOKEN": "fake",
               "SANCHU_CLOUD_MASTER_KEY": Fernet.generate_key().decode()}
        with TemporaryDirectory() as folder, patch.dict(os.environ, env, clear=True):
            root = Path(folder)
            (root / reports.file_names(report, day)[0]).write_bytes(b"fixture image")
            reports.pack(report, day, root, root / "prepared.fernet")
            download = io.BytesIO()
            with ZipFile(download, "w") as package:
                package.write(root / "prepared.fernet", "prepared.fernet")
            with patch.object(reports, "india_now", return_value=now), \
                 patch("coimbatore_sales_pilot.datetime") as pilot_clock, \
                 patch.object(reports, "fetch", return_value=(download.getvalue(), 12)) as find, \
                 patch("green_api_daily_sales.setting", side_effect=[
                     "911234567890", "1", "fake", "fake", "a" * 40,
                 ]), patch("green_api_daily_sales.endpoint", return_value="https://example.invalid"), \
                 patch("green_api_daily_sales.green_request", return_value={"stateInstance": "authorized"}) as green, \
                 patch("green_api_daily_sales.create_tag", return_value=False) as claim, \
                 patch("sys.argv", ["prepared_whatsapp.py", "deliver", report]):
                pilot_clock.now.return_value = now
                reports.main()
            find.assert_called_once_with(report, day, "fake")
            claim.assert_called_once()
            self.assertEqual(green.call_count, 1)
            self.assertIn("getStateInstance", green.call_args.args[0])

    def test_prepared_reports_allow_late_delivery_and_refuse_rollover(self):
        day = date(2026, 12, 17)
        late = datetime.combine(day, time(10, 23), reports.IST)
        rollover = datetime.combine(date(2026, 12, 18), time(9, 5), reports.IST)
        with patch.object(reports, "india_now", return_value=late):
            reports.wait_for_send(day, time(9, 5), report="coimbatore-sales")
            reports.wait_for_send(day, time(5, 13), report="coimbatore-runo")
            reports.wait_for_send(day, time(5, 41), report="no-show")
        with patch.object(reports, "india_now", return_value=rollover):
            with self.assertRaisesRegex(ValueError, "delivery date changed"):
                reports.wait_for_send(day, time(9, 5), report="coimbatore-sales")
            with self.assertRaisesRegex(ValueError, "delivery date changed"):
                reports.wait_for_send(day, time(5, 13), report="coimbatore-runo")
            with patch("sys.argv", ["prepared_whatsapp.py", "deliver", "coimbatore-sales"]), \
                 patch.object(reports, "fetch") as find:
                reports.main()
                find.assert_not_called()

    def test_coimbatore_workflow_does_not_apply_the_shared_morning_command_wrapper(self):
        workflow = (Path(__file__).resolve().parents[1] /
                    ".github/workflows/coimbatore-sales-pilot.yml").read_text()
        self.assertIn("python coimbatore_sales_pilot.py prepare", workflow)
        self.assertIn('python prepared_whatsapp.py "$OPERATION" coimbatore-sales', workflow)
        self.assertNotIn("cloud_delivery_policy.py", workflow)
