"""Build and deliver the ten-day, test-chat-only Coimbatore pilot."""
from collections import defaultdict
from contextlib import redirect_stderr, redirect_stdout
import csv
from datetime import date, datetime, time, timedelta
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import traceback
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import daily_sales_dashboard as dashboard
import daily_sales_rules as rules

IST = ZoneInfo("Asia/Kolkata")
START = date(2026, 12, 8)
END = date(2026, 12, 17)
OUTLET = "Sanchu Coimbatore"
CLINIC = re.compile(r"Sanchu Animal Hospital - Coimbatore\s*\(Division of CKR Retail Pvt Ltd\)")


def authorized(now):
    local = now.astimezone(IST)
    return START <= local.date() <= END and local.time() >= time(9, 5)


def delivery_tag(day):
    return f"coimbatore-whatsapp-pilot-{day}"


def grouped(rows, bill_col, date_col, required, outlet=None):
    header = next((i for i, row in enumerate(rows[:15]) if bill_col in row), None)
    if header is None or not set(required).issubset(rows[header]):
        raise ValueError("Required sales export columns are missing.")
    po_header = rules.po_number_header(rows[header]) if outlet else None
    bills = defaultdict(list)
    for line in rows[header + 1:]:
        row = dict(zip(rows[header], line))
        if outlet and row.get("Outlet Name") != outlet:
            continue
        invoice = rules.text(row.get(bill_col))
        if not invoice:
            continue
        if po_header:
            row["PO No"] = row[po_header]
        billing_date = rules.report_date(row[date_col])
        bills[billing_date, invoice].append(row)
    return bills


def split(hospital, retail, start, end, *, review_audit=None, require_activity=True):
    if require_activity and (not hospital or not retail):
        raise ValueError("No hospital or retail transactions found.")
    if any(not start <= day <= end for day, _ in [*hospital, *retail]):
        raise ValueError("A transaction falls outside the requested report period.")
    vow_phones = set()
    regular = []
    excluded = []
    for (day, bill), lines in hospital.items():
        if not any(CLINIC.fullmatch(rules.text(row["Performed/Carted Clinic"])) for row in lines):
            raise ValueError("Unexpected clinic in the VetBuddy export.")
        names = [row["Services and Goods"] for row in lines]
        vow = any(rules.is_vow_service(name) for name in names)
        vaccine_violation = rules.vow_vaccine_missing_visit(names)
        if vow:
            vow_phones.update((day, p) for row in lines if (p := rules.normalized_phone(row["Primary Phone"])))
        target = excluded if vow else regular
        for row in lines:
            name = rules.text(row["Services and Goods"])
            qty = rules.amount(row["Qty"])
            raw_category = rules.text(row["Plan Category"])
            subcategory = rules.text(row["Plan SubCategory"])
            raw_client = rules.text(row["Client ID"])
            parts = re.fullmatch(r"(\d+)\s*\((\d+)\)", raw_client)
            pet_id = parts[2] if parts else ""
            if review_audit is not None and not vow:
                if phone := rules.normalized_phone(row["Primary Phone"]):
                    review_audit["hospital_phones"][day, bill, pet_id].add(phone)
            sales = rules.amount(row["Net Sales"])
            returns = rules.amount(row["Net Return"])
            target.append({
                "source": "Vetbuddy", "date": day, "bill": bill, "name": name,
                "vow_vaccine_violation": vaccine_violation,
                "qty": qty, "visit": qty > 0, "patient": rules.text(row["Patient"]),
                "client": raw_client, "raw_client": raw_client, "patient_id": pet_id, "row": 0,
                "raw_doctor": rules.text(row.get("Doctor")),
                "raw_category": raw_category, "subcategory": subcategory,
                "category": rules.service_group(raw_category, subcategory, name),
                "sales": sales, "returns": returns, "revenue": sales - returns,
            })
    for (day, bill), lines in retail.items():
        vow = any(rules.has_vow_po(row.get("PO No")) for row in lines)
        violation = not vow and any((day, phone) in vow_phones
                                    for row in lines for phone in rules.retail_phones(row))
        if review_audit is not None and not vow:
            review_audit["GoFrugal"][day, bill].update(phone for row in lines for phone in rules.retail_phones(row))
        target = excluded if vow else regular
        for row in lines:
            quantity = rules.amount(row["Sold Qty"])
            target.append({
                "source": "GoFrugal", "date": day, "bill": bill,
                "qty": quantity, "visit": quantity > 0,
                "item": rules.text(row.get("ItemCode")), "vow_violation": violation,
                "revenue": rules.amount(row["Item Amt BeforeGST"]),
            })
    if len(regular) + len(excluded) != sum(map(len, hospital.values())) + sum(map(len, retail.values())):
        raise ValueError("Regular and VOW lines failed reconciliation.")
    if review_audit is not None:
        review_audit["Vetbuddy"].update(vow_phones)
    return regular, excluded


