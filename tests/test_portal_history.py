"""Closed-month portal history. No network, no publishing and no messages."""
import os
from copy import deepcopy
from datetime import date, timedelta
from io import StringIO
from contextlib import redirect_stdout
from unittest import TestCase
from unittest.mock import patch

import portal_aggregate_refresh as refresh
import portal_feed as feed

UNITS = ("Madurai", "Coimbatore")


def month(first, last):
    """Small synthetic month. The amounts are fixtures, not business figures."""
    days = [str(first + timedelta(days=i)) for i in range((last - first).days + 1)]
    pairs = [(day, unit) for day in days for unit in UNITS]
    n = len(days)
    legacy = {"Madurai": 40 if first == date(2026, 11, 1) else 0, "Coimbatore": 0}
    billing = [[d, u, "Walk-in", 1, "50"] for d, u in pairs]
    daily = [[d, u, "50", "0"] for d, u in pairs]
    if legacy["Madurai"]:
        billing.append(["2026-11-02", "Madurai", "VOW adjustment", 0, "-40"])
        next(r for r in daily if r[:2] == ["2026-11-02", "Madurai"])[2] = "10"
    units = {u: {"sales_before_gst": str(50*n-legacy[u]), "returns_wot": "0",
                 "net_retail_before_gst": str(50*n-legacy[u]), "product_cost_wot_as_exported": str(30*n),
                 "consultation_cogs": str(5*n), "vow_violation_bills": 1, "review": {}} for u in UNITS}
    empty = {k: [] for k in ("traffic", "missing_visits", "doctors", "services", "grooming", "vow_reviews",
                             "departments", "bands", "conversions", "groom_sales", "okr_events", "reports")}
    return {**empty, "version": 3, "window": [days[0], days[-1]], "coverage": days, "units": list(UNITS),
            "targets": {}, "doctor_sources": {}, "wastage": [], "billing": billing,
            "vet_finance": [[d, u, "110", "10"] for d, u in pairs],
            "items": [[d, u, "Clinical", "Consultation", "100", "1"] for d, u in pairs],
            "categories": [[d, u, "Clinical", "100"] for d, u in pairs],
            "unit_abv": [[d, u, "100", 2] for d, u in pairs],
            "finance": {"from": days[0], "to": days[-1], "includes_costs": True, "units": units, "daily": daily,
                        "product_costs": [], "product_coverage": [[d, u] for d, u in pairs],
                        "product_sales": [[d, u, "1", "Item", "1", "50"] for d, u in pairs],
                        "cost_lines": [[d, u, k, "FEED", "1", "Item", v] for d, u in pairs
                                       for k, v in (("Product", "30"), ("Clinical", "5"))]}}


NOVEMBER = (date(2026, 11, 1), date(2026, 11, 30))


class ClosedMonthTests(TestCase):
    def run_history(self, selected, *, test_only, data=None, today=date(2026, 12, 24)):
        calls = []
        def build(first, last):
            calls.append((first, last))
            return month(first, last) if data is None else data
        with patch.dict(os.environ, {"HISTORY_MONTH": selected}), patch.object(refresh, "TEST", test_only), \
             patch.object(refresh, "guard"), patch.object(refresh, "build_finance", side_effect=build), \
             patch.object(feed, "publish") as publish, \
             patch.object(feed, "api", side_effect=AssertionError("Network is not allowed")), \
             redirect_stdout(StringIO()) as log:
            refresh.history(today - timedelta(days=1))
        return calls, publish, log.getvalue()

    def test_november_builds_the_whole_month_for_the_branch_the_portal_reads(self):
        calls, publish, _ = self.run_history("2026-11", test_only=False)
        self.assertEqual(calls, [NOVEMBER])
        self.assertEqual(publish.call_args.args[1], "portal-history-2026-11")

    def test_dry_run_reports_totals_without_publishing(self):
        _, publish, log = self.run_history("2026-11", test_only=True)
        publish.assert_not_called()
        self.assertIn("Reconciled 2026-11 Madurai", log)
        self.assertIn("Dry run verified through 2026-11-30 portal-history-2026-11", log)

    def test_april_to_october_keep_their_archive_branches(self):
        for number in range(4, 11):
            self.assertEqual(refresh.history_branch(f"2026-{number:02}"), f"portal-archive-2026-{number:02}")
        _, publish, _ = self.run_history("2026-10", test_only=False)
        self.assertEqual(publish.call_args.args[1], "portal-archive-2026-10")

    def test_other_months_are_refused(self):
        for value in ("", "2026-03", "2026-12", "2025-11", "2026-11-01", "november"):
            with self.subTest(value), self.assertRaises(ValueError):
                self.run_history(value, test_only=True)

    def test_november_is_refused_until_it_has_closed(self):
        with self.assertRaisesRegex(ValueError, "not closed"):
            self.run_history("2026-11", test_only=True, today=date(2026, 12, 1))

    def test_each_reconciliation_gap_stops_publication(self):
        changes = {
            "hospital items": lambda d: d["items"].pop(),
            "hospital categories": lambda d: d["categories"].pop(),
            "retail sales": lambda d: d["finance"]["daily"][5].__setitem__(2, "49"),
            "retail returns": lambda d: d["finance"]["daily"][5].__setitem__(3, "1"),
            "retail billing": lambda d: d["billing"].clear(),
            "product sales": lambda d: d["finance"]["product_sales"].pop(),
            "product cost": lambda d: d["finance"]["cost_lines"].pop(0),
            "clinical cost": lambda d: d["finance"]["cost_lines"].pop(),
        }
        for name, change in changes.items():
            data = month(*NOVEMBER)
            change(data)
            with self.subTest(name), self.assertRaisesRegex(ValueError, name + " do not reconcile"):
                self.run_history("2026-11", test_only=False, data=data)

    def test_legacy_vow_adjustment_is_the_only_allowed_product_difference(self):
        data = month(*NOVEMBER)
        refresh.closed_month_totals(data)
        data["billing"] = [r for r in data["billing"] if r[2] != "VOW adjustment"]
        with self.assertRaisesRegex(ValueError, "Madurai retail billing"):
            refresh.closed_month_totals(data)


class HistoryPrivacyAndCoverageTests(TestCase):
    branch = "portal-history-2026-11"

    def test_complete_month_is_accepted(self):
        feed.validate_public_aggregate(month(*NOVEMBER), self.branch)

    def test_partial_or_mislabelled_months_are_refused(self):
        partial = month(date(2026, 11, 1), date(2026, 11, 29))
        missing_abv = month(*NOVEMBER)
        missing_abv["unit_abv"][3][3] = None
        no_costs = month(*NOVEMBER)
        no_costs["finance"]["includes_costs"] = False
        october = month(date(2026, 10, 1), date(2026, 10, 31))
        for data in (partial, missing_abv, no_costs, october):
            with self.assertRaises(ValueError):
                feed.validate_public_aggregate(data, self.branch)

    def test_reports_and_identifiers_are_refused(self):
        good = month(*NOVEMBER)
        for change in ({"reports": [{"id": "x"}]}, {"customers": []},
                       {"doctors": [["2026-11-01", "Madurai", "9" * 10, "1", 1]]}):
            with self.assertRaises(ValueError):
                feed.validate_public_aggregate({**deepcopy(good), **change}, self.branch)
