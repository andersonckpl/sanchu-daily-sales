"""Medicines per doctor. All names, items and amounts are made up."""
import unittest
from datetime import date
from decimal import Decimal

from sales_mis_portal import doctor_product_rows

DAY = date(2026, 12, 5)


def vet(name):
    return {"source": "Vetbuddy", "role": "Doctor", "doctor": name, "raw_doctor": name, "date": DAY}


def line(bill, item, qty, amount, **extra):
    return {"source": "GoFrugal", "date": DAY, "bill": bill, "item": item,
            "qty": Decimal(qty), "revenue": Decimal(amount), **extra}


def finance(*products, groups=None):
    groups = groups or {}
    stamp = str(DAY)
    return {"cost_lines": [[stamp, "Madurai", "Product", groups.get(code, "MEDICINE"), code, "ITEM " + code, "1"]
                           for code, _, _ in products],
            "product_sales": [[stamp, "Madurai", code, "ITEM " + code, qty, value] for code, qty, value in products]}


def run(lines, reference, source):
    rows = [vet("Dr Test One P00901"), vet("Dr Test Two P00902"), *lines]
    return doctor_product_rows(rows, reference, {}, "Madurai", DAY, DAY, source)


class DoctorProducts(unittest.TestCase):
    def test_medicine_is_credited_to_the_bill_doctor(self):
        lines = [line("1", "10", "1", "1900"), line("1", "20", "2", "50"), line("2", "10", "2", "3800")]
        reference = {(DAY, "1"): [("testone", Decimal(1950), Decimal(3))],
                     (DAY, "2"): [("testtwo", Decimal(3800), Decimal(2))]}
        result = run(lines, reference, finance(("10", "3", "5700"), ("20", "2", "50"), groups={"20": "SNACKS"}))
        self.assertEqual(result, [
            [str(DAY), "Madurai", "Dr Test One P00901", "10", "ITEM 10", "1", "1900"],
            [str(DAY), "Madurai", "Dr Test Two P00902", "10", "ITEM 10", "2", "3800"]])

    def test_bills_that_do_not_agree_are_not_credited(self):
        lines = [line("1", "10", "1", "1900"), line("2", "10", "1", "1900"), line("3", "10", "1", "1900")]
        reference = {(DAY, "1"): [("testone", Decimal(1800), Decimal(1))],
                     (DAY, "2"): [("testone", Decimal(900), Decimal(1)), ("testtwo", Decimal(1000), Decimal(0))]}
        labels = {row[2] for row in run(lines, reference, finance(("10", "3", "5700")))}
        self.assertEqual(labels, {"Unreconciled", "Mixed doctors"})

    def test_list_is_held_when_a_medicine_sale_is_missing(self):
        reference = {(DAY, "1"): [("testone", Decimal(1900), Decimal(1))]}
        self.assertEqual(run([line("1", "10", "1", "1900")], reference, finance(("10", "2", "3800"))), [])
        self.assertEqual(run([], {}, finance(("10", "2", "3800"))), [])

    def test_vow_lines_and_adjustments_are_ignored(self):
        lines = [line("1", "10", "1", "1900"), line("2", "10", "1", "1900", vow_violation=True),
                 line("3", "10", "1", "500", manual_adjustment=True)]
        reference = {(DAY, "1"): [("walkin", Decimal(1900), Decimal(1))]}
        result = run(lines, reference, finance(("10", "1", "1900")))
        self.assertEqual([row[2:] for row in result], [["Walk-in", "10", "ITEM 10", "1", "1900"]])


if __name__ == "__main__":
    unittest.main()
