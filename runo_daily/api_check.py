"""Read-only Runo API preflight; output counts only, never customer call records."""
import argparse
from datetime import date, datetime, timedelta, timezone
import json
import math
import os
from pathlib import Path
import re
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, HTTPRedirectHandler, build_opener
from zoneinfo import ZoneInfo

IST = ZoneInfo('Asia/Kolkata')
NAMES = ('Sanchu Madurai', 'Sanchu Madurai Petstore')
MAX_PAGES = 100
MAX_RESPONSE = 5 * 1024 * 1024


class CheckError(Exception):
    pass


def canonical(value):
    return ' '.join(str(value or '').split()).casefold()


def normalize_phone(value):
    digits = re.sub(r'\D', '', str(value or ''))
    return digits[2:] if len(digits) == 12 and digits.startswith('91') else digits


def duration_kind(value):
    if value is None:
        return 'missing_or_null'
    if type(value) in (int, float):
        return 'number'
    if isinstance(value, str):
        if re.fullmatch(r'\d+(?:\.\d+)?', value.strip()):
            return 'numeric_text'
        if re.fullmatch(r'\d+:\d+(?::\d+)?', value.strip()):
            return 'clock_text'
        return 'other_text'
    return 'other_type'


def duration_seconds(value):
    kind = duration_kind(value)
    if kind == 'numeric_text':
        value = float(value.strip())
    elif kind != 'number':
        raise CheckError('call_duration_invalid_' + kind)
    if not math.isfinite(value) or value < 0:
        raise CheckError('call_duration_invalid_negative_or_nonfinite')
    return value


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise CheckError('api_redirect_rejected')


def get(path, key, query=None):
    if path not in ('/user', '/call/logs'):
        raise CheckError('unapproved_api_path')
    url = 'https://api.runo.in/v1' + path
    if query:
        url += '?' + urlencode(query)
    request = Request(url, method='GET', headers={'Auth-Key': key, 'Accept': 'application/json',
                                                'User-Agent': 'SanchuRunoReadOnlyCheck'})
    with build_opener(NoRedirects()).open(request, timeout=25) as response:
        raw = response.read(MAX_RESPONSE + 1)
    if len(raw) > MAX_RESPONSE:
        raise CheckError('api_response_too_large')
    data = json.loads(raw)
    if not isinstance(data, dict) or data.get('statusCode') != 0:
        raise CheckError('api_response_not_successful')
    return data


def users_map(payload):
    users = payload.get('data')
    if not isinstance(users, list):
        raise CheckError('unexpected_users_schema')
    result = {}
    for user in users:
        if not isinstance(user, dict) or not user.get('userId') or not user.get('name'):
            raise CheckError('incomplete_user_identity')
        identity = str(user['userId'])
        if identity in result:
            raise CheckError('duplicate_user_identity')
        result[identity] = user
    wanted = {canonical(name) for name in NAMES}
    matches = [u for u in result.values() if canonical(u['name']) in wanted]
    if len(matches) != len(wanted) or {canonical(u['name']) for u in matches} != wanted:
        raise CheckError('madurai_and_petstore_users_not_uniquely_available')
    if any(not isinstance(u.get('phoneNumber'), str) or not u['phoneNumber'].strip() for u in matches):
        raise CheckError('target_user_phone_mapping_missing')
    return result


