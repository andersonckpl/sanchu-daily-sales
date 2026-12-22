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
    def test_doctor_service_scope_and_pet_day_netting(self):
        first, second = 'Dr Jaianusiya S P00194', 'Dr Santhosh Kumar S P00169'
        rows = [line('shared', first, 'Clinical', 'A', 200, role='Doctor', returns=25),
                line('shared', first, 'Diagnostic', 'B', 50, role='Doctor'),
                line('shared', first, 'Saloon', 'C', 500, role='Doctor'),
                line('shared', second, 'Vaccination', 'D', 75, role='Doctor'),
                line('charge', first, 'Clinical', 'E', 100, pet='3', role='Doctor'),
                line('refund', first, 'Clinical', 'E', pet='3', role='Doctor', returns=100),
                line('shared', second, 'Clinical', 'Vaccine Cold Chain Storage Charges', 30, role='Doctor'),
                line('shared', second, 'Clinical', 'Vaccination Disposable Charges', 50, role='Doctor', returns=10),
                line('shared', second, 'Clinical', 'One time Pet Registration', 200, role='Doctor'),
                line('registration', second, 'Clinical', 'One time Pet Registration', 200, pet='4', role='Doctor')]
        doctors, total, *_ = summarize(rows, DAY, DAY)
        self.assertEqual(doctors['Clinical']['P00194'], (1, Decimal(225)))
        self.assertEqual(doctors['Clinical']['P00169'], (0, None))
        self.assertEqual(doctors['Vaccination']['P00169'], (1, Decimal(145)))
        self.assertEqual(total, {'Clinical': (1, Decimal(225)), 'Vaccination': (1, Decimal(145))})

    def test_doctor_pet_days_count_shared_invoices_and_repeat_bills(self):
        first, second = 'Dr Jaianusiya S P00194', 'Dr Santhosh Kumar S P00169'
        rows = [line('visit-1', first, 'Clinical', 'Consultation', 100, role='Doctor', time='10:00:00'),
                line('lab', first, 'Diagnostic', 'Tests', 100, role='Doctor', time='10:30:00'),
                line('visit-2', first, 'Vaccination', 'Vaccine', 100, role='Doctor', time='19:00:00'),
                line('visit-2', first, 'Clinical', 'Consultation', 100, pet='2', role='Doctor', time='19:00:00'),
                line('other-doctor', second, 'Clinical', 'Consultation', 100, role='Doctor', time='10:02:00'),
                line('night', 'Dr Mohan Raj S P00168', 'Clinical', 'Consultation', 100, role='Doctor'),
                line('next-day', first, 'Clinical', 'Consultation', 100, role='Doctor', time='10:02:00', day=DAY.replace(day=25))]
        doctors, total, *_ = summarize(reversed(rows), DAY, DAY.replace(day=25))
        self.assertEqual(doctors['Clinical']['P00194'], (3, Decimal(400) / 3))
        self.assertEqual(doctors['Clinical']['P00169'], (1, Decimal(100)))
        self.assertEqual(doctors['Clinical']['Night Doctors'], (1, Decimal(200)))
        self.assertEqual(doctors['Vaccination']['P00194'], (1, Decimal(100)))
        self.assertEqual(total, {'Clinical': (3, Decimal(200)), 'Vaccination': (1, Decimal(100))})

    def test_combined_clinical_abv_keeps_existing_pet_day_denominator(self):
        doctor = 'Dr Jaianusiya S P00194'
        records = [line('clinical', doctor, 'Clinical', 'Consultation', 100, role='Doctor')]
        eligible = set()
        summarize(records, DAY, DAY, eligible_clinical=eligible)
        self.assertEqual(eligible, {('P00194', DAY, '1')})
        doctors, total, *_ = summarize(records, DAY, DAY, retail={('P00194', DAY, '1'): Decimal(50)})
        self.assertEqual(doctors['Clinical']['P00194'], (1, Decimal(150)))
        self.assertEqual(total['Clinical'], (1, Decimal(150)))
        with self.assertRaisesRegex(ValueError, 'eligible clinical pet-day'):
            summarize(records, DAY, DAY, retail={('P00194', DAY, '2'): Decimal(50)})

    def test_doctor_revenue_requires_pet_id_but_not_billing_time(self):
        doctor = 'Dr Jaianusiya S P00194'
        rows = [line('missing-time', doctor, 'Diagnostic', 'Test', 100, role='Doctor'),
                line('invalid-time', doctor, 'Diagnostic', 'Test', 100, role='Doctor', time='malformed'),
                line('zero', doctor, 'Clinical', 'Test', pet='', role='Doctor')]
        doctors, total, *_ = summarize(rows, DAY, DAY)
        self.assertEqual(doctors['Clinical']['P00194'], (1, Decimal(200)))
        self.assertEqual(total['Clinical'], (1, Decimal(200)))
        for pet in ('', '0'):
            with self.subTest(pet=pet), self.assertRaisesRegex(ValueError, 'require a pet ID'):
                summarize([line('missing-pet', doctor, 'Diagnostic', 'Test', 100, pet=pet, role='Doctor')], DAY, DAY)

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
        before = datetime(2026, 11, 25, 8, 59, tzinfo=IST)
        due = datetime(2026, 11, 25, 9, 0, tzinfo=IST)
        self.assertFalse(sender.review_allowed(before, True))
        self.assertFalse(sender.review_allowed(due, False))
        self.assertTrue(sender.review_allowed(due, True))
        self.assertTrue(sender.review_allowed(due.replace(hour=23, minute=59), True))
        self.assertTrue(sender.review_allowed(due.replace(hour=9, minute=59), True))
        self.assertFalse(sender.send_allowed(due.replace(hour=8, minute=59), True))
        self.assertTrue(sender.send_allowed(due.replace(hour=9, minute=0), True))
        self.assertTrue(sender.send_allowed(due.replace(hour=23, minute=59), True))
        config = dict(GH_TOKEN='test', GITHUB_SHA='a' * 40, GREEN_API_TOKEN='test',
                      GREEN_API_URL='https://api.green-api.com', GREEN_API_MEDIA_URL='https://media.green-api.com',
                      GREEN_API_INSTANCE_ID='1', GREEN_API_RECIPIENT_NUMBER='10000000000',
                      MADURAI_PRIORITY_RECIPIENT_SWAP='20000000000:10000004392',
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


    def test_sales_preloads_verified_image_and_waits_before_claiming_delivery(self):
        self.check_preload(review=False)

    def test_review_preloads_and_waits_before_claiming_delivery(self):
        self.check_preload(review=True)

    def check_preload(self, *, review):
        early = datetime(2026, 12, 11, 8, 45, tzinfo=IST)
        due = early.replace(hour=9, minute=0)
        self.assertFalse(sender.sales_preparation_allowed(early.replace(minute=39), True))
        self.assertFalse(sender.sales_preparation_allowed(early, False))
        self.assertTrue(sender.sales_preparation_allowed(early, True))
        self.assertFalse(sender.send_allowed(early, True))
        current = [early]
        config = dict(GH_TOKEN='test', GITHUB_SHA='a' * 40, GREEN_API_TOKEN='test',
                      GREEN_API_URL='https://api.green-api.com', GREEN_API_MEDIA_URL='https://media.green-api.com',
                      GREEN_API_INSTANCE_ID='1', GREEN_API_RECIPIENT_NUMBER='10000000000',
                      MADURAI_PRIORITY_RECIPIENT_SWAP='20000000000:10000004392',
                      GREEN_API_ADDITIONAL_NUMBERS='20000000000')

        def advance(seconds):
            assert seconds == 900
            download.assert_called_once()
            claim.assert_not_called()
            self.assertEqual(request.call_count, 1)
            current[0] = due

        with patch.dict(os.environ, config, clear=True), patch.object(sender, 'pilot_verified', return_value=True), \
             patch.object(sender, 'india_now', side_effect=lambda: current[0]), \
             patch.object(sender, 'sleep', side_effect=advance) as wait, \
             patch.object(sender.scorecard, 'download', return_value=(b'dummy', {}, {'github_run_id': 42})) as download, \
             patch.object(sender, 'claim_delivery', return_value=True) as claim, \
             patch.object(sender, 'green_request', side_effect=[
                 {'stateInstance': 'authorized'}, {'idMessage': '1'}, {'idMessage': '2'}
             ]) as request:
            sender.main(review=review)
        download.assert_called_once_with(due.date(), 'test', review=review)
        wait.assert_called_once_with(900)
        self.assertEqual([call.args[3] for call in claim.call_args_list],
                         ['10000000000', '10000004392'])
        self.assertEqual(request.call_count, 3)


if __name__ == '__main__':
    unittest.main()
