"""Collect dated exports and an encrypted doctor index for the private MIS."""
import argparse
import csv
import hashlib
import hmac
import json
import os
import re
import shutil
import subprocess
from base64 import urlsafe_b64encode
from collections import defaultdict
from contextlib import redirect_stdout
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile
from zoneinfo import ZoneInfo

from cryptography.fernet import Fernet

IST = ZoneInfo("Asia/Kolkata")
DAY = timedelta(days=1)
UNITS = {"Madurai": "Sanchu Madurai", "Coimbatore": "Sanchu Coimbatore"}


def days(first, last):
    return (first + timedelta(days=i) for i in range((last - first).days + 1))


def plan(last, covered):
    fiscal = date(last.year - (last.month < 4), 4, 1)
    missing = [day for day in days(fiscal, last) if day not in covered and day != last]
    if last not in covered:
        yield last, last
    while missing:
        first = end = missing.pop(0)
        while missing and missing[0] == end + DAY and missing[0].month == first.month and (end-first).days < 27:
            end = missing.pop(0)
        yield first, end


def coverage(archive):
    seen = set()
    for index in archive.glob("*/*/*.fernet"):
        if not index.with_suffix(".vet.age").is_file():
            raise ValueError("Archive interval lacks its encrypted VetBuddy exports.")
        first, last = map(date.fromisoformat, index.stem.split("_"))
        span = set(days(first, last))
        if seen.intersection(span):
            raise ValueError("Archive intervals overlap.")
        seen.update(span)
    return seen


def incomplete_retail(archive):
    return sorted(tuple(map(date.fromisoformat, path.stem.split("_")))
                  for path in archive.glob("*/*/*.fernet") if not path.with_suffix(".retail.age").exists())


def index_cipher():
    master = os.environ["SANCHU_CLOUD_MASTER_KEY"].strip().encode("ascii")
    Fernet(master)  # Validate the existing secret before deriving an independent key.
    return Fernet(urlsafe_b64encode(hmac.digest(master, b"sales-mis-index-v1", "sha256")))


def browser_paths(module, folder):
    module.ROOT = folder
    module.PRIVATE = folder / "profile"
    module.OUT = folder / "exports"
    module.AUTH_SUBMITTED = False
    (module.PRIVATE / "chrome-profile").mkdir(parents=True, mode=0o700)


def vet_exports(root, first, last):
    import vetbuddy_download as vb
    from coimbatore_sales_pilot import CLINIC

    configure = vb.configure
    madurai = vb.CLINIC

    def coimbatore(page, start, end):
        labels = page.locator("select[name=selclinic] option").all_text_contents()
        matches = [label for item in labels if CLINIC.fullmatch(label := " ".join(item.split()))]
        if len(matches) != 1:
            raise ValueError("Coimbatore clinic selection is ambiguous.")
        vb.CLINIC = matches[0]
        configure(page, start, end)

    args = SimpleNamespace(headless=True, login=False, refresh=True, test_relogin=False, diagnose=False)
    locations = {}
    for unit in UNITS:
        browser_paths(vb, root / unit)
        with patch.object(vb, "CLINIC", madurai), patch.object(
            vb, "configure", coimbatore if unit == "Coimbatore" else configure
        ):
            vb.run(args, [(first, last)])
        source = vb.OUT / f"Vetbuddy_Madurai_{first}_to_{last}.xls"
        if not source.is_file():
            raise ValueError("VetBuddy export is missing.")
        locations[f"VetBuddy_{unit}.xls"] = source
    return locations


def selected_rows(rows, column, start=0):
    from daily_sales_rules import canonical

    allowed = {canonical(name) for name in UNITS.values()}
    return [row for row in rows[start:] if len(row) > column and canonical(row[column]) in allowed]


def report_has_rows(gf, frame, budget):
    gf.button(frame, "Apply").click(timeout=budget.milliseconds())
    results = frame.get_by_text(re.compile(r"Total:\s*[\d,]+\s*Record\(s\)", re.I))
    empty = frame.locator(".no-record-label").filter(has_text="No Records Found!")
    while True:
        budget.remaining()
        gf.pump(frame.page.context)
        if empty.is_visible():
            return False
        if any(footer.is_visible() for footer in results.all()):
            return True


