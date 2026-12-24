import csv
from datetime import date, datetime
import io
import json
from pathlib import Path
from shutil import copy
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from openpyxl import load_workbook

from runo_daily import cloud_build, coimbatore_report
from runo_daily.api_check import IST
from runo_daily.mac_download import validate
from runo_daily.public_copy import MASK, Masker, mask_csv, mask_workbook, phone_like

CUSTOMERS = ('9000000123', '9000000456')
LINES = ('9000000001', '9000000002')
IDS = ('639000000123aa', 'call-9000000456', 'call-callback')
DAY = date(2026, 12, 23)
REFERENCE = Path(cloud_build.__file__).with_name('reference_2026-11-13.json')


def records(site):
    start = int(datetime(2026, 12, 23, 10, tzinfo=IST).timestamp())
    common = {'selected': True, 'invalid_duration': False, 'caller': 'user-7781'}
    return [
        dict(common, id=IDS[0], start=start, duration=0, type='missed', tag='unanswered',
             name=site, customer=CUSTOMERS[0], line_phone=LINES[0]),
        dict(common, id=IDS[1], start=start + 60, duration=30, type='incoming', tag='answered',
             name=site + ' Petstore', customer=CUSTOMERS[1], line_phone=LINES[1]),
        dict(common, id=IDS[2], start=start + 120, duration=30, type='outgoing', tag='answered',
             name=site, customer=CUSTOMERS[0], line_phone=LINES[0]),
    ]


def month(rows):
    return ([(r['id'], datetime.fromtimestamp(r['start'], IST).replace(tzinfo=None), r['type'], r['tag'],
              r['duration'], r['caller'], r['name'], r['line_phone'], r['customer'])
             for r in rows if r['type'] != 'outgoing'], [date(2026, 12, 1), date(2026, 12, 2)])


def everything(path):
    """All text in a workbook's files, including shared strings and properties."""
    with ZipFile(path) as archive:
        return b'\n'.join(archive.read(name) for name in archive.namelist()).decode('utf-8', 'replace')


class PublicCopyChecks(unittest.TestCase):
    def assert_private_values_absent(self, text):
        for value in (*CUSTOMERS, *LINES, *IDS, 'user-7781'):
            self.assertNotIn(value, text)

    def test_madurai_upload_is_masked_and_still_accepted_by_the_mac_downloader(self):
        rows = records('Sanchu Madurai')
        with TemporaryDirectory() as folder:
            root = Path(folder)
            copy(REFERENCE, root)
            full = root / 'full'
            with patch.object(cloud_build, 'ROOT', root), patch.object(cloud_build, 'users_map'), \
                 patch.object(cloud_build, 'get'), patch.object(cloud_build, 'fetch_rows', return_value=rows), \
                 patch.object(cloud_build, 'month_inbound', return_value=month(rows)), \
                 patch.dict('os.environ', {'RUNO_API_KEY': 'fake'}), \
                 patch('sys.argv', ['cloud_build.py', '--date', str(DAY), '--full-dir', str(full)]):
                self.assertEqual(cloud_build.main(), 0)
            output = root / 'cloud-output'
            package = io.BytesIO()
            with ZipFile(package, 'w') as archive:
                for path in output.iterdir():
                    archive.write(path, path.name)
            files, meta = validate(package.getvalue(), DAY)
            self.assertTrue(meta['phone_numbers_masked'])
            for name in files:
                text = everything(output / name) if name.endswith('.xlsx') else files[name].decode('utf-8-sig')
                self.assert_private_values_absent(text)
                self.assertIn(MASK, text)
            self.assert_private_values_absent((output / 'Runo_Cloud_Result.json').read_text())
            workbook = f'Daily Runo Analysis {DAY}.xlsx'
            self.assertIn(CUSTOMERS[0], everything(full / workbook))
            original, public = (load_workbook(place / workbook) for place in (full, output))
            for sheet in ('Summary', 'Missed by Hour'):
                self.assertEqual(list(original[sheet].values), list(public[sheet].values))

    def test_failed_madurai_mask_uploads_no_report(self):
        rows = records('Sanchu Madurai')
        with TemporaryDirectory() as folder:
            root = Path(folder)
            copy(REFERENCE, root)
            with patch.object(cloud_build, 'ROOT', root), patch.object(cloud_build, 'users_map'), \
                 patch.object(cloud_build, 'get'), patch.object(cloud_build, 'fetch_rows', return_value=rows), \
                 patch.object(cloud_build, 'month_inbound', return_value=month(rows)), \
                 patch.object(cloud_build, 'mask_workbook', side_effect=ValueError) as mask, \
                 patch.dict('os.environ', {'RUNO_API_KEY': 'fake'}), \
                 patch('sys.argv', ['cloud_build.py', '--date', str(DAY)]):
                self.assertEqual(cloud_build.main(), 1)
            mask.assert_called_once()
            self.assertEqual([p.name for p in (root / 'cloud-output').iterdir()], ['Runo_Cloud_Result.json'])
            self.assertEqual(json.loads((root / 'cloud-output/Runo_Cloud_Result.json').read_text())['status'], 'held')

    def test_coimbatore_copy_is_masked_with_totals_and_links_intact(self):
        rows = records('Sanchu Coimbatore')
        with TemporaryDirectory() as folder:
            source, target = Path(folder) / 'full.xlsx', Path(folder) / 'public/full.xlsx'
            coimbatore_report.build(DAY, rows, source, mtd=month(rows))
            mask_workbook(source, target, Masker())
            coimbatore_report.verify_workbook(target, DAY)
            self.assert_private_values_absent(everything(target))
            book = load_workbook(target)
            missed = dict(zip(*list(book['Missed call detail'].values)[:2]))
            evidence = [row[0] for row in book['Inbound and callbacks'].values]
            self.assertIn(missed['First callback Call Id'], evidence)
            self.assertNotEqual(missed['First callback Call Id'], missed['Missed Call Id'])

    def test_unrecognized_phone_column_stops_the_copy(self):
        with TemporaryDirectory() as folder:
            source, target = Path(folder) / 'in.csv', Path(folder) / 'out.csv'
            with source.open('w', newline='') as stream:
                csv.writer(stream).writerows([['Phone', 'Other contact'], [CUSTOMERS[0], '+91 90000 00456']])
            with self.assertRaisesRegex(ValueError, 'phone number remains'):
                mask_csv(source, target, Masker())
            self.assertFalse(target.exists())

    def test_dates_counts_and_masks_are_not_mistaken_for_phones(self):
        for value in (datetime(2026, 12, 23, 10, 5), '2026-12-23 10:05:00', 12.35, 180, MASK, None, True):
            self.assertFalse(phone_like(value))
        for value in (9000000123, '+91 90000-00123', '919000000123'):
            self.assertTrue(phone_like(value))


if __name__ == '__main__':
    unittest.main()
