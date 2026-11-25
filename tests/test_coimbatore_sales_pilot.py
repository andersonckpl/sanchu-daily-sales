from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PIL import Image

import coimbatore_sales_pilot as pilot
from daily_sales_dashboard import day_score
import daily_sales_rules as rules


class CoimbatoreSalesPilotTests(unittest.TestCase):
    def test_zero_value_tracking_lines_allow_scorecard_to_render(self):
        report_day = date(2026, 11, 24)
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
            (report_day, 'R'): [{'Customer Code': 'REGULAR', 'Sold Qty': 1, 'Item Amt BeforeGST': 100}],
            (report_day, 'V'): [{'Customer Code': '15N51563', 'Sold Qty': 1, 'Item Amt BeforeGST': 50}],
        }
        regular, excluded = pilot.split(hospital, retail, report_day, report_day)
        with TemporaryDirectory() as folder:
            root = Path(folder)
            master = root / 'service_master.csv'
            master.write_text('Service name,PowerBI plan,PowerBI subcategory,Count as service walk-in\n'
                              'Consultation,Services,Consultation,1\n'
                              'Prescription Rx,Treatment,Prescription,0\n', encoding='utf-8')
            output = root / 'scorecard.png'
            pilot.render(output, report_day, regular, excluded, master)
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
