from datetime import date
import unittest

from runo_daily.api_check import CheckError
from runo_daily.cloud_build import engine_calls, measures, phone_calls
from runo_daily import analysis_engine as engine


class CloudBuildChecks(unittest.TestCase):
    def row(self, **updates):
        result = {'id': 'call-a', 'caller': 'line-a', 'start': 1794547800, 'duration': 30,
                  'type': 'incoming', 'tag': None, 'selected': True, 'invalid_duration': False,
                  'name': 'Sanchu Madurai', 'customer': '9000000000', 'line_phone': '9000000001'}
        result.update(updates)
        return result

    def test_only_untyped_null_records_are_excluded(self):
        rows, excluded = phone_calls([self.row(), self.row(id='not-a-call', type=None, duration=None)])
        self.assertEqual(excluded, 1)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['tag'], 'answered')
        for bad in (self.row(type='different'), self.row(type=None, duration=30)):
            with self.assertRaises(CheckError):
                phone_calls([bad])

    def test_missing_phone_call_duration_is_still_blocked(self):
        for bad in (self.row(duration=None), self.row(duration=None, invalid_duration=True),
                    self.row(duration=12.5), self.row(type='missed', duration=30)):
            with self.assertRaises(CheckError):
                phone_calls([bad])

    def test_unanswered_outgoing_tag_is_not_guessed(self):
        with self.assertRaisesRegex(CheckError, 'tag_cannot'):
            phone_calls([self.row(type='outgoing', duration=0)])
        result, _ = phone_calls([self.row(type='outgoing', duration=0, tag='unanswered')])
        self.assertEqual(result[0]['duration'], 0)

    def test_proven_missing_tags_are_normalized_and_pass_to_existing_engine(self):
        rows, _ = phone_calls([self.row(), self.row(id='miss', start=1794547900, type='missed', duration=0),
                              self.row(id='callback', start=1794548000, type='outgoing', duration=30)])
        calls = engine_calls(rows)
        day = calls[0]['start'].date()
        selected, details = engine.analyze(calls, day)
        result = measures(selected, details)
        self.assertEqual(result['inbound_answered'], 1)
        self.assertEqual(result['missed_inbound'], 1)
        self.assertEqual(result['callback_attempted'], 1)
        self.assertEqual(result['callback_connected'], 1)
        self.assertEqual(calls[0]['row'], 2)

    def test_selected_phone_numbers_are_required(self):
        with self.assertRaisesRegex(CheckError, 'phone_mapping'):
            phone_calls([self.row(customer='')])


if __name__ == '__main__':
    unittest.main()
