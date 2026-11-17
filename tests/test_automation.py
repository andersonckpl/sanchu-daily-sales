import json
import shutil
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import daily_delivery as delivery
import deploy_local_update as deploy
import install_delivery_schedule as schedule
from automation_policy import END


class AutomationWindowTests(unittest.TestCase):
    def test_twentieth_is_inclusive_and_twenty_first_blocked(self):
        self.assertEqual(END, date(2026, 11, 20))
        self.assertTrue(delivery.active(date(2026, 11, 20)))
        self.assertFalse(delivery.active(date(2026, 11, 21)))
        self.assertFalse(delivery.active(date(2027, 11, 20)))
        self.assertFalse(delivery.active(date(2026, 11, 11)))

    def test_expired_pipeline_cannot_download(self):
        with patch.object(delivery, 'now', return_value=datetime(2026, 11, 21)), \
                patch.object(delivery.subprocess, 'run') as child:
            with self.assertRaises(delivery.wa.StopRun):
                delivery.prepare()
            child.assert_not_called()

    def test_schedule_contains_nineteenth_and_twentieth_only_within_window(self):
        spec = schedule.job_spec(Path('/python'), Path('/runtime'), Path('/logs'))
        dates = spec['StartCalendarInterval']
        self.assertEqual([row['Day'] for row in dates], list(range(12, 21)))
        self.assertTrue(all(row['Month'] == 11 and row['Hour'] == 10 and row['Minute'] == 10 for row in dates))
        self.assertFalse(spec['RunAtLoad'])
        self.assertFalse(spec['KeepAlive'])

    def test_uncertain_or_multiple_new_images_are_not_attributed(self):
        self.assertIsNone(delivery.observed_image([{'id': 'old'}], {'old'}))
        self.assertIsNone(delivery.observed_image([{'id': 'one'}, {'id': 'two'}], {'old'}))
        self.assertEqual(delivery.observed_image([{'id': 'old'}, {'id': 'new'}], {'old'}), {'id': 'new'})

    def test_existing_send_attempt_blocks_preparation_and_resend(self):
        today = date(2026, 11, 14)
        with patch.object(delivery, 'now', return_value=datetime(2026, 11, 14, 12)), \
                patch.object(delivery, 'recipient', return_value={}), \
                patch.object(delivery, 'load', return_value={delivery.delivery_key(today): {'status': 'outcome_uncertain'}}), \
                patch.object(delivery, 'prepare') as prepare, patch.object(delivery, 'send') as send:
            with self.assertRaises(delivery.wa.StopRun):
                delivery.full_run()
            prepare.assert_not_called()
            send.assert_not_called()


class LocalDeploymentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.runtime = Path(self.temp.name)
        for name in deploy.CODE:
            shutil.copy2(ROOT / name, self.runtime / name)
        private = self.runtime / '.whatsapp-private'
        private.mkdir()
        self.pin = {'phone': '1000000000', 'name': 'Demo Recipient'}
        (private / 'delivery-target.json').write_text(json.dumps(self.pin))
        (private / 'delivery-recipient.json').write_text(json.dumps({
            'phone': self.pin['phone'], 'header': self.pin['name'], 'verified_at_IST': 'test'}))
        (private / 'delivery-ledger.json').write_text('{"old-attempt":"retained"}')
        (private / 'prepared.json').write_text('{"previous":"retained"}')
        (self.runtime / 'Masters').mkdir()
        (self.runtime / 'Masters/service_master.csv').write_text('existing local master')

    def tearDown(self):
        self.temp.cleanup()

    def test_deployment_preserves_state_and_does_not_start_reports(self):
        protected = ['.whatsapp-private/delivery-ledger.json', '.whatsapp-private/prepared.json',
                     '.whatsapp-private/delivery-recipient.json', 'Masters/service_master.csv']
        before = {name: (self.runtime / name).read_bytes() for name in protected}
        with patch.object(deploy.subprocess, 'run') as child:
            deploy.deploy(self.runtime, ROOT)
            command = child.call_args.args[0]
            self.assertEqual(command[-1], str(self.runtime / 'install_delivery_schedule.py'))
            self.assertEqual(child.call_count, 1)
        self.assertEqual(before, {name: (self.runtime / name).read_bytes() for name in protected})
        self.assertEqual(deploy.deploy(self.runtime, ROOT, schedule=False), [])

    def test_unknown_runtime_change_is_not_overwritten(self):
        target = self.runtime / 'daily_sales_rules.py'
        target.write_text(target.read_text() + '\n# local unreviewed change\n')
        before = target.read_bytes()
        with self.assertRaisesRegex(RuntimeError, 'differs from the reviewed code'):
            deploy.deploy(self.runtime, ROOT, schedule=False)
        self.assertEqual(target.read_bytes(), before)

    def test_local_recipient_mismatch_holds(self):
        path = self.runtime / '.whatsapp-private/delivery-target.json'
        path.write_text(json.dumps({'phone': '2000000000', 'name': 'Demo Recipient'}))
        with self.assertRaisesRegex(RuntimeError, 'does not match'):
            deploy.recipient_pin(self.runtime)

    def test_existing_verified_literal_pin_is_migrated(self):
        (self.runtime / '.whatsapp-private/delivery-target.json').unlink()
        (self.runtime / 'daily_delivery.py').write_text("PHONE='1000000000'\nEXPECTED_NAME='Demo Recipient'\n")
        self.assertEqual(json.loads(deploy.recipient_pin(self.runtime)), self.pin)

    def test_failed_schedule_update_restores_code_and_pin(self):
        target = self.runtime / 'automation_policy.py'
        target.write_text('END = "previous-policy"\n')
        pin = self.runtime / '.whatsapp-private/delivery-target.json'
        before = {target: target.read_bytes(), pin: pin.read_bytes()}
        with patch.object(deploy.subprocess, 'run', side_effect=RuntimeError('schedule failure')):
            with self.assertRaisesRegex(RuntimeError, 'schedule failure'):
                deploy.deploy(self.runtime, ROOT)
        self.assertEqual(before, {path: path.read_bytes() for path in before})


