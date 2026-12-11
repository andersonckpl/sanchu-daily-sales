"""Build a private, offline browser Q&A view from verified MIS aggregates."""
import argparse
import json
import os
from collections import defaultdict
from contextlib import redirect_stdout
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from sales_mis_archive import DAY, IST, UNITS, coverage, days, index_cipher, retail_exports

TEMPLATE = Path(__file__).with_name("mis_portal")


def decimal(value):
    number = Decimal(str(value))
    if not number.is_finite():
        raise ValueError("An archived amount is invalid.")
    return number


def snapshot(archive, first, last, finance=None):
    covered = coverage(archive)
    if first > last or not set(days(first, last)).intersection(covered):
        raise ValueError("No archived dates overlap the selected portal range.")

    doctors = defaultdict(lambda: [Decimal(0), 0])
    services = defaultdict(lambda: [Decimal(0), Decimal(0)])
    categories = defaultdict(Decimal)
    first_key, last_key = first.isoformat(), last.isoformat()
    cipher = index_cipher()
    for path in sorted(archive.glob("*/*/*.fernet")):
        low, high = map(date.fromisoformat, path.stem.split("_"))
        if high < first or low > last:
            continue
        data = json.loads(cipher.decrypt(path.read_bytes()))
        for day, unit, doctor, revenue, pets in data["doctor_days"]:
            if first_key <= day <= last_key and unit in UNITS:
                row = doctors[day, unit, doctor]
                row[0] += decimal(revenue)
                row[1] += int(pets)
        for day, unit, _, _, service, category, _, qty, sold, returned, vow, *_ in data["service_lines"]:
            if not first_key <= day <= last_key or unit not in UNITS or vow:
                continue
            revenue = decimal(sold) - decimal(returned)
            categories[day, unit, category or "Unclassified"] += revenue
            if service:
                row = services[day, unit, service]
                row[0] += revenue
                row[1] += decimal(qty)
    return {
        "version": 1,
        "window": [first_key, last_key],
        "coverage": [day.isoformat() for day in days(first, last) if day in covered],
        "units": list(UNITS),
        "doctors": [[*key, str(amount), count] for key, (amount, count) in sorted(doctors.items())],
        "services": [[*key, str(amount), str(qty)] for key, (amount, qty) in sorted(services.items())],
        "categories": [[*key, str(amount)] for key, amount in sorted(categories.items())],
        "finance": finance,
    }


def render(data, output):
    # A report label can contain HTML. Preserve the JSON while preventing tags from ending the script element.
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    html = (TEMPLATE / "portal.html").read_text(encoding="utf-8")
    html = html.replace("/* PORTAL_CSS */", (TEMPLATE / "portal.css").read_text(encoding="utf-8"))
    html = html.replace("// PORTAL_JS", (TEMPLATE / "portal.js").read_text(encoding="utf-8"))
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(html.replace("PORTAL_DATA", payload), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--start", type=date.fromisoformat)
    parser.add_argument("--end", type=date.fromisoformat)
    parser.add_argument("--finance", action="store_true")
    args = parser.parse_args()
    last = args.end or datetime.now(IST).date() - DAY
    first = args.start or last.replace(day=1)
    if first > last or last >= datetime.now(IST).date():
        parser.error("Use an ordered range containing completed IST report dates.")
    os.umask(0o077)
    data = snapshot(args.archive, first, last)
    if args.finance:
        if (last - first).days >= 28:
            parser.error("GoFrugal finance verification supports up to 28 completed days per export.")
        with TemporaryDirectory(prefix="mis-portal-finance-") as temp, open(os.devnull, "w") as quiet:
            try:
                with redirect_stdout(quiet):
                    _, data["finance"] = retail_exports(Path(temp), first, last)
            except Exception as exc:
                raise SystemExit(f"GoFrugal finance verification stopped ({type(exc).__name__}).") from None
    render(data, args.output)
    print(f"Private portal created for {first} through {last}. VetBuddy coverage: {len(data['coverage'])} days.")
    if data["finance"]:
        print("GoFrugal finance was verified for the selected range.")


if __name__ == "__main__":
    main()
