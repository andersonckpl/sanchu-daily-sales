"""Deploy code to the existing Mac runtime; retain all local state."""
import ast
import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path

SOURCE = Path(__file__).resolve().parent
RUNTIME = Path.home() / 'Library/Application Support/SanchuDailySalesWhatsApp'
CODE = [
    'daily_delivery.py', 'whatsapp_image_test.py', 'automation_policy.py',
    'install_delivery_schedule.py', 'run_daily_sales.py', 'run_daily_sales.sh',
    'daily_sales_dashboard.py', 'daily_sales_image.py', 'daily_sales_rules.py',
    'report_design.py',
    'service_self_check.py', 'vetbuddy_download.py', 'vetbuddy_keychain.py',
    'download_vetbuddy.sh', 'gofrugal_download.py', 'sales_keychain.py',
    'download_gofrugal.sh',
]


def atomic(path, data):
    temporary = path.with_name(path.name + '.github-update.tmp')
    temporary.write_bytes(data)
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)


def recipient_pin(runtime):
    private = runtime / '.whatsapp-private'
    existing = private / 'delivery-target.json'
    if existing.exists():
        pin = json.loads(existing.read_text(encoding='utf-8'))
    else:
        pin = {}
        tree = ast.parse((runtime / 'daily_delivery.py').read_text(encoding='utf-8'))
        for node in tree.body:
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id in ('PHONE', 'EXPECTED_NAME'):
                        pin['phone' if target.id == 'PHONE' else 'name'] = ast.literal_eval(node.value)
    verified = json.loads((private / 'delivery-recipient.json').read_text(encoding='utf-8'))
    if (not re.fullmatch(r'\d{10,15}', pin.get('phone', '')) or not pin.get('name') or
            pin['phone'] != verified.get('phone') or pin['name'] != verified.get('header') or
            not verified.get('verified_at_IST')):
        raise RuntimeError('Pinned target does not match the existing verified recipient. No code changed.')
    return (json.dumps(pin, indent=2) + '\n').encode('utf-8')


def deploy(runtime, source, schedule=True):
    expected = json.loads((source / 'previous_code_hashes.json').read_text(encoding='utf-8'))
    payloads = {}
    for name in CODE:
        path = source / name
        if path.is_symlink():
            raise RuntimeError('Source code must be regular files.')
        payload = path.read_bytes()
        if path.suffix == '.py':
            ast.parse(payload, feature_version=(3, 9))
        target = runtime / name
        if target.is_symlink():
            raise RuntimeError('Runtime code must be regular files.')
        if name in expected and target.exists():
            digest = hashlib.sha256(target.read_bytes()).hexdigest()
            if digest not in (expected[name], hashlib.sha256(payload).hexdigest()):
                raise RuntimeError('Runtime ' + name + ' differs from the reviewed code. No files changed. Share this filename.')
        payloads[target] = payload
    pin = runtime / '.whatsapp-private/delivery-target.json'
    payloads[pin] = recipient_pin(runtime)
    originals = {path: path.read_bytes() if path.exists() else None for path in payloads}
    changed = [path for path in payloads if originals[path] != payloads[path]]
    backup = runtime / '.github-deploy-backups' / datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    backup.mkdir(parents=True, mode=0o700)
    for path in changed:
        if originals[path] is not None:
            relative = path.relative_to(runtime)
            destination = backup / relative
            destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            destination.write_bytes(originals[path])
    try:
        for path in changed:
            atomic(path, payloads[path])
        if schedule:
            subprocess.run([str(runtime / '.venv-vetbuddy/bin/python'),
                            str(runtime / 'install_delivery_schedule.py')], cwd=str(runtime), check=True)
    except Exception:
        for path in changed:
            if originals[path] is None:
                path.unlink(missing_ok=True)
            else:
                atomic(path, originals[path])
        raise
    return changed


def main():
    if sys.platform != 'darwin':
        raise RuntimeError('Apply this update on the existing Mac.')
    os.umask(0o077)
    if SOURCE.resolve() == RUNTIME.resolve():
        raise RuntimeError('Run from the downloaded project or Git checkout, outside the runtime.')
    if RUNTIME.is_symlink() or not (RUNTIME / '.venv-vetbuddy/bin/python').is_file():
        raise RuntimeError('Existing local runtime not found. No new credential setup or migration attempted.')
    for name in ('service_master.csv', 'item_master.csv', 'doctor_master.csv'):
        if not (RUNTIME / 'Masters' / name).is_file():
            raise RuntimeError('An existing local master is missing. No files changed.')
    with ExitStack() as stack:
        for relative in ('.whatsapp-private/daily-delivery.lock', '.daily-dashboard.lock',
                         '.whatsapp-private/browser.lock', '.vetbuddy-private/download.lock',
                         '.gofrugal-private/download.lock'):
            handle = stack.enter_context((RUNTIME / relative).open('a'))
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        changed = deploy(RUNTIME, SOURCE)
    print('APPLIED: ' + str(len(changed)) + ' code/local-pin updates. No report started or message sent.', flush=True)
    print('ACTIVE THROUGH: 20 November 2026 inclusive; hard stop from 21 November IST.', flush=True)
    print('Existing masters, targets, browser profiles, credentials and send history retained.', flush=True)


if __name__ == '__main__':
    try:
        main()
    except BlockingIOError:
        print('HELD: an automation is running. No forced restart. Apply after it finishes.', file=sys.stderr)
        sys.exit(1)
    except Exception as exc:
        print('UPDATE HELD: ' + str(exc), file=sys.stderr)
        sys.exit(1)
