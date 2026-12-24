"""Download, validate and encrypt the two Madurai sales workbooks in Actions."""
import csv
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta
import hashlib
import io
import json
from math import isclose
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from zipfile import ZIP_STORED, ZipFile
from zoneinfo import ZoneInfo

import daily_sales_rules as rules
import gofrugal_item_master
from openpyxl import load_workbook
import service_self_check

from . import sales_core as sales

IST = ZoneInfo("Asia/Kolkata")
REPO = Path(__file__).resolve().parents[1]
MTD = "MTD Analysis.xlsx"
LAST_MONTH = "Last Month Analysis.xlsx"
FILES = (MTD, LAST_MONTH)
DAY = timedelta(days=1)


def periods(today):
    month = today.replace(day=1)
    last_end = month - DAY
    last_start = last_end.replace(day=1)
    earlier_end = last_start - DAY
    earlier_start = earlier_end.replace(day=1)
    closed = (earlier_start, earlier_end, last_start, last_end)
    if today == month:
        return closed, None
    cutoff = today - DAY
    previous_cutoff = min(last_start + timedelta(days=cutoff.day - 1), last_end)
    return closed, (last_start, previous_cutoff, month, cutoff)


def vetbuddy_ranges(start, end):
    while start <= end:
        cutoff = min(end, start + timedelta(days=29))
        yield start, cutoff
        start = cutoff + DAY


def download_month(root, start, end, item_master):
    import gofrugal_download as gf
    import vetbuddy_download as vb

    args = SimpleNamespace(headless=True, login=False, refresh=True,
                           test_relogin=False, diagnose=False,
                           known_items=set(rules.read_master(item_master)))
    for module, name in ((vb, "vetbuddy"), (gf, "gofrugal")):
        module.ROOT = root
        module.PRIVATE = root / f"{name}-profile"
        module.OUT = root / name
        (module.PRIVATE / "chrome-profile").mkdir(parents=True, exist_ok=True, mode=0o700)

    ranges = list(vetbuddy_ranges(start, end))
    print(f"Downloading Madurai sources for {start} through {end}.", flush=True)
    # The existing downloaders can print control metadata and amounts.
    with open(os.devnull, "w") as silent, redirect_stdout(silent), redirect_stderr(silent):
        vb.run(args, ranges)
        gf.run(args, start, end)
    for line in gofrugal_item_master.adopt(gf.OUT, item_master):
        print("Madurai " + line + ".", flush=True)

    manifest = gf.OUT / f"GoFrugal_3123_{start}_to_{end}.json"
    info = json.loads(manifest.read_text(encoding="utf-8"))
    filename = info["file_name"]
    if Path(filename).name != filename:
        raise ValueError("Unexpected GoFrugal filename.")
    retail = gf.OUT / filename
    if hashlib.sha256(retail.read_bytes()).hexdigest() != info["sha256"]:
        raise ValueError("GoFrugal export checksum differs.")
    hospital = [(vb.OUT / f"Vetbuddy_Madurai_{a}_to_{b}.xls", a, b) for a, b in ranges]
    return hospital, retail


def parse_month(hospital, retail, masters, start, end):
    master = rules.read_master(masters / "item_master.csv")
    roles = rules.roles_file(masters / "doctor_master.csv")
    records = []
    flags = []
    retail_vow = []
    names = [retail.name]
    cursor = start
    for index, (path, first, last) in enumerate(hospital):
        if first != cursor:
            raise ValueError("Vetbuddy exports have a gap or overlap.")
        parsed, issues, coverage, excluded = rules.parse(path, retail, master, roles)
        if (coverage["vb_start"], coverage["vb_end"],
                coverage["gf_start"], coverage["gf_end"]) != (first, last, start, end):
            raise ValueError("Source export dates differ from the requested period.")
        for row in parsed:
            if row["source"] == "Vetbuddy":
                row["source_file"] = path.name
                records.append(row)
            elif index == 0:
                row["source_file"] = "Approved Daily Sales adjustment" if row.get("manual_adjustment") else retail.name
                records.append(row)
        if index == 0:
            retail_vow = excluded
        flags.extend(issues)
        names.append(path.name)
        cursor = last + DAY
    if cursor != end + DAY:
        raise ValueError("Vetbuddy exports do not cover the requested end date.")
    return records, [list(item) for item in dict.fromkeys(map(tuple, flags))], names, retail_vow


