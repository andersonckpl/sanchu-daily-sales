"""Authorization for the cloud Madurai scorecard and its WhatsApp sender."""
from datetime import date, datetime, time
import json
import os
import sys
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

PILOT_DATE = date(2026, 11, 20)
PILOT_TAG = 'daily-sales-whatsapp-pilot-delivered-2026-11-20'
PILOT_TIME = time(10, 10)
SALES_PREPARATION_TIME = time(8, 40)
SALES_DELIVERY_TIME = time(9)
REVIEW_DELIVERY_TIME = time(7, 44)
MORNING_START = time(3)
MORNING_END = time(10)
IST = ZoneInfo('Asia/Kolkata')
REPO = 'andersonckpl/sanchu-daily-sales'


def india_now():
    return datetime.now(IST)


def morning_window_open(now):
    return MORNING_START < now.astimezone(IST).time() < MORNING_END


class MorningWindowClosed(ValueError):
    pass


def manual_recovery_open(now):
    local = now.astimezone(IST)
    return (os.environ.get('GITHUB_EVENT_NAME') == 'workflow_dispatch'
            and os.environ.get('REPORT_RECOVERY_DATE') == str(local.date())
            and MORNING_END <= local.time() < time(13))


def require_morning_delivery(now):
    if not (morning_window_open(now) or manual_recovery_open(now)):
        raise MorningWindowClosed('Daily report delivery is outside the 03:00–10:00 IST window.')


def send_allowed(now, pilot_delivered):
    if now.date() == PILOT_DATE:
        return now.time() >= PILOT_TIME
    return (now.date() > PILOT_DATE and pilot_delivered and morning_window_open(now)
            and now.time() >= SALES_DELIVERY_TIME)


def sales_preparation_allowed(now, pilot_delivered):
    local = now.astimezone(IST)
    return (send_allowed(local, pilot_delivered)
            or (local.date() > PILOT_DATE and pilot_delivered
                and SALES_PREPARATION_TIME <= local.time() < SALES_DELIVERY_TIME))


def pilot_verified(token, tag=PILOT_TAG):
    ref = 'refs/tags/' + tag
    request = Request(
        'https://api.github.com/repos/' + REPO + '/git/ref/tags/' + tag,
        headers={'Authorization': 'Bearer ' + token, 'Accept': 'application/vnd.github+json',
                 'User-Agent': 'SanchuDailySales', 'X-GitHub-Api-Version': '2022-11-28'},
    )
    try:
        with urlopen(request, timeout=15) as response:
            return json.load(response).get('ref') == ref
    except HTTPError as error:
        if error.code == 404:
            return False
        raise


if __name__ == '__main__':
    args = sys.argv[1:]
    scheduled = os.environ.get('GITHUB_EVENT_NAME') == 'schedule'
    if scheduled:
        now = india_now()
        if not morning_window_open(now):
            sys.exit('Scheduled report held outside the 03:00–10:00 IST window.')
        seconds = int((now.replace(hour=10, minute=0, second=0, microsecond=0) - now).total_seconds())
        if seconds < 1:
            sys.exit('Scheduled report held because its morning window has closed.')
        if args:
            args = ['timeout', '--kill-after=5s', f'{seconds}s', *args]
    if args:
        os.execvp(args[0], args)
