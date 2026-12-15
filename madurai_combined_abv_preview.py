"""Private 14 December Madurai combined clinical ABV preview."""
from collections import defaultdict
from datetime import date
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from playwright.sync_api import sync_playwright

import closing_stock_download as stock
from closing_stock_validation import code_text, columns, field_date, number, read_report
from cloud_credentials import browser_options
from cloud_master_config import decrypt_bundle
import daily_sales_rules as rules
import gofrugal_download as gf
from gofrugal_daily_returns import manifest_path, read_range
from sales_mis_archive import report_has_rows
from daily_review_scorecard import DOCTORS, render, summarize
import vetbuddy_download as vb


DAY = date(2026, 12, 14)
FIRST = DAY.replace(day=1)
OUTLET = 'Sanchu Madurai'
OUTPUT = Path('abv-review-preview')


def doctor_id(name):
    found = re.search(r'\bP\d+$', name.strip())
    return found.group() if found else name.strip()


def doctor_alias(name):
    cleaned = re.sub(r'\bP\d+\b', '', str(name), flags=re.I)
    cleaned = re.sub(r'^\s*dr(?:[. ]+|$)', '', cleaned, flags=re.I)
    return re.sub(r'[^a-z0-9]', '', cleaned.casefold())


def download_doctor_report(folder):
    gf.AUTH_SUBMITTED = False
    with sync_playwright() as browser:
        context = browser.chromium.launch_persistent_context(
            str(folder / 'gofrugal-3111-profile'), channel='chrome', headless=True,
            accept_downloads=True, **browser_options())
        try:
            tab = context.new_page()
            print('Opening 3111 in a separate read-only GoFrugal session.', flush=True)
            frame = stock.open_report(gf, context, tab, '3111')
            print('3111 opened. Verifying outlet scope and dates.', flush=True)
            stock.select_all_shops(gf, frame, '3111')
            gf.date_range(frame, FIRST, DAY)
            target = folder / '3111_source.xls'
            if not report_has_rows(gf, frame, gf.ExportBudget(240)):
                raise ValueError('3111 returned no sales.')
            print('3111 filters verified. Downloading XLS.', flush=True)
            stock.export(gf, frame, target, gf.ExportBudget(300))
            report = read_report(target.name, target.read_bytes())
        finally:
            context.close()
    period = rf'\bfrom\s+{FIRST:%d-%m-%Y}\s+(?:to\s+)?{DAY:%d-%m-%Y}\b'
    if 'All Shop Name' not in report[1] or not re.search(period, report[1], re.I):
        raise ValueError('3111 did not verify the required dates and outlet scope.')
    fields = ('Outlet Name', 'Bill No', 'Bill Dt.', 'Doctor Name', 'Item Amt BeforeTax', 'Sold Qty')
    pos = columns(report, fields)
    result = defaultdict(list)
    for row in report[3]:
        if rules.canonical(row[pos['Outlet Name']]) != rules.canonical(OUTLET):
            continue
        day = field_date(row[pos['Bill Dt.']], report[4])
        bill = code_text(row[pos['Bill No']])
        if not FIRST <= day <= DAY or not bill:
            raise ValueError('Invalid 3111 invoice date or number.')
        result[day, bill].append((doctor_alias(row[pos['Doctor Name']]),
                                 number(row[pos['Item Amt BeforeTax']], '3111 amount'),
                                 number(row[pos['Sold Qty']], '3111 quantity', blank_zero=True)))
    return result


def eligible_phone_links(vet_file, records, eligible, roles):
    by_invoice_and_pet = defaultdict(set)
    for row in records:
        if row['source'] == 'Vetbuddy' and row['role'] == 'Doctor':
            visit = (doctor_id(row['doctor']), row['date'], str(row['patient_id']).strip())
            if visit in eligible:
                by_invoice_and_pet[row['date'], row['bill'], visit[2]].add(visit)

    aliases = defaultdict(set)
    for code, label in DOCTORS.items():
        aliases[doctor_alias(label)].add(code)
    for row in records:
        if row['source'] == 'Vetbuddy' and row['role'] == 'Doctor':
            for label in (row['doctor'], row['raw_doctor']):
                if key := doctor_alias(label):
                    aliases[key].add(doctor_id(row['doctor']))
    eligible_doctors = {visit[0] for visit in eligible}
    master_aliases = defaultdict(set)
    for source, (display, role) in roles.items():
        code = doctor_id(display)
        if role == 'Doctor' and code in eligible_doctors:
            for label in (source, display):
                if key := doctor_alias(label):
                    master_aliases[key].add(code)
    for key, codes in master_aliases.items():
        if key not in aliases:
            aliases[key] = codes

    raw = rules.excel_rows(vet_file)
    head = next(i for i, row in enumerate(raw[:15]) if 'Sr No.' in row and 'Invoice #' in row)
    headers = [rules.text(value) for value in raw[head]]
    if not {'Client ID', 'Primary Phone', 'Date', 'Invoice #'}.issubset(headers):
        raise ValueError('VetBuddy link fields are missing.')
    phones = defaultdict(set)
    for values in raw[head + 1:]:
        row = dict(zip(headers, values))
        serial = row.get('Sr No.')
        if not isinstance(serial, (int, float)) or serial <= 0:
            continue
        phone = rules.normalized_phone(row['Primary Phone'])
        ids = re.fullmatch(r'\d+\s*\((\d+)\)', rules.text(row['Client ID']))
        if phone and ids:
            day = rules.report_date(row['Date'])
            key = (day, rules.text(row['Invoice #']), ids[1])
            phones[day, phone].update(by_invoice_and_pet[key])
    return aliases, phones


