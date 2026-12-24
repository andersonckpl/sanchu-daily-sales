"""Send the verified Runo workbook to the explicitly configured Arun chat."""
from datetime import time, timedelta
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep

from cloud_delivery_policy import (
    PILOT_DATE, MorningWindowClosed, india_now, morning_window_open, pilot_verified, require_morning_delivery,
)
from green_api_daily_sales import (
    DeliveryHold, GITHUB_TOKEN_PATTERN, PHONE_PATTERN, create_tag, endpoint,
    green_request, recipients, setting,
)
from prepared_whatsapp import fetch, restore, wait_for_send

RUNO_PRELOAD_TIME = time(6, 20)
RUNO_SEND_TIME = time(6, 37)
XLSX_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


def main():
    check_only = os.environ.get('RUNO_CHECK_ONLY') == 'true'
    now = india_now()
    token = setting('GH_TOKEN', GITHUB_TOKEN_PATTERN)
    if not check_only and (
        now.date() <= PILOT_DATE or not morning_window_open(now)
        or now.time() < RUNO_PRELOAD_TIME or not pilot_verified(token)
    ):
        print('Runo cloud delivery is outside its authorized window.')
        return

    arun = setting('GREEN_API_RUNO_ARUN_NUMBER', PHONE_PATTERN)
    if arun not in recipients()[1:]:
        raise DeliveryHold('Arun’s dedicated number must match one of the additional Sales numbers.')
    api = endpoint('GREEN_API_URL')
    media = endpoint('GREEN_API_MEDIA_URL')
    instance = setting('GREEN_API_INSTANCE_ID', r'[0-9]+')
    credential = setting('GREEN_API_TOKEN', r'[A-Za-z0-9_-]+')
    report_day = now.date() - timedelta(days=1)
    filename = f'Daily Runo Analysis {report_day}.xlsx'
    due = now.replace(hour=RUNO_SEND_TIME.hour, minute=RUNO_SEND_TIME.minute, second=0, microsecond=0)
    deadline = monotonic() + 8 * 60 + max(0, (due - now).total_seconds())
    while True:
        artifact = fetch('madurai-runo', report_day, token)
        if artifact is not None:
            break
        if check_only or monotonic() >= deadline or india_now().date() != now.date():
            raise DeliveryHold('The verified Runo workbook for yesterday is unavailable.')
        print('Waiting for the verified Runo workbook.', flush=True)
        sleep(30)

    sealed, run_id = artifact
    with TemporaryDirectory() as folder:
        restore('madurai-runo', report_day, sealed, Path(folder))
        workbook = (Path(folder) / filename).read_bytes()
    print(f'Validated the {report_day} Runo workbook from Actions run {run_id}.')
    state = green_request(f'{api}/waInstance{instance}/getStateInstance/{credential}')
    if state.get('stateInstance') != 'authorized':
        raise DeliveryHold('Green API instance is not authorized.')
    if check_only:
        print('Arun’s number matches the approved roster. Workbook and Green API checks passed. No message sent.')
        return

    wait_for_send(now.date(), RUNO_SEND_TIME)
    commit = setting('GITHUB_SHA', r'[a-f0-9]{40}')
    with TemporaryDirectory() as folder:
        path = Path(folder) / filename
        path.write_bytes(workbook)
        if india_now().date() != now.date():
            raise DeliveryHold('The IST date changed before delivery.')
        require_morning_delivery(india_now())
        if not create_tag(token, commit, f'daily-runo-whatsapp-attempt-{report_day}'):
            print('A Runo send attempt is already recorded for this workbook.')
            return
        if india_now().date() != now.date():
            raise DeliveryHold('The IST date changed before upload.')
        require_morning_delivery(india_now())
        print('Recorded the Runo send attempt. Uploading the workbook once.', flush=True)
        response = green_request(
            f'{media}/waInstance{instance}/sendFileByUpload/{credential}',
            ['--form-string', f'chatId={arun}@c.us', '--form', f'file=@{path};type={XLSX_TYPE}'],
        )
        if not response.get('idMessage'):
            raise DeliveryHold('Green API acceptance is unconfirmed. Check WhatsApp before taking further action.')
    print('Green API accepted the Runo workbook for Arun.')


if __name__ == '__main__':
    try:
        main()
    except (DeliveryHold, MorningWindowClosed) as error:
        print('Runo delivery stopped. ' + str(error))
        raise SystemExit(1) from None
    except Exception as error:
        print('Runo delivery stopped (' + type(error).__name__ + '). Check the workflow log.')
        raise SystemExit(1) from None
