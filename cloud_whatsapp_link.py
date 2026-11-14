"""Phone-approved cloud WhatsApp link and cold-profile check. Never sends."""
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import sys
import time
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from automation_policy import START, END
from cloud_wa_state import pack, unpack


def work():
    return Path(os.environ['SANCHU_WHATSAPP_WORK'])


def status(phase, **values):
    root = work()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = root / 'status.json'
    data = {'phase': phase, 'no_message_sent': True, **values}
    temporary = target.with_suffix('.tmp')
    temporary.write_text(json.dumps(data, indent=2) + '\n')
    temporary.replace(target)
    print('Cloud WhatsApp: ' + phase, flush=True)


def read_status():
    try:
        return json.loads((work() / 'status.json').read_text())
    except FileNotFoundError:
        return {}


def guard():
    if os.environ.get('GITHUB_ACTIONS') != 'true' or sys.platform != 'linux':
        raise RuntimeError('This command requires the GitHub cloud runner.')
    if not START <= datetime.now(ZoneInfo('Asia/Kolkata')).date() <= END:
        raise RuntimeError('Outside the authorized India-time window.')
    key = os.environ.get('SANCHU_CLOUD_MASTER_KEY', '').strip()
    if not key:
        raise RuntimeError('Cloud encryption key is unavailable.')
    return key


def trusted(page):
    url = urlsplit(page.url)
    if url.scheme != 'https' or url.hostname != 'web.whatsapp.com' or url.port not in (None, 443):
        raise RuntimeError('Unexpected WhatsApp origin.')


def linked(page):
    trusted(page)
    # Check presence only. Never read contact names or messages.
    return page.locator('#pane-side').count() == 1 and page.locator('#pane-side').is_visible()


def qr_control(page):
    controls = page.locator('div[data-ref] canvas')
    visible = [item for item in controls.all() if item.is_visible()]
    return visible[0] if len(visible) == 1 else None


def launch(playwright, profile):
    return playwright.chromium.launch_persistent_context(
        str(profile), channel='chrome', headless=True,
        viewport={'width': 1440, 'height': 1000},
        args=['--window-size=1440,1000', '--password-store=basic'],
    )


def link():
    key = guard()
    root = work()
    profile = root / 'profile'
    if profile.exists():
        raise RuntimeError('A new link requires an empty cloud profile.')
    (root / 'qr').mkdir(mode=0o700, parents=True, exist_ok=True)
    status('opening_link_page')
    from playwright.sync_api import sync_playwright
    ready = False
    with sync_playwright() as p:
        context = launch(p, profile)
        try:
            page = context.pages[0]
            page.goto('https://web.whatsapp.com/', wait_until='domcontentloaded', timeout=90000)
            deadline = time.monotonic() + 420
            last_ref = None
            stable = 0
            while time.monotonic() < deadline:
                guard()
                if linked(page):
                    stable += 1
                    if stable >= 5:
                        ready = True
                        break
                else:
                    stable = 0
                    qr = qr_control(page)
                    if qr is not None:
                        # The login token is never logged. Only its QR is cropped.
                        current_ref = qr.locator('xpath=ancestor::div[@data-ref][1]').get_attribute('data-ref')
                        if current_ref != last_ref:
                            temporary = root / 'qr/qr-next.png'
                            qr.screenshot(path=str(temporary))
                            temporary.replace(root / 'qr/qr.png')
                            status('qr_ready', qr_updated_at_IST=datetime.now(ZoneInfo('Asia/Kolkata')).isoformat())
                            last_ref = current_ref
                page.wait_for_timeout(1000)
            if not ready:
                raise RuntimeError('Phone linking did not finish within seven minutes.')
            status('phone_link_confirmed')
        finally:
            context.close()
    # Snapshot only after Chrome closes and flushes its databases.
    guard()
    details = pack(profile, root / 'export/session.fernet', key)
    status('linked_and_encrypted', **details)
    return 0


def wait_ready():
    deadline = time.monotonic() + 110
    while time.monotonic() < deadline:
        phase = read_status().get('phase')
        if phase == 'failed':
            return 1
        if phase == 'qr_ready' and (work() / 'qr/qr.png').is_file():
            return 0
        time.sleep(1)
    print('QR did not become ready; no login token or screenshot was logged.')
    return 1


def wait_chunk():
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        if read_status().get('phase') in ('failed', 'linked_and_encrypted'):
            break
        time.sleep(1)
    if os.environ.get('GITHUB_OUTPUT'):
        with open(os.environ['GITHUB_OUTPUT'], 'a') as output:
            output.write('phase=' + read_status().get('phase', 'starting') + '\n')
    return 0


def require_link():
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        phase = read_status().get('phase')
        if phase == 'linked_and_encrypted':
            return 0
        if phase == 'failed':
            return 1
        time.sleep(1)
    print('Phone link is not complete. No message sent.')
    return 1


def restore():
    key = guard()
    root = work()
    profile = root / 'restored-profile'
    unpack(root / 'received/session.fernet', profile, key)
    from playwright.sync_api import sync_playwright
    status('checking_restored_session_on_new_runner')
    with sync_playwright() as p:
        context = launch(p, profile)
        try:
            page = context.pages[0]
            page.goto('https://web.whatsapp.com/', wait_until='domcontentloaded', timeout=90000)
            deadline = time.monotonic() + 120
            while time.monotonic() < deadline:
                guard()
                if linked(page):
                    status('restored_session_verified', fresh_runner=True)
                    return 0
                if qr_control(page) is not None:
                    raise RuntimeError('Restored session requires a new phone link.')
                page.wait_for_timeout(1000)
            raise RuntimeError('Restored chat list did not become ready.')
        finally:
            context.close()


if __name__ == '__main__':
    os.umask(0o077)
    for name in ('DEBUG', 'PWDEBUG'):
        os.environ.pop(name, None)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['link', 'wait-ready', 'wait-chunk', 'require-link', 'restore'])
    args = parser.parse_args()
    try:
        code = {'link': link, 'wait-ready': wait_ready, 'wait-chunk': wait_chunk,
                'require-link': require_link, 'restore': restore}[args.command]()
    except Exception as exc:
        status('failed', error_type=type(exc).__name__)
        code = 1
    sys.exit(code)
