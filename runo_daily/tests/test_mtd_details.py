from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from openpyxl import load_workbook

from runo_daily import analysis_engine, cloud_build, coimbatore_report
from runo_daily.api_check import CheckError, IST


class MonthDetailsTests(unittest.TestCase):
    def test_scope_cutoff_and_missing_day_in_both_workbooks(self):
        day = date(2026, 12, 3)
        first = day.replace(day=1)

        def call(identity, date_, name, kind):
            return {'id': identity, 'start': int(datetime.combine(
                date_, datetime.min.time(), IST).timestamp()), 'type': kind,
                'tag': 'unanswered' if kind == 'missed' else 'answered',
                'duration': 0 if kind == 'missed' else 10, 'caller': name,
                'name': name, 'line_phone': '9000000000', 'customer': '9000000001',
                'selected': name in cloud_build.NAMES}

        old = [call('a', first, 'Sanchu Madurai Petstore', 'missed'),
               call('b', first, 'Sanchu Coimbatore Petstore', 'incoming'),
               call('c', first, 'Sanchu Madurai', 'outgoing')]
        current = [call('d', day, 'Sanchu Madurai', 'incoming'),
                   call('e', day, 'Sanchu Coimbatore', 'missed'),
                   call('f', day, 'Sanchu Coimbatore', 'outgoing')]

        def fetch_history(requested, authors, fetch, include_phones):
            if requested == first:
                return old
            raise CheckError('unavailable')

        def verify(path, expected):
            wb = load_workbook(path, read_only=True, data_only=True)
            try:
                self.assertEqual(wb.sheetnames, analysis_engine.DAILY_TABS + [analysis_engine.MTD_TAB])
                sheet = wb[analysis_engine.MTD_TAB]
                self.assertIn('2026-12-02', sheet['A2'].value)
                self.assertEqual([row[0] for row in list(sheet.values)[3:]], expected)
            finally:
                wb.close()

        with TemporaryDirectory() as folder, patch.object(cloud_build, 'fetch_rows', side_effect=fetch_history):
            root = Path(folder)
            madurai = cloud_build.month_inbound(day, current, {}, None, cloud_build.NAMES)
            cloud_build.build(day, current, root, mtd=madurai)
            verify(root / f'Daily Runo Analysis {day}.xlsx', ['a', 'd'])
            coimbatore = cloud_build.month_inbound(day, current, {}, None, coimbatore_report.LINE_NAMES)
            path = root / 'coimbatore.xlsx'
            coimbatore_report.build(day, current, path, mtd=coimbatore)
            coimbatore_report.verify_workbook(path, day)
            verify(path, ['b', 'e'])
