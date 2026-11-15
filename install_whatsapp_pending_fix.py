"""Update confirmation only; optionally inspect the existing sender chat without sending."""
import argparse
import ast
from contextlib import ExitStack
from datetime import datetime
import fcntl
import hashlib
import os
from pathlib import Path
import subprocess
import sys

SOURCE = Path(__file__).resolve().parent
RUNTIME = Path.home() / 'Library/Application Support/SanchuDailySalesWhatsApp'
PREVIOUS_SHA256 = '825d905d35b2310204f25f91193b0794186fecb8d6e4862157fed585df0d8e0e'

REVIEW = '''
import fcntl
import daily_delivery as d
from playwright.sync_api import sync_playwright
with (d.PRIVATE / 'browser.lock').open('a') as lock:
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    config = d.recipient()
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(str(d.PRIVATE / 'chrome-profile'), channel='chrome', headless=False, no_viewport=True)
        try:
            page = d.open_chat(ctx)
            d.ensure_header(page, config['header'])
            print('REVIEW ONLY: existing sending profile and pinned chat opened. No file uploaded or Send clicked.', flush=True)
            print('Leave Chrome open a few minutes. Check the LAST image date and its clock/ticks.', flush=True)
            print('Do not click Send or retry. If an existing queued image arrives, tell us.', flush=True)
            input('Take a cropped screenshot of the last image/status, then press Return to close: ')
        finally:
            ctx.close()
'''


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--review-chat', action='store_true')
    args = parser.parse_args()
    if sys.platform != 'darwin' or not sys.stdin.isatty():
        raise RuntimeError('Run directly in Mac Terminal.')
    os.umask(0o077)
    target = RUNTIME / 'daily_delivery.py'
    source = SOURCE / target.name
    if target.is_symlink() or source.is_symlink() or RUNTIME.is_symlink():
        raise RuntimeError('Expected regular code files.')
    payload = source.read_bytes()
    ast.parse(payload, feature_version=(3, 9))
    private = RUNTIME / '.whatsapp-private'
    with ExitStack() as stack:
        for name in ('daily-delivery.lock', 'browser.lock'):
            lock = stack.enter_context((private / name).open('a'))
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        previous = target.read_bytes()
        if hashlib.sha256(previous).hexdigest() not in (PREVIOUS_SHA256, hashlib.sha256(payload).hexdigest()):
            raise RuntimeError('Installed sender differs from reviewed code. No changes made.')
        if previous != payload:
            backup = RUNTIME / ('daily_delivery.py.before-pending-fix-' + datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
            backup.write_bytes(previous)
            backup.chmod(0o600)
            temporary = target.with_suffix('.py.pending-fix-tmp')
            temporary.write_bytes(payload)
            temporary.chmod(0o600)
            os.replace(temporary, target)
    print('UPDATED: dated-image matching and wait for sent receipt. Pending is never success.', flush=True)
    print('No upload/send, ledger reset or schedule change. Existing attempt retained.', flush=True)
    if args.review_chat:
        python = RUNTIME / '.venv-vetbuddy/bin/python'
        # Keep the delivery lock throughout review, including any input wait.
        with (private / 'daily-delivery.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            subprocess.run([str(python), '-c', REVIEW], cwd=str(RUNTIME), check=True)


if __name__ == '__main__':
    try:
        main()
    except (Exception, KeyboardInterrupt) as error:
        print('HOLD: ' + (str(error) if isinstance(error, RuntimeError) else type(error).__name__) + '. No forced resend.', file=sys.stderr)
        raise SystemExit(1)