def confirm_empty_report(stock, frame, report_id, first, last):
    fields = {
        "3126": ("Outlet Name", "Return Date", "Sold Billdate", "Sold Billno", "Return Value(WOT)"),
        "3218": ("Outlet Name", "Tran Date", "ItemCode", "Reason", "Wastage Value(WOT)"),
    }
    from closing_stock_validation import header

    frame.get_by_role("listitem", name="Filters", exact=True).click(timeout=8000)
    stock.confirm_dates(frame, first, last)
    scope = frame.locator(".sr-filter-column-value:visible").filter(
        has_text=re.compile(r"^\s*:\s*All Shop Name\s*$", re.I))
    scope.wait_for(state="visible", timeout=8000)
    description = f"DATE: from {first:%d-%m-%Y} {last:%d-%m-%Y}; Shop Name: All Shop Name; No Records Found!"
    return f"{report_id}_verified_empty", description, {
        header(label): index for index, label in enumerate(fields[report_id])
    }, [], 0


def retail_exports(root, first, last, *, vet_files=None, include_costs=True, review_returns=None, vow_phones=None, product_costs=None, coimbatore_returns=None):
    import closing_stock_download as stock
    import closing_stock_validation as validation
    import gofrugal_download as gf
    from cloud_credentials import browser_options
    from playwright.sync_api import sync_playwright

    browser_paths(gf, root / "GoFrugal")
    args = SimpleNamespace(headless=True, login=False, refresh=True, test_relogin=False, diagnose=False)
    try:
        gf.run(args, first, last)
    except Exception as exc:
        raise ValueError(f"GoFrugal 3123 export failed ({type(exc).__name__}).") from None
    manifest = json.loads((gf.OUT / f"GoFrugal_3123_{first}_to_{last}.json").read_text())
    filename = manifest["file_name"]
    if Path(filename).name != filename:
        raise ValueError("Unexpected GoFrugal sales filename.")
    sales = gf.OUT / filename
    if hashlib.sha256(sales.read_bytes()).hexdigest() != manifest["sha256"]:
        raise ValueError("GoFrugal sales checksum differs.")
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            with sales.open(encoding=encoding, newline="") as handle:
                rows = list(csv.reader(handle))
            break
        except UnicodeDecodeError:
            continue
    header = next(i for i, row in enumerate(rows[:12]) if "Outlet Name" in row)
    sales_subset = root / "GoFrugal_3123_Sales.csv"
    with sales_subset.open("w", encoding="utf-8-sig", newline="") as handle:
        csv.writer(handle).writerows(rows[:header + 1] + selected_rows(rows, rows[header].index("Outlet Name"), header + 1))

    from sales_mis_finance import is_vow_wastage, reconcile, vet_vow_phones, write_summary

    reports = {}
    files = {sales_subset.name: sales_subset}
    with sync_playwright() as browser:
        context = browser.chromium.launch_persistent_context(
            str(gf.PRIVATE / "chrome-profile"), channel="chrome", headless=False,
            accept_downloads=True, **browser_options()
        )
        try:
            tab = context.new_page()
            report_ids = ("3126", "3218", "13033") if include_costs else ("3126",)
            for report_id in report_ids:
                stage = "opening report"
                target = root / f"{report_id}_source.xls"
                try:
                    gf.AUTH_SUBMITTED = False
                    frame = stock.open_report(gf, context, tab, report_id)
                    has_rows = True
                    if report_id != "13033":
                        stage = "selecting date filters"
                        stock.select_all_shops(gf, frame, report_id)
                        stage = "selecting calendar dates"
                        gf.date_range(frame, first, last)
                        stage = "loading results"
                        has_rows = report_has_rows(gf, frame, gf.ExportBudget(300))
                    if has_rows:
                        stage = "downloading XLS"
                        stock.export(gf, frame, target, gf.ExportBudget(300))
                        stage = "validating export"
                        report = validation.read_report(target.name, target.read_bytes())
                    else:
                        stage = "confirming empty report"
                        report = confirm_empty_report(stock, frame, report_id, first, last)
                except Exception as exc:
                    raise ValueError(f"GoFrugal {report_id} export failed during {stage} ({type(exc).__name__}).") from None
                if report_id != "13033":
                    period = rf"\bfrom\s+{first:%d-%m-%Y}\s+(?:to\s+)?{last:%d-%m-%Y}\b"
                    if "All Shop Name" not in report[1] or not re.search(period, report[1], re.I):
                        raise ValueError(f"GoFrugal {report_id} export failed during period validation (ValueError).")
                reports[report_id] = report
                if report_id == "13033":
                    files[target.name] = target
                    continue
                subset = root / f"GoFrugal_{report_id}_source.csv"
                outlet_column = validation.columns(report, (validation.SHOP,))[validation.SHOP]
                with subset.open("w", encoding="utf-8-sig", newline="") as handle:
                    writer = csv.writer(handle)
                    writer.writerow([report[1], "Outlets retained: Madurai and Coimbatore"])
                    writer.writerow(list(report[2]))
                    rows = selected_rows(report[3], outlet_column)
                    if report_id == "3218":
                        from daily_sales_rules import canonical
                        rows += [row for row in report[3]
                                 if is_vow_wastage(row[outlet_column])
                                 and any(canonical(unit) in canonical(row[outlet_column]) for unit in UNITS)]
                    writer.writerows([row[i] for i in report[2].values()] for row in rows)
                files[subset.name] = subset
        finally:
            context.close()
    if vow_phones is None:
        if vet_files is None:
            try:
                vet_files = vet_exports(root, first, last)
            except Exception as exc:
                raise ValueError(f"VetBuddy export failed ({type(exc).__name__}).") from None
        vow_phones = vet_vow_phones({unit: vet_files[f"VetBuddy_{unit}.xls"] for unit in UNITS}, first, last)
    summary = reconcile(sales_subset, reports["3126"], reports.get("3218"), reports.get("13033"),
                        first, last, vow_phones=vow_phones, include_costs=include_costs, product_costs=product_costs)
    if review_returns is not None or coimbatore_returns is not None:
        from gofrugal_daily_returns import report_rows

        by_outlet = {"sanchu madurai": review_returns, "sanchu coimbatore": coimbatore_returns}
        for row in report_rows(reports["3126"], first, last):
            target = by_outlet.get(row["outlet"])
            if target is not None:
                target.append((date.fromisoformat(row["date"]),
                               date.fromisoformat(row["sold_day"]) if row["sold_day"] else None,
                               row["sold_bill"], Decimal(row["amount"])))
    summary_path = write_summary(root, summary)
    files[summary_path.name] = summary_path
    return files, summary


