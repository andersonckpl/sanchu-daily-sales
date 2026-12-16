from decimal import Decimal
from datetime import date, datetime, time, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PIL import Image

import coimbatore_sales_pilot as pilot
from daily_sales_dashboard import coverage_days, day_score
from daily_sales_image import render
import daily_sales_rules as rules


class CoimbatoreSalesPilotTests(unittest.TestCase):
    def test_delivery_window_allows_late_same_day_within_ten_day_pilot(self):
        self.assertEqual((pilot.END - pilot.START).days + 1, 10)
        self.assertFalse(pilot.authorized(datetime.combine(pilot.START - timedelta(days=1), time(9, 5), pilot.IST)))
        self.assertFalse(pilot.authorized(datetime.combine(pilot.START, time(9, 4), pilot.IST)))
        self.assertTrue(pilot.authorized(datetime.combine(pilot.START, time(9, 5), pilot.IST)))
        self.assertTrue(pilot.authorized(datetime.combine(pilot.END, time(9, 59), pilot.IST)))
        self.assertTrue(pilot.authorized(datetime.combine(pilot.END, time(10), pilot.IST)))
        self.assertTrue(pilot.authorized(datetime.combine(pilot.END, time(23, 59, 59), pilot.IST)))
        self.assertFalse(pilot.authorized(datetime.combine(pilot.END + timedelta(days=1), time.min, pilot.IST)))
        self.assertFalse(pilot.authorized(datetime.combine(pilot.END + timedelta(days=1), time(9, 5), pilot.IST)))

    def test_zero_value_tracking_lines_allow_scorecard_to_render(self):
        report_day = date(2026, 12, 7)
        clinic = 'Sanchu Animal Hospital - Coimbatore (Division of CKR Retail Pvt Ltd)'
        common = {
            'Performed/Carted Clinic': clinic, 'Primary Phone': '', 'Qty': 1,
            'Plan Category': 'Treatment', 'Plan SubCategory': 'Consultation',
        }
        hospital = {
            (report_day, 'A'): [dict(common, **{'Services and Goods': 'Consultation', 'Client ID': '1',
                                               'Patient': 'Spot', 'Net Sales': 500, 'Net Return': 100})],
            (report_day, 'B'): [dict(common, **{'Services and Goods': 'Prescription Rx', 'Client ID': '2',
                                               'Patient': 'Socks', 'Net Sales': 0, 'Net Return': 0})],
            (report_day, 'C'): [dict(common, **{'Services and Goods': 'Home visiting charge', 'Client ID': '3',
                                               'Patient': 'Max', 'Net Sales': 250, 'Net Return': 0})],
        }
        retail = {
            (report_day, 'R'): [{'Customer Code': 'REGULAR', 'ItemCode': 'FOOD', 'Sold Qty': 1, 'Item Amt BeforeGST': 100}],
            (report_day, 'V'): [{'PO No': 'CBE-VoW', 'Sold Qty': 1, 'Item Amt BeforeGST': 50}],
        }
        regular, excluded = pilot.split(hospital, retail, report_day, report_day)
        with TemporaryDirectory() as folder:
            root = Path(folder)
            master = root / 'service_master.csv'
            master.write_text('Service name,PowerBI plan,PowerBI subcategory,Count as service walk-in\n'
                              'Consultation,Services,Consultation,1\n'
                              'Prescription Rx,Treatment,Prescription,0\n', encoding='utf-8')
            (root / 'item_master.csv').write_text('Item Code,Generic,KOM,Generic Category\nFOOD,Food,Food,Food\n',
                                                  encoding='utf-8')
            output = root / 'scorecard.png'
            coverage = coverage_days(date(2026, 11, 1), report_day)
            data = pilot.build_scorecard(report_day, regular, excluded, coverage, [], root,
                                         retail_returns=[(report_day, report_day, 'R', Decimal('20'))])
            self.assertEqual(data['gofrugal_returns_deducted'], 20)
            self.assertEqual(data['mtd']['revenue'], 480)
            self.assertEqual(data['targets']['current_monthly'], 2800000)
            self.assertEqual(data['targets']['previous_monthly'], 3000000)
            self.assertEqual(data['unit_label'], 'COIMBATORE')
            self.assertEqual(data['issues'], [])
            render(data, output)
            with Image.open(output) as image:
                self.assertEqual(image.format, 'PNG')
                image.verify()
        score = day_score(regular)
        self.assertEqual(score['revenue'], 500)
        self.assertEqual(score['hospital_abv'], 400)
        self.assertEqual(score['walkins'], 2)
        self.assertEqual(score['hospital_abv_pet_days'], 1)
        self.assertEqual(score['pet_store_bills'], 1)
        self.assertEqual(rules.total(excluded), 300)

    def test_po_tag_controls_exclusion_and_same_day_phones_only_flag_bills(self):
        report_day = date(2026, 12, 8)
        next_day = report_day + timedelta(days=1)
        hospital_line = {
            'Performed/Carted Clinic': 'Sanchu Animal Hospital - Coimbatore (Division of CKR Retail Pvt Ltd)',
            'Primary Phone': '+91 98765-43210', 'Services and Goods': 'Consultation VOW',
            'Qty': 1, 'Plan Category': 'Treatment', 'Plan SubCategory': 'Consultation',
            'Client ID': '1', 'Patient': 'Spot', 'Net Sales': 100, 'Net Return': 0,
        }
        retail_line = {'Phone1': '09876543210', 'Sold Qty': 1, 'Item Amt BeforeGST': 20, 'PO No': ''}
        hospital = {(report_day, 'H'): [hospital_line]}
        retail = {
            (report_day, 'TAGGED'): [retail_line, dict(retail_line, **{'PO No': 'CBE-vow-1'})],
            (report_day, 'MISSED'): [retail_line, retail_line],
            (report_day, 'OLD-CODE'): [dict(retail_line, **{'Phone1': '', 'Customer Code': '15N51563'})],
            (next_day, 'NEXT-DAY'): [retail_line],
        }
        regular, excluded = pilot.split(hospital, retail, report_day, next_day)
        self.assertEqual([row['bill'] for row in excluded], ['H', 'TAGGED', 'TAGGED'])
        self.assertEqual([row['bill'] for row in regular if row['vow_violation']], ['MISSED', 'MISSED'])
        self.assertEqual(rules.vow_violation_bill_count(regular), 1)
        self.assertEqual(rules.total(regular), 80)
