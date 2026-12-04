"""Build the unit No Show workbooks with Phase II and optionally deliver them."""
import argparse
from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from openpyxl import load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
import xlrd

from appointment_noshow_daily import (
    appointments, deliver, delivery_config, runo_lines, runo_sources, write_workbook,
)
from appointment_noshow_match import UNITS, phone_number, summarize
from runo_daily.api_check import CheckError, IST, canonical, get
from runo_daily.reference_check import fetch_rows
from vetbuddy_appointments_export import CLINICS, validate

CALL_WINDOW = timedelta(hours=24)
CLOSED_STATUSES = {'cancel', 'canceled', 'cancelled', 'no show', 'check out / completed',
                   'completed', 'attended', 'attending'}


@dataclass(frozen=True)
class Appointment:
    unit: str
    identity: str
    client: str
    number: str
    start: datetime
    status: str


@dataclass(frozen=True)
class Call:
    unit: str
    identity: str
    number: str
    start: datetime
    kind: str


def appointment_time(value):
    day = datetime.strptime(value[:11].strip(), '%b %d %Y').date()
    slot = value[11:].strip().split('-', 1)[0].strip()
    for fmt in ('%I:%M%p', '%I:%M:%S%p', '%H:%M', '%H:%M:%S'):
        try:
            return datetime.combine(day, datetime.strptime(slot.replace(' ', ''), fmt).time())
        except ValueError:
            continue
    raise ValueError('An appointment slot has no usable start time.')


def read_appointments(path, first, last, *, allow_extra_days=False):
    validate(path, first, last, allow_extra_days=allow_extra_days)
    book = xlrd.open_workbook(path, on_demand=True)
    try:
        sheet = book.sheet_by_name('Sheet1')
        columns = {name: i for i, name in enumerate(sheet.row_values(6))}
        result = []
        for index in range(7, sheet.nrows):
            row = sheet.row_values(index)
            clinic = CLINICS.fullmatch(row[columns['Clinic']].strip())
            if not clinic:
                continue
            start = appointment_time(row[columns['Appointment Time']])
            if not first <= start.date() <= last:
                continue
            client = re.search(r'\((\d+)\)', row[columns['Client']])
            result.append(Appointment(
                clinic[1].title(), str(row[columns['Appointment ID']]).strip().removesuffix('.0'),
                client[1] if client else '', phone_number(row[columns['Phone']]),
                start, row[columns['Status']].strip(),
            ))
        return result
    finally:
        book.release_resources()


def read_calls(day, cutoff, key):
    users, lines = runo_lines(key)
    result = []
    current = day - timedelta(days=1)
    while current <= cutoff.date():
        for attempt in range(3):
            try:
                rows = fetch_rows(current, users, lambda path, params: get(path, key, params),
                                  include_phones=True)
                break
            except CheckError as error:
                if str(error) != 'comparison_count_invalid_or_changed' or attempt == 2:
                    print(f'Runo call collection stopped on {current}.')
                    raise
        for row in rows:
            line = lines.get(canonical(row['name']))
            if not line:
                continue
            if row['type'] not in {'outgoing', 'missed', 'incoming', None}:
                raise CheckError('unsupported_nonempty_call_type')
            if row['type'] is None and (row['duration'] is not None or row['invalid_duration']):
                raise CheckError('untyped_call_activity')
            start = datetime.fromtimestamp(row['start'], IST).replace(tzinfo=None)
            if start <= cutoff and row['type'] in {'outgoing', 'missed'}:
                result.append(Call(line[0], row['id'], phone_number(row['customer']), start,
                                   row['type']))
        print(f'Runo call direction and timestamps verified for {current}.')
        current += timedelta(days=1)
    return result


def last_four(number):
    return f'•••• {number[-4:]}' if number else ''


def minutes(delta):
    return round(delta.total_seconds() / 60, 2)


