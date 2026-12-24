"""The held-scorecard explanation names catalogue entries and no customer data."""
from datetime import date
import unittest

from cloud_prepare import issue_lines

DAY = date(2026, 12, 23)


def row(source, category, **values):
    return {'date': DAY, 'source': source, 'category': category, 'item': 'A1', 'name': 'Service',
            'appointment_eligible': True, 'client': 'PRIVATE', 'patient': 'PRIVATE', 'bill': 'PRIVATE', **values}


class IssueLinesTest(unittest.TestCase):
    def test_names_codes_and_services_without_customer_fields(self):
        records = [
            row('GoFrugal', 'Unmapped', item='B2'), row('GoFrugal', 'Unmapped', item='A1'),
            row('GoFrugal', 'Food', item='MAPPED'),
            row('Vetbuddy', 'Other / New plan', name='New service'),
            row('Vetbuddy', 'Other / New plan', name='Add-on', appointment_eligible=False),
            row('GoFrugal', 'Unmapped', item='OLD', date=date(2026, 12, 22)),
        ]
        text = '\n'.join(issue_lines(['2 retail item codes need mapping.'], records, DAY))
        self.assertIn('2 retail item codes need mapping.', text)
        self.assertIn('Unmapped retail item codes: A1, B2', text)
        self.assertIn('Services needing a category: New service', text)
        for hidden in ('PRIVATE', 'MAPPED', 'OLD', 'Add-on'):
            self.assertNotIn(hidden, text)

    def test_ready_scorecard_prints_nothing(self):
        self.assertEqual(issue_lines([], [row('GoFrugal', 'Unmapped')], DAY), [])


if __name__ == '__main__':
    unittest.main()
