from datetime import date, datetime, time, timedelta
from io import BytesIO
import os
from zipfile import ZipFile
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from cryptography.fernet import Fernet, InvalidToken
from PIL import Image

import coimbatore_daily_reports as reports
from cloud_delivery_policy import IST


def sealed(report, day, image):
    with TemporaryDirectory() as tmp:
        path = reports.image_path(Path(tmp), report, day)
        path.write_bytes(image)
        reports.seal_images(Path(tmp), day)
        return path.name + ".fernet", path.with_name(path.name + ".fernet").read_bytes()


class CoimbatoreDailyReportsTests(TestCase):
    def setUp(self):
        key = patch.dict(os.environ, {"SANCHU_CLOUD_MASTER_KEY": Fernet.generate_key().decode()})
        key.start()
        self.addCleanup(key.stop)

    def test_saved_image_is_encrypted_and_needs_the_same_report_day_and_key(self):
        day = date(2026, 12, 21)
        name, body = sealed("sales", day, b"image bytes")
        self.assertNotIn(b"image bytes", body)
        data = BytesIO()
        with ZipFile(data, "w") as archive:
            archive.writestr(name, body)
            archive.writestr(name.replace("2026-12-21", "2026-12-20"), body)
        with ZipFile(data) as archive:
            self.assertEqual(reports.open_image(archive, "sales", day), b"image bytes")
            self.assertIsNone(reports.open_image(archive, "review", day))
            with self.assertRaises(InvalidToken):
                reports.open_image(archive, "sales", date(2026, 12, 20))

    def test_public_workflow_uploads_only_encrypted_images(self):
        folder = Path(__file__).resolve().parents[1] / ".github/workflows"
        workflow = (folder / "coimbatore-daily-reports.yml").read_text()
        self.assertIn("path: ${{ runner.temp }}/coimbatore-reports/*.png.fernet\n", workflow)
        self.assertNotIn("*.png\n", workflow)

    def test_preload_uses_only_todays_production_images(self):
        self.assertEqual(reports.SEND_TIME, time(9))
        today = date(2026, 12, 22)
        day = today - timedelta(days=1)
        run = dict(id=42, head_branch="main", event="workflow_dispatch", conclusion="success",
                   path=".github/workflows/coimbatore-daily-reports.yml", created_at="2026-12-22T01:45:00Z")
        image = BytesIO()
        Image.new("RGB", (8, 8)).save(image, format="PNG")
        data = BytesIO()
        with ZipFile(data, "w") as archive:
            for report in reports.REPORTS:
                archive.writestr(*sealed(report, day, image.getvalue()))

        def request(path, token, binary=False):
            if "/workflows/" in path:
                return {"workflow_runs": [dict(run, id=43, head_branch="test"),
                                          dict(run, id=44, created_at="2026-12-21T01:00:00Z"), run]}
            if path == "/actions/runs/42/artifacts":
                return {"artifacts": [dict(expired=False, name=f"coimbatore-daily-images-{today}", id=29)]}
            self.assertEqual(path, "/actions/artifacts/29/zip")
            self.assertTrue(binary)
            return data.getvalue()

        with TemporaryDirectory() as tmp, patch.dict(os.environ, {"RUNNER_TEMP": tmp}), \
                patch("github_scorecard.request", side_effect=request):
            self.assertEqual(reports.restore_images(today, "test", list(reports.REPORTS)), set(reports.REPORTS))
            for report in reports.REPORTS:
                path = reports.image_path(Path(tmp) / "coimbatore-reports", report, day)
                self.assertEqual(path.read_bytes(), image.getvalue())

    def test_review_job_recovers_independently_of_saved_sales(self):
        today = date(2026, 12, 22)
        with patch.dict(os.environ, {"COIMBATORE_REPORT": "review"}), \
                patch.object(reports, "outstanding", return_value=["sales", "review"]):
            self.assertEqual(reports.pending_reports(today - timedelta(days=1), "test"), ["review"])
        with patch.dict(os.environ, {"COIMBATORE_REPORT": "sales"}), \
                patch.object(reports, "outstanding", return_value=["review"]):
            self.assertEqual(reports.pending_reports(today - timedelta(days=1), "test"), [])

    def test_saved_sales_survives_missing_review(self):
        today = date(2026, 12, 22)
        day = today - timedelta(days=1)
        run = dict(id=42, head_branch="main", event="schedule", conclusion="success",
                   path=".github/workflows/coimbatore-daily-reports.yml", created_at="2026-12-22T01:45:00Z")
        artifact = dict(expired=False, name=f"coimbatore-daily-images-{today}", id=29)
        image, data = BytesIO(), BytesIO()
        Image.new("RGB", (8, 8)).save(image, format="PNG")
        with ZipFile(data, "w") as archive:
            archive.writestr(*sealed("sales", day, image.getvalue()))
        responses = [{"workflow_runs": [run]}, {"artifacts": [artifact]}, data.getvalue()]
        with TemporaryDirectory() as tmp, patch.dict(os.environ, {"RUNNER_TEMP": tmp}), \
                patch("github_scorecard.request", side_effect=responses):
            self.assertEqual(reports.restore_images(today, "test", ["sales", "review"]), {"sales"})
            path = reports.image_path(Path(tmp) / "coimbatore-reports", "sales", day)
            self.assertEqual(path.read_bytes(), image.getvalue())

    def test_review_renders_multiple_doctor_panels_from_unit_data(self):
        day = date(2026, 12, 15)
        doctors = [
            dict(source="Vetbuddy", date=day, bill=f"V{i}", name="Consultation", qty=1,
                 revenue=500, sales=500, returns=0, patient_id=str(i), category="Clinical",
                 subcategory="Consultation", doctor=f"Dr Example{i} P00{i}", role="Doctor",
                 raw_doctor=f"Dr Example{i}")
            for i in range(1, 7)
        ]
        groomers = [
            dict(doctors[0], bill=f"G{i}", name="Combo", category="Saloon",
                 subcategory="", role="Staff", doctor=f"Groomer {i}", raw_doctor=f"Groomer {i}",
                 patient_id=f"grooming-{i}")
            for i in range(1, 7)
        ]
        with TemporaryDirectory() as tmp, patch(
            "daily_review_retail.verified_doctor_bills", return_value={(day, "retail"): []}
        ) as verified:
            folder = Path(tmp)
            reports.render_review(doctors + groomers, {"hospital_phones": {}, "Vetbuddy": set(),
                                  "GoFrugal": {}}, [], folder, day, folder)
            with Image.open(reports.image_path(folder, "review", day)) as image:
                image.verify()
            verified.assert_called_once_with(day.replace(day=1), day, 420, outlet="Sanchu Coimbatore")

    def test_sends_both_images_to_runo_chat_once_each(self):
        today = datetime(2026, 12, 16, 11, 0, tzinfo=IST)
        day = date(2026, 12, 15)
        with TemporaryDirectory() as tmp, patch.object(reports, "india_now", return_value=today), \
             patch.object(reports, "outstanding", return_value=list(reports.REPORTS)), \
             patch.object(reports, "wait_for_send"), \
             patch("green_api_daily_sales.setting", side_effect=lambda key, _: key) as setting, \
             patch("green_api_daily_sales.endpoint", return_value="https://example.invalid"), \
             patch("green_api_daily_sales.create_tag", return_value=True) as claim, \
             patch("green_api_daily_sales.green_request", side_effect=[
                 {"stateInstance": "authorized"}, {"idMessage": "first"}, {"idMessage": "second"}
             ]) as green:
            folder = Path(tmp)
            for report in reports.REPORTS:
                Image.new("RGB", (1, 1)).save(reports.image_path(folder, report, day))
            reports.send_reports(folder, today.date())
            self.assertEqual([call.args[2] for call in claim.call_args_list],
                             [reports.attempt_tag(report, day) for report in reports.REPORTS])
            self.assertEqual(green.call_count, 3)
            for request in green.call_args_list[1:]:
                self.assertIn("chatId=GREEN_API_RUNO_COIMBATORE_NUMBER@c.us", request.args[1])
            self.assertNotIn("GREEN_API_TEST_NUMBER", [call.args[0] for call in setting.call_args_list])
