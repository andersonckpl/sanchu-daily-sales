"""Build and optionally deliver yesterday's unit-only no-show workbooks."""
import argparse
from collections import Counter
from datetime import date, datetime, timedelta
from hashlib import sha256
import os
from pathlib import Path
import re

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
import xlrd

from appointment_noshow_match import UNITS, summarize
from runo_daily.api_check import IST, canonical, get, users_map
from runo_daily.cloud_build import phone_calls
from runo_daily.reference_check import fetch_rows
from vetbuddy_appointments_export import CLINICS, validate

HEADERS = (
    'Unit', 'Client ID', 'No-show appointments', 'Pet IDs', 'Review flags',
    'Appointment IDs', 'Slots (IST)', 'Phone last 4', 'Call outcome',
    'Matched attempts', 'Connected calls', 'First attempt', 'First connection',
)
ROUTING = {
    'Coimbatore': '6355e428532def59c179638b259af142a90548443983c35906db39291f011890',
    'Madurai': 'd0daffb649b2768b3edf43f9ee2753bf0523dea2c508aa97bde6540b5a05d78c',
}


def appointments(path, day, daily_only=False):
    validate(path, day if daily_only else day.replace(day=1), day,
             allow_extra_days=daily_only)
    book = xlrd.open_workbook(path, on_demand=True)
    try:
        sheet = book.sheet_by_name('Sheet1')
        cols = {name: i for i, name in enumerate(sheet.row_values(6))}
        results = []
        for index in range(7, sheet.nrows):
            row = sheet.row_values(index)
            if row[cols['Status']].strip().casefold() != 'no show':
                continue
            clinic = CLINICS.fullmatch(row[cols['Clinic']].strip())
            stamp = row[cols['Appointment Time']]
            if not clinic or datetime.strptime(stamp[:11].strip(), '%b %d %Y').date() != day:
                continue
            client = re.search(r'\((\d+)\)', row[cols['Client']])
            pet = re.search(r'\((\d+)\)', row[cols['Patient']])
            results.append((clinic[1].title(), str(row[cols['Appointment ID']]).strip().removesuffix('.0'),
                            stamp[11:].strip(), row[cols['Phone']],
                            client[1] if client else '', pet[1] if pet else ''))
        return results
    finally:
        book.release_resources()


def runo_lines(key):
    users = users_map(get('/user', key))
    lines = {canonical(name): (unit, name) for unit in UNITS
             for name in (f'Sanchu {unit}', f'Sanchu {unit} Petstore')}
    found = Counter(canonical(user['name']) for user in users.values())
    if any(found[line] != 1 for line in lines):
        raise ValueError('Missing or ambiguous Runo unit lines.')
    return users, lines


def runo_calls(day, key, users, lines, *, strict=True):
    raw = fetch_rows(day, users, lambda path, params: get(path, key, params), include_phones=True)
    selected = [dict(row, selected=True) for row in raw if canonical(row['name']) in lines]
    calls, _ = phone_calls(
        selected, allow_missing_outbound_customer=True,
        allow_missing_customer=not strict,
    )
    return [(lines[canonical(row['name'])][0], row) for row in calls]


def runo_sources(day, key):
    users, lines = runo_lines(key)
    outgoing = {unit: [] for unit in UNITS}
    for unit, row in runo_calls(day, key, users, lines):
        if row['type'] == 'outgoing':
            _, caller = lines[canonical(row['name'])]
            start = datetime.fromtimestamp(row['start'], IST).replace(tzinfo=None)
            outgoing[unit].append((row['id'], caller, row['customer'], start, row['tag'], row['duration']))
    return {unit: (rows, len(rows), 'Existing Runo call pipeline') for unit, rows in outgoing.items()}


