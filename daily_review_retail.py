"""Build the Madurai combined clinical ABV and conversion figures from verified exports."""
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

import closing_stock_download as stock
from closing_stock_validation import code_text, columns, field_date, number, read_report
from cloud_credentials import browser_options
import daily_sales_rules as rules
import gofrugal_download as gf
from sales_mis_archive import report_has_rows
from daily_review_scorecard import DOCTORS, summarize


OUTLET = 'Sanchu Madurai'


def doctor_id(name):
    found = re.search(r'\bP\d+$', name.strip())
    return found.group() if found else name.strip()


def doctor_alias(name):
    cleaned = re.sub(r'\bP\d+\b', '', str(name), flags=re.I)
    cleaned = re.sub(r'^\s*dr(?:[. ]+|$)', '', cleaned, flags=re.I)
    return re.sub(r'[^a-z0-9]', '', cleaned.casefold())


def download_doctor_report(folder, first, report_day, *, outlet=OUTLET):
    from playwright.sync_api import sync_playwright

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
            gf.date_range(frame, first, report_day)
            target = folder / '3111_source.xls'
            if not report_has_rows(gf, frame, gf.ExportBudget(240)):
                raise ValueError('3111 returned no sales.')
            print('3111 filters verified. Downloading XLS.', flush=True)
            stock.export(gf, frame, target, gf.ExportBudget(300))
            report = read_report(target.name, target.read_bytes())
        finally:
            context.close()
    return doctor_bills_from_report(report, first, report_day, outlet)


def doctor_bills_from_report(report, first, report_day, outlet):
    period = rf'\bfrom\s+{first:%d-%m-%Y}\s+(?:to\s+)?{report_day:%d-%m-%Y}\b'
    if 'All Shop Name' not in report[1] or not re.search(period, report[1], re.I):
        raise ValueError('3111 did not verify the required dates and outlet scope.')
    fields = ('Outlet Name', 'Bill No', 'Bill Dt.', 'Doctor Name', 'Item Amt BeforeTax', 'Sold Qty')
    pos = columns(report, fields)
    result = defaultdict(list)
    for row in report[3]:
        if rules.canonical(row[pos['Outlet Name']]) != rules.canonical(outlet):
            continue
        day = field_date(row[pos['Bill Dt.']], report[4])
        bill = code_text(row[pos['Bill No']])
        if not first <= day <= report_day or not bill:
            raise ValueError('Invalid 3111 invoice date or number.')
        result[day, bill].append((doctor_alias(row[pos['Doctor Name']]),
                                 number(row[pos['Item Amt BeforeTax']], '3111 amount'),
                                 number(row[pos['Sold Qty']], '3111 quantity', blank_zero=True)))
    return result


def eligible_phone_links(source_phones, records, eligible, roles, *, doctors=DOCTORS):
    by_invoice_and_pet = defaultdict(set)
    for row in records:
        if row['source'] == 'Vetbuddy' and row['role'] == 'Doctor':
            visit = (doctor_id(row['doctor']), row['date'], str(row['patient_id']).strip())
            if visit in eligible:
                by_invoice_and_pet[row['date'], row['bill'], visit[2]].add(visit)

    aliases = defaultdict(set)
    for code, label in doctors.items():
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

    phones = defaultdict(set)
    for (day, bill, pet_id), numbers in source_phones.items():
        for phone in numbers:
            phones[day, phone].update(by_invoice_and_pet[day, bill, pet_id])
    return aliases, phones


def link_retail(records, phone_audit, doctor_bills, returns, aliases, clinical_phones, report_day):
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
        for scope in ('daily', 'mtd') if day == report_day else ('mtd',):
            slot = outcomes[scope][status]
            slot[0] += 1
            slot[1] += net
    return linked, {scope: {status: {'bills': count, 'amount': format(value, '.2f')}
                            for status, (count, value) in labels.items()}
                    for scope, labels in outcomes.items()}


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


def invoice_mix_and_conversions(records, source_phones, audit, returns, report_day, *, band_doctors=BAND_DOCTORS):
    first = report_day.replace(day=1)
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
        if row['role'] == 'Doctor' and code in band_doctors and clinical_line(
                row, vaccine_bills, include_diagnostic=True):
            clinical_by_doctor[day, bill, code].append(row)

    def consultation(row):
        return row['category'] == 'Clinical' and (
            rules.canonical(row['name']) in CONSULTATIONS
            or rules.canonical(row['subcategory']) in CONSULTATIONS)

    bands = {scope: {code: [0] * len(BANDS) for code in band_doctors} for scope in ('daily', 'mtd')}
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
        if day == report_day:
            bands['daily'][code][bucket] += 1

    bills_by_phone = defaultdict(set)
    for (day, bill, _), numbers in source_phones.items():
        if (day, bill) in clinical_bills:
            for phone in numbers:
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
            buckets[code if code in band_doctors else 'unassigned'].add(event)
        result = {code: pair(numerator & buckets[code], buckets[code], start)
                  for code in (*band_doctors, 'unassigned')}
        assert [sum(values[i] for values in result.values()) for i in (0, 1)] == pair(
            numerator, denominator, start)
        return result

    return {'bands': bands, 'band_doctors': band_doctors, 'band_labels': BANDS,
            'doctor_boarding': {scope: doctor_pairs(clinical_pets & ip_pets, clinical_pets, pet_doctors, first)
                                for scope, first in (('daily', report_day), ('mtd', first))},
            'doctor_retail_conversion': {scope: doctor_pairs(retail_converted, clinical_bills, bill_doctors, first)
                                         for scope, first in (('daily', report_day), ('mtd', first))},
            'boarding': {scope: pair(clinical_pets & ip_pets, clinical_pets, first)
                         for scope, first in (('daily', report_day), ('mtd', first))},
            'retail_conversion': {scope: pair(retail_converted, clinical_bills, first)
                                  for scope, first in (('daily', report_day), ('mtd', first))},
            'ambiguous_retail_bills': len(ambiguous_retail)}


