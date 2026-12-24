"""Summarize and draw each unit's doctor ABV and groomer combo image."""
from collections import Counter, defaultdict
from decimal import Decimal, ROUND_HALF_UP
import re

from daily_sales_rules import canonical
from report_design import LEFT, MARGIN, RIGHT, WIDTH, Sheet, inr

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


SHORT_LIST_ABOVE = 8


def grooming_identity(row):
    name = str(row.get('raw_doctor') or row.get('doctor') or '').strip()
    if canonical(name) in ('', 'unassigned', 'not available'):
        return ''
    match = re.match(r'^[A-Z]\d+\s*[-–]', name, re.I)
    return name[:match.end() - 1].strip().upper() if match else canonical(name)


def person(name):
    """Drop staff codes and job titles that VetBuddy stores inside names."""
    name = re.sub(r'^[A-Z]\d+\s*[-–]\s*|\s+P\d+$', '', str(name).strip())
    title = r'(?:VA|Vet Assistant|Bather|Groomer|(?:Pet )?Hair ?Stylist|Bath\s*&\s*Haircut|Haircut\s*&\s*Bath|Customer Obsess.*)'
    name = re.sub(rf'(?<=\S)(?:\s+{title})+$', '', name, flags=re.I)
    return name.title() if name.isupper() and len(name) > 6 else name


def percent(converted, visits):
    return Decimal(100 * converted) / visits if visits else None


def pets(count):
    return f'{count:,} pet' + ('' if count == 1 else 's')


def draw_people(sheet, title, subtitle, rows, total, show, extra=()):
    """Rows are (name, style, daily value, daily detail, month value, month detail)."""
    daily_x = 710
    row_height = 76
    top = sheet.card(118 + row_height * len(rows) + 98 + (48 + 36 * len(extra) if extra else 0))
    sheet.text(LEFT, top + 46, title, 34, weight='SemiBold')
    sheet.text(LEFT, top + 86, subtitle, 25, 'muted', max_width=440)
    for x, heading in ((daily_x, 'Yesterday'), (RIGHT, 'Month so far')):
        sheet.text(x, top + 66, heading, 25, 'muted', 'Medium', 'r')
    top += 114
    for index, (name, style, daily, daily_detail, month, month_detail) in enumerate([*rows, total]):
        is_total = index == len(rows)
        ink, soft = (sheet.theme['ink'],) * 2 if is_total else ('ink', 'muted')
        if is_total:
            top += 8
            sheet.rect(MARGIN + 16, top, WIDTH - MARGIN - 16, top + 80, sheet.theme['tint'], 18)
        elif index:
            sheet.rect(LEFT, top, RIGHT, top + 2, 'line')
        indent = 28 if style == 'sub' else 0
        sheet.text(LEFT + indent, top + 39, name, 30, ink, 'SemiBold' if is_total or style == 'group' else 'Regular',
                   max_width=440 - indent)
        for x, value, detail in ((daily_x, daily, daily_detail), (RIGHT, month, month_detail)):
            if value is None:
                sheet.text(x, top + 39, '–', 30, 'muted', align='r')
            else:
                sheet.text(x, top + 25, show(value), 31, ink, 'SemiBold', 'r')
                sheet.text(x, top + 58, detail, 24, soft, align='r')
        top += row_height
    if extra:
        top += 40
        sheet.text(LEFT, top, 'Others, no combos yet (yesterday / month)', 25, weight='SemiBold')
        for line in extra:
            top += 36
            sheet.text(LEFT, top, line, 25, 'muted', max_width=RIGHT - LEFT)


def wrap(sheet, parts, size, width):
    lines = []
    for part in parts:
        if lines and sheet.width(f'{lines[-1]} · {part}', size) <= width:
            lines[-1] += f' · {part}'
        else:
            lines.append(part)
    return lines


def draw_bill_sizes(sheet, review):
    """Month-to-date bill sizes and conversions, one compact row per doctor with clinical activity."""
    bands, boarding = review['bands']['mtd'], review['doctor_boarding']['mtd']
    store = review['doctor_retail_conversion']['mtd']
    doctors = [(code, person(name)) for code, name in review['band_doctors'].items()
               if sum(bands[code]) or boarding[code][1] or store[code][1]]
    if not doctors:
        return
    top = sheet.card(134 + 112 * len(doctors))
    sheet.text(LEFT, top + 46, 'Bills by size, month so far', 34, weight='SemiBold')
    x = LEFT
    for color, label in zip(sheet.theme['ramp'], ('Consult only', 'to ₹1k', '₹1k–2k', '₹2k–4k', 'over ₹4k')):
        sheet.rect(x, top + 84, x + 26, top + 110, color, 6)
        sheet.text(x + 38, top + 97, label, 25, 'muted')
        x += 66 + sheet.width(label, 25)
    top += 130
    start = 390
    for index, (code, name) in enumerate(doctors):
        if index:
            sheet.rect(LEFT, top, RIGHT, top + 2, 'line')
        values, total = bands[code], sum(bands[code])
        sheet.text(LEFT, top + 36, name, 28, max_width=start - LEFT - 20)
        sheet.text(LEFT, top + 76, f'{total:,} bill' + ('' if total == 1 else 's'), 24, 'muted')
        filled = [(color, value) for color, value in zip(sheet.theme['ramp'], values) if value]
        if filled:
            # Every non-empty band keeps room for its count.
            least = 42
            spare = RIGHT - start - least * len(filled)
            x = start
            for color, value in filled:
                width = least + spare * value / total
                sheet.rect(x, top + 16, x + width - 3, top + 56, color, 8)
                sheet.text(x + width / 2 - 1, top + 36, str(value), 24, align='m')
                x += width
        else:
            sheet.rect(start, top + 16, RIGHT, top + 56, 'track', 8)
        for x, align, label, (converted, eligible) in ((start, 'l', 'Boarding', boarding[code]),
                                                       (RIGHT, 'r', 'Pet store', store[code])):
            share = f'{percent(converted, eligible):.0f}% ({converted} of {eligible})' if eligible else '–'
            sheet.text(x, top + 82, f'{label} {share}', 24, 'muted', align=align, max_width=300)
        top += 112


