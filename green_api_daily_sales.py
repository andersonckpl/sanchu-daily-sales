"""Deliver a validated Madurai scorecard once via Green API."""
import argparse
from datetime import time, timedelta
import hmac
import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import github_scorecard as scorecard
from cloud_delivery_policy import (
    PILOT_DATE, PILOT_TAG, REVIEW_DELIVERY_TIME, SALES_DELIVERY_TIME, india_now, morning_window_open,
    pilot_verified, sales_preparation_allowed, send_allowed,
)

PHONE_PATTERN = r'[1-9][0-9]{7,14}'
DAILY_SALES_REMOVED_SUFFIX = '4392'
# Treat GitHub installation tokens as opaque HTTP Bearer credentials.
GITHUB_TOKEN_PATTERN = r'[A-Za-z0-9._~+/-]+=*'


class DeliveryHold(RuntimeError):
    """A safe explanation for a workflow hold."""


def review_allowed(now, pilot_delivered):
    return (pilot_delivered and now.date() > PILOT_DATE
            and morning_window_open(now)
            and now.time() >= REVIEW_DELIVERY_TIME)


def setting(name, pattern):
    value = os.environ.get(name, '').strip()
    if not re.fullmatch(pattern, value):
        raise DeliveryHold('Missing or invalid setting ' + name)
    return value


def endpoint(name):
    host = setting(name, r'https://[A-Za-z0-9.-]+/?')[8:].rstrip('/').lower()
    domains = ('greenapi.com', 'green-api.com')
    if not any(host == domain or host.endswith('.' + domain) for domain in domains):
        raise DeliveryHold('Unexpected Green API host in ' + name)
    return 'https://' + host


def green_request(url, fields=(), timeout=60):
    # Only the read-only instance check is retried. A timed-out upload could have
    # reached the provider, so its caller retains the claim and sends it once.
    health_check = not fields and '/getStateInstance/' in url
    for attempt in range(3 if health_check else 1):
        result = subprocess.run(
            ['curl', '--disable', '--silent', '--fail', '--connect-timeout', '15',
             '--max-time', str(min(timeout, 12) if health_check else timeout),
             '--proto', '=https', '--write-out', '\n%{http_code}', *fields, '--url', url],
            capture_output=True, check=False,
        )
        body, _, status = result.stdout.rpartition(b'\n')
        if not result.returncode:
            data = json.loads(body)
            if not isinstance(data, dict):
                raise DeliveryHold('Unexpected Green API response.')
            return data
        http = status.decode('ascii', errors='replace')
        http = http if re.fullmatch(r'[1-5][0-9]{2}', http) else 'unavailable'
        transient = (http in {'408', '425', '429', '500', '502', '503', '504'}
                     or result.returncode in {6, 7, 28, 35, 52, 55, 56})
        operation = 'instance check' if health_check else 'request'
        reason = f'Green API {operation} failed (HTTP {http}, curl exit {result.returncode}).'
        if not health_check or not transient or attempt == 2:
            raise DeliveryHold(reason)
        print(reason + ' Retrying the read-only check.', flush=True)
        sleep(5 * (attempt + 1))


def recipients():
    primary = setting('GREEN_API_RECIPIENT_NUMBER', PHONE_PATTERN)
    extras = [line.strip() for line in os.environ.get('GREEN_API_ADDITIONAL_NUMBERS', '').splitlines() if line.strip()]
    if any(not re.fullmatch(PHONE_PATTERN, number) for number in extras):
        raise DeliveryHold('Additional numbers must be international digits only, one number per line.')
    return list(dict.fromkeys([primary, *extras]))


def daily_sales_recipients(*, is_pilot):
    numbers = recipients()
    if is_pilot:
        if len(numbers) != 3:
            raise DeliveryHold('The Daily Sales pilot requires three distinct recipients.')
        return numbers

    retained = [number for number in numbers if not number.endswith(DAILY_SALES_REMOVED_SUFFIX)]
    if len(retained) != 2 or len(numbers) not in (2, 3):
        raise DeliveryHold('Expected two Daily Sales recipients after applying the roster change.')
    return retained


