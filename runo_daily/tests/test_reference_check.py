from copy import deepcopy
import json
import unittest

from runo_daily.reference_check import compare, fingerprints, hypothesis


class ReferenceChecks(unittest.TestCase):
    def rows(self):
        return [
            {'id': 'private-call-a', 'caller': 'private-user', 'start': 1000, 'duration': 20,
             'type': 'incoming', 'tag': 'answered', 'selected': True},
            {'id': 'private-call-b', 'caller': 'private-user', 'start': 1100, 'duration': 0,
             'type': 'missed', 'tag': 'unanswered', 'selected': True},
            {'id': 'private-call-c', 'caller': 'private-user', 'start': 1200, 'duration': 0,
             'type': 'outgoing', 'tag': 'unanswered', 'selected': False}]

    def test_exact_export_matches_without_normalization(self):
        rows = self.rows()
        result = compare({'fingerprints': fingerprints(rows)}, rows)
        self.assertTrue(all(result['direct_match'].values()))
        self.assertTrue(result['reference_match_under_hypothesis'])

    def test_null_zero_hypothesis_must_match_same_record_ids(self):
        source = self.rows()
        api = deepcopy(source)
        for row in api:
            row['tag'] = None
        api[1]['duration'] = None
        api[2]['duration'] = None
        result = compare({'fingerprints': fingerprints(source)}, api)
        self.assertFalse(result['direct_match']['all_zero_duration_ids'])
        self.assertTrue(result['reference_match_under_hypothesis'])
        self.assertIsNone(api[1]['duration'])

    def test_missing_duration_on_positive_export_call_does_not_pass(self):
        source = self.rows()
        api = deepcopy(source)
        api[0]['duration'] = None
        self.assertFalse(compare({'fingerprints': fingerprints(source)}, api)['reference_match_under_hypothesis'])

    def test_same_totals_but_different_call_ids_timestamps_or_callers_fail(self):
        source = self.rows()
        for field, value in [('id', 'different'), ('caller', 'different'), ('start', 9999), ('selected', False), ('duration', 21)]:
            api = deepcopy(source)
            api[0][field] = value
            with self.subTest(field=field):
                self.assertFalse(compare({'fingerprints': fingerprints(source)}, api)['reference_match_under_hypothesis'])

    def test_reference_contains_no_original_call_or_user_ids(self):
        rows = self.rows()
        encoded = json.dumps(fingerprints(rows))
        self.assertNotIn('private-call', encoded)
        self.assertNotIn('private-user', encoded)
        self.assertEqual(fingerprints(rows), fingerprints(list(reversed(rows))))


if __name__ == '__main__':
    unittest.main()
