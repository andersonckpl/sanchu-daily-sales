"""Stage verified reports for independent, date-checked WhatsApp delivery."""
import argparse
import hmac
import io
import os
import re
from base64 import urlsafe_b64encode
from datetime import datetime, time, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from urllib.parse import urlencode
from zipfile import ZIP_DEFLATED, ZipFile

from cloud_delivery_policy import IST, india_now, require_morning_delivery


REPORTS = {
    "coimbatore-sales": ("coimbatore-sales-pilot.yml", time(9, 5), ("Coimbatore Daily Sales {day}.png",)),
    "coimbatore-runo": ("runo-coimbatore-whatsapp.yml", time(5, 13), ("Coimbatore Daily Runo Analysis {day}.xlsx",)),
    "madurai-runo": ("runo-cloud-build.yml", time(6, 37), ("Daily Runo Analysis {day}.xlsx",)),
    "no-show": ("appointment-noshow-whatsapp.yml", time(5, 41), (
        "Madurai_No_Show_Followup_{day}.xlsx", "Coimbatore_No_Show_Followup_{day}.xlsx",
    )),
}
MAX_PLAIN = 8 * 1024 * 1024
MAX_SEALED = 11 * 1024 * 1024


def wait_for_send(delivery_day, due, *, report=None):
    """Allow the runner to preload, then hold all send attempts until the due time."""
    target = datetime.combine(delivery_day, due, tzinfo=IST)
    while True:
        now = india_now()
        if now.date() != delivery_day:
            raise ValueError("The report delivery date changed.")
        remaining = (target - now).total_seconds()
        if remaining <= 0:
            if report == "coimbatore-sales":
                from coimbatore_sales_pilot import authorized

                if not authorized(now):
                    raise ValueError("Outside the Coimbatore delivery window.")
            else:
                require_morning_delivery(now)
            return
        sleep(min(remaining, 60))


def artifact_name(report, day):
    return f"whatsapp-prepared-{report}-{day}"


def file_names(report, day):
    return tuple(pattern.format(day=day) for pattern in REPORTS[report][2])


def cipher(report, day):
    from cryptography.fernet import Fernet

    key = os.environ["SANCHU_CLOUD_MASTER_KEY"].strip().encode("ascii")
    Fernet(key)
    context = f"prepared-whatsapp-v1/{report}/{day}".encode()
    return Fernet(urlsafe_b64encode(hmac.digest(key, context, "sha256")))


def pack(report, day, source, output):
    names = file_names(report, day)
    sizes = [(source / name).stat().st_size for name in names]
    if not all(sizes) or sum(sizes) > MAX_PLAIN:
        raise ValueError("Prepared report is empty or exceeds its size allowance.")
    buffer = io.BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as bundle:
        for name in names:
            bundle.write(source / name, name)
    output.write_bytes(cipher(report, day).encrypt(buffer.getvalue()))


def restore(report, day, downloaded, destination):
    with ZipFile(io.BytesIO(downloaded)) as artifact:
        members = artifact.infolist()
        if (len(members) != 1 or members[0].filename != "prepared.fernet"
                or members[0].file_size > MAX_SEALED):
            raise ValueError("Unexpected prepared artifact layout.")
        clear = cipher(report, day).decrypt(artifact.read(members[0]))
    names = file_names(report, day)
    with ZipFile(io.BytesIO(clear)) as bundle:
        members = bundle.infolist()
        if (sorted(x.filename for x in members) != sorted(names)
                or not all(x.file_size for x in members)
                or sum(x.file_size for x in members) > MAX_PLAIN):
            raise ValueError("Unexpected prepared report layout.")
        for name in names:
            (destination / name).write_bytes(bundle.read(name))


def fetch(report, day, token):
    from github_scorecard import request

    workflow = REPORTS[report][0]
    delivery_day = day + timedelta(days=1)
    query = urlencode({"branch": "main", "status": "success", "per_page": 30,
                       "created": f">={delivery_day - timedelta(days=1)}T18:30:00Z"})
    runs = request(f"/actions/workflows/{workflow}/runs?{query}", token)["workflow_runs"]
    for run in runs:
        if (run["conclusion"] != "success" or run["head_branch"] != "main"
                or run["path"] != ".github/workflows/" + workflow):
            continue
        artifacts = request(f"/actions/runs/{int(run['id'])}/artifacts", token)["artifacts"]
        matches = [a for a in artifacts if not a["expired"] and a["name"] == artifact_name(report, day)]
        if matches:
            newest = max(matches, key=lambda a: (a["created_at"], a["id"]))
            if newest["size_in_bytes"] > MAX_SEALED:
                raise ValueError("Prepared artifact exceeds its size allowance.")
            return request(f"/actions/artifacts/{int(newest['id'])}/zip", token, binary=True), run["id"]
    return None


def deliver(report, day, folder):
    if report == "coimbatore-sales":
        from coimbatore_sales_pilot import send
        send(folder, day + timedelta(days=1))
    elif report == "coimbatore-runo":
        from runo_daily.coimbatore_report import deliver, verify_workbook
        path = folder / file_names(report, day)[0]
        verify_workbook(path, day)
        deliver(path, day, check_only=False)
    else:
        from appointment_noshow_daily import delivery_config, deliver
        paths = {unit: folder / f"{unit}_No_Show_Followup_{day}.xlsx" for unit in ("Madurai", "Coimbatore")}
        deliver(day, paths, delivery_config())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=("pack", "deliver", "verify"))
    parser.add_argument("report", choices=REPORTS)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    now = india_now()
    day = now.date() - timedelta(days=1)
    if args.operation == "pack":
        pack(args.report, day, args.source, args.output)
        return

    due = REPORTS[args.report][1]
    if args.operation == "deliver":
        if args.report == "coimbatore-sales":
            from coimbatore_sales_pilot import START, END

            if not START <= now.date() <= END:
                print("Outside the Coimbatore pilot dates.")
                return
        else:
            require_morning_delivery(now)
    token = os.environ["GH_TOKEN"].strip()
    if not re.fullmatch(r"[A-Za-z0-9._~+/-]+=*", token):
        raise ValueError("GitHub artifact access is unavailable.")
    deadline = monotonic() + 480 + max(0, (datetime.combine(now.date(), due, tzinfo=IST) - now).total_seconds())
    while True:
        staged = fetch(args.report, day, token)
        if staged is not None:
            break
        if args.operation == "verify" or monotonic() >= deadline or india_now().date() != now.date():
            raise ValueError("The validated report artifact was unavailable.")
        sleep(30)

    downloaded, run_id = staged
    with TemporaryDirectory() as folder:
        path = Path(folder)
        restore(args.report, day, downloaded, path)
        print(f"Loaded {args.report} for {day} from preparation run {run_id}.", flush=True)
        if args.operation == "deliver":
            wait_for_send(now.date(), due, report=args.report)
            deliver(args.report, day, path)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        raise SystemExit(f"Prepared report stopped ({type(error).__name__}).") from None
