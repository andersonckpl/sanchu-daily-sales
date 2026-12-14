"""Read-only, one-day unit sales lookup for GitHub Actions."""
import hashlib
import json
import os
import sys
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
ROOT = Path(__file__).resolve().parent


def request(unit, requested, now):
    if unit not in ("Madurai", "Coimbatore"):
        raise ValueError("Unsupported unit.")
    today = now.astimezone(IST).date()
    day = date.fromisoformat(requested) if requested else today
    if day not in (today, today - timedelta(days=1)):
        raise ValueError("Choose today's or yesterday's date in IST.")
    return day, day == today


def result(unit, day, partial, rows, provenance, started):
    from daily_sales_rules import vow_violation_bill_count

    totals = {source: Decimal("0") for source in ("Vetbuddy", "GoFrugal")}
    snapshots = {}
    for item in provenance:
        stamp = datetime.fromisoformat(item["downloaded_at_IST"])
        if (item["source"] not in totals or item["source"] in snapshots
                or item["from"] != str(day) or item["to"] != str(day)
                or stamp.tzinfo is None or not started <= stamp <= datetime.now(IST)):
            raise ValueError("Source date or freshness could not be verified.")
        snapshots[item["source"]] = stamp.astimezone(IST).isoformat(timespec="seconds")
    if totals.keys() != snapshots.keys():
        raise ValueError("Both source snapshots are required.")
    violation_revenue = Decimal('0')
    for row in rows:
        if row["date"] != day or row["source"] not in totals:
            raise ValueError("Unexpected row date or source.")
        revenue = Decimal(str(row["revenue"]))
        totals[row["source"]] += revenue
        if row["source"] == "GoFrugal" and row.get("vow_violation"):
            violation_revenue += revenue
    def money(value):
        return str(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    subtotals = {key: money(value) for key, value in totals.items()}
    return {"unit": unit, "report_date_IST": str(day), "intraday": partial,
            "vow_excluded": True, "basis": "before GST",
            "gofrugal_vow_violation_bills": vow_violation_bill_count(rows),
            "total": money(sum(map(Decimal, subtotals.values()))),
            "source_totals": subtotals, "snapshot_times_IST": snapshots,
            "matched_untagged_deduction": money(violation_revenue),
            "corrected_gofrugal": money(totals["GoFrugal"] - violation_revenue),
            "corrected_total": money(sum(totals.values()) - violation_revenue)}


def madurai(root, day):
    import daily_sales_dashboard as dashboard
    import gofrugal_download as gf
    import vetbuddy_download as vb
    from cloud_master_config import decrypt_bundle

    decrypt_bundle(ROOT / "encrypted/cloud-masters.fernet",
                   os.environ["SANCHU_CLOUD_MASTER_KEY"], root)
    dashboard.MASTERS = root / "Masters"
    args = SimpleNamespace(headless=True, login=False, refresh=True,
                           test_relogin=False, diagnose=False)
    for module, label in ((vb, "vetbuddy"), (gf, "gofrugal")):
        module.ROOT = root
        module.PRIVATE = root / (label + "-private")
        module.OUT = root / label
        (module.PRIVATE / "chrome-profile").mkdir(parents=True, mode=0o700)
    vb.run(args, [(day, day)])
    gf.run(args, day, day)
    vet = vb.OUT / f"Vetbuddy_Madurai_{day}_to_{day}.xls"
    span = json.loads((gf.OUT / f"GoFrugal_3123_{day}_to_{day}.json").read_text())
    name = span["file_name"]
    if Path(name).name != name:
        raise ValueError("Unexpected GoFrugal export name.")
    retail = gf.OUT / name
    if hashlib.sha256(retail.read_bytes()).hexdigest() != span["sha256"]:
        raise ValueError("GoFrugal export failed checksum validation.")
    rows, coverage, _, sources, _ = dashboard.load_sources([vet], [retail])
    if not dashboard.covered(coverage, day, day):
        raise ValueError("Both exports must cover the requested day.")
    return rows, sources


def coimbatore(root, day):
    from coimbatore_sales_pilot import download
    rows, _, sources = download(root, day, day)
    return rows, sources


def main():
    started = datetime.now(IST).replace(microsecond=0)
    unit = os.environ.get("UNIT", "")
    stage = "validating request"
    try:
        day, partial = request(unit, os.environ.get("SALES_DATE", ""), started)
        stage = "checking source access"
        from cloud_credentials import credentials
        for service in ("VETBUDDY", "GOFRUGAL"):
            credentials(service).clear()
        stage = "fetching and validating both source exports"
        os.umask(0o077)
        for key in ("DEBUG", "PWDEBUG"):
            os.environ.pop(key, None)
        with TemporaryDirectory(prefix="sanchu-unit-sales-") as tmp, open(os.devnull, "w") as quiet:
            with redirect_stdout(quiet), redirect_stderr(quiet):
                rows, provenance = (madurai if unit == "Madurai" else coimbatore)(Path(tmp), day)
            stage = "validating unit totals and source times"
            report = result(unit, day, partial, rows, provenance, started)
        print("UNIT_SALES_RESULT " + json.dumps(report, separators=(",", ":")), flush=True)
    except Exception as error:
        print(f"Sales lookup stopped while {stage} ({type(error).__name__}); no total published.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