def madurai_priority_recipients(*, is_pilot):
    numbers = daily_sales_recipients(is_pilot=is_pilot)
    if is_pilot:
        return numbers

    old_number, new_number = setting(
        'MADURAI_PRIORITY_RECIPIENT_SWAP', f'{PHONE_PATTERN}:{PHONE_PATTERN}'
    ).split(':')
    if old_number in numbers and new_number not in numbers:
        return [new_number if number == old_number else number for number in numbers]
    if old_number not in numbers and new_number in numbers:
        return numbers
    raise DeliveryHold('Madurai priority recipient swap does not match the expected roster.')


def create_tag(token, commit, tag):
    request = Request(
        scorecard.API + '/git/refs',
        data=json.dumps({'ref': 'refs/tags/' + tag, 'sha': commit}).encode(),
        headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json',
                 'Accept': 'application/vnd.github+json', 'User-Agent': 'SanchuDailySales',
                 'X-GitHub-Api-Version': '2022-11-28'},
        method='POST',
    )
    try:
        with urlopen(request, timeout=20) as response:
            if response.status != 201:
                raise DeliveryHold('Could not record the delivery attempt.')
    except HTTPError as error:
        if error.code not in (409, 422):
            raise
        existing = scorecard.request('/git/ref/tags/' + tag, token)
        if existing.get('ref') == 'refs/tags/' + tag:
            return False
        raise
    return True


def claim_delivery(token, commit, delivery_day, recipient, credential, *, review=False):
    # Create-only ref is the persistent record. A second run cannot acquire it.
    chat_key = hmac.digest(credential.encode(), recipient.encode(), 'sha256').hex()[:32]
    report = 'daily-review' if review else 'daily-sales'
    return create_tag(token, commit, f'{report}-whatsapp-attempt-{delivery_day}-{chat_key}')


def verify_pilot_receipts(url, outgoing):
    pending = dict(outgoing)
    deadline = monotonic() + 8 * 60
    while pending and monotonic() < deadline:
        for chat, message_id in list(pending.items()):
            payload = json.dumps({'chatId': chat, 'idMessage': message_id})
            try:
                message = green_request(
                    url, ['--header', 'Content-Type: application/json', '--data', payload],
                    timeout=12,
                )
            except (RuntimeError, ValueError, OSError):
                continue
            if (message.get('idMessage') == message_id and message.get('chatId') == chat
                    and message.get('type') == 'outgoing' and message.get('sendByApi') is True
                    and message.get('statusMessage') in ('delivered', 'read')):
                del pending[chat]
        if pending and monotonic() < deadline:
            sleep(15)
    if pending:
        raise DeliveryHold(f'Pilot receipt unconfirmed for {len(pending)} chat(s). Recurring delivery remains paused.')