def grooming_days(records, unit, first, last):
    from daily_review_scorecard import GROOMERS, grooming_identity, summarize

    daily = defaultdict(list)
    roster = {} if unit == "Coimbatore" else None
    for row in records:
        if row["category"] != "Saloon" or row["qty"] <= 0:
            continue
        match = re.fullmatch(r"(\d+)\s*\((\d+)\)", row["raw_client"])
        normalized = {**row, "patient_id": match[2] if match else ""}
        daily[row["date"]].append(normalized)
        if roster is not None and (code := grooming_identity(normalized)):
            roster.setdefault(code, row["doctor"])
    labels = GROOMERS if roster is None else roster
    for day in days(first, last):
        rows = daily[day]
        if any(not row["patient_id"] or not row["bill"] for row in rows):
            continue
        _, _, totals, _, _, _ = summarize(rows, day, day, roster=None if roster is None else ({}, roster, ()))
        yield [day.isoformat(), unit, [[labels[code], visits, converted]
               for code, (visits, converted) in totals.items() if visits]]


def vet_index(files, first, last, roles, *, include_grooming=False):
    import daily_sales_rules as rules

    indexed = {"doctor_days": [], "service_lines": []}
    if include_grooming:
        indexed["grooming_days"] = []
    key = hmac.digest(os.environ["SANCHU_CLOUD_MASTER_KEY"].strip().encode(),
                      b"sales-mis-pseudonyms-v1", "sha256")

    def pseudonym(parts):
        return hmac.digest(key, json.dumps(parts).encode(), "sha256").hex()[:32]

    for unit in UNITS:
        rows = rules.excel_rows(files[f"VetBuddy_{unit}.xls"])
        header = next(i for i, row in enumerate(rows[:12]) if "Invoice #" in row)
        required = {"Date", "Invoice #", "Client ID", "Patient", "Doctor", "Services and Goods",
                    "Qty", "Net Sales", "Net Return", "Plan Category", "Plan SubCategory"}
        if not required.issubset(rows[header]):
            raise ValueError("VetBuddy doctor index fields are missing.")
        records = []
        for i, values in enumerate(rows[header + 1:], header + 2):
            source = dict(zip(rows[header], values))
            serial = source.get("Sr No.", source.get("Sr No"))
            if not re.fullmatch(r"[1-9][0-9]*", rules.text(serial)):
                continue
            if not rules.text(source["Invoice #"]) or not source["Date"]:
                raise ValueError("VetBuddy transaction is missing an invoice or date.")
            day = rules.report_date(source["Date"])
            if not first <= day <= last:
                raise ValueError("VetBuddy date is outside the index interval.")
            name = rules.text(source["Doctor"])
            display, role = roles.get(name, (name, "Doctor" if re.match(r"^Dr\.?\s", name, re.I) else "Staff"))
            sales = rules.amount(source["Net Sales"])
            returns = rules.amount(source["Net Return"])
            records.append({
                "source": "Vetbuddy", "row": i, "date": day, "bill": rules.text(source["Invoice #"]),
                "raw_client": rules.text(source["Client ID"]), "patient": rules.text(source["Patient"]),
                "name": rules.text(source["Services and Goods"]), "visit": rules.amount(source["Qty"]) > 0,
                "qty": rules.amount(source["Qty"]), "subcategory": rules.text(source["Plan SubCategory"]),
                "doctor": display, "raw_doctor": name, "role": role, "sales": sales,
                "returns": returns, "revenue": sales - returns,
                "category": rules.service_group(source["Plan Category"], source["Plan SubCategory"],
                                                source["Services and Goods"]),
            })
        if unit == "Madurai":
            vow = set()
            rules.exclude_vow_invoices(records, [], excluded_bills=vow)
        else:
            vow = {(row["date"], row["bill"]) for row in records if rules.is_vow_service(row["name"])}
        if include_grooming:
            regular = (row for row in records if (row["date"], row["bill"]) not in vow)
            indexed["grooming_days"].extend(grooming_days(regular, unit, first, last))
        groups = defaultdict(list)
        for row in records:
            row["appointment_eligible"] = rules.appointment_rule(row)[0]
            is_vow = (row["date"], row["bill"]) in vow
            if row["role"] == "Doctor" and not is_vow:
                groups[row["date"], row["doctor"]].append(row)
            stamp = row["date"].isoformat()
            pet_day = None
            if row["raw_client"] and row["patient"]:
                pet_day = pseudonym(["pet-day", unit, stamp, rules.canonical(row["raw_client"]),
                                     rules.canonical(row["patient"])])
            indexed["service_lines"].append([
                stamp, unit, row["doctor"], row["role"], row["name"], row["category"], row["subcategory"],
                row["qty"], row["sales"], row["returns"], is_vow,
                pseudonym(["invoice", unit, stamp, row["bill"]]), pet_day, row["appointment_eligible"],
            ])
        for (day, doctor), lines in sorted(groups.items()):
            indexed["doctor_days"].append([day.isoformat(), unit, doctor, rules.total(lines), rules.visits(lines)])
    return indexed


