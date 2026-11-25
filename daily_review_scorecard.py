"""Render Madurai's daily Doctors’ ABV and Groomers’ Combo Conversion."""
from collections import Counter, defaultdict
from datetime import datetime, time, timedelta
from decimal import Decimal, ROUND_HALF_UP
from functools import lru_cache
from pathlib import Path
import re

from PIL import Image, ImageDraw, ImageFont

from daily_sales_rules import canonical

PAISE = Decimal('0.01')
DOCTORS = {
    'P00194': 'Dr Jaianusiya S',
    'P00169': 'Dr Santhosh Kumar S',
    'P00158': 'Dr Vairavasamy K',
    'P00157': 'Dr Chinthanaiyalan K',
    'P00168': 'Dr Mohan Raj S',
    'P00182': 'Dr Archana S',
}
GROOMERS = {
    'A0693': 'Shyam D A',
    'A0709': 'Kollabathina Vivek',
    'A0764': 'Abinaya L',
    'A0761': 'Sasikumar K',
}
DOCTOR_CATEGORIES = {'Clinical', 'Diagnostic', 'Vaccination'}
DOCTOR_VISIT_WINDOW = timedelta(minutes=30)


def money(value):
    if value is None:
        return '—'
    whole, cents = f'{value.quantize(PAISE, rounding=ROUND_HALF_UP):.2f}'.split('.')
    tail = whole[-3:]
    head = whole[:-3]
    groups = []
    while head:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return f"₹{','.join(groups + [tail])}.{cents}"


def rate(converted, visits):
    if not visits:
        return '—'
    percent = (Decimal(100 * converted) / visits).quantize(Decimal('.1'), rounding=ROUND_HALF_UP)
    return f'{percent}%'


def doctor_visit_counts(invoices, billing_details):
    counts = Counter()
    close_bills = defaultdict(list)
    for (doctor, day, bill), subtotal in invoices.items():
        if subtotal == 0:
            continue
        details = billing_details[doctor, day, bill]
        if len(details) != 1:
            counts[doctor] += 1
            continue
        pet_id, billed_at = next(iter(details))
        if not pet_id or not billed_at:
            counts[doctor] += 1
            continue
        try:
            stamp = datetime.combine(day, time.fromisoformat(billed_at))
        except ValueError:
            counts[doctor] += 1
            continue
        if stamp.tzinfo is not None:
            counts[doctor] += 1
            continue
        close_bills[doctor, day, pet_id].append(stamp)

    for (doctor, _, _), stamps in close_bills.items():
        visit_start = None
        for stamp in sorted(stamps):
            if visit_start is None or stamp - visit_start > DOCTOR_VISIT_WINDOW:
                counts[doctor] += 1
                visit_start = stamp
    return counts


def summarize(records, start, end):
    visits = defaultdict(set)
    converted = defaultdict(set)
    unit_pets = set()
    invoices = defaultdict(Decimal)
    billing_details = defaultdict(set)
    doctor_names = DOCTORS.copy()
    grooming = []
    for row in records:
        day = row['date']
        if row['source'] != 'Vetbuddy' or not start <= day <= end:
            continue
        if row['category'] == 'Saloon' and row['qty'] > 0:
            if not row['patient_id'] or not row['bill']:
                raise ValueError('Grooming lines require a pet ID and an invoice number.')
            grooming.append(row)
        if row['role'] == 'Doctor' and row['category'] in DOCTOR_CATEGORIES:
            name = row['doctor'].strip()
            code = re.search(r'\bP\d+$', name)
            key = code.group() if code else name
            if not key or not row['bill']:
                raise ValueError('Doctor sales lines require attribution and an invoice number.')
            display = name[:code.start()].strip() if code else name
            if doctor_names.setdefault(key, display) != display and key not in DOCTORS:
                raise ValueError('Doctor attribution differs across source lines.')
            invoice_key = (key, day, row['bill'])
            net = Decimal(str(row['sales'])) - Decimal(str(row['returns']))
            invoices[invoice_key] += net.quantize(PAISE, rounding=ROUND_HALF_UP)
            pet_id = str(row.get('patient_id') or '').strip()
            billed_at = str(row.get('time') or '').strip()
            billing_details[invoice_key].add((pet_id, billed_at))

    combo_pets = {(row['date'], row['bill'], row['patient_id']) for row in grooming
                  if canonical(row['name']) == 'combo'}
    for row in grooming:
        pet_day = row['date'], row['patient_id']
        unit_pets.add(pet_day)
        code = row['doctor'].partition('-')[0].strip()
        if code not in GROOMERS:
            code = row['raw_doctor'].partition('-')[0].strip()
        if code in GROOMERS:
            visits[code].add(pet_day)
            if (row['date'], row['bill'], row['patient_id']) in combo_pets:
                converted[code].add(pet_day)

    totals = defaultdict(Decimal)
    for (code, _, _), subtotal in invoices.items():
        totals[code] += subtotal
    counts = doctor_visit_counts(invoices, billing_details)
    doctors = {code: (counts[code], totals[code] / counts[code] if counts[code] else None)
               for code in doctor_names}
    count = sum(counts.values())
    doctor_abv = (count, sum(totals.values()) / count if count else None)
    groomers = {code: (len(visits[code]), len(converted[code])) for code in GROOMERS}
    grooming_total = tuple(len(set().union(*bucket.values())) for bucket in (visits, converted))
    return doctors, doctor_abv, groomers, grooming_total, len(unit_pets), doctor_names