class WalkinRuleTests(unittest.TestCase):
    def setUp(self):
        import daily_sales_rules
        import daily_sales_dashboard
        self.rules = daily_sales_rules
        self.dashboard = daily_sales_dashboard

    def row(self, pet='Pet A', client='10 (20)', day=date(2026, 11, 16), category='Saloon', qty=1, revenue=0):
        row = dict(source='Vetbuddy', date=day, raw_client=client, client=client.split()[0],
                   patient=pet, patient_id='shared-old-id', bill='shared-invoice',
                   name='Nail trimming', category=category, subcategory='Hygiene',
                   pbi_plan='(Not in reference master)', pbi_sub='', visit=qty > 0,
                   qty=qty, revenue=revenue, row=1)
        row['appointment_eligible'], row['eligibility_reason'], row['walkin_category'] = self.rules.appointment_rule(row)
        return row

    def test_multiple_pets_in_one_invoice_count_separately(self):
        self.assertEqual(self.rules.visits([self.row('Pet A'), self.row('Pet B')]), 2)

    def test_repeat_lines_categories_and_case_do_not_inflate_overall(self):
        rows = [self.row(' PET   A '), self.row('pet a'), self.row('pet a', category='Clinical')]
        self.assertEqual(self.rules.visits(rows), 1)
        self.assertEqual(self.rules.visits([r for r in rows if r['walkin_category'] == 'Clinical']), 1)

    def test_different_customers_or_dates_are_separate(self):
        self.assertEqual(self.rules.visits([self.row(), self.row(client='11 (21)'),
                                          self.row(day=date(2026, 11, 15))]), 3)

    def test_free_addon_only_and_review_quantity_count_pets(self):
        self.assertEqual(self.rules.visits([self.row('Free pet'), self.row('Review pet', qty=4),
                                          self.row('Zero quantity', qty=0), self.row('Return only', qty=-1)]), 2)

    def test_29_main_service_pets_plus_four_hygiene_only_pets_are_33(self):
        rows = [self.row('Consultation pet ' + str(i), category='Clinical') for i in range(29)]
        rows.extend(self.row('Hygiene pet ' + str(i)) for i in range(4))
        self.assertEqual(self.dashboard.summary(rows)['walkins'], 33)

    def test_abv_uses_revised_pet_day_denominator(self):
        result = self.dashboard.summary([self.row('Pet A', revenue=300), self.row('Pet B', revenue=100)])
        self.assertEqual(result['walkins'], 2)
        self.assertEqual(result['hospital_abv'], 200)

    def test_missing_identity_is_not_counted_as_invoice(self):
        with self.assertRaises(ValueError):
            self.rules.visits([self.row(pet='')])

    def test_unknown_service_in_known_category_does_not_block_walkins(self):
        import service_self_check
        rows = [self.row()]
        service_self_check.resolve(rows, [])
        report = service_self_check.report(rows, date(2026, 11, 16), date(2026, 11, 16))
        self.assertEqual(report['unresolved_qualifying_services'], 0)


if __name__ == '__main__':
    unittest.main()

