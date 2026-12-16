"""Render Madurai's daily Doctors’ ABV and Groomers’ Combo Conversion."""
from collections import Counter, defaultdict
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
ABV_SECTIONS = ('Clinical', 'Vaccination')
DOCTOR_CATEGORIES = {*ABV_SECTIONS, 'Diagnostic'}
VACCINE_ADD_ONS = {'vaccine cold chain storage charges', 'vaccination disposable charges'}
REGISTRATION = 'one time pet registration'
NIGHT_DOCTORS = ('P00168', 'P00169')
NIGHT_TOTAL = 'Night Doctors'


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


def summarize(records, start, end, *, retail=None, eligible_clinical=None, roster=None):
    doctors_roster, groomers_roster, night_doctors = roster if roster is not None else (DOCTORS, GROOMERS, NIGHT_DOCTORS)
    visits = defaultdict(set)
    converted = defaultdict(set)
    unit_pets = set()
    doctor_pet_days = {section: defaultdict(Decimal) for section in ABV_SECTIONS}
    doctor_names = doctors_roster.copy()
    grooming = []
    records = [row for row in records if row['source'] == 'Vetbuddy' and start <= row['date'] <= end]
    vaccine_bills = {(row['date'], row['bill']) for row in records
                     if row['category'] == 'Vaccination' and row['bill']}
    for row in records:
        day = row['date']
        if row['category'] == 'Saloon' and row['qty'] > 0:
            if not row['patient_id'] or not row['bill']:
                raise ValueError('Grooming lines require a pet ID and an invoice number.')
            grooming.append(row)
        item = canonical(row['name']).replace('-', ' ')
        if row['role'] == 'Doctor' and row['category'] in DOCTOR_CATEGORIES and item != REGISTRATION:
            name = row['doctor'].strip()
            code = re.search(r'\bP\d+$', name)
            key = code.group() if code else name
            if not key:
                raise ValueError('Doctor sales lines require doctor attribution.')
            display = name[:code.start()].strip() if code else name
            if doctor_names.setdefault(key, display) != display and key not in doctors_roster:
                raise ValueError('Doctor attribution differs across source lines.')
            net = (Decimal(str(row['sales'])) - Decimal(str(row['returns']))).quantize(
                PAISE, rounding=ROUND_HALF_UP)
            if not net:
                continue
            pet_id = str(row.get('patient_id') or '').strip()
            if not pet_id or pet_id == '0':
                raise ValueError('Doctor sales lines with net value require a pet ID.')
            vaccination = row['category'] == 'Vaccination' or (
                (day, row['bill']) in vaccine_bills and item in VACCINE_ADD_ONS)
            section = 'Vaccination' if vaccination else 'Clinical'
            doctor_pet_days[section][key, day, pet_id] += net

    combo_pets = {(row['date'], row['bill'], row['patient_id']) for row in grooming
                  if canonical(row['name']) == 'combo'}
    for row in grooming:
        pet_day = row['date'], row['patient_id']
        unit_pets.add(pet_day)
        if roster is None:
            code = row['doctor'].partition('-')[0].strip()
            if code not in groomers_roster:
                code = row['raw_doctor'].partition('-')[0].strip()
        else:
            code = grooming_identity(row)
        if code in groomers_roster:
            visits[code].add(pet_day)
            if (row['date'], row['bill'], row['patient_id']) in combo_pets:
                converted[code].add(pet_day)

    if eligible_clinical is not None:
        eligible_clinical.update(key for key, net in doctor_pet_days['Clinical'].items() if net)
    doctors, doctor_abv = {}, {}
    for section, pet_days in doctor_pet_days.items():
        totals = defaultdict(Decimal)
        counts = Counter()
        unit_pet_days = defaultdict(Decimal)
        night_pet_days = defaultdict(Decimal)
        for (code, day, pet_id), subtotal in pet_days.items():
            totals[code] += subtotal
            counts[code] += int(subtotal != 0)
            unit_pet_days[day, pet_id] += subtotal
            if code in night_doctors:
                night_pet_days[day, pet_id] += subtotal
        night_count, night_abv = pet_day_abv(night_pet_days.values())
        unit_count, unit_abv = pet_day_abv(unit_pet_days.values())
        if retail is not None and section == 'Clinical':
            added, night_added = Decimal(0), Decimal(0)
            for (code, day, pet_id), amount in retail.items():
                if not start <= day <= end:
                    continue
                if not pet_days.get((code, day, pet_id)):
                    raise ValueError('Retail revenue must link to an eligible clinical pet-day.')
                totals[code] += amount
                added += amount
                if code in night_doctors:
                    night_added += amount
            if unit_count:
                unit_abv = (sum(unit_pet_days.values()) + added) / unit_count
            if night_count:
                night_abv = (sum(night_pet_days.values()) + night_added) / night_count
        doctors[section] = {code: (counts[code], totals[code] / counts[code] if counts[code] else None)
                            for code in doctor_names}
        doctors[section][NIGHT_TOTAL] = (night_count, night_abv)
        doctor_abv[section] = (unit_count, unit_abv)
    groomers = {code: (len(visits[code]), len(converted[code])) for code in groomers_roster}
    grooming_total = tuple(len(set().union(*bucket.values())) for bucket in (visits, converted))
    return doctors, doctor_abv, groomers, grooming_total, len(unit_pets), doctor_names


