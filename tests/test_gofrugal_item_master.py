"""New items take their category from GoFrugal; the approved master always wins."""
import csv
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import closing_stock_download
from closing_stock_validation import header
import daily_sales_rules as rules
import gofrugal_download
import gofrugal_item_master as items

HEADINGS = "Item Code,Item Name,Generic,KOM,Generic Category\n"


def report(*rows):
    titles = ("Item Code", "Item Name", "KOM")
    return "13033_source.xls", "", {header(v): i for i, v in enumerate(titles)}, list(rows), 0


class NewItemTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.master = self.folder / "item_master.csv"
        self.master.write_text(HEADINGS + "1,Old tablet,Drug,Medicine,Oral\n2,Shampoo,Care,Grooming,Care",
                               encoding="utf-8-sig")
        self.sales = self.folder / "sales.csv"
        self.browser = SimpleNamespace(progress=lambda _: None, write_json=gofrugal_download.write_json,
                                       ExportBudget=lambda _: None)

    def sell(self, *lines):
        with self.sales.open("w", encoding="utf-8-sig", newline="") as handle:
            csv.writer(handle).writerows([["Sanchu"], ["DATE"], ["Outlet Name", "Bill No", "ItemCode"], *lines,
                                          ["", "", ""]])

    def fetch(self, source, **failure):
        def export(browser, frame, target, budget):
            target.write_bytes(b"xls")

        known = set(rules.read_master(self.master))
        with patch.object(closing_stock_download, "open_report", **failure) as opened, \
             patch.object(closing_stock_download, "export", side_effect=export), \
             patch.object(items, "read_report", return_value=source):
            items.download(self.browser, None, None, self.sales, known, self.folder)
        return opened

    def test_new_item_is_adopted_with_the_masters_spelling(self):
        self.sell(["Sanchu Madurai", "B1", "1"], ["Sanchu Madurai", "B1", "9001"])
        self.fetch(report([9001.0, "New tablet", "MEDICINE"], [1.0, "Old tablet", "FEED"]))
        lines = items.adopt(self.folder, self.master)
        master = rules.read_master(self.master)
        self.assertEqual(master["9001"], ("", "Medicine", ""))
        self.assertEqual(master["1"], ("Drug", "Medicine", "Oral"))
        self.assertEqual(lines, ["new item 9001 takes its GoFrugal category Medicine"])
        self.assertEqual(items.adopt(self.folder, self.master), [])

    def test_a_category_new_to_the_master_is_kept_as_gofrugal_has_it(self):
        self.sell(["Sanchu Coimbatore", "B1", "9001"])
        self.fetch(report(["9001", "Lead", "ACCESSORIES"]))
        items.adopt(self.folder, self.master)
        self.assertEqual(rules.read_master(self.master)["9001"][1], "ACCESSORIES")

    def test_known_items_and_other_outlets_do_not_open_the_report(self):
        self.sell(["Sanchu Madurai", "B1", "1"], ["Another shop", "B2", "9001"])
        self.fetch(report()).assert_not_called()
        self.assertEqual(items.adopt(self.folder, self.master), [])

    def test_blank_conflicting_and_absent_categories_stay_unmapped(self):
        self.sell(*(["Sanchu Madurai", "B1", code] for code in ("9001", "9002", "9003")))
        self.fetch(report([9001.0, "A", ""], [9002.0, "B", "FEED"], [9002.0, "B", "SNACKS"]))
        lines = items.adopt(self.folder, self.master)
        self.assertEqual(lines, ["new items without a usable GoFrugal category: 9001, 9002, 9003"])
        self.assertFalse({"9001", "9002", "9003"} & set(rules.read_master(self.master)))

    def test_a_failed_report_does_not_stop_the_sales_export(self):
        self.sell(["Sanchu Madurai", "B1", "9001"])
        self.fetch(report(), side_effect=RuntimeError("private page text"))
        self.assertEqual(items.adopt(self.folder, self.master),
                         ["new items without a usable GoFrugal category: 9001"])

    def test_an_unreadable_sales_file_is_ignored(self):
        self.sales.write_text("nothing here\n")
        self.fetch(report())
        self.assertEqual(items.adopt(self.folder, self.master), [])


if __name__ == "__main__":
    unittest.main()