def commit(archive, paths, message):
    subprocess.run(["git", "add", "--", *(str(path.relative_to(archive)) for path in paths)], cwd=archive, check=True)
    subprocess.run(["git", "commit", "-m", message], cwd=archive, check=True)
    subprocess.run(["git", "push", "origin", "HEAD:refs/heads/sales-mis-data"], cwd=archive, check=True)


def encrypt_exports(root, output, files, recipient):
    payload = root / "raw.zip"
    with ZipFile(payload, "w", ZIP_DEFLATED) as bundle:
        for label, path in files.items():
            bundle.write(path, label)
    encrypted = root / output.name
    subprocess.run(["age", "-r", recipient, "-o", str(encrypted), str(payload)], check=True)
    if encrypted.stat().st_size >= 90_000_000:
        raise ValueError("Encrypted interval exceeds the archive file size limit.")
    shutil.copyfile(encrypted, output)


def publish(archive, first, last):
    import daily_sales_rules as rules
    from cloud_master_config import decrypt_bundle

    name = f"{first}_{last}"
    folder = archive / f"{first.year:04}" / f"{first.month:02}"
    recipient = os.environ["MADURAI_REPORTS_AGE_RECIPIENT"]
    if not re.fullmatch(r"age1[acdefghjklmnpqrstuvwxyz023456789]{58}", recipient):
        raise ValueError("The established reports encryption recipient is missing.")
    folder.mkdir(parents=True, exist_ok=True)
    hospital = folder / (name + ".vet.age")
    doctor = folder / (name + ".fernet")
    retail = folder / (name + ".retail.age")
    with TemporaryDirectory(prefix="sales-mis-") as temp, open(os.devnull, "w") as quiet:
        root = Path(temp)
        vet_files = None
        if not doctor.is_file():
            decrypt_bundle(Path(__file__).parent / "encrypted/cloud-masters.fernet",
                           os.environ["SANCHU_CLOUD_MASTER_KEY"], root)
            with redirect_stdout(quiet):
                try:
                    vet_files = vet_exports(root, first, last)
                except Exception as exc:
                    raise ValueError(f"VetBuddy export failed ({type(exc).__name__}).") from None
                try:
                    index = vet_index(vet_files, first, last, rules.roles_file(root / "Masters/doctor_master.csv"))
                except (KeyError, ValueError, StopIteration) as exc:
                    raise ValueError(f"VetBuddy index validation failed ({type(exc).__name__}).") from None
            token = index_cipher().encrypt(json.dumps(index, ensure_ascii=False).encode())
            if len(token) >= 90_000_000:
                raise ValueError("Encrypted index exceeds the archive file size limit.")
            encrypt_exports(root, hospital, vet_files, recipient)
            doctor.write_bytes(token)
            commit(archive, [hospital, doctor], f"Archive verified VetBuddy exports {name}")
        if retail.is_file():
            return
        # Source rows, customer data and credentials never enter the job log.
        with redirect_stdout(quiet):
            try:
                files, _ = retail_exports(root, first, last, vet_files=vet_files)
            except ValueError as exc:
                if re.fullmatch(r"(?:VetBuddy|GoFrugal (?:3123|3126|3218|13033)) export failed(?: during [a-z ]+)? \([A-Za-z]+\)\.", str(exc)):
                    raise
                raise ValueError("GoFrugal export validation failed.") from None
            except Exception as exc:
                raise ValueError(f"GoFrugal export validation failed ({type(exc).__name__}).") from None
        encrypt_exports(root, retail, files, recipient)
        commit(archive, [retail], f"Archive verified GoFrugal sales and returns {name}")


