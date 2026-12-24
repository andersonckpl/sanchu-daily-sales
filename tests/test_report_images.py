from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest

import daily_review_scorecard as review
import daily_sales_image as sales
import report_design


def scorecard(day='2026-12-22', **changes):
    metrics = dict(revenue=52623.11, hospital_revenue=37413.48, retail_revenue=15209.63, walkins=30,
                   consultations=13.0, grooming=14, pet_store_bills=18, boarding=2, vaccination=5, night=0, daycare=0)
    return {'date': day, 'unit_label': 'COIMBATORE', 'issues': [], 'mtd': {'revenue': 864638.45},
            'daily_comparison': [{'date': when, 'metrics': metrics} for when in (day, '2026-12-21', '2026-12-15')],
            'aligned_current': {'revenue': 864638.45, 'walkins': 621},
            'aligned_previous': {'revenue': 989842.0, 'walkins': 787},
            'targets': {'current_monthly': 1600000.0, 'required_ads': 81706.84}, **changes}


def drawn(function, *args, **kwargs):
    """Every string an image draws."""
    values, original = [], report_design.Sheet.text

    def record(sheet, x, y, value, *rest, **options):
        values.append(value)
        return original(sheet, x, y, value, *rest, **options)

    with TemporaryDirectory() as folder, patch.object(report_design.Sheet, 'text', record):
        function(*args, Path(folder) / 'image.png', **kwargs)
    return values


class DailySalesImageTests(unittest.TestCase):
    def test_shows_figures_without_working_notes(self):
        data = scorecard(issues=['2 retail item codes need mapping.'], gofrugal_vow_violation_bills=3,
                         vetbuddy_vow_review={'bills': 1, 'services': ['Nursing VOW']})
        text = drawn(sales.render, data)
        for value in ('Coimbatore', '₹52,623', '₹8.65 L', '! Behind target pace', '₹39,302', '₹81,707', '−12.6%'):
            self.assertIn(value, text)
        joined = ' '.join(text)
        for word in ('GST', 'mapping', 'VOW', 'Provisional'):
            self.assertNotIn(word, joined)
        notes = sales.image_notes(data)
        self.assertEqual(len(notes), 3)
        self.assertNotIn('Nursing', ' '.join(notes))

    def test_missing_comparisons_and_targets_are_dashes(self):
        data = scorecard(mtd=None, aligned_current=None, aligned_previous=None, targets={})
        for item in data['daily_comparison'][1:]:
            item['metrics'] = None
        self.assertIn('—', drawn(sales.render, data))

    def test_target_status_at_month_end_and_with_net_retail_returns(self):
        for revenue, status in ((1600000, '✓ Target reached'), (1599999, '! Target missed')):
            data = scorecard('2026-12-31', mtd={'revenue': revenue},
                             targets={'current_monthly': 1600000.0, 'required_ads': None})
            data['daily_comparison'][0]['metrics'] = dict(data['daily_comparison'][0]['metrics'], retail_revenue=-6)
            text = drawn(sales.render, data)
            self.assertIn(status, text)
            self.assertIn('−₹6', text)

    def test_indian_money(self):
        self.assertEqual([report_design.inr(v) for v in (0, -0.2, 999, 117891.69, 12345678)],
                         ['₹0', '₹0', '₹999', '₹1,17,892', '₹1,23,45,678'])


class DailyReviewImageTests(unittest.TestCase):
    def test_person_drops_codes_and_job_titles(self):
        for raw, shown in {
            'A0363-Sumit Ghar Hair Stylist': 'Sumit Ghar', 'A0456-Karthikeyan P VA Bather': 'Karthikeyan P',
            'A0593-Kanishka Bath & Haircut': 'Kanishka', 'A0844-Hemasruthi A VA': 'Hemasruthi A',
            'Dr Anjitha S P00116': 'Dr Anjitha S', 'DR UNNIMAYA T P': 'Dr Unnimaya T P', 'Shyam D A': 'Shyam D A',
        }.items():
            self.assertEqual(review.person(raw), shown)

    def test_every_groomer_is_shown_once_with_occasional_ones_listed_briefly(self):
        day = date(2026, 12, 22)
        row = dict(source='Vetbuddy', date=day, qty=1, revenue=500, sales=500, returns=0, subcategory='')
        records = [dict(row, bill='D', name='Consultation', patient_id='d', category='Clinical',
                        doctor='Dr Example P001', raw_doctor='Dr Example', role='Doctor')]
        groomers = {f'A{n:04}': f'A{n:04}-Person {chr(65 + n)} Bather' for n in range(10)}
        for n, (code, name) in enumerate(groomers.items()):
            for visit in range(1 if n == 9 else 5):
                records.append(dict(row, bill=f'{code}-{visit}', name='Combo' if n == 0 else 'Bath', category='Saloon',
                                    patient_id=f'{code}-{visit}', doctor=name, raw_doctor=name, role='Staff'))
        text = drawn(lambda output: review.render(records, day, output, retail={}, unit='Coimbatore',
                                                  roster=({'P001': 'Dr Example'}, groomers, ())))
        for n in range(9):
            self.assertEqual(text.count(f'Person {chr(65 + n)}'), 1)
        self.assertIn('Person J 1/1', text)
        self.assertIn('100.0%', text)
        self.assertIn('5 of 46', text)

    def test_unassigned_invoices_go_to_the_log(self):
        pairs = {'daily': {'unassigned': [0, 1]}, 'mtd': {'unassigned': [0, 4]}}
        self.assertEqual(review.review_notes({'doctor_retail_conversion': pairs}),
                         ['1 clinical invoices yesterday and 4 this month have no single doctor.'])


if __name__ == '__main__':
    unittest.main()
