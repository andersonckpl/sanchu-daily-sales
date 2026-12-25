"""Phone-first daily sales image. Data only: working notes go to the run log through image_notes."""
import calendar
from datetime import date

from report_design import LEFT, MARGIN, RIGHT, WIDTH, Sheet, inr, lakh, signed

ACTIVITY = (
    ('Pet walk-ins', 'walkins'), ('Consultations and reviews', 'consultations'), ('Grooming', 'grooming'),
    ('Pet store bills', 'pet_store_bills'), ('Boarding', 'boarding'), ('Vaccinations', 'vaccination'),
    ('Night visits', 'night'), ('Day care', 'daycare'),
)


def image_notes(data):
    """Checks that used to be printed on the image. Counts only: the run log is public."""
    notes = []
    for key, label in (
        ('vetbuddy_vow_vaccine_violations', 'VetBuddy bills excluded for a vaccine billed without a home visit'),
        ('gofrugal_vow_violation_bills', 'GoFrugal bills excluded for a missing VOW tag'),
        ('gofrugal_unmatched_return_lines_mtd', 'GoFrugal return lines this month without a matching bill'),
    ):
        if data.get(key):
            notes.append(f'{data[key]} {label}.')
    review = data.get('vetbuddy_vow_review', {})
    if review.get('bills'):
        notes.append(f"{review['bills']} VetBuddy bills carry a VOW service that needs a Home Visit check.")
    return notes + list(data['issues'])


def count(value):
    if value is None:
        return '—'
    return format(int(value), ',') if value == int(value) else f'{value:,.1f}'


def render(data, output):
    day = date.fromisoformat(data['date'])
    sheet = Sheet(data.get('unit_label', 'MADURAI').title(), 'Daily sales', day)
    comparison = [(date.fromisoformat(item['date']), item['metrics']) for item in data['daily_comparison']]
    draw_yesterday(sheet, comparison)
    draw_month(sheet, data, day)
    draw_activity(sheet, comparison)

    current, previous = data['aligned_current'], data['aligned_previous']
    if current and previous:
        sheet.y += 8
        sheet.text(LEFT, sheet.y, f"Sales over the same days last month: {lakh(previous['revenue'])}", 26, 'muted')
        change = f" ({signed((current['walkins'] / previous['walkins'] - 1) * 100)})" if previous['walkins'] else ''
        sheet.text(LEFT, sheet.y + 36, f"Walk-ins this month: {count(current['walkins'])} vs "
                   f"{count(previous['walkins'])} last month{change}", 26, 'muted')
        sheet.y += 66
    return sheet.save(output)


def draw_yesterday(sheet, comparison):
    today = comparison[0][1]
    top = sheet.card(330)
    sheet.text(LEFT, top + 46, "Yesterday's sales", 28, 'muted', 'Medium')
    sheet.text(LEFT, top + 116, inr(today['revenue']), 84, weight='Bold', max_width=410)
    table = 516
    sheet.rect(table, top + 22, RIGHT + 12, top + 168, 'bg', 20)
    sheet.rect(table + 20, top + 94, RIGHT - 8, top + 96, 'line')
    for index, (label, (when, metrics)) in enumerate(zip(('Day before', 'Week ago'), comparison[1:])):
        middle = top + 59 + 72 * index
        sheet.text(table + 20, middle - 14, label, 25, weight='Medium')
        sheet.text(table + 20, middle + 16, f'{when:%a} {when.day} {when:%b}', 24, 'muted')
        value = metrics['revenue'] if metrics else None
        sheet.text(RIGHT - 114, middle, inr(value), 30, weight='SemiBold', align='r')
        if value and value > 0:
            change = (today['revenue'] / value - 1) * 100
            up = change >= 0
            sheet.text(RIGHT - 8, middle, f"{'▲' if up else '▼'} {abs(change):.0f}%", 25,
                       'good_ink' if up else 'warn_ink', 'SemiBold', 'r', max_width=98)

    hospital, store = today['hospital_revenue'], today['retail_revenue']
    if hospital > 0 and store > 0:
        split = LEFT + (RIGHT - LEFT) * hospital / (hospital + store)
        sheet.rect(LEFT, top + 188, max(LEFT + 6, split - 2), top + 216, sheet.theme['mark'], 8)
        sheet.rect(min(RIGHT - 6, split + 2), top + 188, RIGHT, top + 216, 'store', 8)
    else:
        fill = sheet.theme['mark'] if hospital > 0 else 'store' if store > 0 else 'track'
        sheet.rect(LEFT, top + 188, RIGHT, top + 216, fill, 8)
    sheet.text(LEFT, top + 252, 'Hospital (VetBuddy)', 26, 'muted')
    sheet.text(LEFT, top + 290, inr(hospital), 32, weight='SemiBold')
    sheet.text(RIGHT, top + 252, 'Pet store (GoFrugal)', 26, 'muted', align='r')
    sheet.text(RIGHT, top + 290, inr(store), 32, weight='SemiBold', align='r')


