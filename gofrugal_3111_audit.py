"""Private one-day comparison of the two GoFrugal sales reports."""
from collections import defaultdict
from datetime import date
from decimal import Decimal
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from playwright.sync_api import sync_playwright

import closing_stock_download as stock
from closing_stock_validation import code_text, columns, field_date, number, read_report
import gofrugal_download as gf
from cloud_credentials import browser_options
from cloud_master_config import decrypt_bundle
from daily_sales_rules import roles_file
from sales_mis_archive import report_has_rows


DAY = date(2026, 12, 14)
OUTLETS = {"sanchu madurai", "sanchu coimbatore"}
COMMON = ("Outlet Name", "Bill No", "Bill Dt.", "Item Code", "Sold Qty")


def normalize(value):
    return " ".join(str(value).strip().casefold().split())


def person_key(value):
    text = re.sub(r'^dr(?:[. ]+|$)', '', normalize(value))
    return re.sub(r'[^a-z0-9]', '', text)


def summarize(report, report_id):
    is_doctor_report = report_id == "3111"
    amount = "Item Amt BeforeTax" if is_doctor_report else "Item Amt BeforeGST"
    if is_doctor_report:
        print("3111 doctor-related export fields: " + json.dumps(
            [field for field in sorted(report[2]) if "doctor" in field or "salesman" in field]), flush=True)
        if "doctorname" not in report[2]:
            raise ValueError("Doctor Name is missing from the exported view.")
    fields = (*COMMON, amount, "Doctor Name") if is_doctor_report else (*COMMON, amount)
    pos = columns(report, fields)
    period = rf"\bfrom\s+{DAY:%d-%m-%Y}\s+(?:to\s+)?{DAY:%d-%m-%Y}\b"
    if "all shop name" not in normalize(report[1]) or not re.search(period, report[1], re.I):
        raise ValueError("Outlet scope or date could not be verified.")
    bills = {outlet: defaultdict(Decimal) for outlet in OUTLETS}
    items = {outlet: defaultdict(lambda: [Decimal(0), Decimal(0)]) for outlet in OUTLETS}
    attributions = {outlet: defaultdict(set) for outlet in OUTLETS}
    blank_attributions = {outlet: set() for outlet in OUTLETS}
    row_counts = {outlet: 0 for outlet in OUTLETS}
    for row in report[3]:
        unit = normalize(row[pos["Outlet Name"]])
        if unit not in OUTLETS:
            continue
        day = field_date(row[pos["Bill Dt."]], report[4])
        bill = code_text(row[pos["Bill No"]]).strip().casefold()
        item = code_text(row[pos["Item Code"]]).strip().casefold()
        if day != DAY or not bill or not item:
            raise ValueError("An item has an invalid bill, item code or date.")
        value = number(row[pos[amount]], amount)
        quantity = number(row[pos["Sold Qty"]], "Sold Qty", blank_zero=True)
        bills[unit][bill] += value
        items[unit][bill, item][0] += value
        items[unit][bill, item][1] += quantity
        row_counts[unit] += 1
        if is_doctor_report:
            name = normalize(row[pos["Doctor Name"]])
            if name and name not in {"-", "0", "na", "n/a", "none", "null", "nil", "not available", "unassigned"}:
                attributions[unit][bill].add(name)
            else:
                blank_attributions[unit].add(bill)
    return bills, items, attributions, blank_attributions, row_counts


def amount_str(amount):
    return format(amount, ".2f")