def write_workbook(path, day, unit, results):
    rows = [row for row in results['customers'] if row[0] == unit]
    coverage = results['units'][unit]
    counts = Counter(row[8] for row in rows)
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = 'No Show Follow-up'
    sheet.sheet_view.showGridLines = False
    sheet.append([f'{unit} | No Show Follow-up', day.isoformat()])
    sheet.append(['Unique clients', 'No-show appointments', 'Attempted', 'Connected',
                  'Attempted & not connected', 'No attempt', 'Phone review', 'Client ID missing',
                  'Callback pending'])
    connected = counts['Attempted & connected']
    unconnected = counts['Attempted & not connected']
    missing = sum(not row[1] for row in rows)
    attempted_pending = counts['Attempted · outcome pending']
    pending = attempted_pending + counts['Pending · incomplete call log']
    sheet.append([len(rows) - missing, sum(row[2] for row in rows),
                  connected + unconnected + attempted_pending, connected, unconnected,
                  counts['Team did not attempt'], counts['Phone needs review'], missing, pending])
    sheet.append([f"Runo outbound coverage: {coverage['available']}/{coverage['reported']}",
                  f"Unusable outbound numbers: {coverage['unmatchable']}"])
    sheet.append([])
    sheet.append(HEADERS)
    for row in rows:
        sheet.append(row)
    for index in (1, 2, 6):
        sheet.row_dimensions[index].height = 31
        for cell in sheet[index]:
            cell.fill = PatternFill('solid', fgColor='17434B')
            cell.font = Font(color='FFFFFF', bold=True)
            cell.alignment = Alignment(vertical='center', wrap_text=True)
    for index, width in enumerate((35, 20, 23, 18, 31, 20, 26, 16, 30, 17, 17, 15, 15), 1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.auto_filter.ref = f'A6:M{6 + len(rows)}'
    sheet.freeze_panes = 'C7'
    workbook.save(path)
    checked = load_workbook(path, read_only=True, data_only=True)
    try:
        report = checked.active
        if (report['B1'].value != day.isoformat() or report['A1'].value != f'{unit} | No Show Follow-up'
                or list(report.values)[6:] != [tuple(None if v == "" else v for v in row) for row in rows]):
            raise ValueError('Saved workbook failed its unit or row validation.')
    finally:
        checked.close()


def delivery_config():
    from green_api_daily_sales import endpoint, green_request, setting

    settings = ('GREEN_API_RUNO_COIMBATORE_NUMBER', 'GREEN_API_RUNO_ARUN_NUMBER',
                'GREEN_API_RECIPIENT_NUMBER', 'GREEN_API_ADDITIONAL_NUMBERS')
    numbers = {line.strip().lstrip('+') for name in settings
               for line in os.environ.get(name, '').splitlines() if line.strip()}
    by_hash = {sha256(number.encode()).hexdigest(): number for number in numbers
               if re.fullmatch(r'91[0-9]{10}', number)}
    recipients = {}
    for unit, fingerprint in ROUTING.items():
        if fingerprint not in by_hash:
            raise ValueError(f'{unit} approved WhatsApp recipient is missing from the existing secrets.')
        recipients[unit] = by_hash[fingerprint]
    api = endpoint('GREEN_API_URL')
    media = endpoint('GREEN_API_MEDIA_URL')
    instance = setting('GREEN_API_INSTANCE_ID', r'[0-9]+')
    credential = setting('GREEN_API_TOKEN', r'[A-Za-z0-9_-]+')
    if green_request(f'{api}/waInstance{instance}/getStateInstance/{credential}').get('stateInstance') != 'authorized':
        raise ValueError('WhatsApp instance is not authorized.')
    return recipients, f'{media}/waInstance{instance}/sendFileByUpload/{credential}'


def deliver(day, paths, config):
    from cloud_delivery_policy import require_morning_delivery
    from green_api_daily_sales import GITHUB_TOKEN_PATTERN, create_tag, green_request, setting

    if day != datetime.now(IST).date() - timedelta(days=1):
        raise ValueError('Delivery requires yesterday’s IST report date.')
    recipients, endpoint_url = config
    token = setting('GH_TOKEN', GITHUB_TOKEN_PATTERN)
    commit = setting('GITHUB_SHA', r'[a-f0-9]{40}')
    failed = []
    for unit, path in paths.items():
        require_morning_delivery(datetime.now(IST))
        try:
            tag = f'appointment-noshow-{unit.lower()}-whatsapp-attempt-{day}'
            if not create_tag(token, commit, tag):
                print(f'{unit} already has a delivery attempt for {day}.')
                continue
            require_morning_delivery(datetime.now(IST))
            response = green_request(endpoint_url, [
                '--form-string', f'chatId={recipients[unit]}@c.us',
                '--form', f'file=@{path};type=application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            ])
            if not response.get('idMessage'):
                raise ValueError('WhatsApp acceptance unconfirmed.')
            print(f'{unit} workbook accepted by WhatsApp.')
        except Exception:
            failed.append(unit)
    if failed:
        raise ValueError('Check WhatsApp or the delivery claim for ' + ' and '.join(failed) + '.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('export', type=Path)
    parser.add_argument('report_day', type=date.fromisoformat)
    parser.add_argument('--send', action='store_true')
    parser.add_argument('--daily-only', action='store_true', help='Require the single-day export')
    args = parser.parse_args()
    try:
        config = delivery_config()
        key = os.environ.get('RUNO_API_KEY', '').strip()
        if not key:
            raise ValueError('Runo API key is unavailable.')
        sources = runo_sources(args.report_day, key)
        results = summarize(appointments(args.export, args.report_day, args.daily_only), args.report_day, sources)
        paths = {}
        for unit in UNITS:
            path = args.export.parent / f'{unit}_No_Show_Followup_{args.report_day}.xlsx'
            write_workbook(path, args.report_day, unit, results)
            paths[unit] = path
            coverage = results['units'][unit]
            print(f"{unit} workbook validated with {coverage['available']}/{coverage['reported']} "
                  f"matchable outbound calls ({coverage['unmatchable']} unusable numbers).")
        if args.send:
            deliver(args.report_day, paths, config)
    except (ValueError, RuntimeError) as error:
        if str(error).startswith(('Coimbatore approved', 'Madurai approved', 'Check WhatsApp', 'WhatsApp instance',
                                  'Daily report delivery')):
            print(str(error))
        else:
            print(f'Appointment report job stopped ({type(error).__name__}).')
        raise SystemExit(1) from None
    except Exception as error:
        print(f'Appointment report job stopped ({type(error).__name__}).')
        raise SystemExit(1) from None


if __name__ == '__main__':
    main()