def pet_day_abv(subtotals):
    count = sum(subtotal != 0 for subtotal in subtotals)
    return count, sum(subtotals) / count if count else None


SCALE = 2
WIDTH, HEIGHT = 1260, 1516
PALETTE = {
    'bg': '#FFFCF3', 'white': '#FFFFFF', 'ink': '#172938', 'muted': '#405265',
    'dark': '#172938', 'light_green': '#FFEFAE', 'mint': '#B5DECC',
    'green': '#21463C', 'line': '#D6E0E8', 'pale': '#EEF3F9', 'soft': '#F1F5F8',
    'cream': '#FFEFAE', 'amber': '#6A340D', 'inverse': '#172938',
    'salvia': '#97ACC8', 'orange': '#F37420',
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


def grooming_identity(row):
    name = str(row.get('raw_doctor') or row.get('doctor') or '').strip()
    if canonical(name) in ('', 'unassigned', 'not available'):
        return ''
    match = re.match(r'^[A-Z]\d+\s*[-–]', name, re.I)
    return name[:match.end() - 1].strip().upper() if match else canonical(name)


def render(records, report_day, output, *, retail=None, hidden_doctors=(), review_metrics=None,
           unit='Madurai', roster=None):
    _, groomers_roster, night_doctors = roster if roster is not None else (DOCTORS, GROOMERS, NIGHT_DOCTORS)
    day = summarize(records, report_day, report_day, retail=retail, roster=roster)
    mtd = summarize(records, report_day.replace(day=1), report_day, retail=retail, roster=roster)
    sections = ('Clinical',) if retail is not None else ABV_SECTIONS
    doctor_names = {code: name for code, name in mtd[-1].items() if code not in hidden_doctors}
    displayed_night = [code for code in night_doctors if code in doctor_names]
    doctor_rows = [code for code in doctor_names if code not in displayed_night]
    if displayed_night:
        doctor_rows.extend([NIGHT_TOTAL, *displayed_night])
    extra = 44 * (len(doctor_rows) - 6)
    groomer_extra = 46 * (len(groomers_roster) - len(GROOMERS))
    panel_step = 513 + extra
    offset = 0
    doctor_conversions = review_metrics is not None and 'doctor_boarding' in review_metrics
    unassigned_daily = unassigned_mtd = 0
    if doctor_conversions:
        unassigned_daily = review_metrics['doctor_retail_conversion']['daily']['unassigned'][1]
        unassigned_mtd = review_metrics['doctor_retail_conversion']['mtd']['unassigned'][1]
    attribution_note_height = 28 if unassigned_daily or unassigned_mtd else 0
    review_step = 611 + attribution_note_height if doctor_conversions else 516
    review_groups = []
    if review_metrics is not None:
        keys = list(review_metrics['band_doctors'])
        review_groups = [keys[i:i + 5] for i in range(0, len(keys), 5)] or [[]]
    review_height = review_step * len(review_groups)
    image = Image.new('RGB', (WIDTH * SCALE, (HEIGHT + extra + groomer_extra + (len(sections) - 1) * panel_step + review_height) * SCALE), PALETTE['bg'])
    draw = ImageDraw.Draw(image)

    def rect(x1, y1, x2, y2, fill, radius=0):
        draw.rounded_rectangle(tuple(v * SCALE for v in (x1, y1 + offset, x2, y2 + offset)), radius * SCALE, fill=PALETTE[fill])

    def line(x1, y1, x2, y2, fill='line'):
        draw.line(tuple(v * SCALE for v in (x1, y1 + offset, x2, y2 + offset)), fill=PALETTE[fill], width=SCALE)

    def text(x, y, value, size, color='ink', weight='Regular', align='l', max_width=None, ellipsis=False):
        f = font(size, weight, '₹' in value)
        if max_width is not None:
            while size > 15 and draw.textlength(value, font=f) > max_width * SCALE:
                size -= 1
                f = font(size, weight, '₹' in value)
            if ellipsis and draw.textlength(value, font=f) > max_width * SCALE:
                while value and draw.textlength(value + '…', font=f) > max_width * SCALE:
                    value = value[:-1]
                value = value.rstrip() + '…'
            if draw.textlength(value, font=f) > max_width * SCALE:
                raise ValueError('Scorecard text exceeds the column width.')
        draw.text((x * SCALE, (y + offset) * SCALE), value, font=f, fill=PALETTE[color], anchor=align + 'm')

    rect(42, 38, 1218, 204, 'salvia', 24)
    text(76, 79, f'SANCHU ANIMAL HOSPITAL  /  {unit.upper()}', 23, 'ink', 'Bold')
    text(73, 141, 'Daily Review Scorecard', 64, 'ink', 'Bold', max_width=820)
    rect(961, 73, 1187, 120, 'light_green', 12)
    date_label = report_day.strftime('%d %b').upper()
    text(1074, 96, report_day.strftime('%d %b %Y').upper(), 23, 'dark', 'Bold', align='m')
    text(1183, 150, f'MTD 1–{report_day.day} {report_day:%b}'.upper(), 21, 'inverse', 'SemiBold', align='r')

    daily_doctors, daily_abv, daily_groomers, daily_combo, daily_unit_pets, _ = day
    mtd_doctors, mtd_abv, mtd_groomers, mtd_combo, _, _ = mtd
    cards = [
        *((42 + i * 398, ('Combined Clinical ABV' if retail is not None else f'{section} ABV'), money(daily_abv[section][1]),
           f'{daily_abv[section][0]} eligible pets', 'mint', 'green')
          for i, section in enumerate(sections)),
        ((639 if retail is not None else 838), 'Grooming combo conversion', rate(daily_combo[1], daily_combo[0]),
         f'{daily_combo[1]} of {daily_combo[0]} roster visits', 'cream', 'amber'),
    ]
    card_width = 579 if retail is not None else 380
    for x, title, value, detail, background, foreground in cards:
        rect(x, 226, x + card_width, 365, background, 20)
        text(x + 24, 254, title, 25, foreground, 'Bold', max_width=card_width-48)
        text(x + 24, 299, value, 45, foreground, 'Bold', max_width=card_width-48)
        text(x + 24, 340, detail, 21, foreground, 'SemiBold', max_width=card_width-48)

    cols = (560, 765, 919, 1168)
    for panel, section in enumerate(sections):
        offset = panel * panel_step
        rect(42, 386, 1218, 879 + extra, 'white', 23)
        text(72, 425, f'{section} ABV', 39, weight='Bold')
        text(1181, 427, ('VetBuddy + matched GoFrugal net sales' if retail is not None else 'Net sales per billed pet per day'), 23, 'muted', 'SemiBold', align='r')
        rect(64, 462, 1196, 540, 'pale', 10)
        rect(439, 466, 796, 536, 'mint', 8)
        text(77, 513, 'Doctor', 24, weight='Bold')
        text(619, 483, date_label, 19, 'green', 'Bold', align='m')
        text(991, 483, 'MTD', 19, 'green', 'Bold', align='m')
        for x, label in zip(cols, ('Pet-days', 'ABV', 'Pet-days', 'ABV')):
            text(x, 517, label, 22, 'muted', 'SemiBold', align='r')
        for i, code in enumerate(doctor_rows):
            top = 545 + i * 44
            subtotal = code == NIGHT_TOTAL
            if subtotal or i % 2:
                rect(65, top, 1195, top + 43, 'mint' if subtotal else 'pale', 5)
            name = NIGHT_TOTAL if subtotal else doctor_names[code]
            x = 103 if code in displayed_night else 77
            text(x, top + 21, name, 25, 'green' if subtotal else 'ink',
                 'Bold' if subtotal else 'SemiBold', max_width=320, ellipsis=roster is not None)
            previous = daily_doctors[section].get(code, (0, None))
            current = mtd_doctors[section][code]
            for x, value in zip(cols, (str(previous[0]), money(previous[1]), str(current[0]), money(current[1]))):
                text(x, top + 21, value, 25, 'green' if subtotal else 'ink', 'SemiBold', align='r')
        offset += extra
        rect(65, 813, 1195, 861, 'mint', 8)
        text(77, 837, 'Unit total', 27, 'green', 'Bold')
        previous, current = daily_abv[section], mtd_abv[section]
        for x, value in zip(cols, (str(previous[0]), money(previous[1]), str(current[0]), money(current[1]))):
            text(x, 837, value, 27, 'green', 'Bold', align='r')

    for group_index, group in enumerate(review_groups):
        offset = extra + (len(sections) - 1) * panel_step + group_index * review_step
        rect(42, 899, 1218, 1396 + (95 if doctor_conversions else 0) + attribution_note_height, 'white', 23)
        text(72, 940, 'Clinical invoice mix', 37, weight='Bold')
        text(1176, 942, 'Invoice count  ·  Daily / MTD', 21, 'muted', 'SemiBold', align='r')
        rect(64, 970, 1196, 1021, 'pale', 8)
        text(78, 997, 'VetBuddy invoice band', 21, 'muted', 'Bold', max_width=292)
        centres = (449, 612, 778, 940, 1101)
        labels = {code: review_metrics['band_doctors'][code] for code in group}
        for x, label in zip(centres, labels.values()):
            title, _, name = label.partition(' ')
            if roster is not None and len(name) > 16:
                name = name[:15].rstrip() + '…'
            text(x, 984, title, 15, 'muted', 'SemiBold', align='m')
            text(x, 1006, name, 17, 'green', 'Bold', align='m', max_width=156, ellipsis=roster is not None)
        bands = review_metrics['bands']
        for index, label in enumerate(review_metrics['band_labels']):
            top = 1026 + index * 40
            if index % 2 == 0:
                rect(65, top, 1195, top + 39, 'pale', 5)
            text(78, top + 20, label, 22, weight='SemiBold', max_width=300)
            for x, code in zip(centres, labels):
                daily_n = bands['daily'][code][index]
                mtd_n = bands['mtd'][code][index]
                text(x, top + 20, f'{daily_n} / {mtd_n}', 22, weight='SemiBold', align='m')
        if not doctor_conversions:
            line(67, 1241, 1193, 1241)
            text(78, 1268, 'Clinical conversions', 24, weight='Bold')
            text(776, 1269, date_label, 19, 'green', 'Bold', align='r')
            text(1170, 1269, 'MTD', 19, 'green', 'Bold', align='r')
            for i, (label, key) in enumerate((('To IP Boarding', 'boarding'), ('To GoFrugal', 'retail_conversion'))):
                y = 1311 + i * 42
                rect(65, y - 18, 1195, y + 18, 'pale', 6)
                text(78, y, label, 22, weight='SemiBold')
                for x, scope in ((776, 'daily'), (1170, 'mtd')):
                    numerator, denominator = review_metrics[key][scope]
                    text(x, y, f'{numerator}/{denominator} · {rate(numerator, denominator)}', 22,
                         'green', 'Bold', align='r')

        if doctor_conversions:
            line(67, 1241, 1193, 1241)
            text(78, 1266, 'Clinical conversions by doctor', 24, weight='Bold')
            rect(64, 1286, 1196, 1328, 'pale', 8)
            text(78, 1307, 'Converted / eligible', 17, 'muted', 'SemiBold')
            for x, label in zip(centres, labels.values()):
                _, _, surname = label.partition(' ')
                if roster is not None and len(surname) > 16:
                    surname = surname[:15].rstrip() + '…'
                text(x, 1307, surname, 17, 'green', 'Bold', align='m', max_width=155, ellipsis=roster is not None)
            rows = (
                ('IP Boarding · daily', 'doctor_boarding', 'daily'),
                ('IP Boarding · MTD', 'doctor_boarding', 'mtd'),
                ('GoFrugal · daily', 'doctor_retail_conversion', 'daily'),
                ('GoFrugal · MTD', 'doctor_retail_conversion', 'mtd'),
            )
            for i, (label, key, scope) in enumerate(rows):
                y = 1345 + i * 37
                if i % 2 == 0:
                    rect(65, y - 16, 1195, y + 18, 'pale', 5)
                text(78, y, label, 20, weight='SemiBold')
                for x, code in zip(centres, labels):
                    numerator, denominator = review_metrics[key][scope][code]
                    value = f'{numerator}/{denominator} · {rate(numerator, denominator)}' if denominator else '—'
                    text(x, y, value, 17, 'green', 'SemiBold', align='m', max_width=155)

            if attribution_note_height and group_index == len(review_groups) - 1:
                rect(70, 1491, 79, 1500, 'orange', 4)
                text(92, 1495,
                     f'Doctor attribution violation: {unassigned_daily} unassigned invoices daily · {unassigned_mtd} MTD.',
                     15, 'amber', 'SemiBold', max_width=1100)

    offset = extra + (len(sections) - 1) * panel_step + review_height
    rect(42, 899, 1218, 1326 + groomer_extra, 'white', 23)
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
    for i, (code, name) in enumerate(groomers_roster.items()):
        top = 1060 + i * 46
        if i % 2:
            rect(65, top, 1195, top + 45, 'pale', 5)
        text(77, top + 22, name, 27, weight='SemiBold', max_width=302, ellipsis=roster is not None)
        previous, current = daily_groomers[code], mtd_groomers[code]
        values = (str(previous[0]), str(previous[1]), rate(previous[1], previous[0]),
                  str(current[0]), str(current[1]), rate(current[1], current[0]))
        for x, value in zip(cols, values):
            text(x, top + 22, value, 25, weight='SemiBold', align='r')
    offset += groomer_extra
    rect(65, 1248, 1195, 1304, 'mint', 8)
    text(77, 1276, 'Team', 27, 'green', 'Bold')
    values = (str(daily_combo[0]), str(daily_combo[1]), rate(daily_combo[1], daily_combo[0]),
              str(mtd_combo[0]), str(mtd_combo[1]), rate(mtd_combo[1], mtd_combo[0]))
    for x, value in zip(cols, values):
        text(x, 1276, value, 27, 'green', 'Bold', align='r')

    text(53, 1354, f'{report_day:%d %b} grooming walk-ins  {daily_unit_pets} unit-wide · {daily_combo[0]} on roster · {daily_unit_pets - daily_combo[0]} outside roster',
         23, 'green', 'Bold', max_width=1154)
    line(53, 1377, 1207, 1377)
    if retail is None:
        text(53, 1400, 'Clinical includes diagnostics. Vaccination includes cold-chain and disposable charges on vaccine bills.',
             19, 'muted', max_width=1154)
        text(53, 1426, 'ABV is before GST, net of returns, and excludes registration fees and zero-net pet-days.',
             19, 'muted', max_width=1154)
    else:
        daily_retail = sum((value for (_, day, _), value in retail.items() if day == report_day), Decimal(0))
        mtd_retail = sum(retail.values(), Decimal(0))
        text(53, 1400, f'GoFrugal net sales linked to clinical pet-days: {money(daily_retail)} daily | {money(mtd_retail)} MTD.',
             19, 'muted', max_width=1154)
        text(53, 1426, 'Clinical includes diagnostics. ABV is before GST, net of returns. Unlinked retail sales are excluded.',
             19, 'muted', max_width=1154)
    text(53, 1452, 'Each ABV section counts one pet per day per doctor. Night and unit totals deduplicate shared pets.',
         19, 'muted', max_width=1154)
    text(53, 1478, 'Grooming deduplicates pets daily per groomer and for the team. Exact Combo item only. Vet on Wheels excluded.',
         19, 'muted', max_width=1154)

    image.save(output, format='PNG', optimize=True)
    with Image.open(output) as saved:
        if saved.format != 'PNG' or saved.size != image.size:
            raise ValueError('Daily Review output is not the expected PNG.')
        saved.verify()
    return list(image.size)