def compare(sales, doctors, role_index):
    result = {}
    for unit in sorted(OUTLETS):
        sb, db = sales[0][unit], doctors[0][unit]
        si, di = sales[1][unit], doctors[1][unit]
        names, blank = doctors[2][unit], doctors[3][unit]
        shared = sb.keys() & db.keys()
        agreeing = {key for key in shared if abs(sb[key] - db[key]) <= Decimal("0.01")}
        item_keys = si.keys() & di.keys()
        item_agreement = {key for key in item_keys if abs(si[key][0] - di[key][0]) <= Decimal("0.01")
                          and si[key][1] == di[key][1]}
        single = {key for key in agreeing if len(names[key]) == 1 and key not in blank}
        multiple = {key for key in agreeing if len(names[key]) > 1}
        labelled = [name for key in single for name in names[key]]
        groups = defaultdict(list)
        for bill in single:
            name, = names[bill]
            roles = role_index.get(person_key(name), set())
            status = ('verified_doctor' if roles == {'doctor'}
                      else 'known_non_doctor' if roles and 'doctor' not in roles
                      else 'ambiguous_or_unmatched')
            groups[status].append(bill)
        result[unit] = {
            "3123_rows": sales[4][unit], "3111_rows": doctors[4][unit],
            "3123_bills": len(sb), "3111_bills": len(db),
            "3123_before_gst": amount_str(sum(sb.values())), "3111_before_tax": amount_str(sum(db.values())),
            "matched_bills": len(shared), "matched_bill_values": len(agreeing),
            "3123_only_bills": len(sb.keys() - db.keys()), "3111_only_bills": len(db.keys() - sb.keys()),
            "3123_only_amount": amount_str(sum(sb[key] for key in sb.keys() - db.keys())),
            "3111_only_amount": amount_str(sum(db[key] for key in db.keys() - sb.keys())),
            "3123_bill_item_keys": len(si), "3111_bill_item_keys": len(di),
            "matching_item_value_and_qty": len(item_agreement),
            "single_doctor_field_bills": len(single), "multiple_doctor_field_values_bills": len(multiple),
            "other_or_missing_doctor_field_bills": len(agreeing - single - multiple),
            "single_doctor_field_bill_amount": amount_str(sum(sb[key] for key in single)),
            "unique_doctor_field_labels": len(set(labelled)),
            "doctor_master_coverage": {status: {"bills": len(groups[status]),
                                                 "before_gst": amount_str(sum(sb[bill] for bill in groups[status]))}
                                       for status in ("verified_doctor", "known_non_doctor", "ambiguous_or_unmatched")},
            "single_doctor_field_bills_with_dr_prefix": sum(bool(re.match(r"^dr(?:[. ]|$)", name)) for name in labelled),
        }
    return result


def main():
    stage = "opening GoFrugal"
    try:
        with TemporaryDirectory(prefix="gofrugal-report-reconciliation-") as folder:
            stage = "reading the private doctor master"
            root = Path(folder)
            decrypt_bundle(Path(__file__).with_name("encrypted") / "cloud-masters.fernet",
                           os.environ["SANCHU_CLOUD_MASTER_KEY"], root)
            role_index = defaultdict(set)
            for source, (display, role) in roles_file(root / "Masters" / "doctor_master.csv").items():
                for label in (source, display):
                    if key := person_key(label):
                        role_index[key].add(normalize(role))
            stage = "opening GoFrugal"
            with sync_playwright() as browser:
                context = browser.chromium.launch_persistent_context(
                    str(Path(folder) / "chrome-profile"), channel="chrome", headless=True,
                    accept_downloads=True, **browser_options())
                try:
                    tab = context.new_page()
                    reports = {}
                    for report_id in ("3111", "3123"):
                        stage = f"opening report {report_id}"
                        print(stage, flush=True)
                        frame = stock.open_report(gf, context, tab, report_id)
                        stage = f"setting report {report_id} filters"
                        stock.select_all_shops(gf, frame, report_id)
                        gf.date_range(frame, DAY, DAY)
                        stage = f"loading report {report_id}"
                        if not report_has_rows(gf, frame, gf.ExportBudget(180)):
                            raise ValueError("An export has no rows.")
                        stage = f"exporting report {report_id}"
                        target = Path(folder) / f"{report_id}_source.xls"
                        stock.export(gf, frame, target, gf.ExportBudget(240))
                        stage = f"validating report {report_id}"
                        report = read_report(target.name, target.read_bytes())
                        reports[report_id] = summarize(report, report_id)
                        print(f"report {report_id} aggregate row counts: " +
                              json.dumps(reports[report_id][4], sort_keys=True), flush=True)
                finally:
                    context.close()
            stage = "reconciling the exports"
            print("GOFRUGAL_3111_AUDIT " + json.dumps({"date": str(DAY), "units": compare(reports["3123"], reports["3111"], role_index)}),
                  flush=True)
    except Exception as error:
        print(f"Audit stopped while {stage} ({type(error).__name__}).", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
