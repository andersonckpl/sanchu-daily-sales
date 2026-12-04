"""Install the current validated month-end export bundle in the Mac folders."""
from collections import Counter
from datetime import datetime, timedelta
import os
from pathlib import Path, PurePosixPath
from shutil import copyfileobj
import subprocess
from tempfile import TemporaryDirectory
from urllib.parse import urlencode
from zipfile import ZipFile

from closing_stock_schedule import IST, active
from madurai_reports.mac_sync import KEY, REPO, gh_json

WORKFLOW = 'closing-stock-download.yml'
ARTIFACT = 'closing-stock-downloads'
COMPARISON_ARTIFACT = 'closing-stock-final-comparison'
COMPARISON_PARTS = {'xl/workbook.xml', '[Content_Types].xml'}
CODES = Counter('3138 3130 3123 3126 3218 30000004 30000005 3332 3230 13033 40000256 3434 3434'.split())


def fetch(today):
    params = urlencode({'branch': 'main', 'status': 'success', 'per_page': 20})
    path = f'repos/{REPO}/actions/workflows/{WORKFLOW}/runs?{params}'
    for run in gh_json(path)['workflow_runs']:
        started = datetime.fromisoformat(run['created_at'].replace('Z', '+00:00')).astimezone(IST)
        if started.date() != today or run['event'] not in ('schedule', 'workflow_dispatch'):
            continue
        artifacts = gh_json(f"repos/{REPO}/actions/runs/{run['id']}/artifacts")
        if any(a['name'] == ARTIFACT and not a['expired'] for a in artifacts['artifacts']):
            return int(run['id'])
    return None


def unpack(archive, output, today):
    end = today.replace(day=1) - timedelta(days=1)
    xls = output / 'xls'
    xls.mkdir()
    csv_name = f'3434_Stock_{end}.csv'
    expected = {f'{code}_{end:%Y-%m}.xls' for code in CODES if code != '3434'}
    expected.update(f'3434_{kind}_{end:%Y-%m}.xls' for kind in ('Opening', 'Closing'))
    with ZipFile(archive) as zipped:
        files = [item for item in zipped.infolist() if not item.is_dir()]
        paths = [item.filename for item in files]
        if len(files) != 14 or set(paths) != {f'xls/{name}' for name in expected} | {csv_name}:
            raise ValueError('Invalid file set in the encrypted closing-stock bundle.')
        for item in files:
            if not 0 < item.file_size <= 80 * 1024 * 1024:
                raise ValueError('Unexpected size in the closing-stock bundle.')
            path = PurePosixPath(item.filename)
            target = output / path
            with zipped.open(item) as source, target.open('xb') as destination:
                copyfileobj(source, destination)
    return xls, output / csv_name


def publish(xls, csv_file, destination, input_dir):
    input_dir.mkdir(parents=True, exist_ok=True)
    archive = input_dir.parent / 'Archive' / 'GoFrugal 3434'
    archive.mkdir(parents=True, exist_ok=True)
    current = list(input_dir.glob('3434*.csv'))
    if any(p.is_symlink() or not p.is_file() for p in current):
        raise ValueError('Existing 3434 inputs must be regular files.')
    if destination.exists() or destination.is_symlink():
        raise ValueError('Closing stock destination already exists.')
    moved = []
    published = False
    try:
        for p in current:
            target = archive / (datetime.now(IST).strftime('%Y%m%d-%H%M%S-%f_') + p.name)
            p.rename(target)
            moved.append((p, target))
        xls.rename(destination)
        published = True
        os.replace(csv_file, input_dir / csv_file.name)
    except OSError:
        if published:
            destination.rename(xls)
        for original, backup in reversed(moved):
            backup.rename(original)
        raise


def download_and_decrypt(run, artifact, encrypted_name, target):
    stage = target.parent
    subprocess.run(['gh', 'run', 'download', str(run), '--repo', REPO,
                    '--name', artifact, '--dir', str(stage)], check=True, timeout=180)
    subprocess.run(['age', '--decrypt', '--identity', str(KEY), '--output', str(target),
                    str(stage / encrypted_name)], check=True, timeout=120)


def sync_closing_stock(today, output):
    now = datetime.now(IST)
    if now.date() != today or not active(now):
        return
    root = output / 'Closing Stock'
    destination = root / today.isoformat()
    previous = today.replace(day=1) - timedelta(days=1)
    comparison = destination / f'Final_Comparison_{previous:%Y-%m}.xlsx'
    if destination.is_dir() and comparison.is_file():
        return
    run_marker = destination / '.gofrugal-run'
    run = int(run_marker.read_text().strip()) if run_marker.is_file() else fetch(today)
    if run is None:
        return
    root.mkdir(parents=True, exist_ok=True)
    if not destination.is_dir():
        with TemporaryDirectory(prefix='.closing-stock-', dir=root) as temporary:
            stage = Path(temporary)
            archive = stage / 'closing-stock.zip'
            download_and_decrypt(run, ARTIFACT, 'closing-stock.age', archive)
            xls, csv_file = unpack(archive, stage, today)
            (xls / run_marker.name).write_text(f'{run}\n')
            now = datetime.now(IST)
            if now.date() != today or not active(now):
                return
            publish(xls, csv_file, destination, output.parent / 'Closing Stock' / 'Input')
        print(f'Closing stock: 13 XLS exports and the closing 3434 CSV synced from run {run}.')

    artifacts = gh_json(f'repos/{REPO}/actions/runs/{run}/artifacts')['artifacts']
    if not any(a['name'] == COMPARISON_ARTIFACT and not a['expired'] for a in artifacts):
        return
    with TemporaryDirectory(prefix='.final-comparison-', dir=root) as temporary:
        workbook = Path(temporary) / comparison.name
        download_and_decrypt(run, COMPARISON_ARTIFACT, 'final-comparison.age', workbook)
        with ZipFile(workbook) as zipped:
            if not COMPARISON_PARTS <= set(zipped.namelist()) or zipped.testzip() is not None:
                raise ValueError('The Final Comparison artifact is not a valid XLSX workbook.')
        now = datetime.now(IST)
        if now.date() != today or not active(now):
            return
        os.replace(workbook, comparison)
    print(f'Closing stock: Final Comparison synced from run {run}.')