def draw_month(sheet, data, day):
    targets, month = data.get('targets', {}), data['mtd']
    revenue, target = month['revenue'] if month else None, targets.get('current_monthly')
    days = calendar.monthrange(day.year, day.month)[1]
    measured = revenue is not None and target is not None
    estimate = data.get('month_estimate') if revenue is not None else None
    top = sheet.card(280 + 120 * measured + 112 * (estimate is not None))
    sheet.text(LEFT, top + 46, 'Month so far', 28, 'muted', 'Medium')
    sheet.text(LEFT, top + 112, lakh(revenue), 60, weight='Bold')
    if measured:
        if revenue >= target:
            status, kind = '✓ Target reached', 'good'
        elif day.day == days:
            status, kind = '! Target missed', 'warn'
        elif (estimate >= target if estimate is not None else revenue / target >= day.day / days):
            status, kind = '✓ On pace for target', 'good'
        else:
            status, kind = '! Behind target pace', 'warn'
        sheet.pill(top + 50, status, kind, RIGHT)
        sheet.text(RIGHT, top + 118, f'of {lakh(target)} target', 30, 'muted', align='r')
        sheet.rect(LEFT, top + 168, RIGHT, top + 200, 'track', 16)
        reached = min(1, max(0, revenue / target))
        if reached:
            sheet.rect(LEFT, top + 168, LEFT + max(32, (RIGHT - LEFT) * reached), top + 200, sheet.theme['mark'], 16)
        marker = LEFT + (RIGHT - LEFT) * day.day / days
        sheet.rect(marker - 2, top + 158, marker + 2, top + 210, 'ink', 2)
        sheet.text(LEFT, top + 236, f'{revenue / target:.0%} of target reached', 26, 'muted')
        sheet.text(RIGHT, top + 236, f'line = {day.day / days:.0%} of month gone', 26, 'muted', align='r')
        top += 120
    if estimate is not None:
        middle = top + 192
        sheet.rect(LEFT - 12, middle - 40, RIGHT + 12, middle + 40, 'bg', 20)
        sheet.text(LEFT + 8, middle, 'Estimated month close', 28, weight='Medium')
        sheet.text(LEFT + 350, middle, lakh(estimate), 40, weight='Bold')
        if target is not None:
            gap = estimate - target
            sheet.text(RIGHT - 8, middle, f"₹{abs(gap) / 100_000:.2f} L {'above' if gap >= 0 else 'below'} target", 26,
                       'good_ink' if gap >= 0 else 'warn_ink', 'SemiBold', 'r')
        top += 112
    sheet.rect(LEFT, top + 148, RIGHT, top + 150, 'line')
    current, previous = data['aligned_current'], data['aligned_previous']
    change = (signed((current['revenue'] / previous['revenue'] - 1) * 100)
              if current and previous and previous['revenue'] else '—')
    figures = (
        (LEFT, 'l', 'Daily average', inr(revenue / day.day if revenue is not None else None)),
        (LEFT + 262, 'l', 'Needed per day now', inr(targets.get('required_ads'))),
        (RIGHT, 'r', 'vs same days last month', change),
    )
    for x, align, label, value in figures:
        sheet.text(x, top + 188, label, 26, 'muted', align=align)
        sheet.text(x, top + 234, value, 36, weight='SemiBold', align=align)


def draw_activity(sheet, comparison):
    top = sheet.card(118 + 62 * len(ACTIVITY))
    columns = (740, 880, RIGHT)
    sheet.text(LEFT, top + 54, 'Activity', 34, weight='SemiBold')
    for index, (x, (when, _)) in enumerate(zip(columns, comparison)):
        sheet.text(x, top + 54, f'{when.day} {when:%b}' if index else 'Yesterday', 25, 'muted', 'Medium', 'r')
    top += 98
    for index, (label, key) in enumerate(ACTIVITY):
        if index == 0:
            sheet.rect(MARGIN + 16, top, WIDTH - MARGIN - 16, top + 62, sheet.theme['tint'], 16)
        elif index > 1:
            sheet.rect(LEFT, top, RIGHT, top + 2, 'line')
        sheet.text(LEFT, top + 31, label, 30, weight='SemiBold' if index == 0 else 'Regular')
        for column, (x, (_, metrics)) in enumerate(zip(columns, comparison)):
            sheet.text(x, top + 31, count(metrics[key] if metrics else None), 28 if column else 32,
                       'muted' if column else 'ink', 'Regular' if column else 'SemiBold', 'r')
        top += 62
