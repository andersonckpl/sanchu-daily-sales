"""Manual local linking and one read-only cloud restoration; no send operations."""
import argparse
from datetime import datetime, timedelta, timezone
from getpass import getpass
import json
import os
from pathlib import Path
import sys
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

from automation_policy import START, END
from cloud_wa_portable import ORIGIN, cipher, load, save, whatsapp_only


def date_guard():
    today = datetime.now(timezone(timedelta(hours=5, minutes=30))).date()
    if not START <= today <= END:
        raise ValueError('Outside the authorized window through 20 November 2026 IST.')


def verified_page(context):
    pages = [p for p in context.pages if urlsplit(p.url).scheme == 'https'
             and urlsplit(p.url).netloc == 'web.whatsapp.com']
    if len(pages) != 1:
        raise ValueError('Expected one WhatsApp Web tab.')
    page = pages[0]
    page.locator('#pane-side').wait_for(state='visible', timeout=30000)
    return page


def local_export():
    if sys.platform != 'darwin':
        raise ValueError('Visible linking must run on your Mac.')
    challenge = Path(__file__).with_name('whatsapp_export_key_check.fernet')
    key_file = Path.home() / 'Downloads' / 'SANCHU_CLOUD_MASTER_KEY.txt'
    key = key_file.read_text().strip() if key_file.is_file() else getpass('Paste your existing SANCHU_CLOUD_MASTER_KEY (hidden): ').strip()
    if cipher(key).decrypt(challenge.read_bytes()) != b'sanchu-local-export-key-check-v1':
        raise ValueError('The key does not match the existing cloud setup.')
    output = Path.home() / 'Desktop' / 'Sanchu_WhatsApp_Cloud_Session.fernet'
    if output.exists():
        raise ValueError('Desktop export already exists. Move it aside before creating another.')
    print('VISIBLE WHATSAPP LINK — no message will be sent.', flush=True)
    print('In the new Chrome window, link the sending account ending 0015 with your phone.', flush=True)
    print('Wait until WhatsApp finishes loading. Do not open a recipient or send anything.', flush=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel='chrome', headless=False)
        try:
            context = browser.new_context(no_viewport=True, accept_downloads=False)
            page = context.new_page()
            page.goto(ORIGIN, wait_until='domcontentloaded', timeout=60000)
            if input('After confirming the correct sending account, type LINKED here: ').strip() != 'LINKED':
                raise ValueError('Linking was not confirmed. Nothing exported.')
            date_guard()
            page = verified_page(context)
            # IndexedDB is essential for this portability experiment. Never use path= here.
            state = whatsapp_only(context.storage_state(indexed_db=True))
            session = page.evaluate('() => Object.fromEntries(Object.entries(sessionStorage))')
            size = save(output, state, session, key)
        finally:
            browser.close()
    print('EXPORTED: ' + str(output), flush=True)
    print('Encrypted bytes: ' + str(size), flush=True)
    print('Chrome closed. Upload only this .fernet file to encrypted/ in the private repository.', flush=True)
    print('Cloud restoration still needs its one manual test. No message or schedule changed.', flush=True)


def cloud_restore():
    if os.environ.get('GITHUB_ACTIONS') != 'true' or sys.platform != 'linux':
        raise ValueError('Restoration is restricted to the manual GitHub Linux test.')
    key = os.environ.get('SANCHU_CLOUD_MASTER_KEY', '').strip()
    if not key:
        raise ValueError('Cloud master key is unavailable.')
    state, session = load('encrypted/Sanchu_WhatsApp_Cloud_Session.fernet', key)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel='chrome', headless=True)
        try:
            context = browser.new_context(storage_state=state, viewport={'width': 1440, 'height': 1000}, accept_downloads=False)
            context.add_init_script('if (location.origin === ' + json.dumps(ORIGIN) + ') { for (const [k,v] of Object.entries(' + json.dumps(session) + ')) sessionStorage.setItem(k,v); }')
            page = context.new_page()
            page.goto(ORIGIN, wait_until='domcontentloaded', timeout=60000)
            page.locator('#pane-side').wait_for(state='visible', timeout=90000)
            date_guard()
            verified_page(context)
            refreshed = whatsapp_only(context.storage_state(indexed_db=True))
            refreshed_session = page.evaluate('() => Object.fromEntries(Object.entries(sessionStorage))')
            save('cloud-wa-restore/refreshed-session.fernet', refreshed, refreshed_session, key)
        finally:
            browser.close()
    return {'linked_chat_list_visible': True, 'message_sent': False, 'schedule_changed': False}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('mode', choices=('export', 'restore'))
    args = parser.parse_args()
    code = 0
    result = {'linked_chat_list_visible': False, 'message_sent': False, 'schedule_changed': False}
    try:
        date_guard()
        if args.mode == 'export':
            local_export()
        else:
            result = cloud_restore()
            print('PASS: WhatsApp restored in a fresh cloud browser. No upload or send.')
    except (Exception, KeyboardInterrupt) as error:
        # Do not print browser exception payloads, storage state, tokens or chat text.
        code = 1
        print('STOP: ' + type(error).__name__ + '. No automatic retry; no message sent.')
        if args.mode == 'export' and isinstance(error, ValueError):
            print(str(error))
    finally:
        if args.mode == 'restore':
            folder = Path('cloud-wa-restore')
            folder.mkdir(exist_ok=True)
            (folder / 'result.json').write_text(json.dumps(result, indent=2))
    return code


if __name__ == '__main__':
    sys.exit(main())
