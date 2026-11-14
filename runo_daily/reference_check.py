"""Compare API data with aggregate fingerprints from the user's normal export."""
from collections import Counter
from datetime import date, datetime, timezone
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import time

try:
    from .api_check import CheckError, IST, MAX_PAGES, NAMES, canonical, duration_kind, duration_seconds, get, users_map
except ImportError:
    from api_check import CheckError, IST, MAX_PAGES, NAMES, canonical, duration_kind, duration_seconds, get, users_map


def digest(items):
    values = sorted(json.dumps(item, separators=(',', ':'), ensure_ascii=True) for item in items)
    return hashlib.sha256('\n'.join(values).encode()).hexdigest()


def fingerprints(rows):
    result = {}
    for prefix, records in (('all', rows), ('selected', [r for r in rows if r['selected']])):
        result[prefix + '_count'] = len(records)
        result[prefix + '_ids'] = digest([r['id'] for r in records])
        result[prefix + '_zero_duration_ids'] = digest([r['id'] for r in records if r['duration'] == 0])
        result[prefix + '_positive_durations'] = digest([[r['id'], format(Decimal(str(r['duration'])).normalize(), 'f')]
                                                       for r in records if r['duration'] is not None and r['duration'] > 0])
        result[prefix + '_timestamps'] = digest([[r['id'], r['start']] for r in records])
        result[prefix + '_callers'] = digest([[r['id'], r['caller']] for r in records])
        result[prefix + '_types_tags'] = digest([[r['id'], r['type'], r['tag']] for r in records])
    return result


def hypothesis(rows):
    """A comparison hypothesis only. Not a production missing-value policy."""
    converted = []
    for original in rows:
        row = dict(original)
        if row['duration'] is None:
            row['duration'] = 0
        if row['tag'] is None:
            if row['type'] in ('incoming', 'outgoing') and row['duration'] > 0:
                row['tag'] = 'answered'
            elif row['type'] == 'missed' or (row['type'] == 'outgoing' and row['duration'] == 0):
                row['tag'] = 'unanswered'
        converted.append(row)
    return converted


def compare(reference, rows):
    direct = fingerprints(rows)
    candidate = fingerprints(hypothesis(rows))
    expected = reference['fingerprints']
    return {'direct_match': {key: direct.get(key) == value for key, value in expected.items()},
            'hypothesis_match': {key: candidate.get(key) == value for key, value in expected.items()},
            'reference_match_under_hypothesis': candidate == expected}


def fetch_rows(day, users, fetch):
    rows, seen = [], set()
    total = None
    deadline = time.monotonic() + 180
    for page in range(1, MAX_PAGES + 1):
        if time.monotonic() > deadline:
            raise CheckError('comparison_time_limit')
        payload = fetch('/call/logs', {'date': str(day), 'pageNo': page,
                                     'processName': 'all', 'isLatestOnly': 'false'})
        data = payload.get('data', {})
        metadata = data.get('metadata')
        if not isinstance(metadata, list) or len(metadata) != 1 or type(metadata[0].get('total')) is not int:
            raise CheckError('comparison_metadata_invalid')
        count = metadata[0]['total']
        if count < 0 or count > MAX_PAGES * 100 or (total is not None and count != total):
            raise CheckError('comparison_count_invalid_or_changed')
        total = count
        records = data.get('data')
        if not isinstance(records, list) or len(records) > 100:
            raise CheckError('comparison_page_invalid')
        for raw in records:
            if not raw.get('callId') or not raw.get('callerId'):
                raise CheckError('comparison_identity_missing')
            identity = str(raw['callId'])
            if identity in seen:
                raise CheckError('comparison_duplicate_call')
            seen.add(identity)
            caller = str(raw['callerId'])
            user = users.get(caller)
            if not user or canonical(raw.get('calledBy')) != canonical(user['name']):
                raise CheckError('comparison_user_mapping_differs')
            start = raw.get('startTime')
            if type(start) not in (int, float) or int(start) != start:
                raise CheckError('comparison_start_timestamp_invalid')
            if datetime.fromtimestamp(start, timezone.utc).astimezone(IST).date() != day:
                raise CheckError('comparison_date_differs')
            duration = None if raw.get('duration') is None else duration_seconds(raw['duration'])
            call_type = canonical(raw.get('type'))
            if call_type not in ('incoming', 'outgoing', 'missed'):
                raise CheckError('comparison_unknown_call_type')
            tag = canonical(raw['tag']) if raw.get('tag') is not None else None
            if tag not in (None, 'answered', 'unanswered', 'personal'):
                raise CheckError('comparison_unknown_call_tag')
            rows.append({'id': identity, 'caller': caller, 'start': int(start), 'duration': duration,
                         'type': call_type, 'tag': tag,
                         'selected': canonical(user['name']) in {canonical(n) for n in NAMES}})
        if len(rows) == total:
            return rows
        if not records or len(rows) > total:
            raise CheckError('comparison_pagination_incomplete')
    raise CheckError('comparison_page_limit')


def main():
    root = Path(__file__).resolve().parent
    reference = json.loads((root / 'reference_2026-11-13.json').read_text())
    day = date.fromisoformat(reference['date'])
    result = {'status': 'held', 'reference_date': str(day), 'raw_calls_uploaded': False,
              'report_requests': 0, 'schedule_changed': False, 'production_normalization_enabled': False}
    try:
        if day >= datetime.now(IST).date():
            raise CheckError('reference_date_not_completed')
        key = os.environ.get('RUNO_API_KEY', '').strip()
        if not key:
            raise CheckError('RUNO_API_KEY_missing')
        users = users_map(get('/user', key))
        rows = fetch_rows(day, users, lambda path, query: get(path, key, query))
        result.update(compare(reference, rows))
        result['api_call_count'] = len(rows)
        result['api_selected_call_count'] = sum(r['selected'] for r in rows)
        cases = Counter((r['type'], r['tag'], r['selected']) for r in rows if r['duration'] is None)
        result['missing_duration_cases'] = [{'type': t, 'tag': tag, 'selected_units': selected, 'count': count}
                                             for (t, tag, selected), count in cases.items()]
        matched = result['reference_match_under_hypothesis']
        result['status'] = 'reference_comparison_matched' if matched else 'reference_comparison_differs'
        print('RUNO REFERENCE CHECK: ' + result['status'] + '. No production rule or schedule enabled.')
        return 0 if matched else 1
    except Exception as error:
        result['reason'] = str(error) if isinstance(error, CheckError) else type(error).__name__
        print('RUNO REFERENCE HOLD: ' + result['reason'] + '. No automatic retry.')
        return 1
    finally:
        output = root / 'check-output'
        output.mkdir(exist_ok=True)
        (output / 'Runo_Reference_Check.json').write_text(json.dumps(result, indent=2) + '\n')


if __name__ == '__main__':
    raise SystemExit(main())
