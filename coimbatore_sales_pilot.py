"""Build and deliver the seven-day, test-chat-only Coimbatore pilot."""
from calendar import monthrange
from collections import defaultdict
from contextlib import redirect_stderr, redirect_stdout
import csv
from datetime import date, datetime, timedelta
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import daily_sales_rules as rules
from daily_sales_dashboard import day_score, money

IST = ZoneInfo("Asia/Kolkata")
START = date(2026, 11, 24)
END = date(2026, 11, 30)
TARGET = 3_000_000
CODES = {"15N51563", "9N57007"}
RETAIL_PHONES = ("Telephone", "Phone1", "Mobile No/SMS Alerts", "Mobile2")
OUTLET = "Sanchu Coimbatore"
CLINIC = re.compile(r"Sanchu Animal Hospital - Coimbatore\s*\(Division of CKR Retail Pvt Ltd\)")


def authorized(now):
    return START <= now.date() <= END and (now.hour, now.minute) >= (9, 5)


def phone(value):
    digits = re.sub(r"[^0-9]", "", rules.text(value))
    for prefix in ("0091", "091", "91", "0"):
        if len(digits) == 10 + len(prefix) and digits.startswith(prefix):
            digits = digits[len(prefix):]
            break
    if re.fullmatch(r"[6-9][0-9]{9}", digits) and len(set(digits)) > 1:
        return digits
    return None


def grouped(rows, bill_col, date_col, required, outlet=None):
    header = next((i for i, row in enumerate(rows[:15]) if bill_col in row), None)
    if header is None or not set(required).issubset(rows[header]):
        raise ValueError("Required sales export columns are missing.")
    bills = defaultdict(list)
    for line in rows[header + 1:]:
        row = dict(zip(rows[header], line))
        if outlet and row.get("Outlet Name") != outlet:
            continue
        invoice = rules.text(row.get(bill_col))
        if not invoice:
            continue
        billing_date = rules.report_date(row[date_col])
        bills[billing_date, invoice].append(row)
    return bills


def split(hospital, retail, start, end):
    if not hospital or not retail:
        raise ValueError("No hospital or retail transactions found.")
    if any(not start <= day <= end for day, _ in [*hospital, *retail]):
        raise ValueError("A transaction falls outside the requested report period.")
    vow_phones = set()
    regular = []
    excluded = []
    for (day, bill), lines in hospital.items():
        if not any(CLINIC.fullmatch(rules.text(row["Performed/Carted Clinic"])) for row in lines):
            raise ValueError("Unexpected clinic in the VetBuddy export.")
        vow = any(rules.is_vow_service(row["Services and Goods"]) for row in lines)
        if vow:
            vow_phones.update((day, p) for row in lines if (p := phone(row["Primary Phone"])))
        target = excluded if vow else regular
        for row in lines:
            name = rules.text(row["Services and Goods"])
            qty = rules.amount(row["Qty"])
            raw_category = rules.text(row["Plan Category"])
            subcategory = rules.text(row["Plan SubCategory"])
            client = rules.text(row["Client ID"])
            sales = rules.amount(row["Net Sales"])
            returns = rules.amount(row["Net Return"])
            target.append({
                "source": "Vetbuddy", "date": day, "bill": bill, "name": name,
                "qty": qty, "visit": qty > 0, "patient": rules.text(row["Patient"]),
                "client": client, "raw_client": client, "row": 0,
                "raw_doctor": rules.text(row["Doctor"]),
                "raw_category": raw_category, "subcategory": subcategory,
                "category": rules.service_group(raw_category, subcategory),
                "sales": sales, "returns": returns, "revenue": sales - returns,
            })
    for (day, bill), lines in retail.items():
        vow = any(rules.text(row["Customer Code"]).upper() in CODES or
                  any((day, phone(row.get(column))) in vow_phones for column in RETAIL_PHONES)
                  for row in lines)
        target = excluded if vow else regular
        target.extend({"source": "GoFrugal", "date": day, "bill": bill,
                       "visit": rules.amount(row["Sold Qty"]) > 0,
                       "item": rules.text(row["ItemCode"]), "client": rules.text(row["Customer Code"]),
                       "revenue": rules.amount(row["Item Amt BeforeGST"])} for row in lines)
    if len(regular) + len(excluded) != sum(map(len, hospital.values())) + sum(map(len, retail.values())):
        raise ValueError("Regular and VOW lines failed reconciliation.")
    return regular, excluded


def load(hospital_path, retail_rows, start, end):
    hospital = grouped(rules.excel_rows(hospital_path), "Invoice #", "Date",
                      ("Date", "Primary Phone", "Services and Goods", "Performed/Carted Clinic",
                       "Net Sales", "Net Return", "Qty", "Client ID", "Patient",
                       "Plan Category", "Plan SubCategory", "Doctor"))
    retail = grouped(retail_rows, "Bill No", "Bill Dt.",
                     ("Bill Dt.", "Outlet Name", "Customer Code", "ItemCode", "Sold Qty",
                      "Item Amt BeforeGST", *RETAIL_PHONES), OUTLET)
    return split(hospital, retail, start, end)