SCALE = 2
WIDTH, HEIGHT = 1260, 1516
PALETTE = {
    'bg': '#EDF2F0', 'white': '#FFFFFF', 'ink': '#19342F', 'muted': '#4C665F',
    'dark': '#123D34', 'light_green': '#CDE7D8', 'mint': '#E1F1E9',
    'green': '#1C684F', 'line': '#D9E6E0', 'pale': '#F4F8F5', 'soft': '#F1F5F3',
    'cream': '#F6EBDC', 'amber': '#715233', 'inverse': '#E8F6EF',
}
FONTS = Path('/usr/share/fonts/truetype/open-sans')


@lru_cache
def font(size, weight, currency=False):
    if currency:
        suffix = '' if weight == 'Regular' else '-Bold'
        return ImageFont.truetype(f'/usr/share/fonts/truetype/dejavu/DejaVuSans{suffix}.ttf', size * SCALE)
    candidate = FONTS / f'OpenSans-{weight.capitalize()}.ttf'
    if candidate.exists():
        return ImageFont.truetype(str(candidate), size * SCALE)
    suffix = '' if weight == 'Regular' else '-Bold'
    return ImageFont.truetype(f'/usr/share/fonts/truetype/dejavu/DejaVuSans{suffix}.ttf', size * SCALE)


