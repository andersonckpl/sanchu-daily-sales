from datetime import date, datetime
import unittest
from zoneinfo import ZoneInfo

from runo_daily.api_check import CheckError, NoRedirects, canonical, collect, duration_seconds, get, users_map


class RunoApiChecks(unittest.TestCase):
    def setUp(self):
        self.day = date(2026, 11, 13)
        self.users = users_map({'data': [
            {'userId': 'm', 'name': 'Sanchu Madurai', 'phoneNumber': '+910000000001'},
            {'userId': 'p', 'name': 'Sanchu Madurai Petstore', 'phoneNumber': '+910000000002'}]})

    def call(self, identity):
        return {'callId': str(identity), 'callerId': 'm', 'calledBy': 'Sanchu Madurai',
                'startTime': datetime(2026, 11, 13, 11, 0, tzinfo=ZoneInfo('Asia/Kolkata')).timestamp(),
                'duration': 20, 'type': 'incoming', 'phoneNumber': '+910000000000', 'tag': 'answered'}

    def page(self, rows, total):
        return {'data': {'metadata': [{'total': total}], 'data': rows}}

    def test_all_pages_reconcile_before_success(self):
        queried = []
        def fetch(path, params):
            queried.append(params)
            return self.page([self.call(i) for i in range(100)], 101) if params['pageNo'] == 1 else self.page([self.call(100)], 101)
        result = collect(self.day, self.users, fetch)
        self.assertEqual(result['all_call_count'], 101)
        self.assertEqual(result['pages_verified'], 2)
        self.assertEqual(result['selected_call_count'], 101)
        self.assertEqual(queried[0]['isLatestOnly'], 'false')
        self.assertEqual(queried[0]['processName'], 'all')

    def test_repeated_page_cannot_silently_truncate(self):
        with self.assertRaisesRegex(CheckError, 'duplicate'):
            collect(self.day, self.users, lambda path, q: self.page([self.call(1)], 2))

    def test_changed_total_is_rejected(self):
        with self.assertRaisesRegex(CheckError, 'changed'):
            collect(self.day, self.users, lambda path, q: self.page([self.call(q['pageNo'])], 2 if q['pageNo'] == 1 else 3))

    def test_missing_or_duplicate_target_users_are_rejected(self):
        for users in ([], [self.users['m']], [self.users['m'], self.users['p'], dict(self.users['m'], userId='extra')]):
            with self.assertRaises(CheckError):
                users_map({'data': users})

    def test_stale_day_and_missing_analysis_fields_rejected(self):
        for field, value in [('startTime', self.call(1)['startTime'] - 86400), ('callerId', 'unknown'),
                             ('duration', -1), ('calledBy', 'Other name'), ('callId', '')]:
            row = self.call(1)
            row[field] = value
            with self.subTest(field=field):
                with self.assertRaises(CheckError):
                    collect(self.day, self.users, lambda path, q: self.page([row], 1))

    def test_empty_day_is_not_misreported_as_working_analysis(self):
        with self.assertRaisesRegex(CheckError, 'no_selected'):
            collect(self.day, self.users, lambda path, q: self.page([], 0))

    def test_unapproved_paths_and_redirects_are_blocked(self):
        with self.assertRaises(CheckError):
            get('/user/suspend', 'not-a-real-key')
        with self.assertRaises(CheckError):
            NoRedirects().redirect_request(None, None, 302, 'Found', {}, 'https://elsewhere.invalid')

    def test_phone_mapping_and_identity_are_required(self):
        users = [dict(self.users['m'], phoneNumber=''), self.users['p']]
        with self.assertRaisesRegex(CheckError, 'phone_mapping'):
            users_map({'data': users})

    def test_duration_numbers_and_numeric_text_keep_seconds_unit(self):
        for raw, expected in [(0, 0), (20, 20), (20.5, 20.5), ('20', 20), (' 20.5 ', 20.5)]:
            self.assertEqual(duration_seconds(raw), expected)
        row = dict(self.call(1), duration='20')
        audit = {}
        result = collect(self.day, self.users, lambda p, q: self.page([row], 1), audit)
        self.assertEqual(result['all_call_count'], 1)
        self.assertEqual(audit, {'numeric_text': 1})

    def test_missing_or_ambiguous_duration_is_not_invented(self):
        for raw in (None, '', True, -1, float('nan'), float('inf'), '00:20', '00:00:20', 'twenty'):
            with self.subTest(type=type(raw).__name__):
                with self.assertRaises(CheckError):
                    duration_seconds(raw)
        row = dict(self.call(1), duration=None)
        audit = {}
        with self.assertRaisesRegex(CheckError, 'missing_or_null'):
            collect(self.day, self.users, lambda p, q: self.page([row], 1), audit)
        self.assertEqual(audit, {'missing_or_null': 1})


if __name__ == '__main__':
    unittest.main()
