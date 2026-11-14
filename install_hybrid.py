"""Install a GitHub-image/Mac-send bridge while preserving the existing runtime."""
import argparse
import ast
from datetime import datetime
import fcntl
from getpass import getpass
import os
from pathlib import Path
import plistlib
import subprocess
import sys
from urllib.error import HTTPError
from zoneinfo import ZoneInfo

from automation_policy import START, END
from install_delivery_schedule import job_spec as local_job_spec, LABEL
import github_scorecard as cloud

SOURCE = Path(__file__).resolve().parent
RUNTIME = Path.home() / 'Library/Application Support/SanchuDailySalesWhatsApp'
FILES = ('github_scorecard.py', 'github_artifact_keychain.py', 'hybrid_delivery.py')


def hybrid_job_spec(python, runtime, logs):
    spec = local_job_spec(python, runtime, logs)
    spec.update(ProgramArguments=[str(python), str(runtime / 'hybrid_delivery.py')],
                RunAtLoad=True, StartInterval=300)
    return spec


def atomic(path, data):
    temporary = path.with_name(path.name + '.hybrid-tmp')
    temporary.write_bytes(data)
    temporary.chmod(0o600)
    os.replace(temporary, path)


def install_schedule(runtime):
    if datetime.now().astimezone().utcoffset() != datetime.now(ZoneInfo('Asia/Kolkata')).utcoffset():
        raise RuntimeError('Mac system timezone must be India time.')
    folder = Path.home() / 'Library/LaunchAgents'
    folder.mkdir(exist_ok=True)
    logs = Path.home() / 'Library/Logs'
    logs.mkdir(exist_ok=True)
    target = folder / (LABEL + '.plist')
    if not target.is_file() or target.is_symlink():
        raise RuntimeError('Expected the existing normal daily LaunchAgent. Nothing replaced.')
    previous = target.read_bytes()
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    atomic(target.with_name(target.name + '.before-hybrid-' + stamp), previous)
    atomic(target, plistlib.dumps(hybrid_job_spec(runtime / '.venv-vetbuddy/bin/python', runtime, logs)))
    domain = 'gui/' + str(os.getuid())
    subprocess.run(['/bin/launchctl', 'bootout', domain + '/' + LABEL], capture_output=True)
    try:
        subprocess.run(['/bin/launchctl', 'bootstrap', domain, str(target)], check=True)
    except Exception:
        atomic(target, previous)
        subprocess.run(['/bin/launchctl', 'bootstrap', domain, str(target)], capture_output=True)
        raise


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--check-only', action='store_true', help='Validate the bridge without replacing the schedule')
    args = parser.parse_args()
    if sys.platform != 'darwin' or not sys.stdin.isatty():
        raise RuntimeError('Run enable_hybrid.sh directly in Terminal on the existing Mac.')
    today = datetime.now(ZoneInfo('Asia/Kolkata')).date()
    if not START <= today <= END:
        raise RuntimeError('Outside the authorized window ending 20 November 2026 IST.')
    os.umask(0o077)
    python = RUNTIME / '.venv-vetbuddy/bin/python'
    if RUNTIME.is_symlink() or not python.is_file() or not (RUNTIME / '.whatsapp-private/chrome-profile').is_dir():
        raise RuntimeError('Existing runtime and WhatsApp profile are required. No new linking attempted.')
    payloads = {}
    for name in FILES:
        source, target = SOURCE / name, RUNTIME / name
        if source.is_symlink() or target.is_symlink():
            raise RuntimeError('Helper files must be regular files.')
        payloads[target] = source.read_bytes()
        ast.parse(payloads[target], feature_version=(3, 9))
    private = RUNTIME / '.whatsapp-private'
    with (private / 'daily-delivery.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        subprocess.run([str(python), '-c', 'import daily_delivery as d; d.recipient(); print("Existing recipient verified.")'],
                       cwd=str(RUNTIME), check=True)
        from github_artifact_keychain import read, store
        try:
            token = read(interactive=True)
        except Exception:
            print('Create a fine-grained GitHub token for sanchu-daily-sales with Actions: Read-only.', flush=True)
            print('Paste it here only; input is hidden. Do not send the token in chat.', flush=True)
            token = getpass('GitHub read-only token: ').strip()
        if not token:
            raise RuntimeError('No token provided. Nothing enabled.')
        cloud.request('/actions/workflows/' + cloud.WORKFLOW + '/runs?per_page=1', token)
        store(token)
        del token
        read(interactive=False)
        print('PASS: private GitHub Actions access and unattended Keychain access verified.', flush=True)
        backup = RUNTIME / '.hybrid-backups' / datetime.now().strftime('%Y%m%d-%H%M%S-%f')
        backup.mkdir(parents=True, mode=0o700)
        originals = {p: p.read_bytes() if p.exists() else None for p in payloads}
        try:
            for target, data in payloads.items():
                if originals[target] is not None:
                    atomic(backup / target.name, originals[target])
                atomic(target, data)
            if not args.check_only:
                install_schedule(RUNTIME)
        except Exception:
            for target, data in originals.items():
                if data is None:
                    target.unlink(missing_ok=True)
                else:
                    atomic(target, data)
            raise
    if args.check_only:
        subprocess.run([str(python), str(RUNTIME / 'hybrid_delivery.py'), '--check-only'], cwd=str(RUNTIME), check=True)
        print('CHECK ONLY: helper installed; existing schedule unchanged. No send.', flush=True)
    else:
        print('HYBRID ENABLED: login and five-minute checks; sending only from 10:10 IST through 20 November inclusive.', flush=True)
        print('Existing recipient, WhatsApp profile and delivery history retained. Original local schedule replaced.', flush=True)
        print('Today may send if due and no prior normal delivery attempt exists. No backlog sends.', flush=True)


if __name__ == '__main__':
    try:
        main()
    except HTTPError as error:
        print('STOP: GitHub token access failed (HTTP %d). Schedule not enabled; check repository selection and Actions read permission.' % error.code, file=sys.stderr)
        sys.exit(1)
    except (Exception, KeyboardInterrupt) as error:
        print('STOP: ' + (str(error) if isinstance(error, RuntimeError) else type(error).__name__) + '. No forced resend.', file=sys.stderr)
        sys.exit(1)