def read_index(archive, first, last):
    if first > last or not set(days(first, last)).issubset(coverage(archive)):
        raise ValueError("The requested interval is not fully archived.")
    cipher = index_cipher()
    for index in archive.glob("*/*/*.fernet"):
        lo, hi = map(date.fromisoformat, index.stem.split("_"))
        if hi < first or lo > last:
            continue
        yield json.loads(cipher.decrypt(index.read_bytes()))


def query(archive, unit, doctor, first, last):
    if unit not in UNITS or not doctor:
        raise ValueError("Provide a unit and a doctor name.")
    candidates = defaultdict(list)
    for index in read_index(archive, first, last):
        for day, site, name, revenue, pets in index["doctor_days"]:
            if site == unit and first.isoformat() <= day <= last.isoformat() and doctor.casefold() in name.casefold():
                candidates[name].append((revenue, pets))
    if len(candidates) != 1:
        raise ValueError("Doctor search needs one unique match. Refine the name or check the period.")
    name, values = next(iter(candidates.items()))
    revenue = round(sum(r for r, _ in values), 2)
    pets = sum(p for _, p in values)
    return {"doctor": name, "unit": unit, "from": str(first), "to": str(last),
            "net_before_gst": revenue, "eligible_pet_days": pets,
            "abv": round(revenue / pets, 2) if pets else None}