def phase2_rows(unit, day, cutoff, bookings, calls):
    unit_bookings = [row for row in bookings if row.unit == unit]
    outgoing = defaultdict(list)
    unidentified_outgoing = []
    missed = []
    for call in sorted(calls, key=lambda row: (row.start, row.identity)):
        if call.unit != unit:
            continue
        if call.kind == 'outgoing':
            if call.number:
                outgoing[call.number].append(call.start)
            else:
                unidentified_outgoing.append(call.start)
        elif call.start.date() == day:
            missed.append(call)

    upcoming = [row for row in unit_bookings
                if row.start > cutoff and row.status.casefold() not in CLOSED_STATUSES]
    future_numbers = {row.number for row in upcoming if row.number}
    future_clients = {row.client for row in upcoming if row.client}
    clients_by_phone = defaultdict(set)
    for row in unit_bookings:
        if row.client and row.number:
            clients_by_phone[row.number].add(row.client)
    missed_rows = []
    review_count = 0
    unidentified_future = sum(not row.number for row in upcoming)
    for call in missed:
        if not call.number:
            review_count += 1
            continue
        if (bisect_left(outgoing[call.number], call.start) < len(outgoing[call.number])
                or call.number in future_numbers
                or clients_by_phone[call.number] & future_clients):
            continue
        if unidentified_future or bisect_left(unidentified_outgoing, call.start) < len(unidentified_outgoing):
            review_count += 1
            continue
        missed_rows.append((call.identity, call.start, last_four(call.number)))

    timing_rows = []
    for row in sorted(unit_bookings, key=lambda booking: (booking.start, booking.identity)):
        if row.start.date() != day:
            continue
        calls_for_phone = outgoing[row.number]
        left = bisect_left(calls_for_phone, row.start - CALL_WINDOW)
        before = bisect_left(calls_for_phone, row.start)
        after = bisect_right(calls_for_phone, row.start)
        right = bisect_right(calls_for_phone, row.start + CALL_WINDOW)
        prior = calls_for_phone[before - 1] if before > left else None
        later = calls_for_phone[after] if right > after else None
        at_start = after - before
        phases = [label for label, count in (
            ('Before', before - left), ('At appointment', at_start), ('After', right - after),
        ) if count]
        unmatched = 'No outgoing call in window'
        if not row.number:
            unmatched = 'Phone needs review'
        elif (bisect_left(unidentified_outgoing, row.start - CALL_WINDOW)
              < bisect_right(unidentified_outgoing, row.start + CALL_WINDOW)):
            unmatched = 'Unmatched call numbers in window'
        elif cutoff < row.start + CALL_WINDOW:
            unmatched = 'No outgoing call through cutoff'
        timing_rows.append((
            row.identity, row.client, row.status, row.start, last_four(row.number),
            ' + '.join(phases) if phases else unmatched, before - left, at_start, right - after,
            prior, minutes(row.start - prior) if prior else None,
            later, minutes(later - row.start) if later else None,
        ))
    return missed_rows, timing_rows, review_count


def add_sheet(book, title, notes, headers, widths, rows):
    sheet = book.create_sheet(title)
    sheet.sheet_view.showGridLines = False
    sheet.append([notes])
    sheet.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(headers))
    sheet['A1'].alignment = Alignment(wrap_text=True, vertical='center')
    sheet.row_dimensions[1].height = 45
    sheet.append(headers)
    for row in rows:
        sheet.append(row)
        for cell in sheet[sheet.max_row]:
            if isinstance(cell.value, datetime):
                cell.number_format = 'dd mmm yyyy hh:mm:ss'
            elif isinstance(cell.value, str):
                cell.data_type = 's'
    for cell in sheet[2]:
        cell.fill = PatternFill('solid', fgColor='17434B')
        cell.font = Font(color='FFFFFF', bold=True)
    for index, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.freeze_panes = 'B3'
    sheet.auto_filter.ref = f'A2:{get_column_letter(len(headers))}{sheet.max_row}'


