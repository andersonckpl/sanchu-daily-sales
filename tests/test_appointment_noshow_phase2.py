from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from openpyxl import Workbook, load_workbook

from appointment_noshow_phase2 import Appointment, Call, add_phase2, appointment_time, phase2_rows


class PhaseTwoTest(unittest.TestCase):
    def setUp(self):
        self.slot = datetime(2026, 12, 2, 12)
        self.day = self.slot.date()
        self.cutoff = self.slot + timedelta(days=1, hours=1)
        self.bookings = [
            Appointment('Madurai', '1', '111', '9999900001', self.slot, 'No Show'),
            Appointment('Madurai', '2', '222', '9999900002', self.slot, 'Cancel'),
            Appointment('Madurai', '3', '333', '9999900003', self.cutoff + timedelta(days=1), 'Waiting'),
            Appointment('Madurai', '4', '444', '9999900004', self.cutoff + timedelta(days=1), 'Cancel'),
            Appointment('Coimbatore', '5', '555', '9999900005', self.slot, 'No Show'),
        ]

    def call(self, identity, phone_suffix, offset, kind, unit='Madurai'):
        phone = f'999990000{phone_suffix}' if phone_suffix else ''
        return Call(unit, identity, phone, self.slot + timedelta(minutes=offset), kind)

    def test_callback_attempt_future_booking_and_unit_filter(self):
        calls = [
            self.call('prior', 1, -20, 'outgoing'),
            self.call('first', 1, -10, 'missed'),
            self.call('attempt', 1, 0, 'outgoing'),
            self.call('later', 1, 5, 'outgoing'),
            self.call('second', 2, -10, 'missed'),
            self.call('booked', 3, -10, 'missed'),
            self.call('cancelled', 4, -10, 'missed'),
            self.call('other-unit', 2, 5, 'outgoing', 'Coimbatore'),
        ]
        missed, timing, review = phase2_rows('Madurai', self.day, self.cutoff, self.bookings, calls)
        self.assertEqual([row[0] for row in missed], ['cancelled', 'second'])
        self.assertEqual([row[0] for row in timing], ['1', '2'])
        self.assertEqual(timing[0][5:9], ('Before + At appointment + After', 1, 1, 1))
        self.assertEqual((timing[0][10], timing[0][12]), (20, 5))
        self.assertEqual(timing[1][5], 'No outgoing call in window')
        self.assertEqual(review, 0)

    def test_unidentified_callback_is_held_and_workbook_keeps_original_tab(self):
        calls = [self.call('missed', 2, -10, 'missed'), self.call('unknown', None, 5, 'outgoing')]
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'preview.xlsx'
            book = Workbook()
            book.active.title = 'No Show Follow-up'
            book.save(path)
            book.close()
            self.assertEqual(add_phase2(path, 'Madurai', self.day, self.cutoff,
                                        self.day + timedelta(days=30), self.bookings, calls), (0, 2, 1))
            result = load_workbook(path, read_only=True)
            try:
                self.assertEqual(result.sheetnames, ['No Show Follow-up', 'Missed Connect',
                                                     'Appointment Call Timing'])
                self.assertEqual(result['Appointment Call Timing']['F4'].value,
                                 'Unmatched call numbers in window')
            finally:
                result.close()

    def test_slots_use_start_time(self):
        self.assertEqual(appointment_time('Dec 02 2026 12:00pm - 12:15pm'), self.slot)
        self.assertEqual(appointment_time('Dec 02 2026 11:50 AM - 12:00 PM'),
                         self.slot - timedelta(minutes=10))


if __name__ == '__main__':
    unittest.main()
