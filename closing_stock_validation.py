"""Reconcile stock movements against GoFrugal month-end snapshots."""
import argparse
from collections import Counter, defaultdict
import csv
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path, PurePosixPath
import re
import zipfile

from openpyxl import Workbook
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
import xlrd

ZERO = Decimal(0)
SHOP = 'Outlet Name'
CODE = 'Item Code'
ITEM = 'Item Name'
SNAPSHOT = '3434'

# Report ID, worksheet label, outlet, item, original quantity fields, value, sign.
MOVEMENTS = (
    ('3138', 'Purchase', SHOP, CODE, ('Qty', 'Free Qty'), 'Item Amount', 1),
    ('3130', 'Purchase Return', SHOP, CODE, ('Quantity', 'Free Qty'), 'Return Value(WOT)', -1),
    ('3123', 'Sales', SHOP, CODE, ('Sold Qty',), 'Item Amt BeforeGST', -1),
    ('3126', 'Sales Return', SHOP, CODE, ('Quantity',), 'Return Value(WOT)', 1),
    ('3218', 'Wastage', SHOP, CODE, ('Quantity',), 'Wastage Value(WOT)', -1),
    ('30000004', 'Transfer In', 'Outlet Name (Received To)', CODE, ('TI Qty(Unit)',), 'TI Amt WOT', 1),
    ('30000005', 'Transfer Out', 'Outlet Name (Sent From)', CODE, ('TO Qty(Unit)',), 'TO Amt(WO Tax)', -1),
    ('3332', 'OS Entry', SHOP, ITEM, ('Received Qty',), 'Opening Value WOT', 1),
    ('3230', 'Stock Adjustment', SHOP, CODE, ('Adj Qty',), None, 1),
)
EXPECTED = Counter({code: 1 for code, *_ in MOVEMENTS})
EXPECTED.update({'13033': 1, '40000256': 1, SNAPSHOT: 2})


def month_dates(month):
    if not re.fullmatch(r'\d{4}-\d{2}', month):
        raise ValueError('Month must be YYYY-MM.')
    first = date.fromisoformat(month + '-01')
    next_first = (first.replace(day=28) + timedelta(days=4)).replace(day=1)
    return first, next_first - timedelta(days=1)


def label(value):
    return ' '.join(str(value).split())


def header(value):
    return re.sub(r'\s+', '', str(value)).casefold()


def code_text(value):
    return str(int(value)) if isinstance(value, float) and value.is_integer() else label(value)


def number(value, field, *, blank_zero=False):
    if value == '' and blank_zero:
        return ZERO
    try:
        parsed = Decimal(str(value).replace(',', '').strip())
    except ArithmeticError as error:
        raise ValueError(f'Invalid numeric value in {field}.') from error
    if not parsed.is_finite():
        raise ValueError(f'Nonfinite value in {field}.')
    return parsed


def read_report(name, content):
    book = xlrd.open_workbook(file_contents=content, on_demand=True)
    try:
        if book.nsheets != 1:
            raise ValueError(f'{name} must contain one GoFrugal report sheet.')
        sheet = book.sheet_by_index(0)
        if sheet.nrows < 4:
            raise ValueError(f'{name} lacks GoFrugal report headers.')
        titles = sheet.row_values(3)
        columns = {header(v): i for i, v in enumerate(titles) if label(v)}
        if len(columns) != sum(bool(label(v)) for v in titles):
            raise ValueError(f'{name} has duplicate column labels.')
        return name, str(sheet.cell_value(2, 0)), columns, [
            sheet.row_values(i) for i in range(4, sheet.nrows)
        ], book.datemode
    finally:
        book.release_resources()


def report_id(name):
    return name.split('_', 1)[0]


def read_inputs(path):
    reports = defaultdict(list)
    if path.is_dir():
        candidates = [(f.name, f.read_bytes) for f in sorted(path.glob('*.xls'))
                      if report_id(f.name) in EXPECTED]
        for name, read in candidates:
            reports[report_id(name)].append(read_report(name, read()))
    else:
        with zipfile.ZipFile(path) as bundle:
            for info in bundle.infolist():
                name = PurePosixPath(info.filename).name
                source = report_id(name)
                if info.is_dir() or not name.endswith('.xls') or source not in EXPECTED:
                    continue
                if info.file_size > 80 * 1024 * 1024 or len(reports[source]) >= EXPECTED[source]:
                    raise ValueError(f'Unexpected size or duplicate export for report {source}.')
                reports[source].append(read_report(name, bundle.read(info)))
    counts = Counter({code: len(files) for code, files in reports.items()})
    if counts != EXPECTED:
        raise ValueError(f'Expected 13 exports. Missing {dict(EXPECTED-counts)}, extra {dict(counts-EXPECTED)}.')
    return reports


