from datetime import timedelta
"""Reconcile GoFrugal sales, returns, and wastage for the two MIS units."""
import csv
import json
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path


KOM_CATEGORIES = {
    **dict.fromkeys(("MEDICINE", "INTERNAL MEDICINE", "FEED", "WELLNESS", "GRAVY", "SNACKS"), "consultation_cogs"),
    "GROOMING": "grooming_cogs",
    "HYGIENE": "cleaning_supplies",
    "STATIONARY": "office_supplies",
}
AMOUNTS = ("sales_before_gst", "returns_wot", "vow_sales_before_gst", "vow_returns_wot",
           "product_cost_wot_as_exported", "consultation_cogs", "grooming_cogs",
           "cleaning_supplies", "office_supplies", "unmapped_wastage_wot", "vow_wastage_wot")


def is_vow_wastage(value):
    from daily_sales_rules import canonical

    return "vet on wheel" in canonical(value)


def vet_vow_phones(files, first, last):
    from daily_sales_rules import excel_rows, exclude_vow_invoices, is_vow_service, normalized_phone, report_date, text

    result = {}
    for unit, path in files.items():
        rows = excel_rows(path)
        header = next(i for i, row in enumerate(rows[:12]) if "Invoice #" in row)
        if not {"Date", "Invoice #", "Services and Goods", "Primary Phone"}.issubset(rows[header]):
            raise ValueError("VetBuddy export is missing the VOW phone audit fields.")
        records = []
        phones = defaultdict(set)
        for index, values in enumerate(rows[header + 1:], header + 2):
            source = dict(zip(rows[header], values))
            serial = source.get("Sr No.", source.get("Sr No"))
            if not text(serial).isdigit():
                continue
            day = report_date(source["Date"])
            bill = text(source["Invoice #"])
            if not bill or not first <= day <= last:
                raise ValueError("VetBuddy audit found an invalid invoice or date.")
            phone = normalized_phone(source["Primary Phone"])
            if phone:
                phones[day, bill].add(phone)
            records.append({
                "source": "Vetbuddy", "row": index, "date": day, "bill": bill,
                "name": source["Services and Goods"],
                "revenue": 0,
            })
        if unit == "Madurai":
            vow = set()
            exclude_vow_invoices(records, [], excluded_bills=vow)
        else:
            vow = {(row["date"], row["bill"]) for row in records if is_vow_service(row["name"])}
        result[unit] = {(day, phone) for day, bill in vow for phone in phones[day, bill]}
    return result


def read_sales(path, *, include_costs=True):
    from daily_sales_rules import po_number_header
    from closing_stock_validation import header

    for encoding in ("utf-8-sig", "cp1252"):
        try:
            with path.open(encoding=encoding, newline="") as handle:
                rows = list(csv.reader(handle))
            break
        except UnicodeDecodeError:
            continue
    header_index, titles = next((i, row) for i, row in enumerate(rows[:15]) if "Outlet Name" in row)
    cost = [i for i, title in enumerate(titles)
            if header(title) in {"costwot", "costvaluewot", "cost(wot)", "costvalue(wot)"}]
    if include_costs and len(cost) != 1:
        raise ValueError("3123 must contain one Cost WOT column.")
    pos = {name: titles.index(name) for name in
           ("Outlet Name", "Bill Dt.", "Bill No", "Item Amt BeforeGST", "Sold Qty")}
    pos["po"] = titles.index(po_number_header(titles))
    if include_costs:
        pos["cost"] = cost[0]
    return titles, pos, [row for row in rows[header_index + 1:] if row and row[0].strip()]


