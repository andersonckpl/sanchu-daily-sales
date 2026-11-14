import csv
from datetime import date
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

from runo_daily.mac_download import already_downloaded, candidates, save, validate
from runo_daily.install_mac_download import job_spec


class MacDownloadChecks(unittest.TestCase):
    def payload(self, day=date(2026, 11, 13), mutate=None):
        xlsx = io.BytesIO()
        names = ['Summary', 'Phone lines', 'Missed by Hour', 'Missed call detail', 'Inbound and callbacks']
        xml = '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheets>'
        xml += ''.join('<sheet name="' + n + '" sheetId="' + str(i) + '"/>' for i, n in enumerate(names, 1))
        xml += '</sheets></workbook>'
        with ZipFile(xlsx, 'w') as archive:
            archive.writestr('xl/workbook.xml', xml)
        csv_text = io.StringIO()
        writer = csv.writer(csv_text)
        writer.writerow(['Call Id', 'Call Start Date (IST)', 'Call Type', 'Call Tag', 'Duration (in Sec)',
                         'Caller ID', 'Caller Name', 'Caller Phone Number', 'Phone'])
        writer.writerow(['sample-id', str(day) + ' 10:00:00', 'incoming', 'answered', '30',
                         'sample-line', 'Sanchu Madurai', '9000000001', '9000000000'])
        files = {'Daily Runo Analysis ' + str(day) + '.xlsx': xlsx.getvalue(),
                 'Runo Calls Madurai ' + str(day) + '.csv': csv_text.getvalue().encode('utf-8-sig')}
        meta = {'status': 'passed', 'report_date': str(day), 'scope': ['Sanchu Madurai', 'Sanchu Madurai Petstore'],
                'message_sent': False, 'metrics': {'selected_call_count': 1},
                'files': {name: {'bytes': len(body), 'sha256': hashlib.sha256(body).hexdigest()}
                          for name, body in files.items()}}
        if mutate:
            mutate(meta)
        result = io.BytesIO()
        with ZipFile(result, 'w') as archive:
            for name, body in files.items():
                archive.writestr(name, body)
            archive.writestr('Runo_Cloud_Result.json', json.dumps(meta))
        return result.getvalue(), files, meta

    def test_date_scope_checksum_and_count_validation(self):
        raw, expected, _ = self.payload()
        self.assertEqual(validate(raw, date(2026, 11, 13))[0], expected)
        with self.assertRaises(ValueError):
            validate(raw, date(2026, 11, 14))
        for mutate in (lambda x: x.update(scope=['Other unit']),
                       lambda x: x['metrics'].update(selected_call_count=2),
                       lambda x: x['files'][next(iter(x['files']))].update(sha256='bad')):
            bad, _, _ = self.payload(mutate=mutate)
            with self.assertRaises(ValueError):
                validate(bad, date(2026, 11, 13))

    def test_modified_file_is_preserved_before_replacement(self):
        day = date(2026, 11, 13)
        _, files, meta = self.payload()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            save(root, day, files, meta, 1)
            self.assertTrue(already_downloaded(root, day))
            name = next(iter(files))
            (root / 'Output' / name).write_bytes(b'local edited version')
            self.assertFalse(already_downloaded(root, day))
            save(root, day, files, meta, 2)
            self.assertTrue(already_downloaded(root, day))
            backups = list((root / 'previous-files').glob('*/*'))
            self.assertTrue(any(p.read_bytes() == b'local edited version' for p in backups))

    def test_only_completed_main_manual_or_scheduled_runs_are_candidates(self):
        good = {'id': 1, 'conclusion': 'success', 'head_branch': 'main', 'event': 'workflow_dispatch',
                'path': '.github/workflows/runo-cloud-build.yml', 'created_at': '2026-11-15T00:00:00Z'}
        runs = [good, dict(good, id=2, event='pull_request'), dict(good, id=3, conclusion='failure'),
                dict(good, id=4, head_branch='different')]
        self.assertEqual(candidates(runs, date(2026, 11, 14)), [good])

    def test_independent_login_schedule_has_no_sales_cutoff(self):
        spec = job_spec(Path('/python'), Path('/runo'), Path('/logs'))
        self.assertEqual(spec['Label'], 'com.sanchu.runocloud.download')
        self.assertTrue(spec['RunAtLoad'])
        self.assertEqual(spec['StartInterval'], 300)
        self.assertEqual(spec['StartCalendarInterval'], {'Hour': 6, 'Minute': 0})
        self.assertFalse(spec['KeepAlive'])
        self.assertNotIn('daily_delivery.py', str(spec))


if __name__ == '__main__':
    unittest.main()
