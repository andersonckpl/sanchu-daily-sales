"""Regression checks for report recovery without touching external systems."""
from datetime import date
from hashlib import sha256
from io import BytesIO
import json
import os
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

from PIL import Image

import github_scorecard as scorecard
import gofrugal_download as gofrugal


class GoFrugalRetryTests(unittest.TestCase):
    def test_report_load_retry_reuses_the_login(self):
        tab = Mock()
        context = object()
        report = object()

        def find_login(_context):
            return "login-form" if tab.goto.call_count == 1 and not login.called else None

        with patch.object(gofrugal, "automatic_login") as login, \
             patch.object(gofrugal, "login_frame", side_effect=find_login), \
             patch.object(gofrugal, "report_frame", return_value=None), \
             patch.object(gofrugal.time, "monotonic", side_effect=range(0, 4000, 5)), \
             patch.object(gofrugal, "open_report_from_home", return_value=report) as fallback:
            self.assertIs(gofrugal.open_report(context, tab, False), report)
            login.assert_called_once_with("login-form")
            fallback.assert_called_once_with(context, tab)
        self.assertEqual(tab.goto.call_count, 2)

    def test_bad_login_stops_without_retrying_credentials(self):
        tab = Mock()
        with patch.object(gofrugal, "automatic_login") as login, \
             patch.object(gofrugal, "login_frame", return_value="login-form"), \
             patch.object(gofrugal, "report_frame", return_value=None), \
             patch.object(gofrugal, "pump"), \
             patch.object(gofrugal.time, "monotonic", side_effect=range(0, 4000, 5)), \
             patch.object(gofrugal, "open_report_from_home") as fallback:
            with self.assertRaisesRegex(gofrugal.StopRun, "did not leave the login screen"):
                gofrugal.open_report(object(), tab, False)
            login.assert_called_once()
            fallback.assert_not_called()

    def test_home_search_opens_report_by_number_and_validates_filters(self):
        tab = Mock()
        context = object()
        search = tab.get_by_role.return_value.get_by_role.return_value
        search.first.is_visible.return_value = True
        field, option, report = Mock(), Mock(), object()
        with patch.object(gofrugal, "one", side_effect=(field, option)), \
             patch.object(gofrugal, "report_frame", side_effect=(None, report)):
            self.assertIs(gofrugal.open_report_from_home(context, tab), report)
        tab.goto.assert_called_once_with(gofrugal.PORTAL_URL, wait_until="domcontentloaded", timeout=45000)
        field.fill.assert_called_once_with("3123", timeout=10000)
        option.click.assert_called_once_with(timeout=15000)

    def test_home_search_wait_is_bounded_if_filters_do_not_load(self):
        tab = Mock()
        tab.get_by_role.return_value.get_by_role.return_value.first.is_visible.return_value = True
        with patch.object(gofrugal, "one", return_value=Mock()), \
             patch.object(gofrugal, "report_frame", return_value=None), \
             patch.object(gofrugal.time, "monotonic", side_effect=range(0, 4000, 5)):
            with self.assertRaisesRegex(gofrugal.StopRun, "filters did not load"):
                gofrugal.open_report_from_home(object(), tab)
        self.assertEqual(tab.goto.call_count, 1)


