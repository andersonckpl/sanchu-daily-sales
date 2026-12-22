from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from closing_stock_validation import header
from sales_mis_finance import reconcile


def report(titles, rows):
    return ("test.xls", "", {header(name): index for index, name in enumerate(titles)}, rows, 0)


class FinanceReconciliationTests(TestCase):
    def test_unit_sales_returns_and_costs_reconcile_with_vow_separated(self):
        start, end = date(2026, 12, 1), date(2026, 12, 10)
        with TemporaryDirectory() as tmp:
            sales = Path(tmp) / "sales.csv"
            sales.write_text(
                "S.No,Outlet Name,Bill Dt.,Bill No,Item Amt BeforeGST,Sold Qty,PO No,Cost WOT,Phone1\n"
                "1,Sanchu Madurai,01-12-2026,M1,100.10,1,,40,9876543210\n"
                "2,Sanchu Madurai,02-12-2026,M2,10,1,Ref-vOw-12,4,9876543210\n"
                "3,Sanchu Madurai,02-12-2026,M2,5,1,,2,\n"
                "4,Sanchu Coimbatore,02-12-2026,C1,65,1,,25,\n"
                "5,Sanchu Velachery,02-12-2026,V1,999,1,,200,\n"
                "6,Sanchu Madurai,01-12-2026,M3,7,1,,3,\n"
                "7,Sanchu Madurai,01-12-2026,M1,2,1,,1,\n"
                ",,,,1188.10,,,\n",
                encoding="utf-8",
            )
            returns = report(("Outlet Name", "Return Date", "Sold Billdate", "Sold Billno", "Return value(WOT)"), [
                ("Sanchu Madurai", "03-12-2026", "01-12-2026", "M1", 9.20),
                ("Sanchu Madurai", "03-12-2026", "02-12-2026", "M2", 5),
                ("Sanchu Coimbatore", "04-12-2026", "30-11-2026", "C0", 2),
            ])
            wastage = report(("Outlet Name", "Tran Date", "ItemCode", "Reason", "Wastage Value(WOT)"), [
                ("Sanchu Madurai", "01-12-2026", 10, "", 20),
                ("Sanchu Madurai", "01-12-2026", 20, "Vet on Wheels", 12),
                ("Sanchu Madurai", "01-12-2026", 30, "", 6),
                ("Sanchu Coimbatore", "01-12-2026", 20, "", 15),
                ("Sanchu Coimbatore", "01-12-2026", 99, "", 1),
            ])
            master = report(("Item Code", "KOM"), [(10, "FEED"), (20, "GROOMING"), (30, "HYGIENE")])
            summary = reconcile(sales, returns, wastage, master, start, end, vow_phones={
                "Madurai": {(start, "9876543210"), (date(2026, 12, 2), "9876543210")},
                "Coimbatore": set(),
            })["units"]

        madurai, coimbatore = summary["Madurai"], summary["Coimbatore"]
        self.assertEqual(madurai["net_retail_before_gst"], "7")
        self.assertEqual(madurai["product_cost_wot_as_exported"], "3")
        self.assertEqual(madurai["consultation_cogs"], "20")
        self.assertEqual(madurai["cleaning_supplies"], "6")
        self.assertEqual(madurai["vow_violation_bills"], 1)
        self.assertEqual(madurai["vow_sales_before_gst"], "117.10")
        self.assertEqual(madurai["vow_returns_wot"], "14.2")
        self.assertEqual(madurai["vow_wastage_wot"], "12")
        self.assertEqual(coimbatore["net_retail_before_gst"], "63")
        self.assertEqual(coimbatore["grooming_cogs"], "15")
        self.assertEqual(coimbatore["unmapped_wastage_wot"], "1")
        self.assertEqual(coimbatore["review"], {
            "return_lines_without_original_bill": 1,
            "wastage_lines_with_unmapped_kom": 1,
        })

    def test_cost_detail_reconciles_by_day_and_source(self):
        first, last = date(2026, 12, 1), date(2026, 12, 3)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "sales.csv"
            path.write_text(
                "S.No,Outlet Name,Bill Dt.,Bill No,Item Amt BeforeGST,Sold Qty,PO No,Cost WOT,Phone1,ItemCode,Item Name\n"
                "1,Sanchu Madurai,01-12-2026,M1,100,1,,41,,10,Feed A\n"
                "2,Sanchu Madurai,02-12-2026,M2,200,1,VOW,80,,10,Feed A\n")
            returns = report(("Outlet Name", "Return Date", "Sold Billdate", "Sold Billno", "Return value(WOT)"),
                             [("Sanchu Madurai", "03-12-2026", "01-12-2026", "M1", 10)])
            wastage = report(("OUTLET NAME", "Tran Date", "ItemCode", "Reason", "Wastage Value(WOT)"), [
                ("Sanchu Madurai", "02-12-2026", 20, "", 15),
                ("Sanchu Madurai", "02-12-2026", 20, "Vet on Wheels", 30),
                ("Sanchu Madurai", "02-12-2026", 21, "", 40)])
            master = report(("Item Code", "Item Name", "KOM", "Category"),
                            [(10, "Feed A", "FEED", "Food"), (20, "Medicine B", "MEDICINE", ""),
                             (21, "Shampoo", "GROOMING", "")])
            data = reconcile(path, returns, wastage, master, first, last, product_costs={})
            self.assertEqual(data["cost_lines"], [
                ["2026-12-01", "Madurai", "Product", "FOOD", "10", "Feed A", "41"],
                ["2026-12-02", "Madurai", "Clinical", "MEDICINE", "20", "Medicine B", "15"]])
            self.assertEqual(data["units"]["Madurai"]["net_retail_before_gst"], "90")
