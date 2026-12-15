"""Invoice-level exclusion regression checks; no browser or business downloads."""
import csv
from datetime import date, datetime
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


def load_engines():
    here = Path(__file__).resolve().parent
    paths = [here / 'Daily_Sales/daily_sales_rules.py',
             here / 'Regular_Sales/madurai_sales_core.py']
    if not paths[0].exists():
        paths = [here.parent / 'daily_sales_rules.py']
    engines = []
    for index, path in enumerate(paths):
        spec = importlib.util.spec_from_file_location('vow_engine_' + str(index), path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        engines.append(module)
    return engines


ENGINES = load_engines()


def row(name, bill='100', day=17, source='Vetbuddy', revenue=10, qty=1, client='1', pet='Fido'):
    return dict(name=name, bill=bill, date=date(2026,11,day), source=source,
                revenue=revenue, qty=qty, row=1, client=client, patient=pet,
                visit=qty>0, category='Clinical')


class VowExclusionTests(unittest.TestCase):
    def test_all_six_labels_and_punctuation(self):
        labels=['Home visit charges - I','Home visit charges - II',
                'Home visit charges - III','Home visit charges - IV',
                'Home Visiting Charge','Consultation VOW',' CONSULTATION - vow ']
        for engine in ENGINES:
            for label in labels:
                with self.subTest(engine=engine.__name__, label=label):
                    self.assertTrue(engine.is_vow_service(label))
            for label in ['Consultation','Home care medicine','Consultation VOW follow-up',
                          'Home visit charges - VI']:
                self.assertFalse(engine.is_vow_service(label))

    def test_entire_invoice_all_pets_and_clients_removed(self):
        for engine in ENGINES:
            flags=[]
            rows=[row('Home Visiting Charge',qty=0,revenue=0),
                  row('Treatment',pet='Milo',client='2',revenue=80),
                  row('Medicine',revenue=20),row('Consultation',bill='101',revenue=30)]
            kept=engine.exclude_vow_invoices(rows,flags)
            self.assertEqual([r['bill'] for r in kept],['101'])
            self.assertEqual(engine.total(kept),30)
            self.assertEqual(len(flags),1)
            self.assertEqual(flags[0][:2],['INFO','VOW invoice excluded'])
            self.assertIn('100.00',flags[0][3])
            self.assertIn('3 source lines',flags[0][3])
            self.assertEqual(len(rows),4)

    def test_vow_vaccine_excludes_entire_invoice_and_flags_only_missing_visit_markers(self):
        for engine in ENGINES:
            rows = [
                row('Nobivac DHPPI + L + ARV', bill='A', revenue=800),
                row('Consultation', bill='A', revenue=150),
                row('Nobivac DHPPI+L+ARV', bill='B'),
                row('Mobile Veterinary - 1', bill='B'),
                row('Nobivac DHPPI+L+ARV', bill='C'),
                row('Home Visit Charges - II', bill='C'),
                row('Nobivac DHPPI+L', bill='D'),
            ]
            flags, excluded = [], set()
            self.assertEqual(engine.exclude_vow_invoices(rows, flags, excluded_bills=excluded), [rows[-1]])
            self.assertEqual({bill for _, bill in excluded}, {'A', 'B', 'C'})
            self.assertEqual([flag[3] for flag in flags if flag[1] == engine.VOW_VACCINE_VIOLATION], ['A'])
            self.assertTrue(any('950.00' in flag[3] for flag in flags if flag[1] == 'VOW invoice excluded'))

    def test_launch_date_retail_and_reused_invoice_number(self):
        for engine in ENGINES:
            rows=[row('Home Visiting Charge',day=16),row('Consultation',day=16),
                  row('Consultation VOW',day=17,qty=-1),row('Treatment',day=17),
                  row('Retail medicine',source='GoFrugal',day=17),
                  row('Consultation',day=18)]
            kept=engine.exclude_vow_invoices(rows,[])
            self.assertEqual(kept,[rows[0],rows[1],rows[4],rows[5]])

    def test_positive_pet_count_retains_other_invoice_and_date_parser(self):
        for engine in ENGINES:
            rows=[row('Home Visiting Charge'),row('Nail trimming'),
                  row('Nail trimming',bill='102')]
            kept=engine.exclude_vow_invoices(rows,[])
            for r in kept:
                r['appointment_eligible']=engine.appointment_rule(r)[0]
            self.assertEqual(engine.visits(kept),1)
            for text in ['2026-11-17','17-11-2026','17/11/2026']:
                self.assertEqual(engine.report_date(text),date(2026,11,17))

    def test_parse_invokes_exclusion_before_metrics(self):
        headers=['Sr No.','Date','Client ID','Invoice #','Services and Goods','Net Sales',
                 'Net Return','Qty','Doctor','Plan Category','Plan SubCategory','Patient']
        vb=[headers,
            [1,datetime(2026,11,17,9),'1','A','Consultation VOW',10,0,1,'','Treatment','Consultation','Fido'],
            [2,datetime(2026,11,17,9),'1','A','Medicine',50,0,1,'','Treatment','Medicine','Fido'],
            [3,datetime(2026,11,17,9),'2','B','Consultation',30,0,1,'','Treatment','Consultation','Milo']]
        for engine in ENGINES:
            with tempfile.TemporaryDirectory() as tmp:
                path=Path(tmp)/'gf.csv'
                with path.open('w',newline='') as handle:
                    writer=csv.writer(handle)
                    writer.writerow(['From 2026-11-17 to 2026-11-17'])
                    writer.writerow(['Outlet Name','Bill No','ItemCode','Customer Code','Bill Dt.',
                                     'Item Name','Item Amt BeforeGST','Sold Qty','PO No'])
                    writer.writerow(['Sanchu Madurai','A','I1','R1','2026-11-17','Retail medicine',20,1,''])
                with patch.object(engine,'excel_rows',return_value=vb), \
                     patch.object(engine,'period_vb',return_value=(date(2026,11,17),date(2026,11,17))):
                    records,flags,span,vow=engine.parse(Path('unused.xls'),path,{'I1':('Goods','Retail','Medicine')},{})
                self.assertEqual([(r['source'],r['bill']) for r in records],[('Vetbuddy','B'),('GoFrugal','A')])
                self.assertEqual(engine.total(records),50)
                self.assertEqual(len([f for f in flags if f[1]=='VOW invoice excluded']),1)
                self.assertEqual(span['vb_start'],date(2026,11,17))
                self.assertEqual(vow, [])


class GoFrugalVowTests(unittest.TestCase):
    header = ['Outlet Name', 'Bill No', 'ItemCode', 'Customer Code', 'Bill Dt.',
              'Item Name', 'Item Amt BeforeGST', 'Sold Qty', 'PO No', 'Telephone']
    masters = {'I1': ('Goods', 'Retail', 'Medicine')}
    engine = ENGINES[0]

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def retail(self, first, last, rows, *, header=None):
        path = self.root / f'retail_{first}_{last}.csv'
        with path.open('w', newline='', encoding='utf-8') as handle:
            writer = csv.writer(handle)
            writer.writerow([f'From {first} to {last}'])
            writer.writerow(self.header if header is None else header)
            writer.writerows(rows)
        return path

    @staticmethod
    def line(day, bill, revenue, po='', *, outlet='Sanchu Madurai', qty=1, item='I1', phone=''):
        return [outlet, bill, item, 'R1', day, 'Retail medicine', revenue, qty, po, phone]

    def hospital(self, first, last, rows):
        from openpyxl import Workbook

        path = self.root / f'hospital_{first}_{last}.xlsx'
        workbook = Workbook()
        sheet = workbook.active
        sheet.append([self.engine.CLINIC, f'From {first:%b %d, %Y} To {last:%b %d, %Y}'])
        sheet.append(['Sr No.', 'Date', 'Client ID', 'Invoice #', 'Services and Goods', 'Net Sales',
                      'Net Return', 'Qty', 'Doctor', 'Plan Category', 'Plan SubCategory', 'Patient', 'Primary Phone'])
        for index, (day, bill, revenue, *details) in enumerate(rows, 1):
            service, phone = details or ('Consultation', '')
            sheet.append([index, day, '1', bill, service, revenue, 0, 1,
                          'Dr Test', 'Treatment', 'Consultation', 'Fido', phone])
        workbook.save(path)
        workbook.close()
        return path

    def test_bill_split_matches_po_and_preserves_dates_outlet_and_return_sign(self):
        first, last = date(2026, 11, 17), date(2026, 11, 18)
        hospital = self.hospital(first, last, [(first, 'A', 50)])
        retail = self.retail(first, last, [
            self.line(first, 'A', 120, ' voW Madurai ', item='UNKNOWN'),
            self.line(first, 'A', -20, qty=-1),
            self.line(first, 'B', 30, 'Regular', outlet='Sanchu Madurai'),
            self.line(first, 'B', 100, 'VOW', outlet='Sanchu Coimbatore'),
            self.line(last, 'A', 90),
            self.line(last, 'C', 60, 'MDUVOW123'),
        ], header=self.header[:-2] + ['P.O. No.', 'Telephone'])
        unit, flags, _, excluded = self.engine.parse(hospital, retail, self.masters, {})
        self.assertEqual([(row['source'], row['date'], row['bill']) for row in unit],
                         [('Vetbuddy', first, 'A'), ('GoFrugal', first, 'B'), ('GoFrugal', last, 'A')])
        self.assertEqual(self.engine.total(unit), 170)
        self.assertEqual(self.engine.total(excluded), 160)
        self.assertEqual(excluded[0]['source_rows'], [3, 4])
        self.assertEqual(excluded[0]['po_numbers'], ['voW Madurai'])
        self.assertEqual(excluded[0]['qty'], 0)
        self.assertEqual(flags, [])

    def test_november_2_exclusion_is_applied_only_once(self):
        day = date(2026, 11, 2)
        hospital = self.hospital(day, day, [(day, bill, revenue)
                                            for bill, revenue in self.engine.VETBUDDY_INVOICES.items()])
        for tagged, legacy in [(0, 3160), (1060.55, 2099.45), (3160, 0), (3300, 0)]:
            with self.subTest(tagged=tagged):
                lines = [self.line(day, 'UNIT', 5000)]
                if tagged:
                    lines.append(self.line(day, 'VOW', tagged, 'VOW'))
                retail = self.retail(day, day, lines)
                unit, flags, _, excluded = self.engine.parse(hospital, retail, self.masters, {})
                self.assertEqual(self.engine.total(excluded), tagged)
                self.assertAlmostEqual(self.engine.total(unit), 5000 - legacy, places=2)
                self.assertEqual([r['revenue'] for r in unit if r.get('manual_adjustment')],
                                 [-legacy] if legacy else [])
                self.assertIn(f'{legacy:.2f} legacy adjustment', flags[-1][3])

    def test_missing_po_column_fails_before_unit_sales_are_reported(self):
        day = date(2026, 11, 17)
        hospital = self.hospital(day, day, [(day, 'A', 50)])
        retail = self.retail(day, day, [self.line(day, 'R', 100)[:-2]], header=self.header[:-2])
        with self.assertRaisesRegex(ValueError, 'one PO No column'):
            self.engine.parse(hospital, retail, self.masters, {})

    def test_daily_scorecard_excludes_and_flags_bills_using_the_matching_hospital_export(self):
        from daily_sales_dashboard import build, load_sources
        from daily_sales_image import render
        from PIL import Image

        masters = self.root / 'Masters'
        masters.mkdir()
        (masters / 'item_master.csv').write_text('Item Code,Generic,KOM,Generic Category\nI1,Goods,Retail,Medicine\n')
        (masters / 'service_master.csv').write_text(
            'Service name,PowerBI plan,PowerBI subcategory,Count as service walk-in\n'
            'Consultation,Clinical,Consultation,1\n')
        first, day = date(2026, 12, 1), date(2026, 12, 2)
        earlier = self.hospital(first, first, [(first, 'H0', 40)])
        later = self.hospital(day, day, [
            (day, 'H1', 50, 'Nursing voW', ''),
            (day, 'H1', 0, 'Portable X-Ray VOW', ''),
            (day, 'V1', 40, 'Consultation VOW', ''),
            (day, 'V1', 10, 'Medicine VOW', '+91 98765-43210'),
        ])
        retail = self.retail(first, day, [
            self.line(first, 'REUSED', 20, phone='09876543210'),
            self.line(day, 'REUSED', 30, phone='09876543210'),
            self.line(day, 'REUSED', 10),
            self.line(day, 'TAGGED', 50, 'MDU-vow-1'),
            self.line(day, 'TAGGED', 20, phone='09876543210'),
        ])
        with patch('daily_sales_dashboard.MASTERS', masters):
            unit, coverage, flags, sources, vow = load_sources([earlier, later], [retail])
            scorecard = build(unit, coverage, day, flags, sources, retail_vow=vow)
        self.assertEqual(scorecard['daily']['retail_revenue'], 0)
        self.assertEqual(scorecard['daily']['revenue'], 50)
        self.assertEqual(scorecard['vetbuddy_vow_review'],
                         {'bills': 1, 'services': ['Nursing voW', 'Portable X-Ray VOW']})
        self.assertEqual(scorecard['mtd']['retail_revenue'], 20)
        self.assertEqual(scorecard['daily_comparison'][0]['metrics']['pet_store_bills'], 0)
        self.assertEqual(scorecard['gofrugal_vow_violation_bills'], 1)
        self.assertEqual([(r['date'], r['bill']) for r in unit if r.get('vow_violation')],
                         [(day, 'REUSED'), (day, 'REUSED')])
        self.assertEqual(scorecard['gofrugal_vow_excluded']['daily'], {'bills': 2, 'revenue': 110})
        with patch('daily_sales_dashboard.MASTERS', masters):
            net = build(unit, coverage, day, flags, sources, retail_vow=vow, retail_returns=[
                (day, first, 'REUSED', 4),
                (day, day, 'REUSED', 9),
                (day, day, 'TAGGED', 12),
                (day, None, '', 2),
            ])
        self.assertEqual(net['daily']['retail_revenue'], -6)
        self.assertEqual(net['daily']['revenue'], 44)
        self.assertEqual(net['mtd']['retail_revenue'], 14)
        self.assertEqual(net['gofrugal_returns_deducted'], 6)
        self.assertEqual(net['gofrugal_unmatched_return_lines_mtd'], 1)
        self.assertEqual(net['daily_comparison'][0]['metrics']['pet_store_bills'], 0)
        self.assertEqual(net['gofrugal_vow_violation_bills'], 1)
        self.assertFalse(any('no transaction lines' in issue for issue in net['issues']))

        output = self.root / 'Daily Sales.png'
        render(scorecard, output)
        with Image.open(output) as image:
            image.verify()

    def test_daily_scorecard_and_workbook_keep_vow_out_of_unit_totals(self):
        from daily_sales_dashboard import build, load_sources
        from daily_sales_image import render
        from madurai_reports.build import build_workbook, parse_month
        from openpyxl import load_workbook
        from PIL import Image

        masters = self.root / 'Masters'
        masters.mkdir()
        (masters / 'item_master.csv').write_text('Item Code,Generic,KOM,Generic Category\nI1,Goods,Retail,Medicine\n')
        (masters / 'service_master.csv').write_text(
            'Service name,PowerBI plan,PowerBI subcategory,Count as service walk-in\n'
            'Consultation,Clinical,Consultation,1\n')
        previous, previous_end = date(2026, 12, 1), date(2026, 12, 31)
        current, day = date(2027, 1, 1), date(2027, 1, 2)
        prev_hospital = self.hospital(previous, previous_end, [(previous, 'H0', 40)])
        prev_retail = self.retail(previous, previous_end, [self.line(previous, 'R0', 60)])
        curr_hospital = self.hospital(current, day, [(day, 'H1', 50)])
        curr_retail = self.retail(current, day, [self.line(current, 'R1', 70), self.line(day, 'R2', 90, '=VOW')])
        with patch('daily_sales_dashboard.MASTERS', masters):
            unit, coverage, flags, sources, vow = load_sources([prev_hospital, curr_hospital], [prev_retail, curr_retail])
            scorecard = build(unit, coverage, day, flags, sources, retail_vow=vow)
        self.assertTrue(scorecard['ready_for_delivery'])
        self.assertEqual(scorecard['daily']['retail_revenue'], 0)
        self.assertEqual(scorecard['daily_comparison'][0]['metrics']['pet_store_bills'], 0)
        self.assertEqual(scorecard['mtd']['retail_revenue'], 70)
        self.assertEqual(scorecard['gofrugal_vow_excluded']['daily'], {'bills': 1, 'revenue': 90})
        image_path = self.root / 'Daily Sales.png'
        render(scorecard, image_path)
        with Image.open(image_path) as image:
            self.assertEqual(image.format, 'PNG')
            image.verify()

        months = {
            previous: parse_month([(prev_hospital, previous, previous_end)], prev_retail,
                                  masters, previous, previous_end),
            current: parse_month([(curr_hospital, current, day)], curr_retail, masters, current, day),
        }
        for mode in ('mtd', 'last_month'):
            with self.subTest(workbook=mode):
                target = self.root / f'{mode}.xlsx'
                build_workbook(target, (previous, date(2026, 12, 2), current, day), months, masters, [], mode)
                workbook = load_workbook(target, read_only=True)
                try:
                    self.assertEqual(workbook['Dashboard']['C5'].value, 120)
                    self.assertEqual(workbook['Dashboard']['C13'].value, 70)
                    self.assertEqual(workbook['GoFrugal VOW']['D6'].value, 90)
                    self.assertEqual(workbook['GoFrugal VOW']['C11'].value, '=VOW')
                    self.assertEqual(workbook['GoFrugal VOW']['C11'].data_type, 's')
                    self.assertTrue(all(row[4] != 'R2' for row in workbook['Source detail'].values))
                finally:
                    workbook.close()


if __name__=='__main__':
    unittest.main()
