"""Download completed Runo artifacts at Mac login; never request or analyze locally."""
import argparse
import csv
from datetime import date, datetime, timedelta, timezone
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import sys
from urllib.error import HTTPError
from urllib.request import Request, build_opener
from xml.etree import ElementTree
from zipfile import ZipFile
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
WORKFLOW = 'runo-cloud-build.yml'
NAMES = ['Sanchu Madurai', 'Sanchu Madurai Petstore']
IST = ZoneInfo('Asia/Kolkata')
MAX_BYTES = 25 * 1024 * 1024
_EXPIRY_REPORTED = False


def request(path, token, binary=False):
    global _EXPIRY_REPORTED
    from github_scorecard import API, SafeRedirect
    if not path.startswith('/') or path.startswith('//'):
        raise ValueError('Unexpected GitHub API path.')
    req = Request(API + path, headers={'Authorization': 'Bearer ' + token,
                  'Accept': 'application/vnd.github+json', 'User-Agent': 'SanchuRunoDownloader',
                  'X-GitHub-Api-Version': '2022-11-28'})
    with build_opener(SafeRedirect()).open(req, timeout=30) as response:
        expiry = response.headers.get('GitHub-Authentication-Token-Expiration')
        if expiry and not _EXPIRY_REPORTED:
            print('GitHub download token expires: ' + expiry + '. Renew with setup_runo_cloud.sh --renew-token before expiry.', flush=True)
            _EXPIRY_REPORTED = True
        body = response.read(MAX_BYTES + 1)
    if len(body) > MAX_BYTES:
        raise ValueError('GitHub response exceeds the download allowance.')
    return body if binary else json.loads(body)


