from copy import deepcopy
import json
import unittest

from runo_daily.reference_check import audit, compare, fingerprints, hypothesis, safe_enum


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

    def test_unknown_types_are_audited_but_not_assumed_phone_calls(self):
        source = self.rows()
        api = deepcopy(source)
        api.append(dict(source[0], id='unknown-extra', type=None, tag=None, duration=None, duration_format='missing_or_null'))
        result = audit({'fingerprints': fingerprints(source)}, api)
        self.assertFalse(result['reference_match_under_hypothesis'])
        self.assertTrue(result['known_call_types_comparison']['reference_match_under_hypothesis'])
        self.assertEqual(result['known_call_type_count'], len(source))
        self.assertTrue(any(r['type'] == '<missing>' for r in result['api_field_categories']))

    def test_invalid_duration_cannot_pass_even_if_zero_hypothesis_matches(self):
        source = self.rows()
        api = deepcopy(source)
        api[1].update(duration=None, invalid_duration=True)
        result = compare({'fingerprints': fingerprints(source)}, api)
        self.assertFalse(result['reference_match_under_hypothesis'])
        self.assertEqual(result['invalid_duration_count'], 1)

    def test_unexpected_enum_text_is_hashed_in_diagnostics(self):
        value = 'potentially private text'
        self.assertNotIn(value, safe_enum(value))
        self.assertEqual(safe_enum('missed'), 'missed')


if __name__ == '__main__':
    unittest.main()
