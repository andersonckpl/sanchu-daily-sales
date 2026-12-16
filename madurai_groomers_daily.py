"""Build yesterday's Madurai Groomers Dashboard and deliver it to Arun."""
from collections import defaultdict
from contextlib import redirect_stdout, redirect_stderr
from datetime import datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from time import sleep
from types import SimpleNamespace
import json
import os
import re
import shutil
import sys

import xlsxwriter
from openpyxl import load_workbook
from xlsxwriter.utility import xl_col_to_name

import daily_sales_rules as rules
from cloud_delivery_policy import MorningWindowClosed, india_now, require_morning_delivery
from green_api_daily_sales import (
    GITHUB_TOKEN_PATTERN, PHONE_PATTERN, create_tag, endpoint,
    green_request, recipients, setting,
)

DAY = timedelta(days=1)
GROOMERS = {'A0693': 'Shyam', 'A0709': 'Vivek', 'A0764': 'Abinaya', 'A0761': 'Sasi'}
SERVICES = json.loads(Path(__file__).with_name('groomer_services.json').read_text())
COLS = ('Sr No.', 'Date', 'Invoice #', 'Services and Goods', 'Doctor', 'Qty', 'Net Sales', 'Net Return')


def cycle(day):
    month = day.replace(day=1)
    if day.day <= 20:
        return (month - DAY).replace(day=21), day.replace(day=20)
    return day.replace(day=21), (month + timedelta(days=32)).replace(day=20)


def extract(path, start, day):
    rows = rules.excel_rows(path)
    if rules.period_vb(rows) != (start, day):
        raise ValueError('VetBuddy date range differs from the requested cycle.')
    header = next((i for i, row in enumerate(rows[:15]) if set(COLS).issubset(row)), None)
    if header is None:
        raise ValueError('Missing VetBuddy report headers.')
    records = []
    seen = set()
    coverage = set()
    for row in rows[header + 1:]:
        r = dict(zip(rows[header], row))
        serial_text = rules.text(r['Sr No.'])
        if not re.fullmatch(r'[1-9]\d*(?:\.0+)?', serial_text):
            continue
        serial = int(serial_text.split('.')[0])
        raw_date = r['Date']
        if isinstance(raw_date, datetime):
            d = raw_date.date()
        else:
            label = re.match(r'[A-Za-z]{3}\s+\d{1,2},\s+\d{4}', rules.text(raw_date))
            d = datetime.strptime(label[0], '%b %d, %Y').date() if label else rules.report_date(raw_date)
        bill = rules.text(r['Invoice #'])
        if serial in seen or not bill or not start <= d <= day:
            raise ValueError('Invalid VetBuddy transaction sequence or date.')
        seen.add(serial)
        coverage.add(d)
        records.append(dict(source='Vetbuddy', date=d, bill=bill,
                            name=rules.text(r['Services and Goods']),
                            groomer=rules.text(r['Doctor']).partition('-')[0].strip(),
                            qty=Decimal(str(rules.amount(r['Qty']))),
                            revenue=(Decimal(str(rules.amount(r['Net Sales']))) -
                                     Decimal(str(rules.amount(r['Net Return'])))),
                            row=serial))
    if coverage != {start + DAY * i for i in range((day - start).days + 1)}:
        raise ValueError('The export is missing a billing day.')
    names = {rules.canonical(item): item for group in SERVICES.values() for item in group}
    totals = defaultdict(lambda: [Decimal(0), Decimal(0)])
    for row in rules.exclude_vow_invoices(records, []):
        item = names.get(rules.canonical(row['name']))
        groomer = GROOMERS.get(row['groomer'])
        if item and groomer:
            pair = totals[row['date'], item, groomer]
            pair[0] += row['qty']
            pair[1] += row['revenue']
    return [(*key, *pair) for key, pair in sorted(totals.items())]


