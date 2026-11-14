"""Read-only cold restoration of the Desktop export in a fresh local Chrome context."""
from getpass import getpass
import json
from pathlib import Path
import sys

from playwright.sync_api import sync_playwright, TimeoutError as BrowserTimeout

from cloud_wa_portable import ORIGIN, load
from whatsapp_portable_check import date_guard


def main():
    if sys.platform != 'darwin':
        raise ValueError('Run this check on the Mac used for export.')
    date_guard()
    source = Path.home() / 'Desktop' / 'Sanchu_WhatsApp_Cloud_Session.fernet'
    key_file = Path.home() / 'Downloads' / 'SANCHU_CLOUD_MASTER_KEY.txt'
    key = key_file.read_text().strip() if key_file.is_file() else getpass('Existing cloud master key (hidden): ').strip()
    print('STEP: decrypting the existing Desktop export in memory.', flush=True)
    state, session = load(source, key)
    print('PASS: export decrypted and validated. No file changed.', flush=True)
    print('Do NOT scan a QR, link again, open recipients or send anything in this check.', flush=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel='chrome', headless=False)
        try:
            print('STEP: restoring into a fresh Chrome context without your browser profiles.', flush=True)
            context = browser.new_context(storage_state=state, no_viewport=True, accept_downloads=False)
            context.add_init_script('if (location.origin === ' + json.dumps(ORIGIN) + ') { for (const [k,v] of Object.entries(' + json.dumps(session) + ')) sessionStorage.setItem(k,v); }')
            page = context.new_page()
            page.goto(ORIGIN, wait_until='domcontentloaded', timeout=60000)
            print('STEP: waiting up to 90 seconds for the authenticated chat-list container.', flush=True)
            try:
                page.locator('#pane-side').wait_for(state='visible', timeout=90000)
                print('LOCAL RESTORE PASSED: chat-list container is visible.', flush=True)
            except BrowserTimeout:
                print('LOCAL RESTORE NOT CONFIRMED: chat-list container did not appear.', flush=True)
            answer = input('Look at Chrome. Type CHATS, LINK or LOADING for the screen you see: ').strip().upper()
            print('USER OBSERVED: ' + (answer if answer in ('CHATS', 'LINK', 'LOADING') else 'UNCONFIRMED'), flush=True)
        finally:
            browser.close()
    print('Read-only check finished. Export, send history and schedules unchanged.', flush=True)


if __name__ == '__main__':
    try:
        main()
    except (Exception, KeyboardInterrupt) as error:
        print('STOP: ' + type(error).__name__ + '. No automatic retry or message send.')
        if isinstance(error, ValueError):
            print(str(error))
        sys.exit(1)