def build_workbook(target, periods_to_compare, months, masters, reference, mode):
    ps, pe, cs, ce = periods_to_compare
    previous, previous_flags, previous_files, previous_vow = months[ps]
    current, current_flags, current_files, current_vow = months[cs]
    records = [row.copy() for row in previous + current]
    flags = list(dict.fromkeys(map(tuple, previous_flags + current_flags)))
    rules.enrich(records, masters / "service_master.csv", flags)
    service_self_check.resolve(records, flags)
    source_window = dict(vb_start=ps, vb_end=ce, gf_start=ps, gf_end=ce)
    spec = sales.generate(records, flags, source_window,
                          ce, mode, previous_files + current_files, reference,
                          periods=periods_to_compare, retail_vow=previous_vow + current_vow)
    selected = ([row for row in previous if ps <= row["date"] <= pe]
                + [row for row in current if cs <= row["date"] <= ce])
    detail = next(sheet for sheet in spec["sheets"] if sheet["name"] == "Source detail")["blocks"][0]
    if len(detail["rows"]) != len(selected):
        raise ValueError("Source detail failed to reconcile to the selected transaction rows.")
    detail["widths"][len(detail["headers"])] = 60
    detail["headers"].append("Source file")
    for output_row, source in zip(detail["rows"], selected):
        output_row.append(source["source_file"])
    sales.write_excel(spec, target)
    workbook = load_workbook(target, read_only=True)
    try:
        sheet = workbook["Dashboard"]
        expected = (spec["controls"]["previous_revenue"], spec["controls"]["current_revenue"])
        if any(not isclose(cell.value, value, rel_tol=0, abs_tol=0.005)
               for cell, value in zip((sheet["B5"], sheet["C5"]), expected)):
            raise ValueError("Saved dashboard amounts failed validation.")
        if workbook["Source detail"].max_row != len(selected) + 4:
            raise ValueError("Saved transaction detail row count differs.")
    finally:
        workbook.close()


def build_empty_mtd(target, today):
    from openpyxl import Workbook
    from openpyxl.styles import Font

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Dashboard"
    sheet["A1"] = f"Madurai MTD business review | {today:%B %Y}"
    sheet["A1"].font = Font(bold=True, size=15)
    sheet["A2"] = "No completed calendar days in the current month as of this run."
    sheet.append([])
    sheet.append(["Metric", "Previous period", "Current period", "Change", "Change %"])
    sheet.column_dimensions["A"].width = 74
    workbook.save(target)
    workbook.close()


def package(root, today, recipient, destination):
    metadata = {"build_date": today.isoformat(), "files": {}}
    archive_path = root / "workbooks.zip"
    with ZipFile(archive_path, "w", compression=ZIP_STORED) as archive:
        for name in FILES:
            path = root / name
            metadata["files"][name] = hashlib.sha256(path.read_bytes()).hexdigest()
            archive.write(path, name)
        archive.writestr("manifest.json", json.dumps(metadata))
    subprocess.run(["age", "--encrypt", "--recipient", recipient, "--output",
                    str(destination), str(archive_path)], check=True)


def main():
    from cloud_credentials import credentials
    from cloud_master_config import decrypt_bundle

    os.umask(0o077)
    today = datetime.now(IST).date()
    closed, mtd = periods(today)
    recipient = os.environ.get("MADURAI_REPORTS_AGE_RECIPIENT", "")
    validation_only = os.environ.get("MADURAI_REPORTS_VALIDATE_ONLY") == "true"
    if not validation_only and not recipient.startswith("age1"):
        raise ValueError("Set the Mac's age public recipient before publishing.")
    for service in ("VETBUDDY", "GOFRUGAL"):
        credentials(service).clear()
    with TemporaryDirectory(prefix="madurai-workbooks-") as temporary:
        root = Path(temporary)
        decrypt_bundle(REPO / "encrypted/cloud-masters.fernet",
                       os.environ["SANCHU_CLOUD_MASTER_KEY"], root)
        masters = root / "Masters"
        reference = list(csv.DictReader(io.StringIO(
            os.environ.get("MADURAI_REPORTS_PBI_REFERENCE", "").lstrip("\ufeff"))))

        ranges = [(closed[0], closed[1]), (closed[2], closed[3])]
        if mtd:
            ranges.append((mtd[2], mtd[3]))
        months = {}
        for start, end in ranges:
            hospital, retail = download_month(root, start, end, masters / "item_master.csv")
            months[start] = parse_month(hospital, retail, masters, start, end)

        build_workbook(root / LAST_MONTH, closed, months, masters, reference, "last_month")
        if mtd:
            build_workbook(root / MTD, mtd, months, masters, reference, "mtd")
        else:
            build_empty_mtd(root / MTD, today)
        if datetime.now(IST).date() != today:
            raise RuntimeError("India date changed while the reports were building.")
        if not validation_only:
            package(root, today, recipient, Path(os.environ["RUNNER_TEMP"]) / "madurai-sales.age")
    print("Both Madurai sales workbooks validated.", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        # Business rows and website errors can include private source values.
        print(f"Madurai workbook job failed ({type(exc).__name__}).", file=sys.stderr)
        sys.exit(1)