def render(records, report_day, output):
    day = summarize(records, report_day, report_day)
    mtd = summarize(records, report_day.replace(day=1), report_day)
    doctor_names = mtd[-1]
    extra = 44 * (len(doctor_names) - len(DOCTORS))
    offset = 0
    image = Image.new('RGB', (WIDTH * SCALE, (HEIGHT + extra) * SCALE), PALETTE['bg'])
    draw = ImageDraw.Draw(image)

    def rect(x1, y1, x2, y2, fill, radius=0):
        draw.rounded_rectangle(tuple(v * SCALE for v in (x1, y1 + offset, x2, y2 + offset)), radius * SCALE, fill=PALETTE[fill])

    def line(x1, y1, x2, y2, fill='line'):
        draw.line(tuple(v * SCALE for v in (x1, y1 + offset, x2, y2 + offset)), fill=PALETTE[fill], width=SCALE)

    def text(x, y, value, size, color='ink', weight='Regular', align='l', max_width=None):
        f = font(size, weight, '₹' in value)
        if max_width is not None:
            while size > 15 and draw.textlength(value, font=f) > max_width * SCALE:
                size -= 1
                f = font(size, weight, '₹' in value)
            if draw.textlength(value, font=f) > max_width * SCALE:
                raise ValueError('Scorecard text exceeds the column width.')
        draw.text((x * SCALE, (y + offset) * SCALE), value, font=f, fill=PALETTE[color], anchor=align + 'm')

    rect(42, 38, 1218, 204, 'dark', 24)
    text(76, 79, 'SANCHU ANIMAL HOSPITAL  /  MADURAI', 23, 'light_green', 'Bold')
    text(73, 141, 'Daily Review Scorecard', 64, 'white', 'Bold', max_width=820)
    rect(961, 73, 1187, 120, 'light_green', 12)
    date_label = report_day.strftime('%d %b').upper()
    text(1074, 96, report_day.strftime('%d %b %Y').upper(), 23, 'dark', 'Bold', align='m')
    text(1183, 150, f'MTD 1–{report_day.day} {report_day:%b}'.upper(), 21, 'inverse', 'SemiBold', align='r')

    daily_doctors, daily_abv, daily_groomers, daily_combo, daily_unit_pets, _ = day
    mtd_doctors, mtd_abv, mtd_groomers, mtd_combo, _, _ = mtd
    cards = [
        (42, 'Doctors’ ABV', money(daily_abv[1]), f'{daily_abv[0]} eligible visits', 'mint', 'green'),
        (642, 'Grooming combo conversion', rate(daily_combo[1], daily_combo[0]),
         f'{daily_combo[1]} of {daily_combo[0]} roster visits', 'cream', 'amber'),
    ]
    for x, title, value, detail, background, foreground in cards:
        rect(x, 226, x + 576, 365, background, 20)
        text(x + 26, 256, title, 25, foreground, 'Bold', max_width=490)
        text(x + 24, 312, value, 54, foreground, 'Bold', max_width=342)
        text(x + 550, 325, detail, 22, foreground, 'SemiBold', align='r', max_width=270)

    rect(42, 386, 1218, 879 + extra, 'white', 23)
    text(72, 425, 'Doctors’ ABV', 39, weight='Bold')
    text(1181, 427, 'Net sales per eligible visit', 23, 'muted', 'SemiBold', align='r')
    rect(64, 462, 1196, 540, 'pale', 10)
    rect(439, 466, 796, 536, 'mint', 8)
    text(77, 513, 'Doctor', 24, weight='Bold')
    text(619, 483, date_label, 19, 'green', 'Bold', align='m')
    text(991, 483, 'MTD', 19, 'green', 'Bold', align='m')
    cols = (560, 765, 919, 1168)
    for x, label in zip(cols, ('Visits', 'ABV', 'Visits', 'ABV')):
        text(x, 517, label, 22, 'muted', 'SemiBold', align='r')
    for i, (code, name) in enumerate(doctor_names.items()):
        top = 545 + i * 44
        if i % 2:
            rect(65, top, 1195, top + 43, 'pale', 5)
        text(77, top + 21, name, 27, weight='SemiBold', max_width=350)
        previous, current = daily_doctors.get(code, (0, None)), mtd_doctors[code]
        for x, value in zip(cols, (str(previous[0]), money(previous[1]), str(current[0]), money(current[1]))):
            text(x, top + 21, value, 25, 'muted' if value == '—' else 'ink', 'SemiBold', align='r')
    offset = extra
    rect(65, 813, 1195, 861, 'mint', 8)
    text(77, 837, 'Total', 27, 'green', 'Bold')
    for x, value in zip(cols, (str(daily_abv[0]), money(daily_abv[1]), str(mtd_abv[0]), money(mtd_abv[1]))):
        text(x, 837, value, 27, 'green', 'Bold', align='r')

    rect(42, 899, 1218, 1326, 'white', 23)
    text(72, 939, 'Groomers’ Combo Conversion', 37, weight='Bold', max_width=750)
    text(1181, 942, 'Pet visits', 22, 'muted', 'SemiBold', align='r')
    rect(64, 975, 1196, 1055, 'pale', 10)
    rect(383, 979, 790, 1051, 'mint', 8)
    text(77, 1032, 'Groomer', 24, weight='Bold')
    text(587, 996, date_label, 19, 'green', 'Bold', align='m')
    text(991, 996, 'MTD', 19, 'green', 'Bold', align='m')
    cols = (493, 636, 768, 909, 1055, 1171)
    for x, label in zip(cols, ('Groomed', 'Converted', 'Rate', 'Groomed', 'Converted', 'Rate')):
        text(x, 1031, label, 21, 'muted', 'SemiBold', align='r', max_width=135)
    for i, (code, name) in enumerate(GROOMERS.items()):
        top = 1060 + i * 46
        if i % 2:
            rect(65, top, 1195, top + 45, 'pale', 5)
        text(77, top + 22, name, 27, weight='SemiBold', max_width=302)
        previous, current = daily_groomers[code], mtd_groomers[code]
        values = (str(previous[0]), str(previous[1]), rate(previous[1], previous[0]),
                  str(current[0]), str(current[1]), rate(current[1], current[0]))
        for x, value in zip(cols, values):
            text(x, top + 22, value, 25, weight='SemiBold', align='r')
    rect(65, 1248, 1195, 1304, 'mint', 8)
    text(77, 1276, 'Team', 27, 'green', 'Bold')
    values = (str(daily_combo[0]), str(daily_combo[1]), rate(daily_combo[1], daily_combo[0]),
              str(mtd_combo[0]), str(mtd_combo[1]), rate(mtd_combo[1], mtd_combo[0]))
    for x, value in zip(cols, values):
        text(x, 1276, value, 27, 'green', 'Bold', align='r')

    text(53, 1354, f'{report_day:%d %b} grooming walk-ins  {daily_unit_pets} unit-wide · {daily_combo[0]} on roster · {daily_unit_pets - daily_combo[0]} outside roster',
         23, 'green', 'Bold', max_width=1154)
    line(53, 1377, 1207, 1377)
    text(53, 1400, 'Doctors’ ABV uses their own Clinical, Diagnostics and Vaccination lines, net of returns and before GST.',
         19, 'muted', max_width=1154)
    text(53, 1426, 'Same doctor, pet ID and date: bills within 30 minutes of the first bill count as one visit. Zero-value bills are excluded.',
         19, 'muted', max_width=1154)
    text(53, 1452, 'Grooming counts each pet ID once per groomer per day. Team totals deduplicate shared visits.',
         19, 'muted', max_width=1154)
    text(53, 1478, 'Combo counts the exact item. Vet on Wheels is excluded.',
         19, 'muted', max_width=1154)

    image.save(output, format='PNG', optimize=True)
    with Image.open(output) as saved:
        if saved.format != 'PNG' or saved.size != image.size:
            raise ValueError('Daily Review output is not the expected PNG.')
        saved.verify()
    return list(image.size)

