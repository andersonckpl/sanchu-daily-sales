"""Build the usual Madurai call analysis from validated, API-derived phone calls."""
import argparse
import csv
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from time import monotonic
from zoneinfo import ZoneInfo

try:
    from .api_check import CheckError, IST, NAMES, canonical, get, users_map
    from .reference_check import fetch_rows, fingerprints
    from . import analysis_engine as engine
    from .public_copy import Masker, mask_csv, mask_workbook
except ImportError:
    from api_check import CheckError, IST, NAMES, canonical, get, users_map
    from reference_check import fetch_rows, fingerprints
    import analysis_engine as engine
    from public_copy import Masker, mask_csv, mask_workbook

ROOT = Path(__file__).resolve().parent


def phone_calls(rows, *, allow_missing_outbound_customer=False):
    result = []
    excluded = 0
    for original in rows:
        row = dict(original)
        if row['type'] is None and row['duration'] is None and not row.get('invalid_duration'):
            excluded += 1
            continue
        if row['type'] not in ('incoming', 'outgoing', 'missed'):
            raise CheckError('unsupported_nonempty_call_type')
        if row['duration'] is None or row.get('invalid_duration'):
            raise CheckError('phone_call_duration_unavailable')
        if int(row['duration']) != row['duration']:
            raise CheckError('fractional_duration_requires_export_comparison')
        row['duration'] = int(row['duration'])
        if row['tag'] is None:
            if row['type'] in ('incoming', 'outgoing') and row['duration'] > 0:
                row['tag'] = 'answered'
            elif row['type'] == 'missed' and row['duration'] == 0:
                row['tag'] = 'unanswered'
            else:
                raise CheckError('call_tag_cannot_be_established')
        if row['tag'] not in ('answered', 'unanswered', 'personal'):
            raise CheckError('unsupported_call_tag')
        if row['type'] == 'missed' and (row['duration'] != 0 or row['tag'] != 'unanswered'):
            raise CheckError('missed_call_fields_conflict')
        if row['tag'] == 'unanswered' and row['duration'] != 0:
            raise CheckError('unanswered_call_duration_conflicts')
        if row['selected']:
            customer_required = not (allow_missing_outbound_customer and row['type'] == 'outgoing')
            if not row.get('line_phone') or (customer_required and not row.get('customer')):
                raise CheckError('selected_call_phone_mapping_missing')
        result.append(row)
    return sorted(result, key=lambda r: (r['start'], r['id'])), excluded


def engine_calls(rows):
    selected = [r for r in rows if r['selected']]
    names = {canonical(n): n for n in NAMES}
    calls = []
    for index, row in enumerate(selected, 2):
        start = datetime.fromtimestamp(row['start'], IST).replace(tzinfo=None)
        name = names.get(canonical(row.get('name')))
        if not name:
            raise CheckError('selected_unit_name_differs')
        calls.append({'id': row['id'], 'row': index, 'name': name, 'group': 'Madurai',
                      'caller_id': row['caller'], 'line_phone': row['line_phone'],
                      'customer': row['customer'], 'start': start,
                      'end': start + timedelta(seconds=row['duration']), 'seconds': row['duration'],
                      'type': row['type'], 'tag': row['tag']})
    return calls


def measures(calls, details):
    return {'selected_call_count': len(calls),
            'total_outbound_calls': sum(c['type'] == 'outgoing' for c in calls),
            'total_inbound_calls': sum(c['type'] in ('incoming', 'missed') for c in calls),
            'inbound_answered': sum(c['type'] == 'incoming' and c['tag'] == 'answered' for c in calls),
            'missed_inbound': len(details),
            'possible_busy_overlap': sum(d['overlap'] is not None for d in details),
            'callback_attempted': sum(d['first'] is not None for d in details),
            'callback_connected': sum(d['connected'] is not None for d in details),
            'customer_return_only': sum(d['customer_return'] is not None and d['outbound_attempt'] is None
                                        for d in details)}


def month_inbound(day, records, users, fetch, line_names):
    """Collect completed IST dates and retain only the workbook's inbound rows."""
    first = day.replace(day=1)
    history = [day - timedelta(days=offset) for offset in range(1, day.day)]
    names = {canonical(name): name for name in line_names}
    deadline = monotonic() + 240

    def historical(day):
        def bounded_fetch(path, query):
            if monotonic() >= deadline:
                raise CheckError('runo_mtd_history_time_limit')
            return fetch(path, query)

        try:
            return day, fetch_rows(day, users, bounded_fetch, include_phones=True)
        except (CheckError, OSError, ValueError):
            return day, None

    by_date = {day: records}
    with ThreadPoolExecutor(max_workers=3) as executor:
        by_date.update(executor.map(historical, history))
    rows = {}
    missing = []
    for requested, source in sorted(by_date.items()):
        if source is None:
            missing.append(requested)
            continue
        for call in source:
            name = names.get(canonical(call.get('name')))
            if not name or call['type'] not in ('incoming', 'missed'):
                continue
            stamp = datetime.fromtimestamp(call['start'], IST).replace(tzinfo=None)
            if not first <= stamp.date() <= day:
                raise CheckError('runo_mtd_call_date_differs')
            rows[call['id']] = (call['id'], stamp, call['type'], call['tag'], call['duration'],
                                call['caller'], name, call.get('line_phone'), call.get('customer'))
    return sorted(rows.values(), key=lambda row: (row[1], row[0])), missing


def file_details(paths):
    return {p.name: {'bytes': p.stat().st_size, 'sha256': hashlib.sha256(p.read_bytes()).hexdigest()}
            for p in paths}