def build(path, rows, start, day, end):
    names = list(GROOMERS.values())
    totals_by_tab = {}
    with xlsxwriter.Workbook(path) as book:
        previous = book.add_worksheet('Previous Day')
        current = book.add_worksheet('Cycle to Date')
        source = book.add_worksheet('Service Data')
        dark = book.add_format({'bg_color': '#123D34', 'font_color': 'white', 'bold': True, 'valign': 'vcenter'})
        light = book.add_format({'bg_color': '#E1F1E9', 'font_color': '#123D34', 'bold': True})
        date_fmt = book.add_format({'num_format': 'dd mmm yyyy'})
        quantity_format = '#,##0' if all(row[3] == int(row[3]) for row in rows) else '#,##0.00'
        number = (quantity_format, '#,##0.00')
        formats = [book.add_format({'num_format': fmt}) for fmt in number]
        total_formats = [book.add_format({'num_format': fmt, 'bg_color': '#E1F1E9', 'bold': True}) for fmt in number]
        source.hide_gridlines(2)
        source.freeze_panes(4, 0)
        source.set_column('A:E', 19)
        source.set_column('B:B', 38)
        source.merge_range('A1:E1', 'Madurai VetBuddy service data', dark)
        source.merge_range('A2:E2', 'Source  •  VetBuddy Detailed Goods & Services Usage')
        source.write_row('A4', ['Billing date', 'Service name', 'Groomer', 'Qty', 'Value before GST (₹)'], dark)
        for i, (date, item, groomer, qty, net) in enumerate(rows, 4):
            source.write_datetime(i, 0, date, date_fmt)
            source.write_row(i, 1, (item, groomer))
            source.write_number(i, 3, qty, formats[0])
            source.write_number(i, 4, net, formats[1])
        limit = max(len(rows) + 4, 5)
        data_ref = lambda col: f"'Service Data'!${col}$5:${col}${limit}"
        for sheet, since, caption in (
            (previous, day, f'Previous Day  •  {day:%d %b %Y}'),
            (current, start, f'Incentive Cycle to Date  •  {start:%d %b} – {day:%d %b %Y}'),
        ):
            sheet.hide_gridlines(2)
            sheet.freeze_panes(7, 0)
            sheet.set_column('A:A', 21)
            sheet.set_column('B:B', 39)
            sheet.set_row(0, 28)
            sheet.merge_range('A1:L1', 'SANCHU MADURAI   /   GROOMERS DASHBOARD', dark)
            sheet.merge_range('A2:L2', caption, light)
            sheet.merge_range('A3:L3', f'Incentive cycle {start:%d %b} – {end:%d %b %Y}  •  Qty is billed service units. Value is after returns and before GST.')
            sheet.merge_range('A5:A6', 'Category', dark)
            sheet.merge_range('B5:B6', 'Service Name', dark)
            for i, groomer in enumerate([*names, 'Team']):
                col = 2 + 2 * i
                sheet.set_column(col, col, 8)
                sheet.set_column(col + 1, col + 1, 14)
                sheet.merge_range(4, col, 4, col + 1, groomer, dark)
                sheet.write_row(5, col, ('Qty', 'Value (₹)'), dark)
            period = defaultdict(lambda: [Decimal(0), Decimal(0)])
            for date, item, groomer, qty, net in rows:
                if since <= date <= day:
                    period[item, groomer][0] += qty
                    period[item, groomer][1] += net
            i = 7
            subtotal_rows = []
            totals = [Decimal(0)] * 10
            for category, services in SERVICES.items():
                visible = [item for item in services if any(period[item, g][0] >= 1 for g in names)]
                if not visible:
                    continue
                first = i + 1
                cat = [Decimal(0)] * 10
                for item in visible:
                    row = i + 1
                    sheet.write_row(i, 0, (category, item))
                    values = [v for groomer in names for v in period[item, groomer]]
                    values.extend((sum(values[::2]), sum(values[1::2])))
                    for j, cached in enumerate(values):
                        k = j % 2
                        if j < 8:
                            groomer = xl_col_to_name(2 + j - k)
                            measure = data_ref('DE'[k])
                            lower = f'DATE({since.year},{since.month},{since.day})'
                            upper = f'DATE({day.year},{day.month},{day.day})'
                            formula = (f'=SUMIFS({measure},{data_ref("B")},$B{row},{data_ref("C")},${groomer}$5,'
                                       f'{data_ref("A")},">="&{lower},{data_ref("A")},"<="&{upper})')
                        else:
                            formula = '=SUM(' + ','.join(f'{xl_col_to_name(col + k)}{row}' for col in (2, 4, 6, 8)) + ')'
                        sheet.write_formula(i, j + 2, formula, formats[k], float(cached))
                        cat[j] += cached
                    i += 1
                sheet.write(i, 1, f'{category} subtotal', light)
                for j, cached in enumerate(cat):
                    col = xl_col_to_name(j + 2)
                    sheet.write_formula(i, j + 2, f'=SUM({col}{first}:{col}{i})', total_formats[j % 2], float(cached))
                    totals[j] += cached
                subtotal_rows.append(i + 1)
                i += 1
            sheet.write('B7', 'Total for shown services', light)
            for j, cached in enumerate(totals):
                col = xl_col_to_name(j + 2)
                formula = '=SUM(' + ','.join(f'{col}{r}' for r in subtotal_rows) + ')' if subtotal_rows else '=0'
                sheet.write_formula(6, j + 2, formula, total_formats[j % 2], float(cached))
            totals_by_tab[sheet.name] = totals
    check = load_workbook(path, read_only=True, data_only=True)
    try:
        for tab, total in totals_by_tab.items():
            if [cell.value for cell in check[tab][7]][2:] != list(map(float, total)):
                raise ValueError('Saved workbook did not reconcile to the source totals.')
    finally:
        check.close()


