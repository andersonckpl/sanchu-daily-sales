"""Build a fresh cloud scorecard, with no WhatsApp import, send or schedule."""
from contextlib import redirect_stdout
from datetime import datetime, timedelta
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from automation_policy import START, END
from cloud_credentials import credentials
from cloud_download_test import ProgressLog
from cloud_master_config import decrypt_bundle

ROOT = Path(__file__).resolve().parent


def allowed_day(today, pilot_delivered=False):
    if not (START <= today <= END or (today > END and pilot_delivered)):
        raise RuntimeError('Cloud preparation is outside the authorized India-time window.')
    return today - timedelta(days=1)


def ranges(start, end):
    while start <= end:
        last = min(start + timedelta(days=29), end)
        yield start, last
        start = last + timedelta(days=1)


def prepare_daily_review(records, coverage, day, output, *, review_options=None, retail_audit=None):
    from daily_review_scorecard import render
    from github_scorecard import image_filename

    start = day.replace(day=1)
    if any(value not in coverage['Vetbuddy'] for value in (start + timedelta(days=n) for n in range(day.day))):
        raise ValueError('Daily Review requires complete Vetbuddy month-to-date coverage.')
    with tempfile.TemporaryDirectory(prefix='madurai-daily-review-') as folder:
        staged = Path(folder)
        image = staged / image_filename(day, review=True)
        size = render(records, day, image, **(review_options or {}))
        payload = image.read_bytes()
        if not 0 < len(payload) <= 10_000_000:
            raise ValueError('Daily Review PNG exceeds the output limit.')
        result = {
            'mode': 'daily_review', 'report_date': str(day), 'mtd_start': str(start),
            'status': 'passed', 'ready_for_delivery': True, 'issue_count': 0,
            'message_sent': False, 'image_size': size, 'image_bytes': len(payload),
            'image_sha256': hashlib.sha256(payload).hexdigest(),
        }
        if retail_audit is not None:
            result['retail_attribution'] = retail_audit
        (staged / 'cloud-prepare-result.json').write_text(json.dumps(result, indent=2) + '\n')
        shutil.copytree(staged, output)


def issue_lines(issues, records, day):
    """Explain a held scorecard using catalogue codes and names only, never client or bill data."""
    rows = [row for row in records if row['date'] == day]
    items = sorted({str(row['item']) for row in rows
                    if row['source'] == 'GoFrugal' and row['category'] == 'Unmapped'})
    services = sorted({str(row['name']) for row in rows
                       if row['source'] == 'Vetbuddy' and row['appointment_eligible']
                       and row['category'].startswith('Other / ')})
    lines = list(issues)
    if issues and items:
        lines.append('Unmapped retail item codes: ' + ', '.join(items[:20]))
    if issues and services:
        lines.append('Services needing a category: ' + ', '.join(name[:80] for name in services[:20]))
    return lines


