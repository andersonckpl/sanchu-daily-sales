"""Authorization for the cloud Madurai scorecard and its WhatsApp sender."""
from datetime import date, datetime, time
import json
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

PILOT_DATE = date(2026, 11, 20)
PILOT_TAG = 'daily-sales-whatsapp-pilot-delivered-2026-11-20'
PILOT_TIME = time(10, 10)
SALES_DELIVERY_TIME = time(9)
IST = ZoneInfo('Asia/Kolkata')
REPO = 'andersonckpl/sanchu-daily-sales'


def india_now():
    return datetime.now(IST)


def send_allowed(now, pilot_delivered):
    if now.date() == PILOT_DATE:
        return now.time() >= PILOT_TIME
    return now.date() > PILOT_DATE and pilot_delivered and now.time() >= SALES_DELIVERY_TIME


def pilot_verified(token):
    ref = 'refs/tags/' + PILOT_TAG
    request = Request(
        'https://api.github.com/repos/' + REPO + '/git/ref/tags/' + PILOT_TAG,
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