def hospital_groups(hospital_path):
    return grouped(rules.excel_rows(hospital_path), "Invoice #", "Date",
                      ("Date", "Primary Phone", "Services and Goods", "Performed/Carted Clinic",
                       "Net Sales", "Net Return", "Qty", "Client ID", "Patient",
                       "Plan Category", "Plan SubCategory", "Doctor"))


def retail_groups(retail_rows):
    return grouped(retail_rows, "Bill No", "Bill Dt.",
                     ("Bill Dt.", "Outlet Name", "ItemCode", "Sold Qty",
                      "Item Amt BeforeGST", *rules.RETAIL_PHONE_COLUMNS), OUTLET)


def load(hospital_path, retail_rows, start, end, *, review_audit=None):
    return split(hospital_groups(hospital_path), retail_groups(retail_rows), start, end, review_audit=review_audit)


def download(root, start, end, *, retail_returns=None, review_audit=None, item_master=None):
    import gofrugal_download as gf
    import vetbuddy_download as vb

    for module, label in ((vb, "vetbuddy"), (gf, "gofrugal")):
        module.AUTH_SUBMITTED = False
        module.ROOT = root
        module.PRIVATE = root / f"{label}-private"
        module.OUT = root / label
        (module.PRIVATE / "chrome-profile").mkdir(parents=True, mode=0o700)

    original_configure = vb.configure

    def configure_coimbatore(page, first, last):
        dropdown = page.locator("select[name=selclinic]")
        dropdown.wait_for(state="visible")
        matches = [re.sub(r"\s+", " ", name).strip()
                   for name in dropdown.locator("option").all_text_contents()
                   if CLINIC.fullmatch(re.sub(r"\s+", " ", name).strip())]
        if len(matches) != 1:
            raise ValueError("VetBuddy did not offer a unique Coimbatore clinic.")
        vb.CLINIC = matches[0]
        original_configure(page, first, last)

    args = SimpleNamespace(headless=True, login=False, refresh=True, test_relogin=False,
                           diagnose=False, include_returns=retail_returns is not None)
    if item_master is not None:
        args.known_items = set(rules.read_master(item_master))
    for module in (vb, gf):
        print(f"Downloading Coimbatore inputs from {module.__name__}.", flush=True)
        try:
            with open(os.devnull, "w") as silent, redirect_stdout(silent), redirect_stderr(silent):
                if module is vb:
                    vb.configure = configure_coimbatore
                    try:
                        vb.run(args, [(start, end)])
                    finally:
                        vb.configure = original_configure
                else:
                    gf.run(args, start, end)
        except Exception as error:
            raise RuntimeError(f"{module.__name__} export failed ({type(error).__name__}).") from None
    if item_master is not None:
        import gofrugal_item_master

        for line in gofrugal_item_master.adopt(gf.OUT, item_master):
            print("Coimbatore " + line + ".", flush=True)
    vb_path = next(vb.OUT.glob("*.xls"))
    meta = json.loads((gf.OUT / f"GoFrugal_3123_{start}_to_{end}.json").read_text())
    filename = meta["file_name"]
    if Path(filename).name != filename:
        raise ValueError("Unexpected retail export filename.")
    gf_path = gf.OUT / filename
    if hashlib.sha256(gf_path.read_bytes()).hexdigest() != meta["sha256"]:
        raise ValueError("GoFrugal checksum differs.")
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            with gf_path.open(encoding=encoding, newline="") as stream:
                regular, excluded = load(vb_path, list(csv.reader(stream)), start, end, review_audit=review_audit)
        except UnicodeDecodeError:
            continue
        provenance = [
            {"source": source, "from": str(start), "to": str(end),
             "downloaded_at_IST": dashboard.download_time(path, source, start, end)}
            for source, path in (("Vetbuddy", vb_path), ("GoFrugal", gf_path))
        ]
        if retail_returns is not None:
            from gofrugal_daily_returns import manifest_path, read_range

            retail_returns.extend(read_range(manifest_path(gf.OUT, start, end), start, end, OUTLET))
        return regular, excluded, provenance
    raise ValueError("Could not read the GoFrugal export.")