def top_services(archive, unit, first, last):
    if unit not in UNITS:
        raise ValueError("Select an archived unit.")
    totals = defaultdict(lambda: [0, 0])
    for index in read_index(archive, first, last):
        for day, site, _, _, service, _, _, qty, sale, returned, vow, *_ in index["service_lines"]:
            if site == unit and first.isoformat() <= day <= last.isoformat() and not vow and service:
                totals[service][0] += sale - returned
                totals[service][1] += qty
    ranked = sorted(totals.items(), key=lambda item: (-item[1][0], item[0]))[:10]
    return [{"service": name, "net_before_gst": round(revenue, 2), "source_quantity": qty}
            for name, (revenue, qty) in ranked]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    parser.add_argument("--batch", type=int, default=3)
    parser.add_argument("--compare", action="store_true")
    parser.add_argument("--top-services", action="store_true")
    parser.add_argument("--verify-retail", action="store_true")
    args = parser.parse_args()
    archive = args.archive.resolve()
    if args.verify_retail:
        first, last = (date.fromisoformat(os.environ[name]) for name in ("START_A", "END_A"))
        if not 0 <= (last - first).days < 28 or last >= datetime.now(IST).date():
            raise ValueError("Test the latest completed days using a range of at most 28 days.")
        os.umask(0o077)
        with TemporaryDirectory(prefix="sales-mis-verify-") as temp, open(os.devnull, "w") as quiet:
            try:
                with redirect_stdout(quiet):
                    _, summary = retail_exports(Path(temp), first, last)
            except ValueError as exc:
                if re.fullmatch(r"(?:VetBuddy|GoFrugal (?:3123|3126|3218|13033)) export failed(?: during [a-z ]+)? \([A-Za-z]+\)\.", str(exc)):
                    raise SystemExit(str(exc)) from None
                raise SystemExit("A GoFrugal export failed finance validation.") from None
            except Exception:
                raise SystemExit("A GoFrugal export failed finance validation.") from None
        print("SALES_MIS_FINANCE " + json.dumps(summary, ensure_ascii=False))
        return
    if args.top_services:
        unit = os.environ["UNIT_A"]
        first, last = (date.fromisoformat(os.environ[name]) for name in ("START_A", "END_A"))
        print("SALES_MIS_RESULT " + json.dumps({
            "unit": unit, "from": str(first), "to": str(last), "ranked_by": "net revenue before GST",
            "vet_on_wheels": "excluded", "top_services": top_services(archive, unit, first, last)
        }, ensure_ascii=False))
        return
    if args.compare:
        result = []
        for suffix in ("A", "B"):
            result.append(query(archive, os.environ["UNIT_" + suffix],
                os.environ["DOCTOR_" + suffix].strip(), date.fromisoformat(os.environ["START_" + suffix]),
                date.fromisoformat(os.environ["END_" + suffix])))
        a, b = (item["abv"] for item in result)
        print("SALES_MIS_RESULT " + json.dumps({
            "compared": result, "abv_change_b_minus_a": round(b-a, 2) if a is not None and b is not None else None
        }, ensure_ascii=False))
        return
    if not 1 <= args.batch <= 16:
        raise ValueError("Batch must be between 1 and 16.")
    os.umask(0o077)
    last = datetime.now(IST).date() - DAY
    failed = False
    planned = list(plan(last, coverage(archive)))
    pending = list(reversed(incomplete_retail(archive)))
    priority = [(a, b) for a, b in planned + pending if b == last]
    older_new = sorted(((a, b) for a, b in planned if b != last),
                       key=lambda interval: (interval[1].strftime("%Y-%m") != last.strftime("%Y-%m"), interval))
    older_pending = [(a, b) for a, b in pending if b != last]
    # A recurring retail failure must not prevent new VetBuddy coverage.
    rest = older_new[:1] + older_pending[:1] + older_new[1:] + older_pending[1:]
    for first, end in (priority + rest)[:args.batch]:
        print(f"Archiving {first} through {end}.", flush=True)
        try:
            publish(archive, first, end)
        except ValueError as exc:
            # Only the fixed, data-free export errors above may be logged.
            message = str(exc)
            print(message if message.startswith(("VetBuddy export failed (", "VetBuddy index validation failed (",
                                                 "GoFrugal 3123 export failed",
                                                 "GoFrugal 3126 export failed", "GoFrugal 3218 export failed",
                                                 "GoFrugal 13033 export failed", "GoFrugal export validation failed"))
                  else "An archive interval did not pass validation.", flush=True)
            failed = True
    if failed:
        raise SystemExit("Some intervals remain pending and will be retried on the next run.")


if __name__ == "__main__":
    main()


