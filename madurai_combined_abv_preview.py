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


BAND_DOCTORS = {
    'P00158': 'Dr Vairavasamy',
    'P00157': 'Dr Chinthanaiyalan',
    'P00194': 'Dr Jaianusiya',
    'P00169': 'Dr Santhosh',
    'P00168': 'Dr Mohan Raj',
}
BANDS = (
    'Consultation only', '₹0–₹1,000', '>₹1,000–₹2,000', '>₹2,000–₹4,000', '>₹4,000',
)
CONSULTATIONS = {'consultation', 'night consultation', 'emergency consultation'}
VACCINE_SUPPORT = {'vaccine cold chain storage charges', 'vaccination disposable charges'}


def clinical_line(row, vaccine_bills, *, include_diagnostic=False):
    if row['category'] != 'Clinical' and not (include_diagnostic and row['category'] == 'Diagnostic'):
        return False
    item = rules.canonical(row['name']).replace('-', ' ')
    return item != 'one time pet registration' and not (
        (row['date'], row['bill']) in vaccine_bills and item in VACCINE_SUPPORT)


def invoice_mix_and_conversions(records, vet_file, audit, returns):
    vet_rows = [r for r in records if r['source'] == 'Vetbuddy']
    vaccine_bills = {(r['date'], r['bill']) for r in vet_rows if r['category'] == 'Vaccination'}
    all_bill_lines = defaultdict(list)
    clinical_by_doctor = defaultdict(list)
    clinical_pets, ip_pets, clinical_bills = set(), set(), set()
    pet_doctors, bill_doctors = defaultdict(set), defaultdict(set)
    for row in vet_rows:
        day, bill = row['date'], row['bill']
        all_bill_lines[day, bill].append(row)
        clinical = clinical_line(row, vaccine_bills)
        if row['qty'] > 0:
            if clinical:
                invoice = (day, bill)
                clinical_bills.add(invoice)
                code = doctor_id(row['doctor']) if row['role'] == 'Doctor' else ''
                if code:
                    bill_doctors[invoice].add(code)
                if row['patient_id']:
                    pet = (day, str(row['patient_id']))
                    clinical_pets.add(pet)
                    if code:
                        pet_doctors[pet].add(code)
            if (row['category'] == 'Boarding' and rules.canonical(row['subcategory']) == 'ip boarding'
                    and row['patient_id']):
                ip_pets.add((day, str(row['patient_id'])))
        code = doctor_id(row['doctor'])
        if row['role'] == 'Doctor' and code in BAND_DOCTORS and clinical_line(
                row, vaccine_bills, include_diagnostic=True):
            clinical_by_doctor[day, bill, code].append(row)

    def consultation(row):
        return row['category'] == 'Clinical' and (
            rules.canonical(row['name']) in CONSULTATIONS
            or rules.canonical(row['subcategory']) in CONSULTATIONS)

    bands = {scope: {code: [0] * len(BANDS) for code in BAND_DOCTORS} for scope in ('daily', 'mtd')}
    for (day, bill, code), rows in clinical_by_doctor.items():
        if not any(row['qty'] > 0 for row in rows):
            continue
        net = sum((Decimal(str(row['sales'])) - Decimal(str(row['returns'])) for row in rows), Decimal(0))
        if net < 0:
            continue
        bill_lines = [row for row in all_bill_lines[day, bill] if row['revenue'] != 0]
        if not bill_lines:
            bill_lines = [row for row in all_bill_lines[day, bill] if row['qty'] > 0]
        if bill_lines and all(consultation(row) for row in bill_lines):
            bucket = 0
        else:
            bucket = next((index for index, upper in enumerate((1000, 2000, 4000), 1) if net <= upper), 4)
        bands['mtd'][code][bucket] += 1
        if day == DAY:
            bands['daily'][code][bucket] += 1

    raw = rules.excel_rows(vet_file)
    head = next(i for i, row in enumerate(raw[:15]) if 'Sr No.' in row and 'Invoice #' in row)
    headers = [rules.text(value) for value in raw[head]]
    if not {'Primary Phone', 'Date', 'Invoice #'}.issubset(headers):
        raise ValueError('VetBuddy conversion link fields are missing.')
    bills_by_phone = defaultdict(set)
    for values in raw[head + 1:]:
        row = dict(zip(headers, values))
        serial = row.get('Sr No.')
        if not isinstance(serial, (int, float)) or serial <= 0:
            continue
        day, bill = rules.report_date(row['Date']), rules.text(row['Invoice #'])
        phone = rules.normalized_phone(row['Primary Phone'])
        if phone and (day, bill) in clinical_bills:
            bills_by_phone[day, phone].add((day, bill))

    net_retail_bills = defaultdict(Decimal)
    for row in records:
        if row['source'] == 'GoFrugal' and not row.get('manual_adjustment'):
            net_retail_bills[row['date'], row['bill']] += Decimal(str(row['revenue']))
    for day, sold_day, bill, amount in returns:
        if (sold_day, bill) in net_retail_bills:
            net_retail_bills[sold_day, bill] -= amount

    retail_converted = set()
    ambiguous_retail = set()
    for key, net in net_retail_bills.items():
        phones = audit['GoFrugal'].get(key, ())
        if net <= 0 or any((key[0], phone) in audit['Vetbuddy'] for phone in phones):
            continue
        matches = {bill for phone in phones for bill in bills_by_phone[key[0], phone]}
        if len(matches) == 1:
            retail_converted.update(matches)
        elif matches:
            ambiguous_retail.add(key)

    def pair(numerator, denominator, start):
        return [sum(day >= start for day, _ in numerator), sum(day >= start for day, _ in denominator)]

    def doctor_pairs(numerator, denominator, attributed, start):
        buckets = defaultdict(set)
        for event in denominator:
            candidates = attributed[event]
            code = next(iter(candidates)) if len(candidates) == 1 else None
            buckets[code if code in BAND_DOCTORS else 'unassigned'].add(event)
        result = {code: pair(numerator & buckets[code], buckets[code], start)
                  for code in (*BAND_DOCTORS, 'unassigned')}
        assert [sum(values[i] for values in result.values()) for i in (0, 1)] == pair(
            numerator, denominator, start)
        return result

    return {'bands': bands, 'band_doctors': BAND_DOCTORS, 'band_labels': BANDS,
            'doctor_boarding': {scope: doctor_pairs(clinical_pets & ip_pets, clinical_pets, pet_doctors, first)
                                for scope, first in (('daily', DAY), ('mtd', FIRST))},
            'doctor_retail_conversion': {scope: doctor_pairs(retail_converted, clinical_bills, bill_doctors, first)
                                         for scope, first in (('daily', DAY), ('mtd', FIRST))},
            'boarding': {scope: pair(clinical_pets & ip_pets, clinical_pets, first)
                         for scope, first in (('daily', DAY), ('mtd', FIRST))},
            'retail_conversion': {scope: pair(retail_converted, clinical_bills, first)
                                  for scope, first in (('daily', DAY), ('mtd', FIRST))},
            'ambiguous_retail_bills': len(ambiguous_retail)}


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
            # P00190 was confirmed as the wrong-unit doctor for this preview.
            wrong_unit_doctor = 'P00190'
            records = [row for row in records if row['source'] != 'Vetbuddy'
                       or row['role'] != 'Doctor'
                       or doctor_id(row['doctor']) != wrong_unit_doctor]
            eligible = set()
            base_mtd = summarize(records, FIRST, DAY, eligible_clinical=eligible)
            roster = base_mtd[-1]
            hidden_doctors = {'P00182'} if not base_mtd[0]['Clinical'].get('P00182', (0, None))[0] else set()
            aliases, phones = eligible_phone_links(vet_file, records, eligible, roles)
            linked, stats = link_retail(records, audit, doctor_bills, returns, aliases, phones)
            review_metrics = invoice_mix_and_conversions(records, vet_file, audit, returns)
            OUTPUT.mkdir(exist_ok=True)
            stage = 'rendering and verifying the two-section scorecard'
            image = OUTPUT / 'Madurai_Daily_Review_2026-12-14_Doctor_Conversions.png'
            summary = {'date': str(DAY), 'stats': stats, 'message_sent': False,
                       'doctor_names': review_doctor_names(records, roles, {code: name for code, name in roster.items()
                                                                          if code not in hidden_doctors}),
                       'review_metrics': review_metrics,
                       'hidden_doctor_codes': sorted(hidden_doctors),
                       'excluded_wrong_unit_doctor': wrong_unit_doctor}
            rendered_metrics = {}
            for scope, start in (('daily', DAY), ('mtd', FIRST)):
                before = summarize(records, start, DAY)
                after = summarize(records, start, DAY, retail=linked)
                rendered_metrics[scope] = after
                base_count, base_abv = before[1]['Clinical']
                count, abv = after[1]['Clinical']
                if base_count != count:
                    raise ValueError('Clinical pet-day denominator changed.')
                summary[scope] = {'pet_days': count, 'vetbuddy_abv': format(base_abv, '.2f'),
                                  'combined_abv': format(abv, '.2f'), 'grooming': list(after[3])}
            (OUTPUT / 'preview-summary.json').write_text(json.dumps(summary, indent=2) + '\n')
            print('MADURAI_ABV_PREVIEW ' + json.dumps(summary), flush=True)
            (OUTPUT / 'render-aggregates.json').write_text(json.dumps({
                'metrics': rendered_metrics,
                'linked_retail_daily': stats['daily'].get('included', {}).get('amount', '0'),
                'linked_retail_mtd': stats['mtd'].get('included', {}).get('amount', '0'),
                'hidden_doctors': sorted(hidden_doctors),
                'review_metrics': review_metrics,
            }, default=str))
            render(records, DAY, image, retail=linked, hidden_doctors=hidden_doctors, review_metrics=review_metrics)
    except Exception as exc:
        import traceback
        trace = traceback.extract_tb(exc.__traceback__)
        location = ' > '.join(f'{Path(frame.filename).name}:{frame.lineno}:{frame.name}' for frame in trace[-5:])
        print(f'ABV preview stopped during {stage} ({type(exc).__name__}) at {location}.', flush=True)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