def columns(report, fields):
    missing = [field for field in fields if header(field) not in report[2]]
    if missing:
        raise ValueError(f'{report[0]} is missing columns {missing}.')
    return {field: report[2][header(field)] for field in fields}


def field_date(value, datemode):
    if isinstance(value, (int, float)):
        return xlrd.xldate_as_datetime(value, datemode).date()
    for fmt in ('%d-%m-%Y', '%d/%m/%Y', '%Y-%m-%d'):
        try:
            return datetime.strptime(label(value), fmt).date()
        except ValueError:
            pass
    raise ValueError('Could not read OS Entry transaction date.')


def validate_dates(reports, first, last):
    previous = first - timedelta(days=1)
    actual = {}
    for report in reports[SNAPSHOT]:
        match = re.search(r'As\s+On\s+(\d{2}-\d{2}-\d{4})', report[1], re.I)
        if not match:
            raise ValueError(f'{report[0]} has no snapshot date.')
        day = field_date(match[1], report[4])
        if day in actual:
            raise ValueError(f'Duplicate stock snapshot for {day}.')
        if 'All Shop Name' not in report[1]:
            raise ValueError(f'{report[0]} does not show All Shop Name.')
        actual[day] = report
    if set(actual) != {previous, last}:
        raise ValueError(f'Stock snapshots must be as of {previous} and {last}.')
    expected = r'\bfrom\s+' + first.strftime('%d-%m-%Y') + r'\s+' + last.strftime('%d-%m-%Y') + r'\b'
    for code, files in reports.items():
        if code in (SNAPSHOT, '13033', '3332'):
            continue
        if not re.search(expected, files[0][1], re.I):
            raise ValueError(f'{files[0][0]} does not show the requested month.')
    return actual[previous], actual[last]


def load_master(report):
    c = columns(report, (CODE, ITEM, 'I/U'))
    by_code, by_name = {}, defaultdict(set)
    for row in report[3]:
        item = code_text(row[c[CODE]])
        if not item:
            continue
        name = label(row[c[ITEM]])
        factor = number(row[c['I/U']], 'Item Master I/U')
        if factor <= 0 or (item in by_code and by_code[item] != (name, factor)):
            raise ValueError(f'Invalid or conflicting Item Master I/U for item {item}.')
        by_code[item] = name, factor
        by_name[name.casefold()].add(item)
    return by_code, by_name


def aggregate_snapshot(report):
    fields = (SHOP, CODE, 'Closing Qty', 'Stk Val WithoutTax')
    c = columns(report, fields)
    totals = defaultdict(lambda: [ZERO, ZERO])
    lines = 0
    for row in report[3]:
        outlet = label(row[c[SHOP]])
        if not outlet:
            continue
        qty = number(row[c['Closing Qty']], 'Closing Qty')
        if qty == 0:
            continue
        item = code_text(row[c[CODE]])
        if not item:
            raise ValueError(f'{report[0]} has a stock line without an item code.')
        v = totals[outlet, item]
        v[0] += qty
        v[1] += number(row[c['Stk Val WithoutTax']], 'Stk Val WithoutTax')
        lines += 1
    return totals, lines


