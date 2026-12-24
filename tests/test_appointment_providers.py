"""Clinical or grooming split of appointments. Names and rows here are made up."""
from contextlib import redirect_stdout
from datetime import date
from io import StringIO
from unittest import TestCase
from unittest.mock import patch

import portal_aggregate_refresh as refresh
from appointment_providers import groomer_names, provider_kind, provider_lines, shape

FINANCE = {'grooming': [['2026-12-01', 'Madurai', [['A0999-Example Person VA Bather', 2, 0], ['Sample Name K', 1, 0],
                                                    ['Dr Made Up P00999', 1, 0]]]]}
COLUMNS = {'Appointment Type': 0, 'Status': 1, 'Resource Details': 2}


class ProviderTests(TestCase):
    def setUp(self):
        self.groomers = groomer_names(FINANCE)

    def test_groomer_list_leaves_doctors_out(self):
        self.assertEqual(self.groomers, {'example person', 'sample name k'})

    def test_kind_comes_from_the_staff_member(self):
        for resource, kind in (('Dr. Made Up', 'Clinical'), ('DR MADE UP P00999', 'Clinical'),
                               ('A0999-Example Person', 'Grooming'), ('Sample Name K', 'Grooming'),
                               ('Hair Stylist 2', 'Grooming'), ('Dr Made Up, Sample Name K', 'Unclear'),
                               ('', 'Unclear'), ('Andrew Drake', 'Unclear')):
            self.assertEqual(provider_kind(resource, self.groomers), kind, resource)

    def test_lines_add_up_to_the_bookings(self):
        rows = [(r, COLUMNS) for r in (['Walkin', 'Check Out / Completed', 'Dr Made Up'],
                                       ['Walkin', 'No Show', 'Dr Made Up'],
                                       ['Walkin', 'Cancel', 'Sample Name K'], ['Walkin', 'Waiting', ''])]
        lines = provider_lines('2026-12-01', 'Madurai', rows, self.groomers)
        self.assertEqual(lines, [['2026-12-01', 'Madurai', 'Walkin', 'Clinical', 2, 1, 1, 0, 0],
                                 ['2026-12-01', 'Madurai', 'Walkin', 'Grooming', 1, 0, 0, 1, 0],
                                 ['2026-12-01', 'Madurai', 'Walkin', 'Unclear', 1, 0, 0, 0, 1]])

    def test_logged_layout_hides_names(self):
        self.assertEqual(shape('Ana B-12'), 'xxx x-99')

    def fill(self, answers):
        data = {'appointment_lines': [], 'appointment_lines_coverage': [['2026-12-02', u] for u in refresh.UNITS]}
        with patch.object(refresh, 'appointment_rows', side_effect=answers) as asked, redirect_stdout(StringIO()):
            added = refresh.fill_providers(data, date(2026, 12, 2), self.groomers)
        return added, data, [call.args[1] for call in asked.call_args_list]

    def test_catch_up_is_newest_first_and_limited(self):
        added, data, asked = self.fill(lambda folder, day, seen: refresh.defaultdict(list))
        self.assertEqual(added, refresh.BACKFILL_DAYS)
        self.assertEqual(asked[:2], ['2026-12-01', '2026-11-30'])
        self.assertEqual(len(data['appointment_lines_coverage']), 2+2*refresh.BACKFILL_DAYS)

    def test_catch_up_keeps_finished_days_when_a_later_one_fails(self):
        added, data, _ = self.fill([refresh.defaultdict(list), ValueError('x')])
        self.assertEqual(added, 1)
        self.assertEqual(len(data['appointment_lines_coverage']), 4)
