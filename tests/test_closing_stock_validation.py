import tempfile
import unittest
from pathlib import Path

from openpyxl import load_workbook

from closing_stock_validation import MOVEMENTS, header, reconcile


def report(name, description, fields, rows):
    return name, description, {header(field): i for i, field in enumerate(fields)}, rows, 0


class ClosingStockTest(unittest.TestCase):
    def test_retains_negative_stock_and_exposes_raw_sales_variance(self):
        period = 'DATE : from 01-11-2026 30-11-2026 ; '
        stock_fields = ('Outlet Name', 'Item Code', 'Closing Qty', 'Stk Val WithoutTax')
        reports = {'3434': [
            report('closing.xls', 'DATE : As On 30-11-2026 ; All Shop Name', stock_fields,
                   [('Adyar', 11, 1, 335), ('Coimbatore', 12, 2, 260), ('Coimbatore', 12, -1, -130)]),
            report('opening.xls', 'DATE : As On 31-10-2026 ; All Shop Name', stock_fields,
                   [('Adyar', 11, 3, 1005), ('Coimbatore', 12, 2, 260), ('Coimbatore', 12, -1, -130),
                    ('Coimbatore', 13, 0, 100)]),
        ], '13033': [report('master.xls', '', ('Item Code', 'Item Name', 'I/U'),
                           [(11, 'Gastro food', 1), (12, 'Treats', 1), (13, 'Tablets', 10)])]}
        extra = {'3138': ('Qty(Tablets)', 'Free Qty(Tablets)'), '3332': ('Trans Date', 'I/U')}
        detail = {
            '3138': [('Adyar', 13, 1, 1, 100, 10, 10)],
            '3130': [('Adyar', 13, 1, 0, 50)],
            '30000004': [('Coimbatore', 13, 1, 50)],
            '30000005': [('Adyar', 13, 10, 50)],
            '3123': [('Adyar', 11, 0, 0), ('Adyar', 11, 0, 0)],
            '3126': [('Adyar', 13, 1, 50)],
            '3332': [('Adyar', 'Tablets', 90, 100, '17-11-2026', 10),
                     ('Adyar', 'Tablets', 900, 100, '31-10-2026', 10)],
            '3230': [('Adyar', 13, -1)],
        }
        for rid, _, outlet, item, qty, amount, _ in MOVEMENTS:
            fields = (outlet, item, *qty, *((amount,) if amount else ()), *extra.get(rid, ()))
            reports[rid] = [report(rid + '.xls', period, fields, detail.get(rid, []))]
        reports['40000256'] = [report('transit.xls', period, ('Source Outlet Name', 'Status', 'Item Qty(Unit)'),
                                      [('Adyar', 'Transferred', 10)])]
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            reconcile(reports, '2026-11', out)
            with (out / 'Closing_Stock_Validation_2026-11.xlsx').open('rb') as f:
                book = load_workbook(f, read_only=True, data_only=True)
                rows = {(v[0], v[1]): v for v in book['Reconciliation'].values if v[0] != 'Outlet'}
                self.assertEqual(rows['Adyar', '11'][13:16], (3, 1, 2))
                self.assertEqual((rows['Coimbatore', '12'][3], rows['Coimbatore', '12'][14],
                                  rows['Coimbatore', '12'][-1]), (1, 1, 130))
                adyar = rows['Adyar', '13']
                self.assertEqual((adyar[4], adyar[5], adyar[8], adyar[10], adyar[11], adyar[12]),
                                 (20, 10, 0, 10, 9, -1))
                self.assertEqual(adyar[13], 9)
                self.assertEqual(rows['Coimbatore', '13'][9:10], (10,))
                self.assertEqual(rows['Coimbatore', '13'][13], 10)
                book.close()


if __name__ == '__main__':
    unittest.main()