def vet_phone_index(vet_files, first, report_day):
    by_day = {}
    for file in vet_files:
        raw = rules.excel_rows(file)
        start, end = rules.period_vb(raw)
        current = {start + timedelta(days=i): defaultdict(set)
                   for i in range((end - start).days + 1)
                   if first <= start + timedelta(days=i) <= report_day}
        if not current:
            continue
        head = next(i for i, row in enumerate(raw[:15]) if 'Sr No.' in row and 'Invoice #' in row)
        headers = [rules.text(value) for value in raw[head]]
        if not {'Client ID', 'Primary Phone', 'Date', 'Invoice #'}.issubset(headers):
            raise ValueError('VetBuddy phone and invoice link fields are missing.')
        for values in raw[head + 1:]:
            row = dict(zip(headers, values))
            serial = row.get('Sr No.')
            if not isinstance(serial, (int, float)) or serial <= 0:
                continue
            day = rules.report_date(row['Date'])
            phone = rules.normalized_phone(row['Primary Phone'])
            ids = re.fullmatch(r'\d+\s*\((\d+)\)', rules.text(row['Client ID']))
            if day in current and phone:
                current[day][day, rules.text(row['Invoice #']), ids[1] if ids else ''].add(phone)
        by_day.update(current)
    return {key: phones for values in by_day.values() for key, phones in values.items()}


def verified_doctor_bills(first, report_day, timeout, *, outlet=OUTLET):
    # A stalled GoFrugal session must not hold Daily Sales indefinitely.
    with TemporaryDirectory(prefix='daily-review-3111-') as temp:
        subprocess.run([sys.executable, str(Path(__file__).resolve()), str(first), str(report_day), temp, outlet],
                       check=True, timeout=timeout)
        payload = json.loads((Path(temp) / 'aggregate.json').read_text(encoding='utf-8'))
    return {(date.fromisoformat(day), bill): [(name, Decimal(value), Decimal(qty))
                                               for name, value, qty in lines]
            for day, bill, lines in payload}


def prepare_clinical_inputs(records, vet_files, audit, returns, roles, first, report_day, *, timeout=150, verified_bills=None):
    # P00190 was confirmed as a wrong-unit entry in the Madurai Daily Review.
    rows = [row for row in records if first <= row['date'] <= report_day and not (
        row['source'] == 'Vetbuddy' and row['role'] == 'Doctor'
        and doctor_id(row['doctor']) == 'P00190')]
    source_phones = vet_phone_index(vet_files, first, report_day)
    doctors = verified_bills if verified_bills is not None else verified_doctor_bills(first, report_day, timeout)
    eligible = set()
    baseline = summarize(rows, first, report_day, eligible_clinical=eligible)
    hidden = {'P00182'} if not baseline[0]['Clinical'].get('P00182', (0, None))[0] else set()
    aliases, phones = eligible_phone_links(source_phones, rows, eligible, roles)
    retail, stats = link_retail(rows, audit, doctors, returns, aliases, phones, report_day)
    return rows, retail, hidden, stats, source_phones


def prepare_review_inputs(records, vet_files, audit, returns, roles, report_day, *, timeout=150):
    rows, retail, hidden, stats, source_phones = prepare_clinical_inputs(
        records, vet_files, audit, returns, roles, report_day.replace(day=1), report_day, timeout=timeout
    )
    review = invoice_mix_and_conversions(rows, source_phones, audit, returns, report_day)
    return rows, {'retail': retail, 'hidden_doctors': hidden, 'review_metrics': review}, stats


if __name__ == '__main__':
    first, report_day = map(date.fromisoformat, sys.argv[1:3])
    folder = Path(sys.argv[3])
    try:
        bills = download_doctor_report(folder, first, report_day, outlet=sys.argv[4] if len(sys.argv) > 4 else OUTLET)
        (folder / 'aggregate.json').write_text(json.dumps(
            [(str(day), bill, lines) for (day, bill), lines in bills.items()], default=str),
            encoding='utf-8')
    except Exception as error:
        print(f'GoFrugal 3111 source unavailable ({type(error).__name__}).', flush=True)
        raise SystemExit(1) from None
