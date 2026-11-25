from datetime import date, datetime
from decimal import Decimal
from io import BytesIO
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from cloud_delivery_policy import IST
from cloud_prepare import prepare_daily_review
from daily_review_scorecard import summarize
import github_scorecard
import green_api_daily_sales as sender


DAY = date(2026, 11, 24)


def line(bill, person, category, name, sales=0, *, pet='1', role='Staff', returns=0, day=DAY, time=''):
    return dict(source='Vetbuddy', date=day, time=time, bill=bill, doctor=person, raw_doctor=person,
                category=category, role=role, name=name, patient_id=pet, qty=1,
                sales=sales, returns=returns)


class DailyReviewTests(unittest.TestCase):
    def test_doctor_service_scope_and_invoice_level_netting(self):
        first, second = 'Dr Jaianusiya S P00194', 'Dr Santhosh Kumar S P00169'
        rows = [line('shared', first, 'Clinical', 'A', 200, role='Doctor', returns=25),
                line('shared', first, 'Diagnostic', 'B', 50, role='Doctor'),
                line('shared', first, 'Saloon', 'C', 500, role='Doctor'),
                line('shared', second, 'Vaccination', 'D', 75, role='Doctor'),
                line('zero', first, 'Clinical', 'E', 100, role='Doctor', returns=100)]
        doctors, total, *_ = summarize(rows, DAY, DAY)
        self.assertEqual(doctors['P00194'], (1, Decimal(225)))
        self.assertEqual(doctors['P00169'], (1, Decimal(75)))
        self.assertEqual(total, (2, Decimal(150)))

    def test_doctor_visits_merge_only_within_thirty_minutes_of_the_first_bill(self):
        first, second = 'Dr Jaianusiya S P00194', 'Dr Santhosh Kumar S P00169'
        rows = [line('visit-1', first, 'Clinical', 'Consultation', 100, role='Doctor', time='10:00:00'),
                line('lab', first, 'Diagnostic', 'Tests', 100, role='Doctor', time='10:30:00'),
                line('visit-2', first, 'Vaccination', 'Vaccine', 100, role='Doctor', time='10:30:01'),
                line('other-pet', first, 'Clinical', 'Consultation', 100, pet='2', role='Doctor', time='10:02:00'),
                line('other-doctor', second, 'Clinical', 'Consultation', 100, role='Doctor', time='10:02:00'),
                line('next-day', first, 'Clinical', 'Consultation', 100, role='Doctor', time='10:02:00', day=DAY.replace(day=25))]
        doctors, total, *_ = summarize(reversed(rows), DAY, DAY.replace(day=25))
        self.assertEqual(doctors['P00194'], (4, Decimal(125)))
        self.assertEqual(doctors['P00169'], (1, Decimal(100)))
        self.assertEqual(total, (5, Decimal(120)))

    def test_uncertain_pet_or_billing_time_keeps_the_original_invoice(self):
        doctor = 'Dr Jaianusiya S P00194'
        rows = [line('regular', doctor, 'Clinical', 'Consultation', 100, role='Doctor', time='10:05:00'),
                line('two-pets', doctor, 'Diagnostic', 'Test', 100, role='Doctor', time='10:05:00'),
                line('two-pets', doctor, 'Diagnostic', 'Test', 100, pet='2', role='Doctor', time='10:05:00'),
                line('missing-pet', doctor, 'Diagnostic', 'Test', 100, pet='', role='Doctor', time='10:05:00'),
                line('missing-time', doctor, 'Diagnostic', 'Test', 100, role='Doctor'),
                line('invalid-time', doctor, 'Diagnostic', 'Test', 100, role='Doctor', time='malformed'),
                line('zero', doctor, 'Clinical', 'Test', 0, role='Doctor', time='12:00:00')]
        doctors, total, *_ = summarize(rows, DAY, DAY)
        self.assertEqual(doctors['P00194'], (5, Decimal(120)))
        self.assertEqual(total, (5, Decimal(120)))

    def test_grooming_counts_pets_and_deduplicates_shared_visits(self):
        shyam, vivek = 'A0693-Shyam D A', 'A0709-Kollabathina Vivek'
        rows = [line('multi', shyam, 'Saloon', 'Combo', pet='1'),
                line('multi', shyam, 'Saloon', 'Combo', pet='2'),
                line('multi', vivek, 'Saloon', 'Bath', pet='1'),
                line('repeat', shyam, 'Saloon', 'Bath', pet='1'),
                line('promo', shyam, 'Saloon', 'Wednesday Bath Combo', pet='3'),
                line('outside', 'A0752-Rayudu Tejaswi', 'Saloon', 'Bath', pet='4')]
        _, _, groomers, total, unit_visits, _ = summarize(rows, DAY, DAY)
        self.assertEqual(groomers['A0693'], (3, 2))
        self.assertEqual(groomers['A0709'], (1, 1))
        self.assertEqual(list(groomers), ['A0693', 'A0709', 'A0764', 'A0761'])
        self.assertEqual((total, unit_visits), ((3, 2), 4))

    def test_artifact_requires_full_coverage_and_is_report_specific(self):
        with TemporaryDirectory() as folder:
            output = Path(folder) / 'review'
            with self.assertRaisesRegex(ValueError, 'complete Vetbuddy'):
                prepare_daily_review([], {'Vetbuddy': {DAY}}, DAY, output)
            coverage = {DAY.replace(day=n) for n in range(1, DAY.day + 1)}
            prepare_daily_review([], {'Vetbuddy': coverage}, DAY, output)
            archive = BytesIO()
            with ZipFile(archive, 'w') as zipped:
                for path in output.iterdir():
                    zipped.write(path, path.name)
            _, metadata = github_scorecard.validate_bundle(archive.getvalue(), DAY, review=True)
            self.assertEqual(metadata['mtd_start'], '2026-11-01')
            with self.assertRaises(ValueError):
                github_scorecard.validate_bundle(archive.getvalue(), DAY)

    def test_schedule_gate_and_review_delivery_use_the_same_roster_once(self):
        before = datetime(2026, 11, 25, 9, 59, tzinfo=IST)
        due = datetime(2026, 11, 25, 10, tzinfo=IST)
        self.assertFalse(sender.review_allowed(before, True))
        self.assertFalse(sender.review_allowed(due, False))
        self.assertFalse(sender.review_allowed(due.replace(hour=12), True))
        config = dict(GH_TOKEN='test', GITHUB_SHA='a' * 40, GREEN_API_TOKEN='test',
                      GREEN_API_URL='https://api.green-api.com', GREEN_API_MEDIA_URL='https://media.green-api.com',
                      GREEN_API_INSTANCE_ID='1', GREEN_API_RECIPIENT_NUMBER='10000000000',
                      GREEN_API_ADDITIONAL_NUMBERS='10000004392\n20000000000')
        with patch.dict(os.environ, config, clear=True), patch.object(sender, 'pilot_verified', return_value=True), \
             patch.object(sender, 'india_now', return_value=due), \
             patch.object(sender.scorecard, 'download', return_value=(b'dummy', {}, {'github_run_id': 42})) as download, \
             patch.object(sender, 'create_tag', side_effect=[True, False]) as create, \
             patch.object(sender, 'green_request', side_effect=[{'stateInstance': 'authorized'}, {'idMessage': '1'}]) as request:
            sender.main(review=True)
        download.assert_called_once_with(due.date(), 'test', review=True)
        self.assertEqual(create.call_count, 2)
        self.assertTrue(all(call.args[2].startswith('daily-review-whatsapp-attempt-') for call in create.call_args_list))
        self.assertEqual(request.call_count, 2)
        self.assertIn('chatId=10000000000@c.us', request.call_args.args[1])


if __name__ == '__main__':
    unittest.main()
