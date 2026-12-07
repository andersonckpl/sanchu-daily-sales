"""Download the finished Sanchu GitHub reports to one folder on the Mac."""
import argparse
from datetime import datetime, timedelta
import fcntl
import io
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from xml.etree import ElementTree
from zipfile import ZipFile
from zoneinfo import ZoneInfo

REPO = 'andersonckpl/sanchu-daily-sales'
LABEL = 'com.sanchu.reports.download'
IST = ZoneInfo('Asia/Kolkata')
ROOT = Path.home() / 'Library/Application Support/SanchuReports'
OUTPUT = Path.home() / 'Documents/Automations/Reports'
DEPENDENCIES = (
    'github_scorecard.py', 'madurai_reports/mac_sync.py', 'runo_daily/mac_download.py',
    'closing_stock_mac_sync.py', 'closing_stock_schedule.py',
)


def configure_path():
    locations = [str(Path.home() / '.local/bin'), '/opt/homebrew/bin', '/usr/local/bin']
    os.environ['PATH'] = os.pathsep.join([*locations, os.environ.get('PATH', os.defpath)])


def load_state(path, today):
    if not path.exists():
        return {}
    state = json.loads(path.read_text())
    return state.get('reports', {}) if state.get('date') == str(today) else {}


def write_file(target, data):
    if target.is_symlink() or (target.exists() and not target.is_file()):
        raise ValueError('Expected a regular report file.')
    with TemporaryDirectory(prefix='.sanchu-sync-', dir=target.parent) as temporary:
        staged = Path(temporary) / target.name
        staged.write_bytes(data)
        staged.replace(target)


def madurai_workbooks(today):
    from madurai_reports import mac_sync as sales

    run = sales.find_artifact(today, 0)
    if run is None:
        return False
    with TemporaryDirectory(prefix='.sanchu-workbooks-', dir=OUTPUT) as temporary:
        staged = Path(temporary)
        subprocess.run(['gh', 'run', 'download', str(run), '--repo', REPO,
                        '--name', sales.ARTIFACT, '--dir', str(staged)],
                       check=True, capture_output=True, timeout=90)
        encrypted = staged / 'madurai-sales.age'
        if encrypted.stat().st_size > sales.MAX_BYTES:
            raise ValueError('Encrypted Madurai artifact exceeds the size limit.')
        archive = staged / 'workbooks.zip'
        subprocess.run(['age', '--decrypt', '--identity', str(sales.KEY), '--output',
                        str(archive), str(encrypted)], check=True, capture_output=True, timeout=30)
        sales.unpack(archive, staged, today)
        if datetime.now(IST).date() != today:
            return False
        sales.publish(staged, OUTPUT)
    return True


def madurai_runo(day, token):
    from runo_daily import mac_download as runo

    artifact = runo.fetch(day, token)
    return None if artifact is None else artifact[0]['Daily Runo Analysis ' + str(day) + '.xlsx']


def madurai_scorecard(today, token):
    import github_scorecard

    artifact = github_scorecard.download(today, token)
    return None if artifact is None else artifact[0]


