"""Install a verified month-end bundle once per reporting month on the Mac."""
from collections import Counter
from datetime import date, datetime, timedelta
import json
import os
from pathlib import Path, PurePosixPath
from shutil import copyfileobj
import subprocess
from tempfile import NamedTemporaryFile, TemporaryDirectory
from urllib.parse import urlencode
from zipfile import ZipFile

from closing_stock_schedule import IST
from madurai_reports.mac_sync import KEY, REPO, gh_json

WORKFLOW = 'closing-stock-download.yml'
ARTIFACT = 'closing-stock-downloads'
COMPARISON_ARTIFACT = 'closing-stock-final-comparison'
COMPARISON_PARTS = {'xl/workbook.xml', '[Content_Types].xml'}
CODES = Counter('3138 3130 3123 3126 3218 30000004 30000005 3332 3230 13033 40000256 3434 3434'.split())


def month_end(day):
    return day.replace(day=1) - timedelta(days=1)


def xls_names(end):
    names = {f'{code}_{end:%Y-%m}.xls' for code in CODES if code != '3434'}
    names.update(f'3434_{kind}_{end:%Y-%m}.xls' for kind in ('Opening', 'Closing'))
    return names


def available_artifacts(run):
    response = gh_json(f'repos/{REPO}/actions/runs/{run}/artifacts')
    return {item['name'] for item in response['artifacts'] if not item['expired']}


def fetch(today, *, run_date=None):
    params = urlencode({'branch': 'main', 'status': 'success', 'per_page': 20})
    path = f'repos/{REPO}/actions/workflows/{WORKFLOW}/runs?{params}'
    first = today.replace(day=1)
    fallback = None
    for run in sorted(gh_json(path)['workflow_runs'], key=lambda item: int(item['id']), reverse=True):
        started = datetime.fromisoformat(run['created_at'].replace('Z', '+00:00')).astimezone(IST).date()
        if not first <= started <= today or (run_date is not None and started != run_date):
            continue
        if run['event'] not in ('schedule', 'workflow_dispatch'):
            continue
        run_id = int(run['id'])
        artifacts = available_artifacts(run_id)
        if ARTIFACT in artifacts:
            candidate = (run_id, started, artifacts)
            if COMPARISON_ARTIFACT in artifacts:
                return candidate
            if fallback is None:
                fallback = candidate
    return fallback


def unpack(archive, output, today):
    end = month_end(today)
    xls = output / 'xls'
    xls.mkdir()
    csv_name = f'3434_Stock_{end}.csv'
    expected = xls_names(end)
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


def write_receipt(path, receipt):
    with NamedTemporaryFile(dir=path.parent, mode='w', prefix='.closing-stock-', delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(receipt, stream)
            stream.close()
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def existing_bundle(root, input_dir, end, today):
    if not (input_dir / f'3434_Stock_{end}.csv').is_file():
        return None
    for folder in sorted(root.iterdir()):
        if not folder.is_dir() or folder.is_symlink():
            continue
        try:
            run_date = date.fromisoformat(folder.name)
        except ValueError:
            continue
        if today.replace(day=1) <= run_date <= today and all(
                (folder / name).is_file() for name in xls_names(end)):
            return folder
    return None


def sync_closing_stock(today, output):
    root = output / 'Closing Stock'
    root.mkdir(parents=True, exist_ok=True)
    end = month_end(today)
    input_dir = output.parent / 'Closing Stock' / 'Input'
    name = f'Final_Comparison_{end:%Y-%m}.xlsx'
    receipt_path = root / f'.gofrugal-{end:%Y-%m}.json'
    artifacts = None

    if receipt_path.is_file():
        receipt = json.loads(receipt_path.read_text())
        if receipt['comparison_synced']:
            return
        destination = root / date.fromisoformat(receipt['run_date']).isoformat()
        run = int(receipt['run'])
    else:
        destination = existing_bundle(root, input_dir, end, today)
        if destination is not None:
            run_date = date.fromisoformat(destination.name)
            marker = destination / '.gofrugal-run'
            if marker.is_file():
                run = int(marker.read_text().strip())
            else:
                match = fetch(today, run_date=run_date)
                if match is None:
                    return
                run, _, artifacts = match
        else:
            match = fetch(today)
            if match is None:
                return
            run, run_date, artifacts = match
            destination = root / run_date.isoformat()
            with TemporaryDirectory(prefix='.closing-stock-', dir=root) as temporary:
                stage = Path(temporary)
                archive = stage / 'closing-stock.zip'
                download_and_decrypt(run, ARTIFACT, 'closing-stock.age', archive)
                xls, csv_file = unpack(archive, stage, today)
                (xls / '.gofrugal-run').write_text(f'{run}\n')
                publish(xls, csv_file, destination, input_dir)
            print(f'Closing stock: 13 XLS exports and the closing 3434 CSV synced from run {run}.')
        receipt = {'run': run, 'run_date': run_date.isoformat(), 'comparison_synced': False}
        write_receipt(receipt_path, receipt)

    comparison = destination / name
    if not comparison.is_file():
        if artifacts is None:
            artifacts = available_artifacts(run)
        if COMPARISON_ARTIFACT not in artifacts:
            return
        destination.mkdir(exist_ok=True)
        with TemporaryDirectory(prefix='.final-comparison-', dir=root) as temporary:
            workbook = Path(temporary) / comparison.name
            download_and_decrypt(run, COMPARISON_ARTIFACT, 'final-comparison.age', workbook)
            with ZipFile(workbook) as zipped:
                if not COMPARISON_PARTS <= set(zipped.namelist()) or zipped.testzip() is not None:
                    raise ValueError('The Final Comparison artifact is not a valid XLSX workbook.')
            os.replace(workbook, comparison)
        print(f'Closing stock: Final Comparison synced from run {run}.')
    receipt['comparison_synced'] = True
    write_receipt(receipt_path, receipt)