class ScorecardRetryTests(unittest.TestCase):
    today = date(2026, 11, 24)

    def bundle(self, digest=None):
        png = BytesIO()
        Image.new("RGB", (2, 2)).save(png, format="PNG")
        image = png.getvalue()
        manifest = {"report_date": "2026-11-23", "status": "passed",
                    "ready_for_delivery": True, "issue_count": 0,
                    "message_sent": False, "image_size": [2, 2],
                    "image_bytes": len(image),
                    "image_sha256": digest or sha256(image).hexdigest()}
        zip_output = BytesIO()
        with ZipFile(zip_output, "w") as out:
            out.writestr("Daily Sales Madurai 2026-11-23.png", image)
            out.writestr("cloud-prepare-result.json", json.dumps(manifest))
        return zip_output.getvalue(), image

    def request(self, payload):
        run = {"id": 15, "head_branch": "refs/heads/main", "event": "workflow_dispatch",
               "created_at": "2026-11-24T05:47:25Z",
               "path": ".github/workflows/" + scorecard.WORKFLOW + "@refs/heads/main", "conclusion": "success",
               "workflow_id": scorecard.WORKFLOW_ID}
        artifacts = [
            {"id": 100, "name": "cloud-sales-scorecard", "size_in_bytes": 628,
             "expired": False, "created_at": "2026-11-24T05:51:18Z"},
            {"id": 101, "name": "cloud-sales-scorecard", "size_in_bytes": len(payload),
             "expired": False, "created_at": "2026-11-24T07:11:06Z"},
        ]
        def fake_request(path, token, binary=False):
            if "/workflows/" in path:
                self.assertNotIn("branch=", path)
                return {"workflow_runs": [dict(run, id=16, head_branch="preview"), run]}
            if path == "/actions/runs/15":
                return run
            if path == "/actions/runs/15/artifacts":
                return {"artifacts": artifacts}
            self.assertEqual(path, "/actions/artifacts/101/zip")
            self.assertTrue(binary)
            return payload
        return fake_request

    def test_successful_rerun_uses_new_artifact_alongside_failed_one(self):
        payload, expected = self.bundle()
        with patch.object(scorecard, "request", side_effect=self.request(payload)):
            image, _, provenance = scorecard.download(self.today, "local-test")
        self.assertEqual(image, expected)
        self.assertEqual(provenance, {"github_run_id": 15, "github_artifact_id": 101})

    def test_newest_run_without_an_image_falls_back_to_earlier_same_day_run(self):
        payload, expected = self.bundle()
        request = self.request(payload)

        def with_empty_backup(path, token, binary=False):
            if '/workflows/' in path:
                result = request(path, token, binary)
                result["workflow_runs"].append(dict(result["workflow_runs"][-1], id=17))
                return result
            if path == "/actions/runs/17/artifacts":
                return {"artifacts": []}
            return request(path, token, binary)

        with patch.object(scorecard, "request", side_effect=with_empty_backup):
            image, _, provenance = scorecard.download(self.today, "local-test")
        self.assertEqual(image, expected)
        self.assertEqual(provenance["github_run_id"], 15)

    def test_explicit_source_run_still_uses_validated_bundle(self):
        payload, expected = self.bundle()
        with patch.dict(os.environ, {"SCORECARD_SOURCE_RUN": "15"}), \
             patch.object(scorecard, "request", side_effect=self.request(payload)) as request:
            image, _, _ = scorecard.download(self.today, "local-test")
        self.assertEqual(image, expected)
        self.assertEqual(request.call_args_list[0].args[0], "/actions/runs/15")

    def test_newest_artifact_still_requires_a_valid_checksum(self):
        payload, _ = self.bundle(digest="invalid")
        with patch.object(scorecard, "request", side_effect=self.request(payload)):
            with self.assertRaisesRegex(ValueError, "checksum"):
                scorecard.download(self.today, "local-test")


class GreenAPIRecoveryTests(unittest.TestCase):
    def test_health_check_retries_transient_failures_and_upload_does_not(self):
        import green_api_daily_sales as green

        bad = Mock(returncode=22, stdout=b"\n503")
        good = Mock(returncode=0, stdout=b'{"stateInstance":"authorized"}\n200')
        with patch.object(green.subprocess, "run", side_effect=(bad, good)) as curl, patch.object(green, "sleep"):
            self.assertEqual(green.green_request("https://example.invalid/getStateInstance/key")["stateInstance"], "authorized")
            self.assertEqual(curl.call_count, 2)
        with patch.object(green.subprocess, "run", return_value=bad) as curl:
            with self.assertRaisesRegex(green.DeliveryHold, "HTTP 503"):
                green.green_request("https://example.invalid/upload/key", ["--form", "file=sample"])
            curl.assert_called_once()


    def test_failed_coimbatore_sales_upload_does_not_block_review(self):
        from datetime import datetime
        from pathlib import Path
        from tempfile import TemporaryDirectory

        import coimbatore_daily_reports as reports
        from cloud_delivery_policy import IST
        from green_api_daily_sales import DeliveryHold

        today = datetime(2026, 12, 17, 11, tzinfo=IST)
        report_day = date(2026, 12, 16)
        with TemporaryDirectory() as tmp, patch.object(reports, "india_now", return_value=today), \
             patch.object(reports, "outstanding", return_value=["sales", "review"]), \
             patch.object(reports, "wait_for_send"), \
             patch("green_api_daily_sales.setting", side_effect=lambda name, pattern: name), \
             patch("green_api_daily_sales.endpoint", return_value="https://example.invalid"), \
             patch("green_api_daily_sales.create_tag", return_value=True) as claim, \
             patch("green_api_daily_sales.green_request", side_effect=[
                 {"stateInstance": "authorized"}, DeliveryHold("uncertain upload"), {"idMessage": "review"}
             ]) as api:
            folder = Path(tmp)
            for name in ("sales", "review"):
                Image.new("RGB", (1, 1)).save(reports.image_path(folder, name, report_day))
            with self.assertRaisesRegex(ValueError, "need review: sales"):
                reports.send_reports(folder, today.date())
            self.assertEqual(api.call_count, 3)
            self.assertEqual([call.args[2] for call in claim.call_args_list],
                             [reports.attempt_tag(name, report_day) for name in ("sales", "review")])


if __name__ == "__main__":
    unittest.main()

