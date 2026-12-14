"""Download and reconcile GoFrugal 3126 for Daily Sales scorecards."""
from datetime import date
from decimal import Decimal
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from closing_stock_validation import code_text, columns, field_date, number, read_report
from daily_sales_rules import canonical


FIELDS = ("Outlet Name", "Return Date", "Sold Billdate", "Sold Billno", "Return value(WOT)")
OUTLETS = {"sanchu madurai", "sanchu coimbatore"}


def manifest_path(folder, first, last):
    return folder / f"GoFrugal_3126_{first}_to_{last}.json"


def report_rows(report, first, last):
    period = rf"\bfrom\s+{first:%d-%m-%Y}\s+(?:to\s+)?{last:%d-%m-%Y}\b"
    if "all shop name" not in report[1].casefold() or not re.search(period, report[1], re.I):
        raise ValueError("GoFrugal 3126 did not confirm the requested dates and all-shop scope.")
    fields = columns(report, FIELDS)
    rows = []
    for row in report[3]:
        outlet = canonical(row[fields["Outlet Name"]])
        if outlet not in OUTLETS:
            continue
        day = field_date(row[fields["Return Date"]], report[4])
        amount = number(row[fields["Return value(WOT)"]], "3126 Return value(WOT)")
        if not first <= day <= last or amount < 0:
            raise ValueError("GoFrugal 3126 has a return outside the period or with an unexpected sign.")
        try:
            sold_day = field_date(row[fields["Sold Billdate"]], report[4])
        except ValueError:
            sold_day = None
        rows.append({"outlet": outlet, "date": str(day), "sold_day": str(sold_day) if sold_day else None,
                     "sold_bill": code_text(row[fields["Sold Billno"]]), "amount": str(amount)})
    return rows


def download(browser, context, tab, first, last, folder):
    import closing_stock_download as stock
    from sales_mis_archive import confirm_empty_report, report_has_rows

    frame = stock.open_report(browser, context, tab, "3126")
    stock.select_all_shops(browser, frame, "3126")
    browser.date_range(frame, first, last)
    if report_has_rows(browser, frame, browser.ExportBudget(300)):
        with TemporaryDirectory(prefix="gofrugal-returns-", dir=folder) as temporary:
            target = Path(temporary) / "3126_source.xls"
            stock.export(browser, frame, target, browser.ExportBudget(300))
            report = read_report(target.name, target.read_bytes())
    else:
        report = confirm_empty_report(stock, frame, "3126", first, last)
    rows = report_rows(report, first, last)
    browser.write_json(manifest_path(folder, first, last),
                       {"report": "3126", "first": str(first), "last": str(last), "rows": rows})


def read_range(path, first, last, outlet):
    data = json.loads(path.read_text(encoding="utf-8"))
    if (data.get("report"), data.get("first"), data.get("last")) != ("3126", str(first), str(last)):
        raise ValueError("GoFrugal returns do not cover the requested sales period.")
    returns = []
    for row in data["rows"]:
        if row["outlet"] != canonical(outlet):
            continue
        day = date.fromisoformat(row["date"])
        sold_day = date.fromisoformat(row["sold_day"]) if row["sold_day"] else None
        amount = number(row["amount"], "3126 Return value(WOT)")
        if not first <= day <= last or amount < 0:
            raise ValueError("Invalid GoFrugal return date or amount.")
        returns.append((day, sold_day, row["sold_bill"], amount))
    return returns


def adjustments(records, excluded_sales, returns):
    """Apply returns on the return date, inheriting VOW status from the original bill."""
    from closing_stock_validation import code_text

    unit_bills = {(row["date"], code_text(row["bill"])) for row in records
                  if row["source"] == "GoFrugal" and not row.get("manual_adjustment")}
    vow_bills = {(row["date"], code_text(row["bill"])) for row in excluded_sales}
    daily_totals = {}
    unmatched = []
    for day, sold_day, sold_bill, amount in returns:
        key = (sold_day, code_text(sold_bill))
        if key in vow_bills:
            continue
        if key not in unit_bills:
            unmatched.append(day)
        daily_totals[day] = daily_totals.get(day, Decimal("0")) + amount
    rows = [{"source": "GoFrugal", "date": day, "bill": "", "category": "Sales returns",
             "revenue": -float(amount), "qty": 0, "visit": False}
            for day, amount in sorted(daily_totals.items()) if amount]
    return rows, unmatched
