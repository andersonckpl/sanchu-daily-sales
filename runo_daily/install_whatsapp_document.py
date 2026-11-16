"""Install Runo document delivery independently of Sales code and send history."""
import argparse
import ast
from datetime import datetime
import fcntl
import os
from pathlib import Path
import subprocess
import sys

SOURCE = Path(__file__).resolve().parent
RUNTIME = Path.home() / 'Library/Application Support/SanchuRunoCloud'
SALES = Path.home() / 'Library/Application Support/SanchuDailySalesWhatsApp'


def atomic(path, data):
    temporary = path.with_name(path.name + '.setup-tmp')
    temporary.write_bytes(data)
    temporary.chmod(0o600)
    os.replace(temporary, path)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--phone', required=True)
    parser.add_argument('--name', required=True)
    parser.add_argument('--diagnose', action='store_true', help='Inspect document preview without sending or enabling delivery')
    args = parser.parse_args()
    if sys.platform != 'darwin' or not sys.stdin.isatty():
        raise RuntimeError('Run directly in Mac Terminal.')
    os.umask(0o077)
    python = SALES / '.venv-vetbuddy/bin/python'
    if not python.is_file() or RUNTIME.is_symlink() or not (RUNTIME / 'mac_download.py').is_file():
        raise RuntimeError('Existing Runo cloud downloader and Sales Python are required.')
    if not (SALES / '.whatsapp-private/chrome-profile').is_dir():
        raise RuntimeError('Existing local WhatsApp profile is required. No new link attempted.')
    agent = Path.home() / 'Library/LaunchAgents/com.sanchu.runocloud.download.plist'
    if not agent.is_file():
        raise RuntimeError('Install setup_runo_cloud.sh first.')
    data = {}
    for name in ('mac_download.py', 'whatsapp_document.py'):
        source, target = SOURCE / name, RUNTIME / name
        if source.is_symlink() or target.is_symlink():
            raise RuntimeError('Expected regular Python files.')
        data[target] = source.read_bytes()
        ast.parse(data[target], feature_version=(3, 9))
    # Existing five-minute/login job now calls the sender after successful download.
    # Hold its download lock through verification/setup to avoid racing a run.
    with (RUNTIME / 'download.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        backup = RUNTIME / 'setup-backups' / datetime.now().strftime('%Y%m%d-%H%M%S-%f')
        backup.mkdir(parents=True, mode=0o700)
        for target, body in data.items():
            if target.exists():
                atomic(backup / target.name, target.read_bytes())
            atomic(target, body)
    # Explicit download-only mode cannot send a document or alter its ledger.
    subprocess.run([str(python), str(RUNTIME / 'mac_download.py'), '--download-only'], cwd=str(RUNTIME), check=True)
    # Keep the download job out while the interactive initial test is running.
    with (RUNTIME / 'download.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        command = [str(python), str(RUNTIME / 'whatsapp_document.py'), '--configure',
                   '--phone', args.phone, '--name', args.name]
        if args.diagnose:
            command.append('--diagnose')
        subprocess.run(command, cwd=str(RUNTIME), check=True)
    print('INSTALLED: verified Runo workbook delivery after login/download from 06:00 IST; no November cutoff.', flush=True)
    print('Sales recipient, schedule and send history unchanged. CSV is not sent.', flush=True)


if __name__ == '__main__':
    try:
        main()
    except (Exception, KeyboardInterrupt) as error:
        print('SETUP HOLD: ' + (str(error) if isinstance(error, RuntimeError) else type(error).__name__) +
              '. No forced resend or ledger reset.', file=sys.stderr)
        raise SystemExit(1)
