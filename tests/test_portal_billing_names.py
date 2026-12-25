"""Doctor labels on linked retail billing. All names and amounts are made up."""
import unittest
from datetime import date
from decimal import Decimal

from daily_review_retail import doctor_alias
from sales_mis_portal import billing_rows

DAY = date(2026, 11, 5)


def vet(name, raw=None, role="Doctor"):
    return {"source": "Vetbuddy", "role": role, "doctor": name, "raw_doctor": raw or name, "date": DAY}


def sale(bill, amount):
    return {"source": "GoFrugal", "date": DAY, "bill": bill, "revenue": Decimal(amount), "qty": Decimal(1)}


def billing(rows, bills, roles=None, unit="Coimbatore"):
    reference = {(DAY, bill): [(alias, Decimal(amount), Decimal(1))] for bill, alias, amount in bills}
    sales = [sale(bill, amount) for bill, _, amount in bills]
    total = sum((row["revenue"] for row in sales), Decimal(0))
    finance = {"daily": [[str(DAY), unit, str(total), "0"]]}
    result = billing_rows(rows + sales, reference, roles or {}, unit, DAY, DAY, finance)
    return {label: (count, Decimal(value)) for _, _, label, count, value in result}


class BillingNames(unittest.TestCase):
    def test_vetbuddy_names_cover_doctors_missing_from_the_master(self):
        result = billing([vet("Dr Test One P00901")], [("1", "testone", "100"), ("2", "testone", "50")])
        self.assertEqual(result, {"Dr Test One P00901": (2, Decimal(150))})

    def test_raw_name_is_also_an_alias(self):
        result = billing([vet("Dr Test One P00901", "DR. T ONE")], [("1", "tone", "100")])
        self.assertEqual(result, {"Dr Test One P00901": (1, Decimal(100))})

    def test_master_name_wins(self):
        roles = {"Dr Test One": ("Dr Test One (master)", "Doctor")}
        result = billing([vet("Dr Test One P00901")], [("1", "testone", "100")], roles)
        self.assertEqual(result, {"Dr Test One (master)": (1, Decimal(100))})

    def test_shared_unknown_and_non_doctor_names_stay_unmapped(self):
        rows = [vet("Dr Test One P00901"), vet("Dr Test One P00902"), vet("Test Groomer P00903", role="Groomer")]
        result = billing(rows, [("1", "testone", "100"), ("2", "someoneelse", "20"), ("3", "testgroomer", "5")])
        self.assertEqual(result, {"Unmapped doctor": (3, Decimal(125))})

    def test_walk_in_and_unassigned_are_unchanged(self):
        result = billing([vet("Dr Test One P00901")], [("1", "walkin", "10"), ("2", "", "5")])
        self.assertEqual(result, {"Walk-in": (1, Decimal(10)), "Unassigned": (1, Decimal(5))})

    def test_mapped_spellings_apply_to_their_own_unit_only(self):
        bills = [("1", doctor_alias("DR .UNNIMAYA P00185"), "100"), ("2", doctor_alias("Dr Akhil P00092"), "20")]
        self.assertEqual(billing([], bills), {"Dr Unnimaya T P P00185": (1, Decimal(100)),
                                              "Dr Akhil P00092": (1, Decimal(20))})
        self.assertEqual(billing([], bills, unit="Madurai"), {"Unmapped doctor": (2, Decimal(120))})

    def test_mapped_spelling_wins_over_an_unassigned_master_entry(self):
        roles = {"JAI ANUSHIYA P00194": ("Unassigned", "Doctor")}
        bills = [("1", doctor_alias("JAI ANUSHIYA P00194"), "100")]
        self.assertEqual(billing([], bills, roles, "Madurai"), {"Dr Jaianusiya S P00194": (1, Decimal(100))})


if __name__ == "__main__":
    unittest.main()