def main(*, review=False, replacement_only_on=None):
    now = india_now()
    delivery_day = now.date()
    if replacement_only_on is not None and replacement_only_on != delivery_day.isoformat():
        raise DeliveryHold('The targeted send date must match today in IST.')
    token = setting('GH_TOKEN', GITHUB_TOKEN_PATTERN)
    delivered = delivery_day > PILOT_DATE and pilot_verified(token)
    policy = review_allowed if review else send_allowed

    def can_deliver():
        current = india_now()
        return current.date() == delivery_day and policy(current, delivered)

    def can_prepare():
        current = india_now()
        return current.date() == delivery_day and sales_preparation_allowed(current, delivered)

    preparation_allowed = review_allowed if review else sales_preparation_allowed
    if not preparation_allowed(now, delivered):
        print('Outside the authorized delivery window.')
        return
    commit = setting('GITHUB_SHA', r'[a-f0-9]{40}')
    api = endpoint('GREEN_API_URL')
    media = endpoint('GREEN_API_MEDIA_URL')
    instance = setting('GREEN_API_INSTANCE_ID', r'[0-9]+')
    credential = setting('GREEN_API_TOKEN', r'[A-Za-z0-9_-]+')
    is_pilot = delivery_day == PILOT_DATE
    numbers = madurai_priority_recipients(is_pilot=is_pilot)
    if replacement_only_on is not None:
        _, new_number = setting(
            'MADURAI_PRIORITY_RECIPIENT_SWAP', f'{PHONE_PATTERN}:{PHONE_PATTERN}'
        ).split(':')
        if is_pilot or new_number not in numbers:
            raise DeliveryHold('The replacement recipient is not on the Madurai priority roster.')
        numbers = [new_number]
    report_day = delivery_day - timedelta(days=1)

    due = now.replace(hour=SALES_DELIVERY_TIME.hour, minute=SALES_DELIVERY_TIME.minute,
                      second=0, microsecond=0)
    preparation_seconds = 0 if review else max(0, (due - now).total_seconds())
    deadline = monotonic() + preparation_seconds + 8 * 60
    while True:
        bundle = scorecard.download(delivery_day, token, review=review)
        if bundle is not None:
            break
        if monotonic() >= deadline or not (can_deliver() if review else can_prepare()):
            raise DeliveryHold('The validated scorecard did not become available.')
        print('Waiting for the validated scorecard.', flush=True)
        sleep(30)
    image, _, provenance = bundle
    print(f"Validated scorecard for {report_day} from Actions run {provenance['github_run_id']}.")
    state = green_request(f'{api}/waInstance{instance}/getStateInstance/{credential}')
    if state.get('stateInstance') != 'authorized':
        raise DeliveryHold('Green API instance is not authorized.')
    if not review and preparation_seconds:
        print('Scorecard ready. Holding for the 09:00 IST send.', flush=True)
        while (remaining := (due - india_now()).total_seconds()) > 0:
            sleep(remaining)
    with TemporaryDirectory() as folder:
        path = Path(folder) / scorecard.image_filename(report_day, review=review)
        path.write_bytes(image)
        failures = 0
        accepted = 0
        outgoing = {}
        for index, number in enumerate(numbers, 1):
            if not can_deliver():
                raise DeliveryHold('The delivery window has closed.')
            try:
                claimed = claim_delivery(token, commit, delivery_day, number, credential, review=review)
            except Exception:
                print(f'Chat {index}: could not record a delivery attempt.', flush=True)
                failures += 1
                continue
            if not claimed:
                print(f'Chat {index}: a cloud attempt is already recorded.', flush=True)
                continue
            if not can_deliver():
                raise DeliveryHold('The delivery window closed before upload.')
            print(f'Chat {index}: delivery attempt recorded. Sending once.', flush=True)
            try:
                result = green_request(
                    f'{media}/waInstance{instance}/sendFileByUpload/{credential}',
                    ['--form-string', f'chatId={number}@c.us', '--form', f'file=@{path};type=image/png'],
                )
                if not result.get('idMessage'):
                    raise DeliveryHold('Green API acceptance was not confirmed.')
            except Exception:
                print(f'Chat {index}: acceptance unconfirmed. Check WhatsApp before any manual action.', flush=True)
                failures += 1
                continue
            accepted += 1
            if is_pilot:
                outgoing[f'{number}@c.us'] = result['idMessage']
    print(f'Green API accepted the scorecard for {accepted} chat(s) in this run.')
    if failures:
        raise DeliveryHold(f'{failures} chat(s) had an error. Review the workflow log and WhatsApp.')
    if is_pilot:
        if len(outgoing) != len(numbers):
            print('Pilot sends previously attempted. This run cannot establish delivery confirmation.')
            return
        print('Waiting for WhatsApp delivery receipts for all three live reports.', flush=True)
        verify_pilot_receipts(f'{api}/waInstance{instance}/getMessage/{credential}', outgoing)
        create_tag(token, commit, PILOT_TAG)
        print('Pilot verified: all three recipients received the live report. Daily delivery enabled.')



if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--review', action='store_true', help='Send the Madurai Daily Review scorecard')
    parser.add_argument('--replacement-only-on', metavar='YYYY-MM-DD',
                        help='Send only to the configured replacement recipient on this IST date')
    args = parser.parse_args()
    try:
        main(review=args.review, replacement_only_on=args.replacement_only_on)
    except DeliveryHold as error:
        print('Delivery stopped. ' + str(error))
        raise SystemExit(1) from None
    except Exception as error:
        # Never print the URL, command line, response body or credential-bearing exception.
        print('Delivery stopped (' + type(error).__name__ + '). Check the workflow and WhatsApp before any manual action.')
        raise SystemExit(1) from None