def reconcile(sales_path, returns, wastage, master, first, last, *, vow_phones=None, include_costs=True, product_costs=None):
    from closing_stock_validation import code_text, columns, field_date, number, header
    from daily_sales_rules import RETAIL_PHONE_COLUMNS, canonical, has_vow_po, retail_phones
    from sales_mis_archive import UNITS

    by_outlet = {canonical(outlet): unit for unit, outlet in UNITS.items()}
    totals = {unit: defaultdict(Decimal) for unit in UNITS}
    daily = defaultdict(lambda: [Decimal(0), Decimal(0)])
    flags = {unit: Counter() for unit in UNITS}
    bills = {}
    sales = []
    titles, pos, rows = read_sales(sales_path, include_costs=include_costs)
    if product_costs is not None:
        item_code, item_name = (titles.index(field) for field in ("ItemCode", "Item Name"))
    product_sales = defaultdict(lambda: [Decimal(0), Decimal(0)])
    violations = defaultdict(set)
    if vow_phones is not None and not set(RETAIL_PHONE_COLUMNS).intersection(titles):
        raise ValueError("3123 is missing phone columns required to audit VOW billing.")

    def transaction_date(value, datemode):
        day = field_date(value, datemode)
        if not first <= day <= last:
            raise ValueError("GoFrugal transaction date is outside the verification period.")
        return day

    for row in rows:
        unit = by_outlet.get(canonical(row[pos["Outlet Name"]]))
        if not unit:
            continue
        day = transaction_date(row[pos["Bill Dt."]], 0)
        bill = code_text(row[pos["Bill No"]])
        if not bill:
            raise ValueError("3123 is missing a sales bill number.")
        sales_key = (unit, day, bill)
        bills[sales_key] = bills.get(sales_key, False) or has_vow_po(row[pos["po"]])
        sales.append((sales_key, row))

    for key, row in sales:
        unit, day, bill = key
        if vow_phones is not None and not bills[key]:
            phones = retail_phones(dict(zip(titles, row)))
            if any((day, phone) in vow_phones[unit] for phone in phones):
                violations[unit].add((day, bill))

    for key, row in sales:
        unit, day, bill = key
        value = number(row[pos["Item Amt BeforeGST"]], "3123 Item Amt BeforeGST")
        quantity = number(row[pos["Sold Qty"]], "3123 Sold Qty")
        if value < 0 or quantity < 0:
            raise ValueError("3123 contains a negative sales line. Review it for returns before using 3126.")
        if bills[key] or (day, bill) in violations[unit]:
            totals[unit]["vow_sales_before_gst"] += value
        else:
            totals[unit]["sales_before_gst"] += value
            daily[day, unit][0] += value
            if include_costs:
                cost = number(row[pos["cost"]], "3123 Cost WOT")
                totals[unit]["product_cost_wot_as_exported"] += cost
                if product_costs is not None:
                    key = (str(day), unit, code_text(row[item_code]), str(row[item_name]).strip())
                    product_costs[key] = product_costs.get(key, Decimal(0)) + cost
                    product_sales[key][0] += quantity
                    product_sales[key][1] += value

    fields = ("Outlet Name", "Return Date", "Sold Billdate", "Sold Billno", "Return value(WOT)")
    c = columns(returns, fields)
    for row in returns[3]:
        unit = by_outlet.get(canonical(row[c["Outlet Name"]]))
        if not unit:
            continue
        return_day = transaction_date(row[c["Return Date"]], returns[4])
        amount = number(row[c["Return value(WOT)"]], "3126 Return Value(WOT)")
        if amount < 0:
            raise ValueError("3126 contains a negative return value. Review the source sign convention.")
        try:
            sold_day = field_date(row[c["Sold Billdate"]], returns[4])
        except ValueError:
            sold_day = None
        sold_bill = code_text(row[c["Sold Billno"]])
        original = bills.get((unit, sold_day, sold_bill))
        if original is None:
            flags[unit]["return_lines_without_original_bill"] += 1
        is_vow = original or (sold_day, sold_bill) in violations[unit]
        totals[unit]["vow_returns_wot" if is_vow else "returns_wot"] += amount
        if not is_vow:
            daily[return_day, unit][1] += amount

    detail = defaultdict(Decimal)
    wastage_daily = defaultdict(Decimal)
    if include_costs:
        item_names, categories = {}, {}
        name_index = master[2].get(header("Item Name"))
        category_index = next((master[2][header(k)] for k in ("Item Category", "Category Name", "Category")
                               if header(k) in master[2]), None)
        c = columns(master, ("Item Code", "KOM"))
        by_code = {}
        for row in master[3]:
            code = code_text(row[c["Item Code"]])
            if not code:
                continue
            kom = " ".join(str(row[c["KOM"]]).upper().split())
            if code in by_code and by_code[code] != kom:
                raise ValueError("13033 contains conflicting KOM values for an item code.")
            by_code[code] = kom
            if name_index is not None:
                item_names[code] = str(row[name_index] or "").strip()
            if category_index is not None:
                categories[code] = " ".join(str(row[category_index] or "").upper().split())
        if not by_code:
            raise ValueError("13033 contains no Item Master entries.")

        def group(code):
            return categories.get(code) or by_code.get(code) or "Unmapped"

        if product_costs is not None:
            for (day, unit, code, name), amount in product_costs.items():
                detail[day, unit, "Product", group(code), code, name] += amount

        c = columns(wastage, ("OUTLET NAME", "Tran Date", "ItemCode", "Reason", "Wastage Value(WOT)"))
        for row in wastage[3]:
            outlet = canonical(row[c["OUTLET NAME"]])
            unit = by_outlet.get(outlet)
            if not unit and is_vow_wastage(outlet):
                unit = next((candidate for candidate in UNITS if canonical(candidate) in outlet), None)
            if not unit:
                continue
            day = transaction_date(row[c["Tran Date"]], wastage[4])
            cost = number(row[c["Wastage Value(WOT)"]], "3218 Wastage Value(WOT)")
            reason = canonical(row[c["Reason"]])
            if is_vow_wastage(outlet) or is_vow_wastage(reason):
                totals[unit]["vow_wastage_wot"] += cost
                wastage_daily[str(day),unit,"VOW"] += cost
                continue
            category = KOM_CATEGORIES.get(by_code.get(code_text(row[c["ItemCode"]])))
            if category is None:
                flags[unit]["wastage_lines_with_unmapped_kom"] += 1
                category = "unmapped_wastage_wot"
            totals[unit][category] += cost
            label={"consultation_cogs":"Clinical","grooming_cogs":"Grooming","cleaning_supplies":"Cleaning supplies","office_supplies":"Office supplies","unmapped_wastage_wot":"Unmapped"}[category]
            wastage_daily[str(day),unit,label] += cost
            if category == "consultation_cogs" and product_costs is not None:
                code = code_text(row[c["ItemCode"]])
                detail[str(day), unit, "Clinical", group(code), code, item_names.get(code) or code] += cost

    sales_keys = ("sales_before_gst", "returns_wot", "vow_sales_before_gst", "vow_returns_wot")
    amount_keys = AMOUNTS if include_costs else sales_keys
    summary = {}
    for unit, values in totals.items():
        values["net_retail_before_gst"] = values["sales_before_gst"] - values["returns_wot"]
        summary[unit] = {key: format(values[key], "f") for key in (*amount_keys, "net_retail_before_gst")}
        if vow_phones is not None:
            summary[unit]["vow_violation_bills"] = len(violations[unit])
        summary[unit]["review"] = dict(flags[unit])
    extra = {}
    if include_costs and product_costs is not None:
        for unit in UNITS:
            for dept, field in (("Clinical", "consultation_cogs"), ("Product", "product_cost_wot_as_exported")):
                amount = sum(value for key, value in detail.items() if key[1:3] == (unit, dept))
                if amount != totals[unit][field]:
                    raise ValueError("Portal COGS detail differs from verified totals.")
        extra["cost_lines"] = [[*key, str(value)] for key, value in sorted(detail.items())]
        for unit in UNITS:
            if sum(v for k,(q,v) in product_sales.items() if k[1]==unit)!=totals[unit]["sales_before_gst"]:
                raise ValueError("Product ranking does not reconcile to eligible 3123 gross sales.")
        extra["product_sales"] = [[*key,str(q),str(v)] for key,(q,v) in sorted(product_sales.items())]
        extra["product_coverage"] = [[str(first+timedelta(days=i)),unit] for i in range((last-first).days+1) for unit in UNITS]
    if include_costs:extra["wastage"] = [[*key,str(amount)] for key,amount in sorted(wastage_daily.items())]
    return {**extra, "from": first.isoformat(), "to": last.isoformat(), "units": summary,
            "daily": [[str(day), unit, format(sold, "f"), format(returned, "f")]
                      for (day, unit), (sold, returned) in sorted(daily.items())]}


def write_summary(root: Path, summary):
    path = root / "GoFrugal_finance_summary.json"
    path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