def download(root, start, end):
    import gofrugal_download as gf
    import vetbuddy_download as vb

    for module, label in ((vb, "vetbuddy"), (gf, "gofrugal")):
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

    vb.configure = configure_coimbatore
    args = SimpleNamespace(headless=True, login=False, refresh=True, test_relogin=False, diagnose=False)
    for module in (vb, gf):
        print(f"Downloading Coimbatore inputs from {module.__name__}.", flush=True)
        try:
            with open(os.devnull, "w") as silent, redirect_stdout(silent), redirect_stderr(silent):
                if module is vb:
                    vb.run(args, [(start, end)])
                else:
                    gf.run(args, start, end)
        except Exception as error:
            raise RuntimeError(f"{module.__name__} export failed ({type(error).__name__}).") from None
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
                return load(vb_path, list(csv.reader(stream)), start, end)
        except UnicodeDecodeError:
            continue
    raise ValueError("Could not read the GoFrugal export.")


def render(path, day, regular, excluded, service_master):
    from PIL import Image, ImageDraw, ImageFont
    import service_self_check

    flags = []
    rules.enrich(regular, service_master, flags)
    service_self_check.resolve(regular, flags)
    current = [row for row in regular if row["date"] == day]
    if {row["source"] for row in [*current, *(r for r in excluded if r["date"] == day)]} != {"Vetbuddy", "GoFrugal"}:
        raise ValueError("Both sources need billing-date activity before the report can be sent.")
    score = day_score(current)
    hospital = [r for r in current if r["source"] == "Vetbuddy"]
    diagnostics = rules.visits([r for r in hospital if r["walkin_category"] == "Diagnostic"])
    mtd = rules.total(regular)
    ads = mtd / day.day
    ads_target = TARGET / monthrange(day.year, day.month)[1]

    image = Image.new("RGB", (1250, 1050), "#ECF3F4")
    draw = ImageDraw.Draw(image)

    def label(x, y, value, size=27, color="#173442", bold=False, anchor=None):
        font = ImageFont.truetype("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf", size)
        draw.text((x, y), str(value), font=font, fill=color, anchor=anchor)

    def row(y, title, value, x=60, width=1130):
        draw.rounded_rectangle((x, y, x + width, y + 55), 9, fill="#FFFFFF")
        label(x + 20, y + 13, title, 25)
        label(x + width - 20, y + 12, value, 27, bold=True, anchor="ra")

    draw.rounded_rectangle((38, 34, 1212, 183), 18, fill="#153644")
    label(65, 55, "COIMBATORE  |  PROVISIONAL PILOT", 24, "#A6DFD7", True)
    label(65, 100, "Daily Sales Scorecard", 43, "#FFFFFF", True)
    label(1180, 112, day.strftime("%d %B %Y"), 25, "#FFFFFF", anchor="ra")
    row(205, "Regular unit sales before GST", money(score["revenue"]))
    row(270, "VetBuddy", money(score["hospital_revenue"]), width=551)
    row(270, "GoFrugal", money(score["retail_revenue"]), x=639, width=551)
    row(335, "Total pet walk-ins", score["walkins"], width=551)
    row(335, "November target", money(TARGET), x=639, width=551)
    row(400, "MTD regular sales", money(mtd), width=551)
    row(400, "ADS target", money(ads_target), x=639, width=551)
    row(465, "MTD ADS actual", money(ads), width=551)
    row(465, "MTD ADS attainment", f"{ads / ads_target:.1%}", x=639, width=551)
    label(60, 544, "Clinical and store activity", 29, bold=True)
    for index, (title, value) in enumerate([
        ("Consultation / review units", f'{score["consultations"]:g}'),
        ("Vaccination walk-ins", score["vaccination"]),
        ("Diagnostic walk-ins", diagnostics), ("Grooming walk-ins", score["grooming"]),
        ("Boarding pets", score["boarding"]), ("Day-care pets", score["daycare"]),
        ("Night walk-ins", score["night"]), ("Pet store bills", score["pet_store_bills"]),
    ]):
        row(590 + (index // 2) * 59, title, value, x=(60, 639)[index % 2], width=551)
    label(60, 836, "Vet on Wheels excluded", 29, bold=True)
    for x, source in [(60, "Vetbuddy"), (639, "GoFrugal")]:
        lines = [r for r in excluded if r["source"] == source and r["date"] == day]
        label(x, 882, f"{source}  {money(rules.total(lines))} · {len({r['bill'] for r in lines})} bills", 25)
    label(60, 942, "VOW classifies whole bills using VetBuddy tags or the approved GoFrugal code and phone rules.", 21)
    label(60, 980, "Pet walk-ins are unique per day. Category counts can overlap. All amounts are before GST.", 21)
    image.save(path, "PNG")
    with Image.open(path) as check:
        check.verify()


def prepare(folder, delivery_day):
    from cloud_master_config import decrypt_bundle

    report_day = delivery_day - timedelta(days=1)
    start = report_day.replace(day=1)
    with TemporaryDirectory(prefix="coimbatore-source-") as tmp:
        root = Path(tmp)
        decrypt_bundle(Path(__file__).parent / "encrypted/cloud-masters.fernet",
                       os.environ["SANCHU_CLOUD_MASTER_KEY"], root)
        regular, excluded = download(root, start, report_day)
        render(folder / f"Coimbatore Daily Sales {report_day}.png", report_day,
               regular, excluded, root / "Masters/service_master.csv")
    print("The provisional Coimbatore scorecard passed export and image checks.", flush=True)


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
    if not create_tag(token, commit, f"coimbatore-whatsapp-pilot-{delivery_day}"):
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