def link_retail(records, phone_audit, doctor_bills, returns, aliases, clinical_phones):
    retail = defaultdict(list)
    for row in records:
        if row['source'] == 'GoFrugal' and not row.get('manual_adjustment'):
            retail[row['date'], row['bill']].append(row)
    excluded = {key for key in retail
                if any((key[0], phone) in phone_audit['Vetbuddy']
                       for phone in phone_audit['GoFrugal'].get(key, ()))}
    refunds = defaultdict(Decimal)
    for day, sold_day, bill, amount in returns:
        refunds[sold_day, bill] += amount
    linked = defaultdict(Decimal)
    outcomes = {scope: defaultdict(lambda: [0, Decimal(0)]) for scope in ('daily', 'mtd')}
    for key, rows in retail.items():
        if key in excluded:
            continue
        day, bill = key
        sales = sum((Decimal(str(row['revenue'])) for row in rows), Decimal(0))
        qty = sum((Decimal(str(row['qty'])) for row in rows), Decimal(0))
        if any(row['qty'] < 0 or row['revenue'] < 0 for row in rows):
            raise ValueError('3123 already has signed rows. Review returns before correcting ABV.')
        net = sales - refunds[key]
        reference = doctor_bills.get(key, ())
        names = {name for name, _, _ in reference}
        status = 'unreconciled_report'
        if (reference and abs(sum(value for _, value, _ in reference) - sales) <= Decimal('0.01')
                and sum(quantity for _, _, quantity in reference) == qty):
            codes = aliases.get(next(iter(names)), set()) if len(names) == 1 and '' not in names else set()
            status = 'unverified_doctor'
            if len(codes) == 1:
                code, = codes
                candidates = {visit for phone in phone_audit['GoFrugal'].get(key, ())
                              for visit in clinical_phones[day, phone] if visit[0] == code}
                status = 'no_unique_pet_day'
                if len(candidates) == 1:
                    visit, = candidates
                    linked[visit] += net
                    status = 'included'
        for scope in ('daily', 'mtd') if day == DAY else ('mtd',):
            slot = outcomes[scope][status]
            slot[0] += 1
            slot[1] += net
    return linked, {scope: {status: {'bills': count, 'amount': format(value, '.2f')}
                            for status, (count, value) in labels.items()}
                    for scope, labels in outcomes.items()}


def is_sathya(name):
    return bool(re.search(r'\b(?:sathya|satya)\b', rules.canonical(name)))


def review_doctor_names(records, roles, names):
    result = []
    for code, shown in names.items():
        raw = sorted({row['raw_doctor'] for row in records if row['source'] == 'Vetbuddy'
                      and row['role'] == 'Doctor' and doctor_id(row['doctor']) == code})
        master = sorted({display for source, (display, role) in roles.items() if role == 'Doctor'
                         and (doctor_id(display) == code or source in raw
                              or re.search(rf'\b{re.escape(code)}\b', source))})
        result.append({'code': code, 'shown': shown, 'vetbuddy': raw, 'master': master,
                       'spelling_matches': any(doctor_alias(shown) == doctor_alias(label)
                                               for label in raw + master)})
    return result


