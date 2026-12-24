"""Prepare and deliver Coimbatore's sales and clinical review images."""
from datetime import date, time, timedelta
from pathlib import Path
import os
import sys
from urllib.error import HTTPError

from cloud_delivery_policy import india_now
from coimbatore_sales_pilot import OUTLET, prepare
from prepared_whatsapp import wait_for_send

SEND_TIME = time(9)
REPORTS = {
    "sales": "Coimbatore Daily Sales",
    "review": "Coimbatore Daily Review Scorecard",
}


def image_path(folder, report, day):
    return folder / f"{REPORTS[report]} {day}.png"


def seal_images(folder, day):
    """Encrypt each image for the run artifact, which others can download from a public repository."""
    from prepared_whatsapp import cipher

    for report in REPORTS:
        path = image_path(folder, report, day)
        if path.is_file():
            sealed = cipher(f"coimbatore-daily-{report}", day).encrypt(path.read_bytes())
            path.with_name(path.name + ".fernet").write_bytes(sealed)


def open_image(archive, report, day):
    from prepared_whatsapp import MAX_SEALED, cipher

    name = image_path(Path(), report, day).name + ".fernet"
    if name not in archive.namelist() or archive.getinfo(name).file_size > MAX_SEALED:
        return None
    return cipher(f"coimbatore-daily-{report}", day).decrypt(archive.read(name))


def prepare_review_sources(records, audit, returns, roles, first, report_day, *, require_activity=True, verified_bills=None):
    from daily_review_retail import (doctor_id, eligible_phone_links,
                                     link_retail, verified_doctor_bills)
    from daily_review_scorecard import grooming_identity, summarize

    rows = [row for row in records if first <= row["date"] <= report_day and not row.get("vow_violation")]
    doctors, groomers = {}, {}
    for row in rows:
        if row["source"] != "Vetbuddy":
            continue
        if row["role"] == "Doctor":
            code = doctor_id(row["doctor"])
            label = row["doctor"].removesuffix(code).strip() if code != row["doctor"] else code
            doctors.setdefault(code, label)
        if row["category"] == "Saloon" and row["qty"] > 0:
            if code := grooming_identity(row):
                groomers.setdefault(code, row["doctor"])
    doctors = dict(sorted(doctors.items(), key=lambda item: item[1].casefold()))
    groomers = dict(sorted(groomers.items(), key=lambda item: item[1].casefold()))
    if require_activity and not doctors:
        raise ValueError("No Coimbatore doctor attribution was available.")
    roster = (doctors, groomers, ())
    eligible = set()
    summarize(rows, first, report_day, eligible_clinical=eligible, roster=roster)
    if not eligible:
        if require_activity:
            raise ValueError("No verified Coimbatore clinical pet-days were available.")
        return rows, {}, roster
    aliases, phones = eligible_phone_links(audit["hospital_phones"], rows, eligible, roles, doctors=doctors)
    doctor_bills = verified_bills if verified_bills is not None else verified_doctor_bills(first, report_day, 420, outlet=OUTLET)
    if not doctor_bills:
        raise ValueError("3111 contained no verified Coimbatore bills.")
    linked, _ = link_retail(rows, audit, doctor_bills, returns, aliases, phones, report_day)
    return rows, linked, roster


def render_review(records, audit, returns, masters, report_day, folder):
    from daily_review_retail import invoice_mix_and_conversions
    from daily_review_scorecard import render, review_notes
    from daily_sales_rules import roles_file

    roles = roles_file(masters / "doctor_master.csv")
    rows, linked, roster = prepare_review_sources(
        records, audit, returns, roles, report_day.replace(day=1), report_day)
    print("Verified Coimbatore doctor attribution for the review image.", flush=True)
    review = invoice_mix_and_conversions(rows, audit["hospital_phones"], audit, returns, report_day,
                                         band_doctors=roster[0])
    render(rows, report_day, image_path(folder, "review", report_day), retail=linked,
           review_metrics=review, unit="Coimbatore", roster=roster)
    for note in review_notes(review):
        print("Check, not shown on the image: " + note, flush=True)


def attempt_tag(report, day):
    return f"coimbatore-daily-{report}-whatsapp-attempt-{day}"


def outstanding(day, token):
    from github_scorecard import request

    reports = []
    for report in REPORTS:
        try:
            request(f"/git/ref/tags/{attempt_tag(report, day)}", token)
        except HTTPError as error:
            if error.code != 404:
                raise
            reports.append(report)
    return reports


def pending_reports(day, token):
    selected = os.environ.get("COIMBATORE_REPORT", "both")
    if selected != "both" and selected not in REPORTS:
        raise ValueError("Invalid Coimbatore report selection.")
    pending = outstanding(day, token)
    return [report for report in pending if selected in ("both", report)]


