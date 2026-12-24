"""Prepare the Coimbatore workbook from a daily Runo read."""
from datetime import datetime, timedelta

from .analysis_engine import DAILY_TABS, MTD_TAB, analyze, make_workbook
from .api_check import CheckError, IST, canonical, get, users_map
from .cloud_build import month_inbound, phone_calls
from .public_copy import Masker, mask_workbook
from .reference_check import fetch_rows

LINE_NAMES = ('Sanchu Coimbatore', 'Sanchu Coimbatore Petstore')
SITE = 'Coimbatore'


def build(day, records, target, *, mtd=None):
    names = {canonical(name): name for name in LINE_NAMES}
    selected = []
    for row in records:
        name = names.get(canonical(row['name']))
        if name:
            selected.append(dict(row, selected=True, name=name))
    rows, _ = phone_calls(selected)
    calls = []
    for index, row in enumerate(rows, 2):
        start = datetime.fromtimestamp(row['start'], IST).replace(tzinfo=None)
        calls.append({'id': row['id'], 'row': index, 'name': row['name'], 'group': SITE,
                      'caller_id': row['caller'], 'line_phone': row['line_phone'],
                      'customer': row['customer'], 'start': start,
                      'end': start + timedelta(seconds=row['duration']), 'seconds': row['duration'],
                      'type': row['type'], 'tag': row['tag']})
    if calls:
        day_calls, details = analyze(calls, day)
    else:
        day_calls, details = [], []
    make_workbook(day_calls, details, day, target, site_name=SITE, line_names=LINE_NAMES, mtd=mtd)


def download_and_build(day, key, target):
    users = users_map(get('/user', key))
    expected = {canonical(name) for name in LINE_NAMES}
    units = [u for u in users.values() if canonical(u['name']) in expected]
    if {canonical(u['name']) for u in units} != expected or len(units) != len(expected):
        raise CheckError('coimbatore_runo_lines_not_uniquely_available')
    fetch = lambda path, params: get(path, key, params)
    records = fetch_rows(day, users, fetch, include_phones=True)
    mtd = month_inbound(day, records, users, fetch, LINE_NAMES)
    build(day, records, target, mtd=mtd)
    print(f'Coimbatore MTD inbound: {len(mtd[0])} calls; {len(mtd[1])} unavailable dates.')


def verify_workbook(target, day):
    from openpyxl import load_workbook

    with target.open('rb') as stream:
        workbook = load_workbook(stream, read_only=True, data_only=True)
        try:
            if workbook.sheetnames not in (DAILY_TABS, DAILY_TABS + [MTD_TAB]):
                raise CheckError('coimbatore_workbook_tabs_differ')
            summary = workbook['Summary']
            if summary['A1'].value != 'Coimbatore Daily Runo Analysis' or summary['B1'].value != day.strftime('%d %b %Y'):
                raise CheckError('coimbatore_workbook_site_or_date_differs')
            lines = workbook['Phone lines']
            if [lines[f'B{n}'].value for n in (2, 3)] != list(LINE_NAMES):
                raise CheckError('coimbatore_workbook_lines_differ')
            total, outbound, inbound, answered, missed = [summary[f'{col}7'].value for col in 'BCDEF']
            hourly_missed = sum(row[0] for row in workbook['Missed by Hour'].iter_rows(
                min_row=2, max_row=25, min_col=4, max_col=4, values_only=True))
            if total != inbound + outbound or inbound < answered + missed or missed != hourly_missed:
                raise CheckError('coimbatore_workbook_call_totals_differ')
            attempts, connected, no_callback = [summary[f'{col}13'].value for col in 'CDJ']
            if not 0 <= connected <= attempts <= missed or no_callback != missed - attempts:
                raise CheckError('coimbatore_workbook_callback_totals_differ')
            if workbook['Missed call detail'].max_row != missed + 1:
                raise CheckError('coimbatore_workbook_followup_count_differs')
        finally:
            workbook.close()


def main():
    import argparse
    import os
    from pathlib import Path

    parser = argparse.ArgumentParser()
    parser.add_argument('mode', choices=('build', 'send', 'check'))
    parser.add_argument('path', type=Path)
    parser.add_argument('report_date')
    args = parser.parse_args()
    day = datetime.strptime(args.report_date, '%Y-%m-%d').date()
    if args.mode == 'build':
        key = os.environ.get('RUNO_API_KEY', '').strip()
        if not key:
            raise CheckError('RUNO_API_KEY_missing')
        download_and_build(day, key, args.path)
        verify_workbook(args.path, day)
        public = args.path.parent / 'public' / args.path.name
        mask_workbook(args.path, public, Masker())
        verify_workbook(public, day)
        print('Coimbatore workbook validated. The copy for the run artifact is masked.')
    else:
        verify_workbook(args.path, day)
        deliver(args.path, day, check_only=args.mode == 'check')


def deliver(target, day, *, check_only):
    from cloud_delivery_policy import require_morning_delivery
    from green_api_daily_sales import (
        DeliveryHold, GITHUB_TOKEN_PATTERN, PHONE_PATTERN, create_tag, endpoint, green_request, setting,
    )

    number = setting('GREEN_API_RUNO_COIMBATORE_NUMBER', PHONE_PATTERN)
    api = endpoint('GREEN_API_URL')
    media = endpoint('GREEN_API_MEDIA_URL')
    instance = setting('GREEN_API_INSTANCE_ID', r'[0-9]+')
    credential = setting('GREEN_API_TOKEN', r'[A-Za-z0-9_-]+')
    state = green_request(f'{api}/waInstance{instance}/getStateInstance/{credential}')
    if state.get('stateInstance') != 'authorized':
        raise DeliveryHold('Green API instance is not authorized.')
    if check_only:
        print('Coimbatore workbook and WhatsApp connection validated.')
        return
    if day != datetime.now(IST).date() - timedelta(days=1):
        raise DeliveryHold('Coimbatore workbook is no longer for yesterday in IST.')
    token = setting('GH_TOKEN', GITHUB_TOKEN_PATTERN)
    commit = setting('GITHUB_SHA', r'[a-f0-9]{40}')
    require_morning_delivery(datetime.now(IST))
    if not create_tag(token, commit, f'coimbatore-runo-whatsapp-attempt-{day}'):
        print('A Coimbatore WhatsApp send attempt is already recorded for this date.')
        return
    require_morning_delivery(datetime.now(IST))
    response = green_request(
        f'{media}/waInstance{instance}/sendFileByUpload/{credential}',
        ['--form-string', f'chatId={number}@c.us', '--form',
         f'file=@{target};type=application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'],
    )
    if not response.get('idMessage'):
        raise DeliveryHold('Green API acceptance is unconfirmed. Check WhatsApp before retrying.')
    print('Green API accepted the Coimbatore Runo workbook.')


if __name__ == '__main__':
    try:
        main()
    except CheckError as error:
        print('Coimbatore Runo held: ' + str(error))
        raise SystemExit(1) from None
    except Exception as error:
        print('Coimbatore Runo held: ' + type(error).__name__)
        raise SystemExit(1) from None
