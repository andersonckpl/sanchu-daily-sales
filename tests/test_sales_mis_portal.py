import json
import os
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from cryptography.fernet import Fernet

from sales_mis_archive import index_cipher
from sales_mis_portal import aggregate, render, snapshot


class PortalAITests(TestCase):
    def test_only_question_and_filters_are_transmitted(self):
        from io import BytesIO
        from unittest.mock import MagicMock

        from portal_ai import interpret

        plan = {"intent": "doctor-leaders", "unit": "Madurai", "from": "2026-12-03", "to": "2026-12-03", "carry": True}
        api_result = {"status": "completed", "output": [
            {"type": "message", "content": [{"type": "output_text", "text": json.dumps(plan)}]},
        ]}
        request = MagicMock()
        request.open.return_value.__enter__.return_value = BytesIO(json.dumps(api_result).encode())
        with patch("portal_ai.build_opener", return_value=request):
            result = interpret({"question": "Best doctor then?", "latest": "2026-12-15",
                                "context": {"unit": "Madurai", "private_total": 999, "intent": "net-sales"},
                                "report": "private workbook"}, "local-test-key")
        self.assertEqual(result, plan)
        payload = json.loads(request.open.call_args.args[0].data)
        self.assertFalse(payload["store"])
        self.assertNotIn("private", payload["input"])


