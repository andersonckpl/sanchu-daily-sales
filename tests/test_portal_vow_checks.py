"""Untagged retail bills by VOW doctors. Bills and amounts are made up."""
import unittest
from datetime import date, timedelta
from decimal import Decimal

from daily_review_retail import doctor_alias
from portal_feed import validate_public_aggregate
from sales_mis_portal import vow_untagged_rows

DAY = date(2026, 12, 5)
NEXT = DAY + timedelta(days=1)
GOFRUGAL = "DR .UNNIMAYA P00185"
NAME = "Dr Unnimaya T P P00185"


def visit(doctor="DR UNNIMAYA T P", day=DAY, category="Clinical", **extra):
    return {"source": "Vetbuddy", "role": "Doctor", "doctor": doctor, "raw_doctor": doctor,
            "category": category, "date": day, "revenue": Decimal(0), **extra}


def check(*bills, visits=(), unit="Coimbatore"):
    lines, reference = [], {}
    for number, (day, doctor, amount, extra) in enumerate(bills):
        bill = str(number)
        lines.append({"source": "GoFrugal", "date": day, "bill": bill, "qty": Decimal(1),
                      "revenue": Decimal(amount), **extra})
        reference[day, bill] = [(doctor_alias(doctor), Decimal(amount), Decimal(1))]
    return vow_untagged_rows([*visits, *lines], reference, unit, DAY, NEXT)


class VowChecks(unittest.TestCase):
    def test_untagged_bills_without_a_visit_are_flagged_by_day(self):
        result = check((DAY, GOFRUGAL, "100", {}), (DAY, GOFRUGAL, "50", {}), (NEXT, GOFRUGAL, "7", {}))
        self.assertEqual(result, [[str(DAY), "Coimbatore", "vow_untagged", NAME, 2, "150"], [str(NEXT), "Coimbatore", "vow_untagged", NAME, 1, "7"]])

    def test_a_visit_clears_only_that_day_even_at_zero_value(self):
        result = check((DAY, GOFRUGAL, "100", {}), (NEXT, GOFRUGAL, "7", {}), visits=[visit()])
        self.assertEqual(result, [[str(NEXT), "Coimbatore", "vow_untagged", NAME, 1, "7"]])

    def test_only_a_clinical_visit_by_that_doctor_clears_the_day(self):
        visits = [visit("Dr Test One P00901"), visit(category="Boarding"), visit(vow_violation=True)]
        self.assertEqual(len(check((DAY, GOFRUGAL, "100", {}), visits=visits)), 1)

    def test_tagged_adjusted_and_other_doctors_bills_are_not_flagged(self):
        self.assertEqual(check((DAY, GOFRUGAL, "100", {"vow_violation": True}),
                               (DAY, GOFRUGAL, "100", {"manual_adjustment": True}),
                               (DAY, "Dr Test One P00901", "100", {}), (DAY, "", "5", {})), [])

    def test_doctor_code_and_madurai_spelling(self):
        bill = (DAY, "JAI ANUSHIYA P00194", "100", {})
        self.assertEqual(check(bill, unit="Madurai"), [[str(DAY), "Madurai", "vow_untagged", "Dr Jaianusiya S P00194", 1, "100"]])
        self.assertEqual(check(bill, unit="Madurai", visits=[visit("Dr Jaianusiya S P00194")]), [])
        self.assertEqual(check(bill), [])

    def test_public_feed_accepts_the_field(self):
        data = {"units": ["Madurai", "Coimbatore"], "window": [str(DAY), str(DAY)], "coverage": [str(DAY)],
                "highlight_rules": ["vow_untagged"],
                "highlights": [[str(DAY), "Coimbatore", "vow_untagged", NAME, 1, "100"]]}
        validate_public_aggregate(data, "portal-mtd-data")


if __name__ == "__main__":
    unittest.main()
