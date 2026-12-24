"""Only a first name and an amount may reach the public feed. Names here are made up."""
import json
from unittest import TestCase
from unittest.mock import patch

import portal_credit_refresh as credit

DETAIL = {'from': '2024-04-01', 'through': '2026-12-23', 'units': {
    'Madurai': [['Mr. Sample K', 'Familyname', '10.00'], ['S', 'Example Person', '250.50']],
    'Coimbatore': [['Madeup 9876543210', '', '3.00'], ['9876543210', 'a@b.example', '1.00'], ['.', '-', '2.00']]}}


class CreditNameTests(TestCase):
    def test_first_name_only(self):
        for given, expected in ((('Mr. Sample K', 'Familyname'), 'Sample'), (('S', 'Example Person'), 'Example'),
                                (('DR.MADEUP', 'X'), 'MADEUP'), (('9876543210', '.'), credit.NO_NAME),
                                (('ab12', ''), credit.NO_NAME), (('அனு ராதா', ''), 'அனு')):
            self.assertEqual(credit.first_name(*given), expected)

    def test_nothing_else_is_published(self):
        names = credit.public_names(DETAIL)
        self.assertEqual(names['units']['Madurai'], [['Example', '250.50'], ['Sample', '10.00']])
        text = json.dumps(names)
        for hidden in ('Familyname', 'Person', '9876543210', '@'):
            self.assertNotIn(hidden, text)
        self.assertEqual(set(names), {'through', 'units'})

    def test_unmasked_value_stops_the_run(self):
        for leak in ('Two Words', '98765', 'a@b'):
            with patch.object(credit, 'first_name', return_value=leak), self.assertRaises(ValueError):
                credit.public_names(DETAIL)

    def test_names_must_match_the_totals_date(self):
        summary = {'from': '2024-04-01', 'through': '2026-12-22', 'units': {}}
        with patch.dict('os.environ', GITHUB_REPOSITORY=credit.REPO), patch('portal_feed.api', side_effect=[
                {'object': {'sha': 'x'}}, {'commit': {'message': 'Verified AR 2026-12-21'}}]):
            with self.assertRaises(ValueError):
                credit.publish(summary, credit.public_names(DETAIL))