def restore_images(delivery_day, token, needed):
    """Reuse only verified PNGs published by today's successful main-branch runs."""
    from datetime import datetime
    from io import BytesIO
    from zipfile import BadZipFile, ZipFile
    from cryptography.fernet import InvalidToken
    from PIL import Image
    from cloud_delivery_policy import IST
    from github_scorecard import request

    workflow = "coimbatore-daily-reports.yml"
    folder = Path(os.environ["RUNNER_TEMP"]) / "coimbatore-reports"
    folder.mkdir(mode=0o700, exist_ok=True)
    day = delivery_day - timedelta(days=1)
    prefix = f"coimbatore-daily-images-{delivery_day}"
    names = {prefix, f"{prefix}-both", *(f"{prefix}-{report}" for report in needed)}
    saved_sales = None
    try:
        runs = request(f"/actions/workflows/{workflow}/runs?status=success&per_page=30", token)
        for run in runs["workflow_runs"]:
            if (run["head_branch"] not in ("main", "refs/heads/main")
                    or run["event"] not in ("schedule", "workflow_dispatch")
                    or run["path"].split("@")[0] != ".github/workflows/" + workflow
                    or run["conclusion"] != "success"
                    or datetime.fromisoformat(run["created_at"]).astimezone(IST).date() != delivery_day):
                continue
            artifacts = request(f"/actions/runs/{run['id']}/artifacts", token)
            for item in artifacts["artifacts"]:
                if item["expired"] or item["name"] not in names:
                    continue
                try:
                    data = request(f"/actions/artifacts/{item['id']}/zip", token, binary=True)
                    with ZipFile(BytesIO(data)) as archive:
                        images = {}
                        for report in needed:
                            path = image_path(folder, report, day)
                            image = open_image(archive, report, day)
                            if image is None:
                                break
                            with Image.open(BytesIO(image)) as png:
                                if png.format != "PNG":
                                    raise ValueError("Expected a PNG.")
                                png.verify()
                            images[path] = image
                        sales_path = image_path(folder, "sales", day)
                        if sales_path in images and saved_sales is None:
                            saved_sales = images[sales_path]
                        if len(images) == len(needed):
                            for path, image in images.items():
                                path.write_bytes(image)
                            print(f"Restored validated Coimbatore images from run {run['id']}.")
                            return set(needed)
                except (BadZipFile, InvalidToken, OSError, ValueError, KeyError):
                    continue
    except (OSError, ValueError, KeyError):
        print("Coimbatore artifact lookup unavailable. Preparing fresh images.")
    if saved_sales is not None:
        image_path(folder, "sales", day).write_bytes(saved_sales)
        return {"sales"}
    return set()


def send_reports(folder, delivery_day, *, check_only=False):
    from PIL import Image
    from green_api_daily_sales import (GITHUB_TOKEN_PATTERN, PHONE_PATTERN, create_tag,
                                       endpoint, green_request, setting)

    if india_now().date() != delivery_day:
        raise ValueError("The IST delivery date has changed.")
    day = delivery_day - timedelta(days=1)
    token = setting("GH_TOKEN", GITHUB_TOKEN_PATTERN)
    commit = setting("GITHUB_SHA", r"[a-f0-9]{40}")
    reports = tuple(REPORTS) if check_only else pending_reports(day, token)
    if not reports:
        print("Both Coimbatore delivery attempts are already recorded for this report date.")
        return
    number = setting("GREEN_API_RUNO_COIMBATORE_NUMBER", PHONE_PATTERN)
    api, media = endpoint("GREEN_API_URL"), endpoint("GREEN_API_MEDIA_URL")
    instance = setting("GREEN_API_INSTANCE_ID", r"[0-9]+")
    credential = setting("GREEN_API_TOKEN", r"[A-Za-z0-9_-]+")
    if green_request(f"{api}/waInstance{instance}/getStateInstance/{credential}").get("stateInstance") != "authorized":
        raise ValueError("Green API instance is not authorized.")
    if not check_only:
        wait_for_send(delivery_day, SEND_TIME)
    failures = []
    for report in reports:
        path = image_path(folder, report, day)
        if not path.is_file():
            print(f"Coimbatore {report} image is unavailable.", flush=True)
            failures.append(report)
            continue
        try:
            with Image.open(path) as image:
                if image.format != "PNG":
                    raise ValueError("Expected a verified PNG.")
                image.verify()
        except (ValueError, OSError):
            print(f"Coimbatore {report} image did not pass validation.", flush=True)
            failures.append(report)
            continue
        if check_only:
            print(f"Verified Coimbatore {report} PNG and configured Runo chat.")
            continue
        if india_now().date() != delivery_day:
            raise ValueError("The IST delivery date has changed.")
        try:
            claimed = create_tag(token, commit, attempt_tag(report, day))
        except Exception:
            print(f"Could not record the Coimbatore {report} delivery attempt.", flush=True)
            failures.append(report)
            continue
        if not claimed:
            print(f"Coimbatore {report} delivery attempt is already recorded.")
            continue
        if india_now().date() != delivery_day:
            raise ValueError("The IST delivery date has changed.")
        try:
            result = green_request(
                f"{media}/waInstance{instance}/sendFileByUpload/{credential}",
                ["--form-string", f"chatId={number}@c.us", "--form", f"file=@{path};type=image/png"],
            )
            if not result.get("idMessage"):
                raise ValueError("Green API acceptance is unconfirmed.")
        except Exception:
            print(f"Green API acceptance is unconfirmed for Coimbatore {report}; its claim was retained.", flush=True)
            failures.append(report)
            continue
        print(f"Green API accepted Coimbatore {report} for {day} in the configured Runo chat.", flush=True)
    if failures:
        raise ValueError("Coimbatore report(s) need review: " + ", ".join(failures))


def main():
    os.umask(0o077)
    operation = sys.argv[1]
    delivery_day = date.fromisoformat(os.environ["COIMBATORE_DELIVERY_DAY"])
    if delivery_day != india_now().date():
        raise ValueError("The IST delivery date has changed.")
    folder = Path(os.environ["RUNNER_TEMP"]) / "coimbatore-reports"
    folder.mkdir(mode=0o700, exist_ok=True)
    if operation == "prepare":
        prepare(folder, delivery_day, review=True, review_only=os.environ.get("REVIEW_ONLY") == "true",
                sales_only=os.environ.get("COIMBATORE_REPORT") == "sales")
        seal_images(folder, delivery_day - timedelta(days=1))
    elif operation in ("deliver", "verify"):
        send_reports(folder, delivery_day, check_only=operation == "verify")
    else:
        raise ValueError("Invalid operation.")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"Coimbatore reports stopped ({type(error).__name__}).", flush=True)
        raise SystemExit(1) from None
