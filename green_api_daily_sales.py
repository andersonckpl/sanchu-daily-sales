"""Deliver a validated Madurai scorecard once via Green API."""
from datetime import date, datetime, time, timedelta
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

DELIVERY_DATE = date(2026, 11, 20)
EARLIEST_TIME = time(10, 10)
PHONE_PATTERN = r'[1-9][0-9]{7,14}'


class DeliveryHold(RuntimeError):
    """A safe explanation for a workflow hold."""


def authorized_now():
    now = datetime.now(scorecard.IST)
    return now.date() == DELIVERY_DATE and now.time() >= EARLIEST_TIME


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


def green_request(url, fields=()):
    result = subprocess.run(
        ['curl', '--disable', '--silent', '--fail', '--connect-timeout', '15',
         '--max-time', '60', '--proto', '=https', *fields, '--url', url],
        capture_output=True, check=False,
    )
    if result.returncode:
        raise DeliveryHold('Green API request failed.')
    data = json.loads(result.stdout)
    if not isinstance(data, dict):
        raise DeliveryHold('Unexpected Green API response.')
    return data


def recipients():
    primary = setting('GREEN_API_RECIPIENT_NUMBER', PHONE_PATTERN)
    extras = [line.strip() for line in os.environ.get('GREEN_API_ADDITIONAL_NUMBERS', '').splitlines() if line.strip()]
    if any(not re.fullmatch(PHONE_PATTERN, number) for number in extras):
        raise DeliveryHold('Additional numbers must be international digits only, one number per line.')
    return list(dict.fromkeys([primary, *extras]))


def claim_delivery(token, commit, recipient, credential):
    # Create-only ref is the persistent record. A second run cannot acquire it.
    chat_key = hmac.digest(credential.encode(), recipient.encode(), 'sha256').hex()[:32]
    tag = f'daily-sales-whatsapp-attempt-{DELIVERY_DATE}-{chat_key}'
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


def main():
    if not authorized_now():
        print('Outside the authorized delivery window.')
        return
    token = setting('GH_TOKEN', r'[A-Za-z0-9_-]+')
    commit = setting('GITHUB_SHA', r'[a-f0-9]{40}')
    api = endpoint('GREEN_API_URL')
    media = endpoint('GREEN_API_MEDIA_URL')
    instance = setting('GREEN_API_INSTANCE_ID', r'[0-9]+')
    credential = setting('GREEN_API_TOKEN', r'[A-Za-z0-9_-]+')
    numbers = recipients()
    report_day = DELIVERY_DATE - timedelta(days=1)

    deadline = monotonic() + 8 * 60
    while True:
        bundle = scorecard.download(DELIVERY_DATE, token)
        if bundle is not None:
            break
        if monotonic() >= deadline or not authorized_now():
            raise DeliveryHold('The validated scorecard did not become available.')
        print('Waiting for the validated scorecard.', flush=True)
        sleep(30)
    image, _, provenance = bundle
    print(f"Validated scorecard for {report_day} from Actions run {provenance['github_run_id']}.")
    state = green_request(f'{api}/waInstance{instance}/getStateInstance/{credential}')
    if state.get('stateInstance') != 'authorized':
        raise DeliveryHold('Green API instance is not authorized.')
    with TemporaryDirectory() as folder:
        path = Path(folder) / f'Daily Sales Madurai {report_day}.png'
        path.write_bytes(image)
        failures = 0
        accepted = 0
        for index, number in enumerate(numbers, 1):
            if not authorized_now():
                raise DeliveryHold('The delivery window has closed.')
            try:
                claimed = claim_delivery(token, commit, number, credential)
            except Exception:
                print(f'Chat {index}: could not record a delivery attempt.', flush=True)
                failures += 1
                continue
            if not claimed:
                print(f'Chat {index}: a cloud attempt is already recorded.', flush=True)
                continue
            if not authorized_now():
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
    print(f'Green API accepted the scorecard for {accepted} chat(s) in this run.')
    if failures:
        raise DeliveryHold(f'{failures} chat(s) had an error. Review the workflow log and WhatsApp.')



if __name__ == '__main__':
    try:
        main()
    except DeliveryHold as error:
        print('Delivery stopped. ' + str(error))
        raise SystemExit(1) from None
    except Exception as error:
        # Never print the URL, command line, response body or credential-bearing exception.
        print('Delivery stopped (' + type(error).__name__ + '). Check the workflow and WhatsApp before any manual action.')
        raise SystemExit(1) from None