def add_phase2(path, unit, day, cutoff, through, bookings, calls):
    missed, timing, review = phase2_rows(unit, day, cutoff, bookings, calls)
    book = load_workbook(path)
    try:
        add_sheet(
            book, 'Missed Connect',
            f'{unit} | {day} | Calls through {cutoff:%d %b %Y %H:%M} IST | '
            f'Future bookings checked through {through:%d %b %Y} | {review} missed calls held for phone review',
            ('Runo call ID', 'Missed call (IST)', 'Phone last 4'),
            (30, 30, 22), missed,
        )
        add_sheet(
            book, 'Appointment Call Timing',
            f'{unit} | {day} | Outgoing calls up to 24 hours either side of the slot, '
            f'through {cutoff:%d %b %Y %H:%M} IST | Phone match within unit',
            ('Appointment ID', 'Client ID', 'Appointment status', 'Appointment start (IST)',
             'Phone last 4', 'Call timing', 'Before count', 'At slot count', 'After count',
             'Closest before (IST)', 'Minutes before', 'Closest after (IST)', 'Minutes after'),
            (19, 14, 24, 26, 15, 38, 15, 15, 15, 26, 17, 26, 17), timing,
        )
        book.save(path)
    finally:
        book.close()
    return len(missed), len(timing), review


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('daily_export', type=Path)
    parser.add_argument('future_export', type=Path)
    parser.add_argument('report_day', type=date.fromisoformat)
    parser.add_argument('future_through', type=date.fromisoformat)
    parser.add_argument('output', type=Path)
    parser.add_argument('--as-of', type=datetime.fromisoformat, help='IST cutoff for historical replay')
    parser.add_argument('--send', action='store_true', help='Deliver both workbooks to the configured unit chats')
    args = parser.parse_args()
    now = datetime.now(IST).replace(tzinfo=None)
    cutoff = args.as_of or datetime.combine(args.report_day, time(23, 59, 59))
    if (args.report_day >= now.date() or cutoff.tzinfo is not None or cutoff > now
            or not args.report_day <= cutoff.date() < args.future_through):
        parser.error('Use a report day, an IST cutoff on or after it, and a future export end date.')
    key = os.environ.get('RUNO_API_KEY', '').strip()
    if not key:
        parser.error('RUNO_API_KEY is required.')
    try:
        config = delivery_config() if args.send else None
        bookings = [
            *read_appointments(args.daily_export, args.report_day, args.report_day,
                               allow_extra_days=True),
            *read_appointments(args.future_export, max(cutoff.date(), args.report_day + timedelta(days=1)),
                               args.future_through),
        ]
        calls = read_calls(args.report_day, cutoff, key)
        results = summarize(appointments(args.daily_export, args.report_day, daily_only=True),
                            args.report_day, runo_sources(args.report_day, key))
        args.output.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=args.output) as temporary:
            paths = {}
            for unit in UNITS:
                path = Path(temporary) / f'{unit}_No_Show_Followup_{args.report_day}.xlsx'
                write_workbook(path, args.report_day, unit, results)
                missed, timing, review = add_phase2(
                    path, unit, args.report_day, cutoff, args.future_through, bookings, calls,
                )
                paths[unit] = path
                print(f'{unit}: {missed} missed without callback or booking, '
                      f'{timing} appointment rows, {review} held for phone review.')
            for unit, path in paths.items():
                paths[unit] = path.replace(args.output / path.name)
        if args.send:
            deliver(args.report_day, paths, config)
    except CheckError as error:
        code = str(error)
        if re.fullmatch(r'[a-z_]{3,80}', code):
            print(f'Phase II Runo validation stopped ({code}).')
        else:
            print('Phase II Runo validation stopped.')
        raise SystemExit(1) from None
    except Exception as error:
        if isinstance(error, ValueError) and str(error).startswith((
            'Coimbatore approved', 'Madurai approved', 'Check WhatsApp', 'WhatsApp instance',
            'Daily report delivery',
        )):
            print(str(error))
        else:
            print(f'Phase II report stopped ({type(error).__name__}).')
        raise SystemExit(1) from None


if __name__ == '__main__':
    main()
