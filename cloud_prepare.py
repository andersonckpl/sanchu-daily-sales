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


def prepare_daily_review(records, coverage, day, output):
    from daily_review_scorecard import render
    from github_scorecard import image_filename

    start = day.replace(day=1)
    if any(value not in coverage['Vetbuddy'] for value in (start + timedelta(days=n) for n in range(day.day))):
        raise ValueError('Daily Review requires complete Vetbuddy month-to-date coverage.')
    with tempfile.TemporaryDirectory(prefix='madurai-daily-review-') as folder:
        staged = Path(folder)
        image = staged / image_filename(day, review=True)
        size = render(records, day, image)
        payload = image.read_bytes()
        if not 0 < len(payload) <= 10_000_000:
            raise ValueError('Daily Review PNG exceeds the output limit.')
        result = {
            'mode': 'daily_review', 'report_date': str(day), 'mtd_start': str(start),
            'status': 'passed', 'ready_for_delivery': True, 'issue_count': 0,
            'message_sent': False, 'image_size': size, 'image_bytes': len(payload),
            'image_sha256': hashlib.sha256(payload).hexdigest(),
        }
        (staged / 'cloud-prepare-result.json').write_text(json.dumps(result, indent=2) + '\n')
        shutil.copytree(staged, output)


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
            args = SimpleNamespace(headless=True, login=False, refresh=True,
                                   test_relogin=False, diagnose=False, include_returns=True)
            for module, name in ((vb, 'Vetbuddy'), (gf, 'GoFrugal')):
                module.ROOT = root
                module.PRIVATE = root / (name.lower() + '-private')
                module.OUT = root / 'Downloads' / name
                (module.PRIVATE / 'chrome-profile').mkdir(parents=True, mode=0o700)
            start = day
            result['coverage_requested'] = {'from': str(start), 'to': str(day)}
            with redirect_stdout(ProgressLog(sys.stdout)):
                stage = 'downloading_and_validating_fresh_vetbuddy_ranges'
                vb_ranges = list(ranges(start, day))
                vb.run(args, vb_ranges)
                vb_files = [vb.OUT / ('Vetbuddy_Madurai_' + str(a) + '_to_' + str(b) + '.xls')
                            for a, b in vb_ranges]
                import daily_sales_rules as rules
                from decimal import Decimal

                stage = 'reconciling_vetbuddy_vow_invoices'
                if len(vb_files) != 1:
                    raise ValueError('Expected one dated VetBuddy export.')
                raw = rules.excel_rows(vb_files[0])
                if rules.period_vb(raw) != (day, day):
                    raise ValueError('Unexpected VetBuddy date coverage.')
                start_row = next(i for i, row in enumerate(raw[:15])
                                 if 'Sr No.' in row and 'Invoice #' in row)
                headers = [rules.text(value) for value in raw[start_row]]
                required = {'Sr No.', 'Date', 'Invoice #', 'Services and Goods', 'Net Sales', 'Net Return'}
                if not required.issubset(headers):
                    raise ValueError('Missing VetBuddy invoice fields.')
                seen = set()
                records = []
                for number, values in enumerate(raw[start_row + 1:], start_row + 2):
                    row = dict(zip(headers, values))
                    serial = row.get('Sr No.')
                    if not isinstance(serial, (int, float)) or serial <= 0:
                        continue
                    bill = rules.text(row['Invoice #'])
                    if serial in seen or not bill or rules.report_date(row['Date']) != day:
                        raise ValueError('Unexpected VetBuddy invoice date, ID or serial.')
                    seen.add(serial)
                    name = rules.text(row['Services and Goods'])
                    net = Decimal(str(rules.amount(row['Net Sales']))) - Decimal(str(rules.amount(row['Net Return'])))
                    records.append(dict(source='Vetbuddy', date=day, bill=bill, name=name, row=number, revenue=net))
                flags, excluded = [], set()
                rules.exclude_vow_invoices(records, flags, excluded_bills=excluded)
                vow_rows = [row for row in records if (row['date'], row['bill']) in excluded]
                net = sum((row['revenue'] for row in vow_rows), Decimal(0))
                unit = sum((row['revenue'] for row in records), Decimal(0)) - net
                result.update(status='passed', ready_for_delivery=False,
                              vetbuddy_vow_net_before_gst=format(net, '.2f'),
                              vetbuddy_vow_bills=len(excluded),
                              vetbuddy_vow_vaccine_violations=sum(flag[1] == rules.VOW_VACCINE_VIOLATION for flag in flags),
                              vetbuddy_unit_net_before_gst=format(unit, '.2f'))
                return
                stage = 'downloading_and_validating_fresh_gofrugal_range'
                gf.run(args, start, day)
                manifest = json.loads((gf.OUT / ('GoFrugal_3123_' + str(start) + '_to_' + str(day) + '.json')).read_text())
                filename = manifest['file_name']
                if Path(filename).name != filename:
                    raise ValueError('Unexpected CSV filename.')
                gf_files = [gf.OUT / filename]
                stage = 'building_scorecard_with_existing_business_rules'
                import daily_sales_dashboard as dashboard
                dashboard.ROOT = root
                dashboard.MASTERS = root / 'Masters'
                records, coverage, flags, sources, retail_vow = dashboard.load_sources(vb_files, gf_files)
                from gofrugal_daily_returns import manifest_path, read_range

                returns = read_range(manifest_path(gf.OUT, start, day), start, day, 'Sanchu Madurai')
                data = dashboard.build(records, coverage, day, flags, sources, retail_vow=retail_vow,
                                       retail_returns=returns)
                from decimal import Decimal
                import re
                from closing_stock_validation import code_text

                vet_vow = {}
                for flag in flags:
                    if flag[1] != 'VOW invoice excluded' or not flag[2].startswith(str(day) + ' / '):
                        continue
                    _, _, identity, detail = flag
                    amount = re.search(r'excluded net pre-GST revenue (-?[0-9]+\.[0-9]{2});', detail)
                    if amount is None:
                        raise ValueError('Could not reconcile the excluded VetBuddy invoice amount.')
                    value = Decimal(amount[1])
                    if identity in vet_vow and vet_vow[identity] != value:
                        raise ValueError('Conflicting VetBuddy invoice totals.')
                    vet_vow[identity] = value

                retail_rows = [row for row in records if row['source'] == 'GoFrugal']
                phone_vow = [row for row in retail_rows if row.get('vow_violation')]
                excluded_keys = {(r['date'], code_text(r['bill'])) for r in retail_vow + phone_vow}
                regular_keys = {(r['date'], code_text(r['bill'])) for r in retail_rows
                                if not r.get('vow_violation') and not r.get('manual_adjustment')}
                tagged_gross = sum((Decimal(str(r['revenue'])) for r in retail_vow if r['date'] == day), Decimal(0))
                matched_gross = sum((Decimal(str(r['revenue'])) for r in phone_vow if r['date'] == day), Decimal(0))
                vow_returns = sum((amount for return_day, sold_day, bill, amount in returns
                                   if return_day == day and (sold_day, code_text(bill)) in excluded_keys), Decimal(0))
                unmatched_returns = sum(return_day == day and (sold_day, code_text(bill)) not in excluded_keys | regular_keys
                                        for return_day, sold_day, bill, amount in returns)
                if (tagged_gross + matched_gross).quantize(Decimal('0.01')) != Decimal(
                        str(data['gofrugal_vow_excluded']['daily']['revenue'])).quantize(Decimal('0.01')):
                    raise ValueError('VOW retail audit does not reconcile to Daily Sales.')
                result['vow_only'] = {
                    'vetbuddy_net_before_gst': format(sum(vet_vow.values(), Decimal(0)), '.2f'),
                    'vetbuddy_bills': len(vet_vow),
                    'gofrugal_tagged_before_gst': format(tagged_gross, '.2f'),
                    'gofrugal_phone_matched_before_gst': format(matched_gross, '.2f'),
                    'gofrugal_linked_returns_before_gst': format(vow_returns, '.2f'),
                    'gofrugal_unmatched_return_lines': unmatched_returns,
                    'gofrugal_net_before_gst': format(tagged_gross + matched_gross - vow_returns, '.2f'),
                    'gofrugal_bills': data['gofrugal_vow_excluded']['daily']['bills'],
                }
                result.update(status='passed', ready_for_delivery=False, daily=data['daily'],
                              vetbuddy_vow_vaccine_violations=data['vetbuddy_vow_vaccine_violations'],
                              gofrugal_return_lines_received=len(returns))
                return
                data['targets'] = dashboard.target_data(day, prefer_local=False)
                data['targets'].update(dashboard.required_ads(day, data['targets']['current_monthly'],
                                      data['mtd']['revenue'] if data['mtd'] else None))
                result['issue_count'] = len(data['issues'])
                if data.get('ready_for_delivery') is not True or data['issues']:
                    raise RuntimeError('Dashboard business validation requires review.')
                stage = 'rendering_and_validating_png'
                from daily_sales_image import render
                from PIL import Image
                image = root / ('Daily Sales Madurai ' + str(day) + '.png')
                render(data, image)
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
                    prepare_daily_review(records, coverage, day, review_output)
                    if allowed_day(datetime.now(ZoneInfo('Asia/Kolkata')).date(), pilot_delivered) != day:
                        raise RuntimeError('India date changed during the Daily Review build.')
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