def enrich_scorecard_records(regular, masters, flags):
    import service_self_check

    item_master = rules.read_master(masters / "item_master.csv")
    role_master = rules.roles_file(masters / "doctor_master.csv")
    for row in regular:
        if row["source"] == "GoFrugal":
            row["category"] = item_master.get(row["item"], (None, "Unmapped", None))[1] or "Unmapped"
        else:
            name = row["raw_doctor"]
            role = "Doctor" if re.match(r"^Dr[.]?\s", name, re.I) else "Staff"
            row["doctor"], row["role"] = role_master.get(name, (name or "Unassigned", role if name else "Unassigned"))

    rules.enrich(regular, masters / "service_master.csv", flags)
    service_self_check.resolve(regular, flags)


def build_scorecard(day, regular, excluded, covered, provenance, masters, *, retail_returns=None):
    if {row["source"] for row in regular + excluded if row["date"] == day} != {"Vetbuddy", "GoFrugal"}:
        raise ValueError("Both sources need billing-date activity before the report can be sent.")
    flags = [["REVIEW", rules.VOW_VACCINE_VIOLATION, str(day), bill]
             for bill in sorted({row["bill"] for row in excluded
                                 if row["date"] == day and row.get("vow_vaccine_violation")})]
    enrich_scorecard_records(regular, masters, flags)
    retail_vow = defaultdict(list)
    for row in excluded:
        if row["source"] == "GoFrugal":
            retail_vow[row["date"], row["bill"]].append(row)
    vow = [{"date": day, "bill": bill, "revenue": rules.total(rows)}
           for (day, bill), rows in retail_vow.items()]
    data = dashboard.build(regular, {"Vetbuddy": covered, "GoFrugal": covered},
                           day, flags, provenance, retail_vow=vow, retail_returns=retail_returns)
    data["targets"] = dashboard.target_data(day, unit="Coimbatore")
    data["targets"].update(dashboard.required_ads(day, data["targets"]["current_monthly"],
                                                 data["mtd"]["revenue"]))
    data["unit_label"] = "COIMBATORE"
    return data


