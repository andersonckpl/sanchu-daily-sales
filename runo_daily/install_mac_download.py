"""Install the independent Runo artifact downloader; reuse read-only GitHub access."""
import argparse
import ast
from datetime import date, datetime, timedelta
import fcntl
from getpass import getpass
import os
from pathlib import Path
import plistlib
import subprocess
import sys
from urllib.error import HTTPError
from zoneinfo import ZoneInfo

SOURCE = Path(__file__).resolve().parent
PROJECT = SOURCE.parent
RUNTIME = Path.home() / 'Library/Application Support/SanchuRunoCloud'
SALES = Path.home() / 'Library/Application Support/SanchuDailySalesWhatsApp'
LABEL = 'com.sanchu.runocloud.download'


def job_spec(python, runtime, logs):
    return {'Label': LABEL, 'ProgramArguments': [str(python), str(runtime / 'mac_download.py')],
            'WorkingDirectory': str(runtime), 'RunAtLoad': True, 'StartInterval': 300,
            'StartCalendarInterval': {'Hour': 6, 'Minute': 0}, 'KeepAlive': False,
            'ProcessType': 'Background', 'LimitLoadToSessionType': 'Aqua',
            'EnvironmentVariables': {'PATH': '/usr/bin:/bin:/usr/sbin:/sbin', 'PYTHONUNBUFFERED': '1'},
            'StandardOutPath': str(logs / 'RunoCloud.download.log'),
            'StandardErrorPath': str(logs / 'RunoCloud.download.error.log')}


def atomic(path, data):
    temp = path.with_name(path.name + '.setup-tmp')
    temp.write_bytes(data)
    temp.chmod(0o600)
    os.replace(temp, path)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--verify-date', type=date.fromisoformat, help='Completed report date for the initial download check')
    parser.add_argument('--renew-token', action='store_true', help='Replace the shared read-only GitHub download token using hidden input')
    args = parser.parse_args()
    if sys.platform != 'darwin' or not sys.stdin.isatty():
        raise RuntimeError('Run setup_runo_cloud.sh directly in Terminal on your Mac.')
    os.umask(0o077)
    ist = ZoneInfo('Asia/Kolkata')
    if datetime.now().astimezone().utcoffset() != datetime.now(ist).utcoffset():
        raise RuntimeError('Mac system timezone must be India time.')
    python = SALES / '.venv-vetbuddy/bin/python'
    if not python.is_file() or RUNTIME.is_symlink():
        raise RuntimeError('Existing Sales Python environment is required; no new dependency installation attempted.')
    today = datetime.now(ist).date()
    day = args.verify_date or today - timedelta(days=1)
    if day >= today:
        raise RuntimeError('Verification date must be a completed India-time day.')
    payloads = {RUNTIME / name: SOURCE / name for name in ('mac_download.py', 'whatsapp_document.py')}
    for name in ('github_scorecard.py', 'github_artifact_keychain.py', 'sales_keychain.py'):
        payloads[RUNTIME / name] = PROJECT / name
    data = {}
    for target, source in payloads.items():
        if source.is_symlink() or target.is_symlink():
            raise RuntimeError('Downloader helpers must be regular files.')
        data[target] = source.read_bytes()
        ast.parse(data[target], feature_version=(3, 9))
    sys.path.insert(0, str(PROJECT))
    from github_artifact_keychain import read, store
    from mac_download import request, WORKFLOW
    try:
        token = None if args.renew_token else read(interactive=True)
    except Exception:
        token = None
    if not token:
        print('Use an Actions: Read-only GitHub token for sanchu-daily-sales. For ongoing Runo, choose an expiry beyond 21 November.', flush=True)
        token = getpass('GitHub download token (hidden): ').strip()
        if not token:
            raise RuntimeError('No token entered.')
        request('/actions/workflows/' + WORKFLOW + '/runs?per_page=1', token)
        store(token)
    else:
        request('/actions/workflows/' + WORKFLOW + '/runs?per_page=1', token)
    read(interactive=False)
    del token
    print('PASS: private Runo workflow and unattended Keychain access verified.', flush=True)
    RUNTIME.mkdir(parents=True, mode=0o700, exist_ok=True)
    with (RUNTIME / 'download.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        backup = RUNTIME / 'setup-backups' / datetime.now(ist).strftime('%Y%m%d-%H%M%S-%f')
        backup.mkdir(parents=True, mode=0o700)
        for target, body in data.items():
            if target.exists():
                atomic(backup / target.name, target.read_bytes())
            atomic(target, body)
    # This is only a read/download check, never report creation or WhatsApp.
    subprocess.run([str(python), str(RUNTIME / 'mac_download.py'), '--date', str(day), '--download-only'], cwd=str(RUNTIME), check=True)
    output = RUNTIME / 'Output'
    output.mkdir(exist_ok=True, mode=0o700)
    shortcut = Path.home() / 'Documents/Automations/Runo Analysis/Cloud'
    shortcut.parent.mkdir(parents=True, exist_ok=True)
    if shortcut.is_symlink():
        if shortcut.resolve() != output.resolve():
            raise RuntimeError('An existing Cloud shortcut points elsewhere. It was not replaced.')
    elif shortcut.exists():
        raise RuntimeError('Runo Analysis/Cloud already exists as a regular folder. It was not replaced.')
    else:
        shortcut.symlink_to(output, target_is_directory=True)
    agents = Path.home() / 'Library/LaunchAgents'
    logs = Path.home() / 'Library/Logs'
    agents.mkdir(exist_ok=True); logs.mkdir(exist_ok=True)
    target = agents / (LABEL + '.plist')
    if target.is_symlink():
        raise RuntimeError('LaunchAgent must be a regular file.')
    previous = target.read_bytes() if target.exists() else None
    if previous is not None:
        atomic(backup / target.name, previous)
    atomic(target, plistlib.dumps(job_spec(python, RUNTIME, logs)))
    domain = 'gui/' + str(os.getuid())
    subprocess.run(['/bin/launchctl', 'bootout', domain + '/' + LABEL], capture_output=True)
    try:
        subprocess.run(['/bin/launchctl', 'bootstrap', domain, str(target)], check=True)
    except Exception:
        if previous is None:
            target.unlink(missing_ok=True)
        else:
            atomic(target, previous)
            subprocess.run(['/bin/launchctl', 'bootstrap', domain, str(target)], capture_output=True)
        raise
    print('RUNO CLOUD DOWNLOAD ENABLED: login and five-minute checks from 06:00 IST; yesterday only; no November cutoff.', flush=True)
    print('OUTPUT FOLDER: ' + str(shortcut), flush=True)
    print('Sales schedule, WhatsApp history and existing Runo profiles/schedules unchanged.', flush=True)


if __name__ == '__main__':
    try:
        main()
    except HTTPError as error:
        print('SETUP HOLD: GitHub HTTP ' + str(error.code) + '. Use --renew-token if the token expired or lacks access.', file=sys.stderr)
        raise SystemExit(1)
    except (Exception, KeyboardInterrupt) as error:
        print('SETUP HOLD: ' + (str(error) if isinstance(error, RuntimeError) else type(error).__name__) + '.', file=sys.stderr)
        raise SystemExit(1)