def movement_totals(report, definition, master, by_name, first, last):
    rid, name, outlet_field, item_field, quantities, amount, _ = definition
    special = {'3138': ('Qty(Tablets)', 'Free Qty(Tablets)'),
               '3332': ('Trans Date', 'I/U')}.get(rid, ())
    c = columns(report, (outlet_field, item_field, *quantities, *special, *((amount,) if amount else ())))
    totals = defaultdict(lambda: [ZERO, ZERO])
    lines, converted = 0, 0
    raw_total = ZERO
    for row in report[3]:
        outlet = label(row[c[outlet_field]])
        if not outlet:
            continue
        item = code_text(row[c[item_field]])
        if not item:
            raise ValueError(f'{report[0]} has a movement without an item identifier.')
        if rid == '3332':
            day = field_date(row[c['Trans Date']], report[4])
            if not first <= day <= last:
                continue
            candidates = by_name.get(item.casefold(), ())
            if len(candidates) != 1:
                raise ValueError(f'OS Entry item name {item!r} must map to one Item Master code.')
            item = next(iter(candidates))
        qty = sum((number(row[c[field]], field, blank_zero=field == 'Free Qty') for field in quantities), ZERO)
        normalized = qty
        if rid in ('3138', '3130', '30000004', '3332'):
            if item not in master:
                raise ValueError(f'{name} item {item} lacks a validated I/U.')
            factor = master[item][1]
            if rid == '3332':
                source_factor = number(row[c['I/U']], 'OS Entry I/U')
                if source_factor != factor:
                    raise ValueError(f'OS Entry I/U differs from Item Master for item {item}.')
                normalized = qty / factor
            else:
                normalized = qty * factor
            if rid == '3138':
                tablets = sum((number(row[c[field]], field, blank_zero=field == 'Free Qty(Tablets)')
                               for field in special), ZERO)
                if normalized != tablets:
                    raise ValueError(f'Purchase tablet and pack quantities disagree for item {item}.')
                normalized = tablets
        v = totals[outlet, item]
        v[0] += normalized
        if amount:
            v[1] += number(row[c[amount]], amount)
        raw_total += qty
        lines += 1
        converted += normalized != qty
    return totals, lines, converted, raw_total


def transit_statuses(report):
    c = columns(report, ('Source Outlet Name', 'Status', 'Item Qty(Unit)'))
    totals = defaultdict(lambda: [0, ZERO])
    for row in report[3]:
        if not label(row[c['Source Outlet Name']]):
            continue
        group = totals[label(row[c['Status']]) or '(blank)']
        group[0] += 1
        group[1] += number(row[c['Item Qty(Unit)']], 'Item Qty(Unit)')
    return totals