def mask_outputs(names, full, output):
    """Copy the build into the uploaded folder with phone numbers and Runo identifiers removed."""
    masker = Masker()
    for name in sorted(names):
        mask = mask_csv if name.endswith('.csv') else mask_workbook
        mask(full / name, output / name, masker)
    return file_details([output / name for name in names])


def build(day, records, output, *, mtd=None):
    from openpyxl import load_workbook
    rows, excluded = phone_calls(records)
    if not rows:
        raise CheckError('no_phone_calls_available')
    calls = engine_calls(rows)
    day_calls, details = engine.analyze(calls, day)
    metrics = measures(day_calls, details)
    reference = json.loads((ROOT / 'reference_2026-11-13.json').read_text())
    reference_verified = None
    if str(day) == reference['date']:
        reference_verified = fingerprints(rows) == reference['fingerprints']
        reference_calls, reference_details = engine.analyze(calls, day, include_customer_returns=False)
        baseline = measures(reference_calls, reference_details)
        expected = reference['analysis_expected']
        if not reference_verified or {key: baseline[key] for key in expected} != expected:
            raise CheckError('supplied_export_or_analysis_comparison_differs')
    output.mkdir(parents=True, exist_ok=True)
    csv_path = output / ('Runo Calls Madurai ' + str(day) + '.csv')
    with csv_path.open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(['Call Id', 'Call Start Date (IST)', 'Call Type', 'Call Tag', 'Duration (in Sec)',
                         'Caller ID', 'Caller Name', 'Caller Phone Number', 'Phone'])
        for c in calls:
            writer.writerow([c['id'], c['start'].isoformat(sep=' '), c['type'], c['tag'], c['seconds'],
                             c['caller_id'], c['name'], c['line_phone'], c['customer']])
    workbook = output / ('Daily Runo Analysis ' + str(day) + '.xlsx')
    engine.make_workbook(day_calls, details, day, workbook, mtd=mtd)
    saved = load_workbook(workbook, read_only=True, data_only=True)
    try:
        expected = engine.DAILY_TABS + ([engine.MTD_TAB] if mtd is not None else [])
        if saved.sheetnames != expected:
            raise CheckError('analysis_workbook_tabs_differ')
        if saved['Summary']['B6'].value != metrics['inbound_answered'] or saved['Summary']['C6'].value != metrics['missed_inbound']:
            raise CheckError('analysis_workbook_totals_differ')
        summary = saved['Summary']
        for cell, metric in (('D6', 'total_inbound_calls'), ('F6', 'total_outbound_calls'),
                             ('G6', 'selected_call_count'), ('C11', 'callback_attempted'),
                             ('D11', 'callback_connected'), ('K11', 'customer_return_only')):
            if summary[cell].value != metrics[metric]:
                raise CheckError('analysis_workbook_totals_differ')
    finally:
        saved.close()
    files = file_details((csv_path, workbook))
    if any(v['bytes'] > 10_000_000 for v in files.values()):
        raise CheckError('runo_output_size_limit')
    return {'report_date': str(day), 'scope': list(NAMES), 'all_phone_call_count': len(rows),
            'excluded_untyped_entries': excluded, 'metrics': metrics, 'files': files,
            'source': 'Runo API call logs', 'contains_ai_transcripts': False,
            'supplied_export_comparison_verified': reference_verified}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--date', type=date.fromisoformat)
    parser.add_argument('--full-dir', type=Path, help='Keep the unmasked files here for encryption; never upload this folder')
    args = parser.parse_args()
    today = datetime.now(IST).date()
    day = args.date or today - timedelta(days=1)
    output = ROOT / 'cloud-output'
    if output.exists():
        shutil.rmtree(output)
    output.mkdir(mode=0o700)
    result = {'status': 'held', 'report_date': str(day), 'report_requests': 0,
              'schedule_changed': False, 'message_sent': False}
    try:
        if day >= today:
            raise CheckError('choose_a_completed_ist_day')
        key = os.environ.get('RUNO_API_KEY', '').strip()
        if not key:
            raise CheckError('RUNO_API_KEY_missing')
        users = users_map(get('/user', key))
        fetch = lambda path, query: get(path, key, query)
        records = fetch_rows(day, users, fetch, include_phones=True)
        mtd = month_inbound(day, records, users, fetch, NAMES)
        with TemporaryDirectory() as temporary:
            full = args.full_dir or Path(temporary)
            built = build(day, records, full, mtd=mtd)
            result.update(built, files=mask_outputs(built['files'], full, output), phone_numbers_masked=True)
        result.update(mtd_inbound_calls=len(mtd[0]), mtd_missing_dates=[str(date) for date in mtd[1]])
        print(f'Madurai MTD inbound: {len(mtd[0])} calls; {len(mtd[1])} unavailable dates.')
        if args.date is None and datetime.now(IST).date() != today:
            raise CheckError('india_date_changed_during_daily_build')
        result.update(status='passed', prepared_at_IST=datetime.now(IST).isoformat())
        print('RUNO CLOUD BUILD PASSED: analysis and selected-unit CSV validated. No message sent.')
        return 0
    except Exception as error:
        result['reason'] = str(error) if isinstance(error, CheckError) else type(error).__name__
        print('RUNO CLOUD HOLD: ' + result['reason'] + '. No automatic retry.')
        return 1
    finally:
        if result['status'] != 'passed':
            for path in output.iterdir():
                if path.is_file():
                    path.unlink()
        (output / 'Runo_Cloud_Result.json').write_text(json.dumps(result, indent=2) + '\n')


if __name__ == '__main__':
    raise SystemExit(main())