def prepare(folder, delivery_day, *, review=False, review_only=False, sales_only=False):
    from PIL import Image
    from cloud_master_config import decrypt_bundle
    from daily_sales_image import image_notes, render

    report_day = delivery_day - timedelta(days=1)
    first = report_day.replace(day=1)
    previous_end = first - timedelta(days=1)
    with TemporaryDirectory(prefix="coimbatore-source-") as tmp:
        root = Path(tmp)
        masters = root / "Masters"
        decrypt_bundle(Path(__file__).parent / "encrypted/cloud-masters.fernet",
                       os.environ["SANCHU_CLOUD_MASTER_KEY"], root)
        dashboard.MASTERS = masters
        regular, excluded, provenance, returns = [], [], [], []
        covered = set()
        audit = {"Vetbuddy": set(), "GoFrugal": defaultdict(set), "hospital_phones": defaultdict(set)} if review else None
        periods = [(first, report_day)]
        if not review_only:
            periods.insert(0, (previous_end.replace(day=1), previous_end))
        for start, end in periods:
            print(f"Checking Coimbatore trading period {start} to {end}.", flush=True)
            source = root / start.isoformat()
            if review:
                try:
                    rows, vow, sources = download(source, start, end, retail_returns=returns, review_audit=audit,
                                                   item_master=masters / "item_master.csv")
                except RuntimeError as error:
                    if str(error) not in ("vetbuddy_download export failed (Error).",
                                          "vetbuddy_download export failed (TimeoutError).",
                                          "gofrugal_download export failed (TimeoutError)."):
                        raise
                    print("Retrying the trading period in a fresh browser session.", flush=True)
                    rows, vow, sources = download(source / "retry", start, end, retail_returns=returns, review_audit=audit,
                                                   item_master=masters / "item_master.csv")
            else:
                rows, vow, sources = download(source, start, end, retail_returns=returns,
                                                   item_master=masters / "item_master.csv")
            regular.extend(rows)
            excluded.extend(vow)
            provenance.extend(sources)
            covered.update(dashboard.coverage_days(start, end))
        data = build_scorecard(report_day, regular, excluded, covered, provenance, masters,
                               retail_returns=returns)
        if not review_only:
            image = folder / f"Coimbatore Daily Sales {report_day}.png"
            render(data, image)
            with Image.open(image) as png:
                if png.format != "PNG":
                    raise ValueError("Expected a PNG scorecard.")
                png.verify()
            print(f"Coimbatore scorecard for {report_day} passed export and image checks.", flush=True)
            for note in image_notes(data):
                print("Check, not shown on the image: " + note, flush=True)
        if review and not sales_only:
            from coimbatore_daily_reports import render_review

            try:
                render_review(regular, audit, returns, masters, report_day, folder)
            except Exception as error:
                (folder / f"Coimbatore Daily Review Scorecard {report_day}.png").unlink(missing_ok=True)
                origin = traceback.extract_tb(error.__traceback__)[-1]
                print(f"Coimbatore Daily Review preparation stopped ({type(error).__name__}, "
                      f"{Path(origin.filename).name}:{origin.lineno}).", flush=True)
                if review_only:
                    raise


def send(folder, delivery_day):
    from green_api_daily_sales import (GITHUB_TOKEN_PATTERN, PHONE_PATTERN, create_tag,
                                       endpoint, green_request, setting)

    now = datetime.now(IST)
    if not authorized(now) or now.date() != delivery_day:
        raise ValueError("Outside the Coimbatore delivery window.")
    number = setting("GREEN_API_TEST_NUMBER", PHONE_PATTERN)
    api, media = endpoint("GREEN_API_URL"), endpoint("GREEN_API_MEDIA_URL")
    instance = setting("GREEN_API_INSTANCE_ID", r"[0-9]+")
    secret = setting("GREEN_API_TOKEN", r"[A-Za-z0-9_-]+")
    token = setting("GH_TOKEN", GITHUB_TOKEN_PATTERN)
    commit = setting("GITHUB_SHA", r"[a-f0-9]{40}")
    path = folder / f"Coimbatore Daily Sales {delivery_day - timedelta(days=1)}.png"
    if not path.is_file():
        raise ValueError("No validated image to send.")
    if green_request(f"{api}/waInstance{instance}/getStateInstance/{secret}").get("stateInstance") != "authorized":
        raise ValueError("Green API instance is not authorized.")
    if not create_tag(token, commit, delivery_tag(delivery_day)):
        print("An attempt for this delivery date is already recorded.")
        return
    now = datetime.now(IST)
    if not authorized(now) or now.date() != delivery_day:
        raise ValueError("The delivery window closed before upload.")
    result = green_request(
        f"{media}/waInstance{instance}/sendFileByUpload/{secret}",
        ["--form-string", f"chatId={number}@c.us", "--form", f"file=@{path};type=image/png"],
    )
    if not result.get("idMessage"):
        raise ValueError("WhatsApp acceptance could not be confirmed.")
    print("Green API accepted one provisional scorecard for the configured test chat.")


if __name__ == "__main__":
    os.umask(0o077)
    try:
        action = sys.argv[1]
        target = Path(os.environ["RUNNER_TEMP"])
        delivery = date.fromisoformat(os.environ["COIMBATORE_DELIVERY_DAY"])
        if action == "prepare":
            prepare(target, delivery)
        elif action == "send":
            send(target, delivery)
        else:
            raise ValueError("Unknown pilot action.")
    except Exception as error:
        message = str(error) if action == "prepare" and str(error).startswith(("vetbuddy_download export", "gofrugal_download export")) else type(error).__name__
        print(f"Coimbatore pilot stopped ({message}).", file=sys.stderr)
        sys.exit(1)

