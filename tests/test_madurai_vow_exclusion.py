"""Invoice-level exclusion regression checks; no browser or business downloads."""
import csv
from datetime import date, datetime
import importlib.util
import os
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
                                     'Item Name','Item Amt BeforeGST','Sold Qty'])
                    writer.writerow(['Sanchu Madurai','A','I1','R1','2026-11-17','Retail medicine',20,1])
                with patch.object(engine,'excel_rows',return_value=vb), \
                     patch.object(engine,'period_vb',return_value=(date(2026,11,17),date(2026,11,17))):
                    records,flags,span=engine.parse(Path('unused.xls'),path,{'I1':('Goods','Retail','Medicine')},{})
                self.assertEqual([(r['source'],r['bill']) for r in records],[('Vetbuddy','B'),('GoFrugal','A')])
                self.assertEqual(engine.total(records),50)
                self.assertEqual(len([f for f in flags if f[1]=='VOW invoice excluded']),1)
                self.assertEqual(span['vb_start'],date(2026,11,17))


if __name__=='__main__':
    unittest.main()