def collect(day, users, fetch, diagnostics=None):
    if diagnostics is None:
        diagnostics = {}
    seen = set()
    selected = 0
    declared_total = None
    wanted = {canonical(name) for name in NAMES}
    deadline = time.monotonic() + 180
    for page in range(1, MAX_PAGES + 1):
        if time.monotonic() > deadline:
            raise CheckError('api_pagination_time_limit')
        payload = fetch('/call/logs', {'date': str(day), 'pageNo': page,
                                     'processName': 'all', 'isLatestOnly': 'false'})
        data = payload.get('data')
        if not isinstance(data, dict) or not isinstance(data.get('data'), list):
            raise CheckError('unexpected_call_logs_schema')
        metadata = data.get('metadata')
        if not isinstance(metadata, list) or len(metadata) != 1 or not isinstance(metadata[0], dict):
            raise CheckError('call_count_metadata_missing')
        total = metadata[0].get('total')
        if type(total) is not int or total < 0 or total > MAX_PAGES * 100:
            raise CheckError('call_count_metadata_invalid')
        if declared_total is None:
            declared_total = total
        if declared_total != total:
            raise CheckError('call_count_changed_during_pagination')
        rows = data['data']
        if len(rows) > 100:
            raise CheckError('unexpected_page_size')
        for row in rows:
            if not isinstance(row, dict) or not row.get('callId') or not row.get('callerId'):
                raise CheckError('call_or_caller_identity_missing')
            identity = str(row['callId'])
            if identity in seen:
                raise CheckError('duplicate_call_or_repeated_page')
            seen.add(identity)
            user = users.get(str(row['callerId']))
            if user is None:
                raise CheckError('caller_not_resolved_to_company_user')
            if canonical(row.get('calledBy')) != canonical(user['name']):
                raise CheckError('caller_name_mapping_differs')
            start = row.get('startTime')
            if type(start) not in (int, float):
                raise CheckError('call_timestamp_not_numeric')
            try:
                actual = datetime.fromtimestamp(start, timezone.utc).astimezone(IST).date()
            except (ValueError, OverflowError, OSError):
                raise CheckError('call_timestamp_invalid') from None
            if actual != day:
                raise CheckError('call_timestamp_outside_requested_ist_day')
            kind = duration_kind(row.get('duration'))
            diagnostics[kind] = diagnostics.get(kind, 0) + 1
            # Numeric text retains the documented seconds unit. Do not infer a
            # zero for missing durations or guess clock-text units.
            duration_seconds(row.get('duration'))
            if not isinstance(row.get('type'), str) or not isinstance(row.get('phoneNumber'), str):
                raise CheckError('call_analysis_fields_missing')
            if 'tag' not in row:
                raise CheckError('call_tag_field_missing')
            selected += canonical(user['name']) in wanted
        if len(seen) == declared_total:
            if not selected:
                raise CheckError('no_selected_unit_calls_for_requested_day')
            return {'company_user_count': len(users), 'selected_user_count': len(wanted),
                    'all_call_count': len(seen), 'selected_call_count': selected,
                    'pages_verified': page, 'requested_ist_date': str(day)}
        if not rows or len(seen) > declared_total:
            raise CheckError('pagination_does_not_reconcile_to_total')
    raise CheckError('api_page_limit_reached')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--date', type=date.fromisoformat)
    args = parser.parse_args()
    today = datetime.now(IST).date()
    day = args.date or today - timedelta(days=1)
    result = {'status': 'held', 'report_requests': 0, 'raw_calls_uploaded': False,
              'schedule_changed': False, 'ai_report_equivalence_verified': False}
    try:
        if day >= today:
            raise CheckError('choose_a_completed_ist_date')
        key = os.environ.get('RUNO_API_KEY', '').strip()
        if not key:
            raise CheckError('RUNO_API_KEY_missing')
        print('Checking Runo API access, company users and paginated past-day calls.', flush=True)
        users = users_map(get('/user', key))
        result['company_user_count'] = len(users)
        result['selected_user_count'] = len(NAMES)
        result['duration_formats_observed'] = {}
        result.update(collect(day, users, lambda path, query: get(path, key, query),
                              result['duration_formats_observed']))
        result['status'] = 'passed'
        print('RUNO API CHECK PASSED. Counts/schema verified; comparison with the usual export is still required.', flush=True)
        return 0
    except HTTPError as error:
        result['reason'] = 'api_http_' + str(error.code)
        print('RUNO API HOLD: HTTP ' + str(error.code) + '. No automatic retry.', flush=True)
        return 1
    except Exception as error:
        result['reason'] = str(error) if isinstance(error, CheckError) else type(error).__name__
        print('RUNO API HOLD: ' + result['reason'] + '. No automatic retry.', flush=True)
        return 1
    finally:
        output = Path(__file__).resolve().parent / 'check-output'
        output.mkdir(exist_ok=True)
        (output / 'Runo_API_Check.json').write_text(json.dumps(result, indent=2) + '\n')


if __name__ == '__main__':
    raise SystemExit(main())