def review_notes(review_metrics):
    """Attribution gaps that used to be printed on the image. Counts only: the run log is public."""
    if not review_metrics or 'doctor_retail_conversion' not in review_metrics:
        return []
    daily, month = (review_metrics['doctor_retail_conversion'][scope]['unassigned'][1] for scope in ('daily', 'mtd'))
    return [f'{daily} clinical invoices yesterday and {month} this month have no single doctor.'] if daily or month else []


def render(records, report_day, output, *, retail=None, hidden_doctors=(), review_metrics=None,
           unit='Madurai', roster=None):
    _, groomers_roster, night_doctors = roster if roster is not None else (DOCTORS, GROOMERS, NIGHT_DOCTORS)
    daily = summarize(records, report_day, report_day, retail=retail, roster=roster)
    month = summarize(records, report_day.replace(day=1), report_day, retail=retail, roster=roster)
    daily_doctors, daily_abv, daily_groomers, daily_combo, _, _ = daily
    month_doctors, month_abv, month_groomers, month_combo, _, names = month
    names = {code: name for code, name in names.items() if code not in hidden_doctors}
    night = [code for code in night_doctors if code in names]
    order = [(code, '') for code in names if code not in night]
    if night:
        order += [(NIGHT_TOTAL, 'group'), *((code, 'sub') for code in night)]

    sheet = Sheet(unit, 'Doctors and groomers', report_day)
    day_pets, day_abv = daily_abv['Clinical']
    all_pets, all_abv = month_abv['Clinical']
    half = (WIDTH - 2 * MARGIN - 20) / 2
    combo_rate = f' ({rate(month_combo[1], month_combo[0])})' if month_combo[0] else ''
    for index, (title, value, detail) in enumerate((
        ('Average bill (ABV)', inr(day_abv), f'{pets(day_pets)} · {inr(all_abv)} this month'),
        ('Grooming combos', f'{daily_combo[1]} of {daily_combo[0]}',
         f'{month_combo[1]} of {month_combo[0]} this month{combo_rate}'),
    )):
        left = MARGIN + index * (half + 20)
        sheet.rect(left, sheet.y, left + half, sheet.y + 184, 'card', 32)
        sheet.text(left + 36, sheet.y + 42, title, 27, 'muted', 'Medium')
        sheet.text(left + 36, sheet.y + 98, value, 58, weight='Bold', max_width=half - 60)
        sheet.text(left + 36, sheet.y + 150, detail, 26, 'muted', max_width=half - 60)
    sheet.y += 208

    sections = ('Clinical',) if retail is not None else ABV_SECTIONS
    for section in sections:
        rows = []
        for code, style in order:
            day_count, day_value = daily_doctors[section].get(code, (0, None))
            count, value = month_doctors[section][code]
            rows.append(('Night doctors' if code == NIGHT_TOTAL else person(names[code]), style,
                         day_value, pets(day_count), value, pets(count)))
        day_count, day_value = daily_abv[section]
        count, value = month_abv[section]
        draw_people(sheet, 'Average bill' if section == 'Clinical' else 'Vaccination bill',
                    'ABV with pet store' if retail is not None else 'ABV per pet', rows,
                    ('Whole clinic', '', day_value, pets(day_count), value, pets(count)), inr)

    if review_metrics is not None:
        draw_bill_sizes(sheet, review_metrics)

    team = percent(month_combo[1], month_combo[0])
    ranked = sorted(groomers_roster, key=lambda code: -month_groomers[code][0])
    # A long roster keeps occasional groomers without a combo in a short list below the team total.
    brief = [code for code in ranked if len(ranked) > SHORT_LIST_ABOVE and not month_groomers[code][1]
             and month_groomers[code][0] * 20 < month_combo[0]]
    rows = []
    for code in ranked:
        if code not in brief:
            (day_visits, day_sold), (visits, sold) = daily_groomers[code], month_groomers[code]
            rows.append((person(groomers_roster[code]), '', percent(day_sold, day_visits), f'{day_sold} of {day_visits}',
                         percent(sold, visits), f'{sold} of {visits}'))
    extra = wrap(sheet, [f'{person(groomers_roster[code])} {daily_groomers[code][0]}/{month_groomers[code][0]}'
                         for code in brief], 25, RIGHT - LEFT)
    draw_people(sheet, 'Combos sold', 'Share of groomed pets', rows,
                ('Team', '', percent(daily_combo[1], daily_combo[0]), f'{daily_combo[1]} of {daily_combo[0]}',
                 team, f'{month_combo[1]} of {month_combo[0]}'), lambda value: f'{value:.1f}%', extra)
    return sheet.save(output)
