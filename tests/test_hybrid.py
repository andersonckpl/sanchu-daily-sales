from datetime import date, datetime
import hashlib
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.request import Request
from zipfile import ZipFile
from zoneinfo import ZoneInfo

from PIL import Image
import github_scorecard as cloud
import hybrid_delivery as hybrid
from install_hybrid import hybrid_job_spec

IST = ZoneInfo('Asia/Kolkata')


class HybridTests(unittest.TestCase):
    def delivery(self, moment=datetime(2026, 11, 16, 14, 0, tzinfo=IST), ledger=None):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        d = SimpleNamespace(ROOT=root, LEDGER=root / 'ledger.json', PREPARED=root / 'prepared.json',
                            now=Mock(return_value=moment), delivery_key=lambda day: str(day) + ':recipient',
                            load=Mock(return_value=ledger or {}), recipient=Mock(), send=Mock(),
                            wa=SimpleNamespace(write_json=Mock(), stamp=Mock(return_value='now')))
        return d

    def bundle(self, day=date(2026, 11, 15), mutate=None):
        buffer = io.BytesIO()
        Image.new('RGB', (20, 20), 'white').save(buffer, format='PNG')
        image = buffer.getvalue()
        data = dict(report_date=str(day), status='passed', ready_for_delivery=True, issue_count=0,
                    message_sent=False, image_sha256=hashlib.sha256(image).hexdigest(),
                    image_bytes=len(image), image_size=[20, 20])
        if mutate:
            mutate(data)
        result = io.BytesIO()
        with ZipFile(result, 'w') as archive:
            archive.writestr('Daily Sales Madurai ' + str(day) + '.png', image)
            archive.writestr('cloud-prepare-result.json', json.dumps(data))
        return result.getvalue(), image, data

    def test_gate_at_1010_and_inclusive_end(self):
        for moment, expected in [(datetime(2026, 11, 16, 10, 9, tzinfo=IST), False),
                                  (datetime(2026, 11, 16, 10, 10, tzinfo=IST), True),
                                  (datetime(2026, 11, 20, 23, 59, tzinfo=IST), True),
                                  (datetime(2026, 11, 21, 12, 0, tzinfo=IST), False)]:
            self.assertEqual(hybrid.due(moment), expected)

    @patch.object(cloud, 'download')
    @patch.object(cloud, 'token_from_keychain')
    def test_existing_uncertain_attempt_skips_network_and_send(self, token, download):
        d = self.delivery(ledger={'2026-11-16:recipient': {'status': 'outcome_uncertain'}})
        self.assertIn('ALREADY ATTEMPTED', hybrid.check_and_run(d))
        download.assert_not_called(); token.assert_not_called(); d.send.assert_not_called()

    @patch.object(cloud, 'download')
    def test_before_time_and_after_cutoff_do_nothing(self, download):
        for moment in (datetime(2026, 11, 16, 10, 9, tzinfo=IST), datetime(2026, 11, 21, 12, 0, tzinfo=IST)):
            d = self.delivery(moment)
            self.assertIn('NOT DUE', hybrid.check_and_run(d))
            d.recipient.assert_not_called(); d.send.assert_not_called()
        download.assert_not_called()

    @patch.object(cloud, 'token_from_keychain', return_value='not-a-real-token')
    @patch.object(cloud, 'download', return_value=None)
    def test_missing_artifact_waits_without_preparing_or_sending(self, download, token):
        d = self.delivery()
        self.assertIn('WAITING', hybrid.check_and_run(d))
        d.send.assert_not_called(); d.wa.write_json.assert_not_called()

    @patch.object(cloud, 'token_from_keychain', return_value='not-a-real-token')
    @patch.object(cloud, 'download')
    def test_check_only_does_not_write_or_send_even_with_ready_image(self, download, token):
        _, image, data = self.bundle()
        download.return_value = image, data, {'github_run_id': 1}
        d = self.delivery()
        self.assertIn('CHECK PASSED', hybrid.check_and_run(d, check_only=True))
        self.assertFalse((d.ROOT / 'Output').exists())
        d.send.assert_not_called(); d.wa.write_json.assert_not_called()

    @patch.object(cloud, 'token_from_keychain', return_value='not-a-real-token')
    @patch.object(cloud, 'download')
    def test_afternoon_catchup_uses_only_yesterday_and_original_sender(self, download, token):
        _, image, data = self.bundle()
        download.return_value = image, data, {'github_run_id': 1}
        d = self.delivery()
        self.assertIn('COMPLETED', hybrid.check_and_run(d))
        d.send.assert_called_once_with(date(2026, 11, 15))
        prep = d.wa.write_json.call_args_list[-1].args[1]
        self.assertEqual(prep['delivery_date'], '2026-11-16')
        self.assertEqual(prep['report_date'], '2026-11-15')

    @patch.object(cloud, 'token_from_keychain', return_value='not-a-real-token')
    @patch.object(cloud, 'download')
    def test_midnight_rollover_prevents_send(self, download, token):
        _, image, data = self.bundle()
        download.return_value = image, data, {}
        d = self.delivery()
        d.now.side_effect = [datetime(2026, 11, 16, 23, 59, tzinfo=IST), datetime(2026, 11, 17, 0, 0, tzinfo=IST)]
        with self.assertRaises(RuntimeError):
            hybrid.check_and_run(d)
        d.send.assert_not_called(); d.wa.write_json.assert_not_called()

    def test_checksum_date_and_review_flags_rejected(self):
        good, image, _ = self.bundle()
        self.assertEqual(cloud.validate_bundle(good, date(2026, 11, 15))[0], image)
        with self.assertRaises(ValueError):
            cloud.validate_bundle(good, date(2026, 11, 14))
        for mutate in (lambda x: x.update(image_sha256='bad'), lambda x: x.update(issue_count=1),
                       lambda x: x.update(ready_for_delivery=False)):
            bad, _, _ = self.bundle(mutate=mutate)
            with self.assertRaises(ValueError):
                cloud.validate_bundle(bad, date(2026, 11, 15))

    def test_only_successful_main_manual_or_scheduled_runs_today(self):
        base = dict(id=1, conclusion='success', head_branch='main', event='workflow_dispatch',
                    path='.github/workflows/cloud-image-test.yml', created_at='2026-11-16T04:10:00Z')
        runs = [base, dict(base, id=2, event='pull_request'), dict(base, id=3, created_at='2026-11-15T04:10:00Z')]
        self.assertEqual(cloud.latest_run(runs, date(2026, 11, 16))['id'], 1)

    def test_cross_host_redirect_strips_token_and_rejects_untrusted_hosts(self):
        request = Request(cloud.API + '/actions/artifacts/1/zip', headers={'Authorization': 'Bearer test-secret'})
        handler = cloud.SafeRedirect()
        redirected = handler.redirect_request(request, None, 302, 'Found', {}, 'https://results.blob.core.windows.net/one?sig=test')
        self.assertIsNone(redirected.get_header('Authorization'))
        for target in ('http://api.github.com/path', 'https://attacker.example/file'):
            with self.assertRaises(ValueError):
                handler.redirect_request(request, None, 302, 'Found', {}, target)

    def test_hybrid_replaces_same_label_and_checks_at_login_and_every_five_minutes(self):
        spec = hybrid_job_spec(Path('/runtime/python'), Path('/runtime'), Path('/logs'))
        self.assertEqual(spec['Label'], 'com.sanchu.dailysales.run')
        self.assertTrue(spec['RunAtLoad'])
        self.assertEqual(spec['StartInterval'], 300)
        self.assertFalse(spec['KeepAlive'])
        self.assertEqual(spec['ProgramArguments'][-1], '/runtime/hybrid_delivery.py')
        self.assertTrue(all(x['Hour'] == 10 and x['Minute'] == 10 and x['Day'] <= 20 for x in spec['StartCalendarInterval']))


if __name__ == '__main__':
    unittest.main()