def coimbatore_runo(today, day, token):
    from runo_daily import mac_download as runo

    workflow = 'runo-coimbatore-whatsapp.yml'
    endpoint = f'/actions/workflows/{workflow}/runs?branch=main&status=completed&per_page=25'
    runs = runo.request(endpoint, token)['workflow_runs']
    name = f'Coimbatore Daily Runo Analysis {day}.xlsx'
    for run in sorted(runs, key=lambda item: item['id'], reverse=True):
        started = datetime.fromisoformat(run['created_at'].replace('Z', '+00:00'))
        if (run.get('head_branch') != 'main'
                or run.get('path') != '.github/workflows/' + workflow
                or run.get('event') not in ('schedule', 'workflow_dispatch')
                or started.astimezone(IST).date() != today):
            continue
        artifacts = runo.request(f"/actions/runs/{run['id']}/artifacts", token)['artifacts']
        matching = [a for a in artifacts if a['name'] == 'coimbatore-runo-workbook' and not a['expired']]
        if not matching:
            continue
        artifact = max(matching, key=lambda item: item['id'])
        if not 0 < artifact['size_in_bytes'] <= runo.MAX_BYTES:
            raise ValueError('Coimbatore artifact exceeds the size limit.')
        raw = runo.request(f"/actions/artifacts/{artifact['id']}/zip", token, binary=True)
        with ZipFile(io.BytesIO(raw)) as archive:
            entries = archive.infolist()
            if len(entries) != 1 or entries[0].filename != name:
                continue
            if not 0 < entries[0].file_size <= runo.MAX_BYTES:
                raise ValueError('Coimbatore workbook exceeds the size limit.')
            workbook = archive.read(entries[0])
        with ZipFile(io.BytesIO(workbook)) as excel:
            root = ElementTree.fromstring(excel.read('xl/workbook.xml'))
            ns = {'s': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
            names = [node.get('name') for node in root.findall('s:sheets/s:sheet', ns)]
            expected = ['Summary', 'Phone lines', 'Missed by Hour', 'Missed call detail', 'Inbound and callbacks']
            if excel.testzip() is not None or names not in (expected, expected + ['MTD Call Details']):
                raise ValueError('Coimbatore workbook failed validation.')
        return workbook
    return None


def sync(*, refresh=False):
    from madurai_reports.mac_sync import FILES

    today = datetime.now(IST).date()
    day = today - timedelta(days=1)
    if OUTPUT.is_symlink():
        raise ValueError('Expected Reports to be a local folder.')
    OUTPUT.mkdir(parents=True, mode=0o700, exist_ok=True)
    state_path = ROOT / 'state.json'
    finished = {} if refresh else load_state(state_path, today)
    jobs = {
        'Madurai workbooks': (FILES, madurai_workbooks, (today,)),
        'Madurai Runo': ((f'Madurai Daily Runo Analysis {day}.xlsx',), madurai_runo, (day,)),
        'Coimbatore Runo': ((f'Coimbatore Daily Runo Analysis {day}.xlsx',), coimbatore_runo, (today, day)),
        'Madurai Daily Sales': ((f'Madurai Daily Sales {day}.png',), madurai_scorecard, (today,)),
    }
    token = None
    for label, (names, downloader, args) in jobs.items():
        if finished.get(label) == list(names) and all((OUTPUT / name).is_file() for name in names):
            continue
        try:
            if downloader is madurai_workbooks:
                ready = downloader(*args)
            else:
                if token is None:
                    token = subprocess.check_output(['gh', 'auth', 'token', '--hostname', 'github.com'],
                                                    stderr=subprocess.DEVNULL, text=True, timeout=15).strip()
                data = downloader(*args, token)
                ready = data is not None and datetime.now(IST).date() == today
                if ready:
                    write_file(OUTPUT / names[0], data)
            if ready:
                finished[label] = list(names)
                write_file(state_path, json.dumps({'date': str(today), 'reports': finished}).encode())
                print(f'{label}: downloaded.', flush=True)
            else:
                print(f'{label}: waiting for the current GitHub artifact.', flush=True)
        except Exception as error:
            print(f'{label}: will retry ({type(error).__name__}).', file=sys.stderr, flush=True)
    try:
        from closing_stock_mac_sync import sync_closing_stock
        sync_closing_stock(today, OUTPUT)
    except Exception as error:
        print(f'Closing stock: will retry ({type(error).__name__}).', file=sys.stderr, flush=True)
    return len(finished) == len(jobs)


def install():
    if sys.platform != 'darwin':
        raise RuntimeError('Run --install in Terminal on the destination Mac.')

    for tool in ('gh', 'age'):
        if not shutil.which(tool):
            raise RuntimeError(f'{tool} is missing. Use the existing Madurai installer first.')
    subprocess.run(['gh', 'auth', 'status', '--hostname', 'github.com'],
                   capture_output=True, check=True, timeout=30)
    key = Path.home() / 'Library/Application Support/SanchuMaduraiWorkbooks/recipient.txt'
    if not key.is_file():
        raise RuntimeError('The existing Madurai workbooks decryption key is missing.')
    ROOT.mkdir(parents=True, mode=0o700, exist_ok=True)
    output_ready = ROOT / 'venv/bin/python'
    if not output_ready.is_file():
        subprocess.run([sys.executable, '-m', 'venv', str(ROOT / 'venv')], check=True)
    pillow_check = subprocess.run([str(output_ready), '-c', 'from PIL import Image'], capture_output=True)
    if pillow_check.returncode:
        subprocess.run([str(output_ready), '-m', 'pip', 'install', 'Pillow==11.3.0'], check=True)
    bundle = ROOT / 'app'
    bundle.mkdir(exist_ok=True)
    # Download the validation helpers from the same revision as one another.
    revision = subprocess.check_output(['gh', 'api', f'repos/{REPO}/commits/main', '--jq', '.sha'],
                                       text=True, timeout=30).strip()
    for filename in (*DEPENDENCIES, 'reports_mac_sync.py'):
        content = subprocess.check_output(['gh', 'api', f'repos/{REPO}/contents/{filename}?ref={revision}',
                                           '-H', 'Accept: application/vnd.github.raw+json'], timeout=30)
        target = bundle / filename
        target.parent.mkdir(exist_ok=True)
        write_file(target, content)

    agents = Path.home() / 'Library/LaunchAgents'
    agents.mkdir(parents=True, exist_ok=True)
    log = Path.home() / 'Library/Logs/SanchuReportsSync.log'
    log.parent.mkdir(parents=True, exist_ok=True)
    plist = agents / (LABEL + '.plist')
    domain = f'gui/{os.getuid()}'
    program = [str(output_ready), str(bundle / 'reports_mac_sync.py')]
    options = {'Label': LABEL, 'ProgramArguments': program, 'RunAtLoad': True, 'StartInterval': 300,
               'StartCalendarInterval': {'Hour': 8, 'Minute': 0},
               'EnvironmentVariables': {'PATH': os.environ['PATH']},
               'StandardOutPath': str(log), 'StandardErrorPath': str(log)}
    subprocess.run(['/bin/launchctl', 'bootout', f'{domain}/{LABEL}'], capture_output=True)
    write_file(plist, plistlib.dumps(options))
    subprocess.run(['/bin/launchctl', 'bootstrap', domain, str(plist)], check=True)
    print(f'Installed. Reports will appear in {OUTPUT}.')


def main():
    os.umask(0o077)
    configure_path()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--install', action='store_true')
    parser.add_argument('--refresh', action='store_true', help='Check fresh artifacts again now')
    args = parser.parse_args()
    if args.install:
        install()
        return
    if (datetime.now(IST).hour, datetime.now(IST).minute) < (7, 45) and not args.refresh:
        return
    ROOT.mkdir(parents=True, mode=0o700, exist_ok=True)
    with (ROOT / 'sync.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        sync(refresh=args.refresh)


if __name__ == '__main__':
    main()