def reconcile(reports, month, output):
    first, last = month_dates(month)
    opening_report, closing_report = validate_dates(reports, first, last)
    master_report = reports['13033'][0]
    master, by_name = load_master(master_report)
    opening, op_lines = aggregate_snapshot(opening_report)
    closing, cl_lines = aggregate_snapshot(closing_report)
    if not opening or not closing:
        raise ValueError('Both stock snapshots must contain nonzero stock lines.')
    ledger = []
    audit = [
        ('13033', 'Item Master', master_report[0], len(master), None, None, None),
        (SNAPSHOT, 'Opening Stock', opening_report[0], op_lines, None, None, None),
        (SNAPSHOT, 'Closing Stock', closing_report[0], cl_lines, None, None, None),
    ]
    for definition in MOVEMENTS:
        rid, name, _, _, _, _, sign = definition
        report = reports[rid][0]
        totals, lines, converted, raw_qty = movement_totals(report, definition, master, by_name, first, last)
        ledger.append((name, sign, totals))
        audit.append((rid, name, report[0], lines, raw_qty, sum(v[0] for v in totals.values()), converted))
    transit = reports['40000256'][0]
    statuses = transit_statuses(transit)
    audit.append(('40000256', 'Transit reference', transit[0], sum(v[0] for v in statuses.values()), None, None, None))

    keys = set(opening) | set(closing)
    for _, _, totals in ledger:
        keys.update(totals)
    rows = []
    for outlet, item in sorted(keys):
        key = outlet, item
        op_qty, op_value = opening.get(key, (ZERO, ZERO))
        cl_qty, cl_value = closing.get(key, (ZERO, ZERO))
        qty, amounts = zip(*(totals.get(key, (ZERO, ZERO)) for _, _, totals in ledger))
        expected = op_qty + sum((q * entry[1] for q, entry in zip(qty, ledger)), ZERO)
        rows.append((outlet, item, master.get(item, ('', None))[0], op_qty, *qty,
                     expected, cl_qty, expected - cl_qty, op_value, *amounts, cl_value))

    output.mkdir(parents=True, exist_ok=True)
    qty_headers = ('Outlet', 'Item code', 'Item name', 'Opening qty', *(f'{v[0]} qty' for v in ledger),
                   'Expected closing qty', 'GoFrugal closing qty', 'Difference')
    value_headers = ('Opening value WOT', *(definition[5] or 'Stock Adjustment value (unused)'
                                             for definition in MOVEMENTS), 'GoFrugal closing value WOT')
    differences = [row for row in rows if row[15]]
    workbook = Workbook()
    summary = workbook.active
    summary.title = 'Summary'
    summary.append(('Month', month))
    summary.append(('Shop–item rows', len(rows)))
    summary.append(('Rows with a difference', len(differences)))
    summary.append(('GoFrugal closing qty', sum(row[14] for row in rows)))
    summary.append(('GoFrugal closing stock before tax', sum(row[-1] for row in rows)))
    summary['B5'].number_format = '#,##0.00'
    summary.append(('Net quantity difference', sum(row[15] for row in differences)))
    summary.append(('Absolute quantity difference', sum(abs(row[15]) for row in differences)))

    def write_sheet(name, headers, values):
        sheet = workbook.create_sheet(name)
        sheet.append(headers)
        for index, row in enumerate(values, 2):
            sheet.append(row)
            for cell in sheet[index]:
                if cell.data_type == 'f':
                    cell.data_type = 's'
        sheet.freeze_panes = 'D2' if name in ('Reconciliation', 'Differences') else 'A2'
        sheet.auto_filter.ref = sheet.dimensions
        for cell in sheet[1]:
            cell.font = Font(bold=True, color='FFFFFF')
            cell.fill = PatternFill('solid', fgColor='17334A')
            sheet.column_dimensions[cell.column_letter].width = min(max(15, len(str(cell.value)) + 3), 45)
        return sheet

    for sheet_name, selected in (('Reconciliation', rows), ('Differences', differences)):
        amount_headers = (value_headers[0], *(f'{entry[0]} — {field}' for entry, field in
                          zip(ledger, value_headers[1:-1])), value_headers[-1])
        sheet = write_sheet(sheet_name, qty_headers + amount_headers, selected)
        sheet.column_dimensions['C'].width = 48
        for c in range(17, 28):
            address = get_column_letter(c)
            sheet.column_dimensions[address].width = 23
            for column in sheet.iter_cols(min_col=c, max_col=c, min_row=2, max_row=sheet.max_row):
                for cell in column:
                    cell.number_format = '#,##0.00;[Red](#,##0.00);0.00'
        if selected:
            sheet.conditional_formatting.add(f'P2:P{sheet.max_row}', CellIsRule(
                operator='notEqual', formula=['0'], fill=PatternFill('solid', fgColor='FCE8E6')))
    write_sheet('Sources', ('Report ID', 'Report', 'Input file', 'Data rows',
                            'Raw qty', 'Stock qty', 'Converted lines'), audit).column_dimensions['C'].width = 68
    write_sheet('Transit reference', ('Status', 'Rows', 'Reported qty'), (
        (status, *counts) for status, counts in sorted(statuses.items())))
    summary.column_dimensions['A'].width = 39
    summary.column_dimensions['B'].width = 17
    book_path = output / f'Closing_Stock_Validation_{month}.xlsx'
    workbook.save(book_path)
    with (output / f'Closing_Stock_Differences_{month}.csv').open('w', newline='', encoding='utf-8-sig') as f:
        writer = csv.writer(f)
        writer.writerow(qty_headers)
        # Formula-like text must display as literal text when opened in Excel.
        for row in differences:
            writer.writerow([("'" + value if isinstance(value, str) and value.startswith(('=', '+', '-', '@'))
                              else value) for value in row[:16]])
    print(f'{month}: {len(rows)} shop–item rows, {len(differences)} quantity differences.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--month', required=True, help='Month to reconcile in YYYY-MM format')
    parser.add_argument('--input', required=True, type=Path, help='Folder of XLS exports or ZIP of XLS files')
    parser.add_argument('--output', type=Path, default=Path('closing-stock-output'))
    args = parser.parse_args()
    try:
        reconcile(read_inputs(args.input), args.month, args.output)
    except (ValueError, OSError, zipfile.BadZipFile, xlrd.XLRDError) as error:
        parser.exit(1, f'Closing stock validation stopped: {error}\n')


if __name__ == '__main__':
    main()