def main():
    os.umask(0o077)
    output = ROOT / 'cloud-output'
    # A fresh output directory prevents a stale PNG surviving a failed test.
    if output.exists():
        shutil.rmtree(output)
    output.mkdir(mode=0o700)
    review_output = ROOT / 'cloud-review-output'
    if review_output.exists():
        shutil.rmtree(review_output)
    result = {'mode': 'cloud_prepare_only', 'status': 'starting',
              'whatsapp_opened': False, 'message_sent': False,
              'schedule_installed': False, 'raw_reports_uploaded': False}
    stage = 'checking_secrets_and_authorized_dates'
    try:
        pilot_delivered = os.environ.get('SANCHU_CLOUD_PILOT_VERIFIED') == 'true'
        day = allowed_day(datetime.now(ZoneInfo('Asia/Kolkata')).date(), pilot_delivered)
        result['report_date'] = str(day)
        # Gate on the GitHub Linux test and required credentials before any browser.
        for service in ('VETBUDDY', 'GOFRUGAL'):
            check = credentials(service)
            check.clear()
        key = os.environ.get('SANCHU_CLOUD_MASTER_KEY', '').strip()
        if not key:
            raise RuntimeError('SANCHU_CLOUD_MASTER_KEY is required.')
        with tempfile.TemporaryDirectory(prefix='sanchu-cloud-build-') as temporary:
            root = Path(temporary)
            stage = 'decrypting_and_validating_current_masters'
            result['config_hashes'] = decrypt_bundle(ROOT / 'encrypted/cloud-masters.fernet', key, root)
            del key
            import vetbuddy_download as vb
            import gofrugal_download as gf
            from playwright.sync_api import TimeoutError as BrowserTimeout
            args = SimpleNamespace(headless=True, login=False, refresh=True,
                                   test_relogin=False, diagnose=False, include_returns=True)
            from daily_sales_rules import read_master
            args.known_items = set(read_master(root / 'Masters/item_master.csv'))
            for module, name in ((vb, 'Vetbuddy'), (gf, 'GoFrugal')):
                module.ROOT = root
                module.PRIVATE = root / (name.lower() + '-private')
                module.OUT = root / 'Downloads' / name
                (module.PRIVATE / 'chrome-profile').mkdir(parents=True, mode=0o700)
            start = (day.replace(day=1) - timedelta(days=1)).replace(day=1)
            result['coverage_requested'] = {'from': str(start), 'to': str(day)}
            with redirect_stdout(ProgressLog(sys.stdout)):
                stage = 'downloading_and_validating_fresh_vetbuddy_ranges'
                vb_ranges = list(ranges(start, day))
                vb.run(args, vb_ranges)
                vb_files = [vb.OUT / ('Vetbuddy_Madurai_' + str(a) + '_to_' + str(b) + '.xls')
                            for a, b in vb_ranges]
                stage = 'downloading_and_validating_fresh_gofrugal_range'
                try:
                    gf.run(args, start, day)
                except (gf.StopRun, BrowserTimeout, TimeoutError) as error:
                    if isinstance(error, gf.StopRun) and not any(
                        phrase in str(error) for phrase in (
                            'filters did not load', 'not ready after login/session recovery',
                            '5-minute limit', '5-minute export budget', 'Could not open GoFrugal Chrome',
                        )
                    ):
                        raise
                    print("Retrying the Madurai GoFrugal export in a fresh session.", flush=True)
                    gf.AUTH_SUBMITTED = False
                    gf.PRIVATE = root / 'gofrugal-retry-private'
                    gf.OUT = root / 'Downloads' / 'GoFrugal-retry'
                    (gf.PRIVATE / 'chrome-profile').mkdir(parents=True, mode=0o700)
                    gf.run(args, start, day)
                manifest = json.loads((gf.OUT / ('GoFrugal_3123_' + str(start) + '_to_' + str(day) + '.json')).read_text())
                filename = manifest['file_name']
                if Path(filename).name != filename:
                    raise ValueError('Unexpected CSV filename.')
                gf_files = [gf.OUT / filename]
                stage = 'building_scorecard_with_existing_business_rules'
                import gofrugal_item_master
                for line in gofrugal_item_master.adopt(gf.OUT, root / 'Masters/item_master.csv'):
                    print('STEP: ' + line, flush=True)
                import daily_sales_dashboard as dashboard
                dashboard.ROOT = root
                dashboard.MASTERS = root / 'Masters'
                review_audit = {}
                records, coverage, flags, sources, retail_vow = dashboard.load_sources(
                    vb_files, gf_files, review_phone_audit=review_audit)
                from gofrugal_daily_returns import manifest_path, read_range

                returns = read_range(manifest_path(gf.OUT, start, day), start, day, 'Sanchu Madurai')
                data = dashboard.build(records, coverage, day, flags, sources, retail_vow=retail_vow,
                                       retail_returns=returns)
                data['targets'] = dashboard.target_data(day, prefer_local=False)
                data['targets'].update(dashboard.required_ads(day, data['targets']['current_monthly'],
                                      data['mtd']['revenue'] if data['mtd'] else None))
                result['issue_count'] = len(data['issues'])
                for line in issue_lines(data['issues'], records, day):
                    print('STEP: held by check: ' + line, flush=True)
                if data.get('ready_for_delivery') is not True or data['issues']:
                    raise RuntimeError('Dashboard business validation requires review.')
                stage = 'rendering_and_validating_png'
                from daily_sales_image import image_notes, render
                from PIL import Image
                image = root / ('Daily Sales Madurai ' + str(day) + '.png')
                render(data, image)
                for note in image_notes(data):
                    print('STEP: check, not shown on the image: ' + note, flush=True)
                if image.stat().st_size > 10_000_000:
                    raise ValueError('Scorecard image exceeds the output limit.')
                with Image.open(image) as png:
                    if png.format != 'PNG':
                        raise ValueError('Scorecard is not PNG.')
                    result['image_size'] = list(png.size)
                    png.verify()
                # Recheck the cutoff after website waits before releasing any image.
                if allowed_day(datetime.now(ZoneInfo('Asia/Kolkata')).date(), pilot_delivered) != day:
                    raise RuntimeError('India date changed during the cloud build.')
                shutil.copyfile(image, output / image.name)
                result.update(status='passed', ready_for_delivery=True, daily=data['daily'],
                              image_sha256=hashlib.sha256(image.read_bytes()).hexdigest(),
                              image_bytes=image.stat().st_size, mtd=data['mtd'],
                              gofrugal_vow_excluded=data['gofrugal_vow_excluded'],
                              vetbuddy_vow_vaccine_violations=data['vetbuddy_vow_vaccine_violations'],
                              gofrugal_returns_deducted=data['gofrugal_returns_deducted'],
                              gofrugal_unmatched_return_lines_mtd=data['gofrugal_unmatched_return_lines_mtd'],
                              november_vow_adjustment=data['november_vow_adjustment'],
                              service_mapping_check={k: data['service_mapping_check'][k]
                                  for k in ('automatic_services', 'unresolved_qualifying_services')})
                try:
                    from daily_review_retail import prepare_review_inputs
                    from daily_sales_rules import roles_file

                    # Preserve the first verified sales image if the independent 3111 export fails.
                    now = datetime.now(ZoneInfo('Asia/Kolkata'))
                    sales_buffer = now.replace(hour=8, minute=57, second=0, microsecond=0)
                    timeout = 150
                    if now < now.replace(hour=9, minute=0, second=0, microsecond=0):
                        timeout = min(timeout, int((sales_buffer - now).total_seconds()))
                    if timeout < 45:
                        raise TimeoutError('Keep the Daily Sales delivery window available.')
                    review_records, review_options, retail_stats = prepare_review_inputs(
                        records, vb_files, review_audit, returns,
                        roles_file(root / 'Masters' / 'doctor_master.csv'), day, timeout=timeout)
                    prepare_daily_review(review_records, coverage, day, review_output,
                                         review_options=review_options, retail_audit=retail_stats)
                    if allowed_day(datetime.now(ZoneInfo('Asia/Kolkata')).date(), pilot_delivered) != day:
                        raise RuntimeError('India date changed during the Daily Review build.')
                    from daily_review_scorecard import review_notes
                    for note in review_notes(review_options.get('review_metrics')):
                        print('STEP: check, not shown on the image: ' + note, flush=True)
                    print('Daily Review scorecard prepared and validated.')
                except Exception as exc:
                    shutil.rmtree(review_output, ignore_errors=True)
                    print('Daily Review scorecard held (' + type(exc).__name__ + ').')
        print('Cloud scorecard prepared and validated. No WhatsApp message sent.')
        return 0
    except Exception as exc:
        result.update(status='failed', stage=stage, error_type=type(exc).__name__)
        print('Cloud preparation held at ' + stage + ' (' + type(exc).__name__ + ').')
        return 1
    finally:
        if result['status'] != 'passed':
            for image in output.glob('*.png'):
                image.unlink()
        (output / 'cloud-prepare-result.json').write_text(json.dumps(result, indent=2) + '\n')


if __name__ == '__main__':
    sys.exit(main())