def main():
    stage = 'reading the private master'
    try:
        with TemporaryDirectory(prefix='madurai-combined-abv-') as temporary:
            root = Path(temporary)
            decrypt_bundle(Path(__file__).with_name('encrypted') / 'cloud-masters.fernet',
                           os.environ['SANCHU_CLOUD_MASTER_KEY'], root)
            for module, name in ((vb, 'vetbuddy'), (gf, 'gofrugal')):
                module.ROOT = root
                module.PRIVATE = root / (name + '-private')
                module.OUT = root / name
                (module.PRIVATE / 'chrome-profile').mkdir(parents=True, mode=0o700)
            args = SimpleNamespace(headless=True, login=False, refresh=True, test_relogin=False,
                                   diagnose=False, include_returns=True)
            stage = 'downloading VetBuddy clinical and grooming sales'
            print(stage, flush=True)
            vb.run(args, [(FIRST, DAY)])
            vet_file = vb.OUT / f'Vetbuddy_Madurai_{FIRST}_to_{DAY}.xls'
            stage = 'downloading GoFrugal reports 3123 and 3126'
            print(stage, flush=True)
            gf.run(args, FIRST, DAY)
            meta = json.loads((gf.OUT / f'GoFrugal_3123_{FIRST}_to_{DAY}.json').read_text())
            filename = meta['file_name']
            if Path(filename).name != filename:
                raise ValueError('Unexpected GoFrugal export name.')
            retail_file = gf.OUT / filename
            if hashlib.sha256(retail_file.read_bytes()).hexdigest() != meta['sha256']:
                raise ValueError('GoFrugal sales export checksum differs.')
            returns = read_range(manifest_path(gf.OUT, FIRST, DAY), FIRST, DAY, OUTLET)
            stage = 'downloading GoFrugal Doctor Name report 3111'
            print(stage, flush=True)
            doctor_bills = download_doctor_report(root)
            stage = 'calculating verified doctor and pet-day attribution'
            master = root / 'Masters'
            roles = rules.roles_file(master / 'doctor_master.csv')
            audit = {}
            records, _, span, _ = rules.parse(vet_file, retail_file, rules.read_master(master / 'item_master.csv'),
                                                roles, phone_audit=audit)
            if (span['vb_start'], span['vb_end'], span['gf_start'], span['gf_end']) != (FIRST, DAY, FIRST, DAY):
                raise ValueError('Source period did not reconcile.')
            # Exclude only the identifiable wrong-unit doctor's reporting-date rows.
            wrong_day_bills = {row['bill'] for row in records
                               if row['source'] == 'Vetbuddy' and row['date'] == DAY
                               and any(is_sathya(row[field]) for field in ('doctor', 'raw_doctor'))}
            wrong_day_codes = {doctor_id(row['doctor']) for row in records
                               if row['source'] == 'Vetbuddy' and row['date'] == DAY
                               and row['bill'] in wrong_day_bills
                               and any(is_sathya(row[field]) for field in ('doctor', 'raw_doctor'))}
            raw_vb = rules.excel_rows(vet_file)
            header_row = next(i for i, row in enumerate(raw_vb[:15]) if 'Sr No.' in row and 'Invoice #' in row)
            source_headers = [rules.text(value) for value in raw_vb[header_row]]
            seen_sathya = defaultdict(lambda: {'bills': set(), 'dates': set(), 'net': Decimal(0)})
            for values in raw_vb[header_row + 1:]:
                row = dict(zip(source_headers, values))
                serial = row.get('Sr No.')
                name = rules.text(row.get('Doctor'))
                if not isinstance(serial, (int, float)) or serial <= 0 or not is_sathya(name):
                    continue
                found = seen_sathya[name]
                found['bills'].add((rules.report_date(row['Date']), rules.text(row['Invoice #'])))
                found['dates'].add(str(rules.report_date(row['Date'])))
                found['net'] += Decimal(str(rules.amount(row['Net Sales']))) - Decimal(str(rules.amount(row['Net Return'])))
            candidates = [{'vetbuddy': name, 'bills': len(value['bills']), 'dates': sorted(value['dates']),
                           'net_before_gst': format(value['net'], '.2f')}
                          for name, value in sorted(seen_sathya.items())]
            # When the operator's name matches zero or multiple bills on the date, retain the figures for review.
            if len(wrong_day_bills) == 1:
                records = [row for row in records if not (
                    row['source'] == 'Vetbuddy' and row['date'] == DAY and row['bill'] in wrong_day_bills
                    and doctor_id(row['doctor']) in wrong_day_codes)]
            eligible = set()
            roster = summarize(records, FIRST, DAY, eligible_clinical=eligible)[-1]
            aliases, phones = eligible_phone_links(vet_file, records, eligible, roles)
            linked, stats = link_retail(records, audit, doctor_bills, returns, aliases, phones)
            OUTPUT.mkdir(exist_ok=True)
            stage = 'rendering and verifying the two-section scorecard'
            image = OUTPUT / 'Madurai_Clinical_ABV_and_Grooming_2026-12-14_Roster_Review.png'
            render(records, DAY, image, retail=linked)
            summary = {'date': str(DAY), 'stats': stats, 'message_sent': False,
                       'doctor_names': review_doctor_names(records, roles, roster),
                       'sathya_candidates_mtd': candidates,
                       'sathya_matching_unit_bills_on_report_day': len(wrong_day_bills),
                       'sathya_unit_bills_removed': int(len(wrong_day_bills) == 1)}
            for scope, start in (('daily', DAY), ('mtd', FIRST)):
                before = summarize(records, start, DAY)
                after = summarize(records, start, DAY, retail=linked)
                base_count, base_abv = before[1]['Clinical']
                count, abv = after[1]['Clinical']
                if base_count != count:
                    raise ValueError('Clinical pet-day denominator changed.')
                summary[scope] = {'pet_days': count, 'vetbuddy_abv': format(base_abv, '.2f'),
                                  'combined_abv': format(abv, '.2f'), 'grooming': list(after[3])}
            (OUTPUT / 'preview-summary.json').write_text(json.dumps(summary, indent=2) + '\n')
            print('MADURAI_ABV_PREVIEW ' + json.dumps(summary), flush=True)
    except Exception as exc:
        print(f'ABV preview stopped during {stage} ({type(exc).__name__}).', flush=True)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