def deliver(path, day):
    arun = setting('GREEN_API_RUNO_ARUN_NUMBER', PHONE_PATTERN)
    if arun not in recipients()[1:]:
        raise ValueError('The configured Arun number is outside the approved roster.')
    api = endpoint('GREEN_API_URL')
    media = endpoint('GREEN_API_MEDIA_URL')
    instance = setting('GREEN_API_INSTANCE_ID', r'[0-9]+')
    token = setting('GREEN_API_TOKEN', r'[A-Za-z0-9_-]+')
    if green_request(f'{api}/waInstance{instance}/getStateInstance/{token}').get('stateInstance') != 'authorized':
        raise ValueError('WhatsApp is not authorized.')
    if os.environ.get('GROOMERS_CHECK_ONLY') == 'true':
        print('Workbook and Arun’s WhatsApp route validated. Nothing sent.')
        return
    while india_now().time() < time(8):
        sleep(15)
    if india_now().date() != day + DAY:
        raise ValueError('The report date is no longer yesterday in India.')
    require_morning_delivery(india_now())
    if not create_tag(setting('GH_TOKEN', GITHUB_TOKEN_PATTERN),
                      setting('GITHUB_SHA', r'[a-f0-9]{40}'),
                      f'madurai-groomers-whatsapp-attempt-{day}'):
        print('A send attempt is already recorded for this report date.')
        return
    require_morning_delivery(india_now())
    result = green_request(f'{media}/waInstance{instance}/sendFileByUpload/{token}', [
        '--form-string', f'chatId={arun}@c.us',
        '--form', f'file=@{path};type=application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    ])
    if not result.get('idMessage'):
        raise ValueError('WhatsApp acceptance is unconfirmed. Check the chat before retrying.')
    print(f'WhatsApp accepted the {day} Madurai Groomers Dashboard for Arun.')


def main():
    import vetbuddy_download as vb

    day = india_now().date() - DAY
    start, end = cycle(day)
    with TemporaryDirectory(prefix='madurai-groomers-') as directory:
        root = Path(directory)
        vb.ROOT, vb.OUT, vb.PRIVATE = root, root / 'Vetbuddy', root / 'vetbuddy-private'
        (vb.PRIVATE / 'chrome-profile').mkdir(parents=True, mode=0o700)
        args = SimpleNamespace(headless=True, login=False, refresh=True,
                               test_relogin=False, diagnose=False)
        print(f'Building the {day} dashboard from the VetBuddy cycle starting {start}.', flush=True)
        with open(os.devnull, 'w') as silent, redirect_stdout(silent), redirect_stderr(silent):
            ranges = list(vb.chunks(start, day))
            vb.run(args, ranges)
        rows = [row for first, last in ranges
                for row in extract(vb.OUT / f'Vetbuddy_Madurai_{first}_to_{last}.xls', first, last)]
        path = root / f'Madurai_Groomers_Dashboard_{day}.xlsx'
        build(path, rows, start, day, end)
        if output := os.environ.get('GROOMERS_PORTAL_OUTPUT'):
            folder = Path(output)
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            shutil.copyfile(path, folder / path.name)
        deliver(path, day)


if __name__ == '__main__':
    try:
        main()
    except MorningWindowClosed as error:
        print(f'Madurai Groomers workflow stopped: {error}', file=sys.stderr)
        raise SystemExit(1) from None
    except Exception as error:
        print(f'Madurai Groomers workflow stopped ({type(error).__name__}).', file=sys.stderr)
        raise SystemExit(1) from None