class SalesMISPortalTests(TestCase):
    def test_coimbatore_retail_parser_receives_indexable_rows(self):
        from sales_mis_portal import coimbatore_sources

        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "Sales.csv"
            source.write_text("Report,3123\nOutlet Name,Bill No\n", encoding="utf-8")
            with patch("coimbatore_sales_pilot.enrich_scorecard_records"), \
                 patch("coimbatore_sales_pilot.retail_groups", side_effect=lambda rows: rows[:1] and {}) as parse:
                records, _ = coimbatore_sources([], source, root)
            self.assertEqual(records, [])
            self.assertEqual(parse.call_args.args[0][0], ["Report", "3123"])

    def test_snapshot_aggregates_vetbuddy_and_omits_all_record_identifiers(self):
        first, last = date(2026, 12, 1), date(2026, 12, 3)
        with TemporaryDirectory() as tmp, patch.dict(
            os.environ, {"SANCHU_CLOUD_MASTER_KEY": Fernet.generate_key().decode()}
        ):
            root = Path(tmp)
            interval = root / "2026/12/2026-12-01_2026-12-01.fernet"
            interval.parent.mkdir(parents=True)
            interval.with_suffix(".vet.age").write_bytes(b"Encrypted export placeholder")
            rows = {"doctor_days": [["2026-12-01", "Madurai", "Dr Sample", 100, 1]],
                    "service_lines": [
                        ["2026-12-01", "Madurai", "Dr Sample", "Doctor", "Consultation", "Clinical",
                         "", 2, 120, 20, False, "invoice-id", "pet-id", True],
                        ["2026-12-01", "Madurai", "Dr Sample", "Doctor", "Consultation", "Clinical",
                         "", 1, 500, 0, True, "vow-invoice", "pet-id", True],
                    ]}
            interval.write_bytes(index_cipher().encrypt(json.dumps(rows).encode()))
            data = snapshot(root, first, last)
            self.assertEqual(data["coverage"], ["2026-12-01"])
            self.assertEqual(data["services"], [["2026-12-01", "Madurai", "Consultation", "100", "2"]])
            self.assertEqual(data["categories"], [["2026-12-01", "Madurai", "Clinical", "100"]])
            self.assertNotIn("invoice-id", json.dumps(data))
            self.assertNotIn("pet-id", json.dumps(data))
            html = root / "portal.html"
            data["doctors"].append(["2026-12-01", "Madurai", "</script><script>probe</script>", "0", 0])
            render(data, html)
            self.assertIn(r"\u003c/script>", html.read_text())
            self.assertNotIn("</script><script>probe", html.read_text())

    def test_vow_reviews_are_counted_by_invoice_and_keep_unexpected_services_in_unit_sales(self):
        day = date(2026, 12, 14)
        data = aggregate([{
            "doctor_days": [],
            "service_lines": [
                [str(day), "Madurai", "", "", name, "Clinical", "", 1, 100, 10, vow, bill]
                for name, vow, bill in [
                    ("Nobivac DHPPI+L+ARV", True, "excluded-invoice"),
                    ("Treatment", True, "excluded-invoice"),
                    ("Nobivac DHPPI+L+ARV", True, "marked-invoice"),
                    ("Mobile Veterinary - 1", True, "marked-invoice"),
                    ("VOW dressing", False, "review-invoice"),
                    ("VOW check", False, "review-invoice"),
                ]
            ],
        }], day, day, {day})
        self.assertEqual(data["categories"], [[str(day), "Madurai", "Clinical", "180"]])
        self.assertEqual(data["vow_reviews"],
                         [[str(day), "Madurai", 1, 1, ["VOW check", "VOW dressing"]]])
        self.assertNotIn("review-invoice", json.dumps(data))

    def test_verified_build_uses_shared_madurai_clinical_rules_for_daily_and_mtd(self):
        from decimal import Decimal
        from unittest.mock import Mock

        from sales_mis_portal import verified_snapshot

        first, last = date(2026, 12, 13), date(2026, 12, 14)
        records = [
            {
                "source": "Vetbuddy", "date": day, "category": category,
                "bill": "private-bill", "name": "Example service", "role": "Doctor",
                "doctor": "Vairavasamy P00158", "patient_id": "private-pet", "qty": 1,
                "sales": sales, "returns": 0,
            }
            for day, category, sales in [
                (first, "Diagnostic", 100), (last, "Clinical", 200), (last, "Vaccination", 500),
            ]
        ]
        index = {"doctor_days": [
            [str(last), "Madurai", "Old doctor index", 999, 1],
            [str(last), "Coimbatore", "CBE Doctor", 80, 1],
        ], "service_lines": []}
        finance = {"from": str(first), "to": str(last), "units": {
            "Madurai": {"sales_before_gst": "30", "net_retail_before_gst": "25"},
        }}
        combined = {("P00158", last, "private-pet"): Decimal("25")}
        vet_files = {f"VetBuddy_{unit}.xls": Path(unit) for unit in ("Madurai", "Coimbatore")}
        with TemporaryDirectory() as tmp, patch.dict(os.environ, {"SANCHU_CLOUD_MASTER_KEY": "test"}), \
             patch("cloud_master_config.decrypt_bundle"), patch("sales_mis_portal.vet_exports", return_value=vet_files), \
             patch("sales_mis_portal.vet_index", return_value=index), \
             patch("sales_mis_finance.vet_vow_phones", return_value={"Madurai": set(), "Coimbatore": set()}), \
             patch("sales_mis_portal.retail_exports", return_value=({"GoFrugal_3123_Sales.csv": Path("sales")}, finance)), \
             patch("sales_mis_portal.coimbatore_sources", return_value=([], {})), \
             patch("coimbatore_daily_reports.prepare_review_sources", return_value=([], {}, ({}, {}, ()))), \
             patch("daily_sales_dashboard.load_sources", return_value=(records, None, None, None, None)), \
             patch("daily_review_retail.prepare_clinical_inputs",
                   Mock(return_value=(records, combined, set(), {}, {}))):
            data = verified_snapshot(Path(tmp), first, last)

        madurai = [row for row in data["doctors"] if row[1] == "Madurai"]
        self.assertEqual(madurai, [
            [str(first), "Madurai", "Dr Vairavasamy K", "100.00", 1],
            [str(last), "Madurai", "Dr Vairavasamy K", "225.00", 1],
        ])
        self.assertEqual(sum(Decimal(row[3]) for row in madurai) / sum(row[4] for row in madurai), Decimal("162.50"))
        self.assertIn([str(last), "Madurai", "225.00", 1], data["unit_abv"])
        self.assertIn([str(last), "Madurai", "Dr Vairavasamy K", "Without diagnostics", "225", 1],
                      data["departments"])
        self.assertEqual(sum(data["bands"][-1][3:]), 1)
        self.assertFalse(data["finance"]["includes_costs"])
        self.assertNotIn("private-", json.dumps(data))



