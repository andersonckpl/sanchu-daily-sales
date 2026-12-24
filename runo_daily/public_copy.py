"""Make Runo files safe to save on a repository that other people can read."""
import csv
import re

# Digits only: the installed Mac downloader requires numeric phone columns.
MASK = '0000000000'
PHONE_HEADERS = {'phone', 'customer phone', 'line phone', 'caller phone number', 'first callback line phone'}
ID_HEADERS = {'call id', 'missed call id', 'overlapping call id', 'first callback call id',
              'connected callback call id', 'customer return call id', 'caller id'}


def header_key(value):
    return str(value or '').strip().casefold()


class Masker:
    """Replace phones with zeros and Runo identifiers with labels that still match across sheets."""

    def __init__(self):
        self.labels = {}

    def value(self, header, value):
        if value is None or value == '':
            return value
        key = header_key(header)
        if key in PHONE_HEADERS:
            return MASK
        if key in ID_HEADERS:
            return self.labels.setdefault(str(value), f'id-{len(self.labels) + 1:05d}')
        return value


def phone_like(value):
    """Find a remaining phone number, with or without common separators."""
    if value is None or isinstance(value, bool):
        return False
    text = str(value).strip()
    return any(re.sub(r'\D', '', run) != MASK and len(re.sub(r'\D', '', run)) >= 10
               for run in re.findall(r'\+?\d[\d ()-]{8,}\d', text)
               if not re.match(r'\d{4}-\d{2}-\d{2}', run))


def mask_workbook(source, target, masker):
    from openpyxl import load_workbook

    book = load_workbook(source)
    try:
        for sheet in book:
            headers = None
            for row in sheet.iter_rows():
                keys = [header_key(cell.value) for cell in row]
                if any(key in PHONE_HEADERS for key in keys):
                    headers = [cell.value for cell in row]
                    continue
                if headers is None:
                    continue
                for header, cell in zip(headers, row):
                    masked = masker.value(header, cell.value)
                    if masked != cell.value:
                        cell.value = masked
        if any(phone_like(value) for sheet in book for row in sheet.iter_rows(values_only=True) for value in row):
            raise ValueError('A phone number remains in the public workbook copy.')
        target.parent.mkdir(parents=True, exist_ok=True)
        book.save(target)
    finally:
        book.close()


def mask_csv(source, target, masker):
    with source.open(encoding='utf-8-sig', newline='') as stream:
        headers, *rows = csv.reader(stream)
    if not any(header_key(header) in PHONE_HEADERS for header in headers):
        raise ValueError('The call list has no recognized phone column.')
    masked = [[masker.value(header, value) for header, value in zip(headers, row, strict=True)] for row in rows]
    if any(phone_like(value) for row in masked for value in row):
        raise ValueError('A phone number remains in the public call list copy.')
    with target.open('w', encoding='utf-8-sig', newline='') as stream:
        csv.writer(stream).writerows([headers, *masked])