def validate(payload, day):
    workbook = 'Daily Runo Analysis ' + str(day) + '.xlsx'
    csv_name = 'Runo Calls Madurai ' + str(day) + '.csv'
    wanted = {workbook, csv_name}
    with ZipFile(io.BytesIO(payload)) as archive:
        entries = archive.infolist()
        if len(entries) != 3 or {e.filename for e in entries} != wanted | {'Runo_Cloud_Result.json'}:
            raise ValueError('Unexpected or duplicate Runo artifact files.')
        if sum(e.file_size for e in entries) > MAX_BYTES:
            raise ValueError('Runo artifact is oversized.')
        meta = json.loads(archive.read('Runo_Cloud_Result.json'))
        if (meta.get('status') != 'passed' or meta.get('report_date') != str(day)
                or meta.get('scope') != NAMES or set(meta.get('files', {})) != wanted
                or meta.get('message_sent') is not False):
            raise ValueError('Runo artifact date, scope or build validation differs.')
        files = {name: archive.read(name) for name in wanted}
    for name, body in files.items():
        declared = meta['files'][name]
        if len(body) != declared['bytes'] or len(body) > 10_000_000 or hashlib.sha256(body).hexdigest() != declared['sha256']:
            raise ValueError('Runo file checksum or byte size differs.')
    with ZipFile(io.BytesIO(files[workbook])) as excel:
        if excel.testzip() is not None:
            raise ValueError('Workbook archive is damaged.')
        tree = ElementTree.fromstring(excel.read('xl/workbook.xml'))
        ns = {'s': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
        tabs = [node.attrib['name'] for node in tree.findall('s:sheets/s:sheet', ns)]
        expected = ['Summary', 'Phone lines', 'Missed by Hour', 'Missed call detail', 'Inbound and callbacks']
        if tabs not in (expected, expected + ['MTD Call Details']):
            raise ValueError('Workbook sheet structure differs.')
    rows = list(csv.reader(io.StringIO(files[csv_name].decode('utf-8-sig'))))
    expected_header = ['Call Id', 'Call Start Date (IST)', 'Call Type', 'Call Tag', 'Duration (in Sec)',
                       'Caller ID', 'Caller Name', 'Caller Phone Number', 'Phone']
    if not rows or rows[0] != expected_header or len(rows) - 1 != meta['metrics']['selected_call_count']:
        raise ValueError('Selected call CSV count or columns differ.')
    seen = set()
    for row in rows[1:]:
        if (len(row) != 9 or not row[0] or row[0] in seen or row[1][:10] != str(day)
                or row[6] not in NAMES or row[2] not in ('incoming', 'outgoing', 'missed')
                or not row[4].isdigit() or not row[7].isdigit() or not row[8].isdigit()):
            raise ValueError('Selected call CSV records failed validation.')
        seen.add(row[0])
    return files, meta


def candidates(runs, day):
    result = []
    for run in runs:
        if (run.get('conclusion') == 'success' and run.get('head_branch') == 'main'
                and run.get('path') == '.github/workflows/' + WORKFLOW
                and run.get('event') in ('schedule', 'workflow_dispatch')):
            created = datetime.fromisoformat(run['created_at'].replace('Z', '+00:00'))
            if created.astimezone(IST).date() > day:
                result.append(run)
    return sorted(result, key=lambda r: r['id'], reverse=True)[:5]


def fetch(day, token):
    runs = request('/actions/workflows/' + WORKFLOW + '/runs?branch=main&status=success&per_page=50', token)['workflow_runs']
    for run in candidates(runs, day):
        artifacts = request('/actions/runs/' + str(run['id']) + '/artifacts', token)['artifacts']
        artifacts = [a for a in artifacts if a.get('name') == 'runo-daily-output' and not a.get('expired')]
        if len(artifacts) != 1:
            continue
        artifact = artifacts[0]
        if artifact['size_in_bytes'] > MAX_BYTES:
            raise ValueError('Runo artifact exceeds the download allowance.')
        raw = request('/actions/artifacts/' + str(artifact['id']) + '/zip', token, binary=True)
        with ZipFile(io.BytesIO(raw)) as archive:
            manifest = json.loads(archive.read('Runo_Cloud_Result.json'))
        if manifest.get('report_date') != str(day):
            continue  # A manual older-date test is never today's report.
        files, meta = validate(raw, day)
        return files, meta, run['id']
    return None


def already_downloaded(root, day):
    marker = root / ('downloaded-' + str(day) + '.json')
    if not marker.is_file():
        return False
    try:
        data = json.loads(marker.read_text())
        for name, declared in data['files'].items():
            if Path(name).name != name:
                return False
            path = root / 'Output' / name
            if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != declared['sha256']:
                return False
        return len(data['files']) == 2 and data.get('report_date') == str(day)
    except (KeyError, ValueError, OSError):
        return False


def atomic(path, body):
    temporary = path.with_name(path.name + '.download-tmp')
    temporary.write_bytes(body)
    temporary.chmod(0o600)
    os.replace(temporary, path)


def save(root, day, files, meta, run_id):
    output = root / 'Output'
    output.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(IST).strftime('%Y%m%d-%H%M%S-%f')
    for name, body in files.items():
        if Path(name).name != name:
            raise ValueError('Unexpected output path.')
        path = output / name
        if path.is_symlink():
            raise ValueError('Runo output must be a regular file.')
        if path.exists() and path.read_bytes() != body:
            backup = root / 'previous-files' / stamp
            backup.mkdir(parents=True, exist_ok=True, mode=0o700)
            shutil.copy2(path, backup / name)
        atomic(path, body)
    marker = {'report_date': str(day), 'files': meta['files'], 'github_run_id': run_id,
              'downloaded_at_IST': datetime.now(IST).isoformat()}
    atomic(root / ('downloaded-' + str(day) + '.json'), (json.dumps(marker, indent=2) + '\n').encode())


def deliver_if_enabled(day, manual=False, download_only=False):
    if manual or download_only:
        return
    try:
        from .whatsapp_document import send_if_configured
    except ImportError:
        from whatsapp_document import send_if_configured
    send_if_configured(day)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--date', type=date.fromisoformat, help='Explicit completed date for a one-time download test')
    parser.add_argument('--download-only', action='store_true', help='Download/validate only, never open WhatsApp')
    args = parser.parse_args()
    if sys.platform != 'darwin':
        raise RuntimeError('Run the downloader on the existing Mac.')
    os.umask(0o077)
    now = datetime.now(IST)
    if args.date is None and now.hour < 6:
        print('NOT DUE: Runo download begins at 06:00 IST.'); return
    day = args.date or now.date() - timedelta(days=1)
    if day >= now.date():
        raise ValueError('Choose a completed India-time date.')
    with (ROOT / 'download.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print('HELD: another Runo download is active.'); return
        if already_downloaded(ROOT, day):
            print('ALREADY DOWNLOADED: ' + str(day) + '. No network request.')
            deliver_if_enabled(day, manual=args.date is not None, download_only=args.download_only)
            return
        from github_artifact_keychain import read
        found = fetch(day, read())
        if found is None:
            print('WAITING: completed Runo output for ' + str(day) + ' is not ready. Next check in five minutes while awake.'); return
        if args.date is None and datetime.now(IST).date() != now.date():
            raise ValueError('India date changed during download. Nothing saved.')
        files, meta, run_id = found
        save(ROOT, day, files, meta, run_id)
        print('RUNO DOWNLOADED: ' + str(day) + '; workbook and call CSV verified. No local analysis run.')
        print('FILES: ' + str(ROOT / 'Output'))
        deliver_if_enabled(day, manual=args.date is not None, download_only=args.download_only)


if __name__ == '__main__':
    try:
        main()
    except HTTPError as error:
        print('RUNO DOWNLOAD HOLD: GitHub HTTP ' + str(error.code) + '. Check token access/expiry; no stale file substituted.', file=sys.stderr)
        raise SystemExit(1)
    except (Exception, KeyboardInterrupt) as error:
        print('RUNO DOWNLOAD HOLD: ' + type(error).__name__ + '. No stale file substituted.', file=sys.stderr)
        raise SystemExit(1)