class PortalRefreshTests(TestCase):
    def test_refresh_windows(self):
        from sales_mis_portal import close_range, periods
        self.assertEqual(close_range(date(2027, 4, 1)), (date(2026, 4, 1), date(2027, 3, 31)))
        self.assertEqual(close_range(date(2027, 1, 1)), (date(2026, 4, 1), date(2026, 12, 31)))
        self.assertEqual(list(periods(date(2026, 12, 1), date(2026, 12, 31))), [
            (date(2026, 12, 1), date(2026, 12, 28)), (date(2026, 12, 29), date(2026, 12, 31))])

    def test_replacement_and_overlap(self):
        from sales_mis_portal import combine_snapshots, UNITS
        def part(day, amount):
            p = dict(window=[day, day], coverage=[day], targets={}, finance={
                "from": day, "to": day, "includes_costs": True, "daily": [], "product_costs": [],
                "units": {u: {"sales_before_gst": str(amount), "review": {}} for u in UNITS}})
            for key in "traffic missing_visits items doctors services categories vet_finance grooming vow_reviews unit_abv departments bands conversions groom_sales".split():
                p[key] = []
            return p
        old = part("2026-12-01", 100)
        revised = part("2026-12-01", 75)
        fresh = combine_snapshots([revised, part("2026-12-02", 10)])
        self.assertEqual(fresh["finance"]["units"]["Madurai"]["sales_before_gst"], "85")
        with self.assertRaises(ValueError):
            combine_snapshots([old, revised])

    def test_only_current_month_replaced(self):
        from io import BytesIO
        from zipfile import ZipFile
        from sales_mis_portal import attach_close, UNITS, days
        def make(start, end, amount):
            snapshot = dict(window=[str(start), str(end)], units=list(UNITS), targets={},
                            coverage=[str(day) for day in days(start, end)],
                            finance={"from": str(start), "to": str(end), "includes_costs": True,
                                     "daily": [[str(start), "Madurai", amount, 0]], "product_costs": [],
                                     "units": {u: {"sales_before_gst": str(amount)} for u in UNITS}})
            for key in "traffic missing_visits items doctors services categories vet_finance grooming vow_reviews unit_abv departments bands conversions groom_sales".split():
                snapshot[key] = []
            return snapshot
        current = make(date(2026, 5, 1), date(2026, 5, 5), 80)
        old = make(date(2026, 4, 1), date(2026, 4, 30), 500)
        buf = BytesIO()
        with ZipFile(buf, "w") as z:
            z.writestr("Sales-MIS-Portal.html", '<script id="portal-data">'+json.dumps(old)+'</script>')
        listing = {"artifacts": [{"name": "Sales-MIS-Fiscal-Close", "id": 1, "expired": False,
                                  "workflow_run": {"head_branch": "main", "head_repository_id": 1,
                                                   "repository_id": 1, "id": 2}}]}
        run = {"event": "schedule", "conclusion": "success", "path": ".github/workflows/sales-mis-portal.yml",
               "created_at": "2026-05-01T08:17:00+00:00"}
        with patch("github_scorecard.request", side_effect=[listing, run, buf.getvalue()]):
            joined = attach_close(current, "test")
        self.assertEqual(joined["window"], ["2026-04-01", "2026-05-05"])
        self.assertEqual([r[2] for r in joined["finance"]["daily"]], [500, 80])
        self.assertEqual(joined["finance"]["units"]["Madurai"]["sales_before_gst"], "80")


class HostedFeedTests(TestCase):
    def test_private_feed_is_month_scoped_and_drops_workbooks(self):
        from portal_feed import feed
        end = "2026-12-01"
        src = dict(version=3, window=["2026-11-30",end], coverage=["2026-11-30",end],
                   units=["Madurai","Coimbatore"], targets={}, doctor_sources={},
                   finance={"from":end,"to":end,"units":{},"includes_costs":True,"daily":[],"cost_lines":[],"product_costs":[]},
                   reports=[dict(id="madurai-runo",workbook="sensitive",sheets=[dict(
                       name="MTD Call Details",complete=True,rows=[["Call ID","Call start (IST)","Call type","Customer"],
                       ["sensitive",end+"T11:33","incoming","sensitive"]])])])
        for k in "traffic missing_visits items doctors services categories vet_finance grooming vow_reviews departments bands conversions groom_sales".split():
            src[k]=[["2026-11-30","sensitive"]]
        src["unit_abv"]=[[end,unit,0,0] for unit in src["units"]]
        value=feed(src,date.fromisoformat(end))
        self.assertNotIn("sensitive",json.dumps(value))
        self.assertEqual(value["reports"][0]["sheets"][0]["rows"][1][1],end+"T11:00")
        with self.assertRaises(ValueError):
            feed(src,date(2026,12,2))

    def test_events_use_pet_days(self):
        from portal_metrics import traffic
        lines = [["2026-12-02","Madurai","","","Test",k,sub,1,10,1,False,"","pet",True]
                 for k,sub in [("Clinical","Night Consultation"),("Clinical","Night Consultation"),
                               ("Saloon","Bath"),("Boarding","IP boarding"),("Vaccination","")]]
        records = traffic([{"service_lines":lines}],"2026-12-02","2026-12-02")["okr_events"]
        self.assertEqual([r[3:] for r in records], [["18",1],["9",1],["0",0],["0",1],["0",1]])


class PortalSourceRetryTests(TestCase):
    def test_timeout_restarts_once_without_retrying_bad_data(self):
        from sales_mis_portal import refresh_with_retry
        args = date(2026,12,1),date(2026,12,21),True
        with patch("time.sleep") as pause, patch("sales_mis_portal.rebuild", side_effect=[TimeoutError(), "ok"]) as run:
            self.assertEqual(refresh_with_retry(*args), "ok")
            pause.assert_called_once_with(60)
            self.assertEqual(run.call_count, 2)
        with patch("sales_mis_portal.rebuild", side_effect=ValueError()) as run:
            with self.assertRaises(ValueError):
                refresh_with_retry(*args)
            run.assert_called_once_with(*args)
