"""Take the category of newly created items from GoFrugal's Item Master (report 13033).

The approved encrypted master always wins. The report is only opened when the sales
export contains an item code that the approved master does not have.
"""
import csv
import json
from tempfile import TemporaryDirectory
from pathlib import Path

from closing_stock_validation import code_text, columns, header, label, read_report
from daily_sales_rules import canonical, read_master, text
from gofrugal_daily_returns import OUTLETS

REPORT_ID = "13033"
FILE_NAME = "GoFrugal_13033_new_items.json"
EXPORT_SECONDS = 120
NO_CATEGORY = {"", "-", "0", "na", "n/a", "nil", "none", "null", "unmapped"}


def new_codes(sales_path, known):
    """Item codes sold by the two units that the approved master does not have."""
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            with Path(sales_path).open(encoding=encoding, newline="") as handle:
                rows = list(csv.reader(handle))
            break
        except UnicodeDecodeError:
            continue
    start = next(i for i, row in enumerate(rows[:15]) if {"Outlet Name", "ItemCode"}.issubset(row))
    outlet, item = (rows[start].index(name) for name in ("Outlet Name", "ItemCode"))
    codes = {text(row[item]) for row in rows[start + 1:]
             if len(row) > max(outlet, item) and canonical(row[outlet]) in OUTLETS}
    return sorted(codes - set(known) - {""})


def find_items(report, wanted):
    """Return the name and KOM of each wanted code, and the codes GoFrugal cannot categorise."""
    fields = columns(report, ("Item Code", "KOM"))
    name = report[2].get(header("Item Name"))
    found = {}
    for row in report[3]:
        code = code_text(row[fields["Item Code"]])
        if code in wanted:
            found.setdefault(code, []).append(
                (label(row[fields["KOM"]]), label(row[name]) if name is not None else ""))
    items = {}
    for code, entries in found.items():
        # A blank or conflicting category is left for a person to decide.
        if len({canonical(kom) for kom, _ in entries}) == 1 and canonical(entries[0][0]) not in NO_CATEGORY:
            items[code] = {"kom": entries[0][0], "name": entries[0][1]}
    return items, sorted(set(wanted) - set(items))


def download(browser, context, tab, sales_path, known, folder):
    """Save the details of new items. A failure leaves them unmapped and never stops the sales export."""
    target = Path(folder) / FILE_NAME
    target.unlink(missing_ok=True)
    codes = []
    try:
        codes = new_codes(sales_path, known)
        if not codes:
            return
        browser.progress("new item codes sold; opening GoFrugal Item Master 13033")
        import closing_stock_download as stock

        frame = stock.open_report(browser, context, tab, REPORT_ID)
        with TemporaryDirectory(prefix="gofrugal-items-", dir=folder) as temporary:
            source = Path(temporary) / "13033_source.xls"
            stock.export(browser, frame, source, browser.ExportBudget(EXPORT_SECONDS))
            items, missing = find_items(read_report(source.name, source.read_bytes()), set(codes))
        browser.write_json(target, {"items": items, "missing": missing})
    except Exception as error:
        browser.progress("GoFrugal Item Master was not read (" + type(error).__name__ + ")")
        browser.write_json(target, {"items": {}, "missing": codes})


def adopt(folder, master_path):
    """Add the saved items to this run's copy of the item master. Returns lines for the log."""
    source = Path(folder) / FILE_NAME
    if not source.is_file():
        return []
    data = json.loads(source.read_text(encoding="utf-8"))
    master = read_master(master_path)
    spelling = {canonical(kom): kom for _, kom, _ in master.values()}
    added = {code: dict(item, kom=spelling.get(canonical(item["kom"]), item["kom"]))
             for code, item in sorted(data["items"].items()) if code not in master}
    if added:
        with master_path.open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            titles, rows = reader.fieldnames, list(reader)
        rows += [{"Item Code": code, "Item Name": item["name"], "KOM": item["kom"]}
                 for code, item in added.items()]
        with master_path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, titles, restval="", extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
    lines = [f"new item {code} takes its GoFrugal category {item['kom']}" for code, item in added.items()]
    if data["missing"]:
        lines.append("new items without a usable GoFrugal category: " + ", ".join(data["missing"][:20]))
    return lines
