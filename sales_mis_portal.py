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
from unittest.mock import patch

from sales_mis_archive import DAY, IST, UNITS, coverage, days, index_cipher, retail_exports, vet_exports, vet_index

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

    cipher = index_cipher()
    indexes = []
    for path in sorted(archive.glob("*/*/*.fernet")):
        low, high = map(date.fromisoformat, path.stem.split("_"))
        if high >= first and low <= last:
            indexes.append(json.loads(cipher.decrypt(path.read_bytes())))
    return aggregate(indexes, first, last, covered, finance)


def aggregate(indexes, first, last, covered, finance=None):
    from portal_metrics import traffic
    from daily_sales_rules import canonical, is_vow_service, vow_vaccine_missing_visit

    doctors = defaultdict(lambda: [Decimal(0), 0])
    services = defaultdict(lambda: [Decimal(0), Decimal(0)])
    categories = defaultdict(Decimal)
    vet_finance = defaultdict(lambda: [Decimal(0), Decimal(0)])
    first_key, last_key = first.isoformat(), last.isoformat()
    invoices = defaultdict(set)
    grooming = {}
    for data in indexes:
        for day, unit, rows in data.get("grooming_days", []):
            if first_key <= day <= last_key and unit in UNITS:
                grooming[day, unit] = rows
        for day, unit, doctor, revenue, pets in data["doctor_days"]:
            if first_key <= day <= last_key and unit in UNITS:
                row = doctors[day, unit, doctor]
                row[0] += decimal(revenue)
                row[1] += int(pets)
        for day, unit, _, _, service, category, _, qty, sold, returned, vow, invoice, *_ in data["service_lines"]:
            if not first_key <= day <= last_key or unit not in UNITS:
                continue
            invoices[day, unit, invoice, vow].add(service)
            if vow:
                continue
            gross, returns = decimal(sold), decimal(returned)
            vet_finance[day, unit][0] += gross
            vet_finance[day, unit][1] += returns
            revenue = gross - returns
            categories[day, unit, category or "Unclassified"] += revenue
            if service:
                row = services[day, unit, service]
                row[0] += revenue
                row[1] += decimal(qty)
    reviews = defaultdict(lambda: [0, 0, set()])
    for (day, unit, _, vow), names in invoices.items():
        if vow:
            if vow_vaccine_missing_visit(names):
                reviews[day, unit][0] += 1
        else:
            unexpected = {name for name in names if "vow" in canonical(name) and not is_vow_service(name)}
            if unexpected:
                review = reviews[day, unit]
                review[1] += 1
                review[2].update(unexpected)
    return {
        "version": 3,
        **traffic(indexes, first_key, last_key),
        "window": [first_key, last_key],
        "coverage": [day.isoformat() for day in days(first, last) if day in covered],
        "units": list(UNITS),
        "doctors": [[*key, str(amount), count] for key, (amount, count) in sorted(doctors.items())],
        "services": [[*key, str(amount), str(qty)] for key, (amount, qty) in sorted(services.items())],
        "categories": [[*key, str(amount)] for key, amount in sorted(categories.items())],
        "finance": finance,
        "vet_finance": [[*key, str(sold), str(returned)] for key, (sold, returned) in sorted(vet_finance.items())],
        "grooming": [[day, unit, rows] for (day, unit), rows in sorted(grooming.items())],
        "vow_reviews": [[day, unit, vaccine, unexpected, sorted(names)]
                        for (day, unit), (vaccine, unexpected, names) in sorted(reviews.items())],
    }


def coimbatore_sources(source_exports, sales_file, masters):
    import csv

    from coimbatore_sales_pilot import enrich_scorecard_records, hospital_groups, retail_groups, split

    with sales_file.open(encoding="utf-8-sig", newline="") as handle:
        retail = retail_groups(list(csv.reader(handle)))
    records = []
    audit = {"Vetbuddy": set(), "GoFrugal": defaultdict(set), "hospital_phones": defaultdict(set)}
    for files, first, last in source_exports:
        interval_retail = {key: lines for key, lines in retail.items() if first <= key[0] <= last}
        hospital = hospital_groups(files["VetBuddy_Coimbatore.xls"])
        regular, _ = split(hospital, interval_retail, first, last, review_audit=audit, require_activity=False)
        records.extend(regular)
    enrich_scorecard_records(records, masters, [])
    return records, audit


def add_clinical_abv(data, unit, rows, retail, first, last, *, audit, returns, phones, hidden=(), roster=None):
    from portal_metrics import people
    from daily_review_scorecard import NIGHT_TOTAL, PAISE, summarize

    for day in days(first, last):
        stamp = day.isoformat()
        doctors, totals, _, _, _, labels = summarize(rows, day, day, retail=retail, roster=roster)
        people(data, unit, rows, retail, day, labels, hidden, roster, audit, returns, phones)
        visits, abv = totals["Clinical"]
        revenue = (abv * visits).quantize(PAISE) if visits else Decimal(0)
        data["unit_abv"].append([stamp, unit, str(revenue), visits])
        for doctor, (pet_days, doctor_abv) in doctors["Clinical"].items():
            if doctor != NIGHT_TOTAL and doctor not in hidden and pet_days:
                net = (doctor_abv * pet_days).quantize(PAISE)
                data["doctors"].append([stamp, unit, labels[doctor], str(net), pet_days])


def retrieve(stage, operation, attempts=3):
    import sys, traceback, time
    for i in range(attempts):
        print(f"{stage} attempt {i+1}", file=sys.stderr, flush=True)
        try:
            return operation()
        except Exception as exc:
            where=traceback.extract_tb(exc.__traceback__)[-1]
            print(f"{stage} {type(exc).__name__} at {Path(where.filename).name} line {where.lineno}",file=sys.stderr,flush=True)
            if i+1==attempts:
                raise
            time.sleep(20*(i+1))


def shared_bills(root, first, last):
    import daily_review_retail as retail
    from coimbatore_sales_pilot import OUTLET
    result = ({}, {})
    start=first
    while start<=last:
        end=min(start+15*DAY,last)
        def read():
            with TemporaryDirectory(dir=root,ignore_cleanup_errors=True) as folder:
                path=Path(folder)
                madurai=retail.download_doctor_report(path,start,end)
                f=path/"3111_source.xls"
                cbe=retail.doctor_bills_from_report(retail.read_report(f.name,f.read_bytes()),start,end,OUTLET)
                return madurai,cbe
        for dest,bills in zip(result,retrieve(f"3111 {start} to {end}",read)):
            dest.update(bills)
        start=end+DAY
    return result


MEDICINE_GROUPS={"MEDICINE","INTERNAL MEDICINE"}


# GoFrugal 3111 spellings that neither the doctor master nor VetBuddy resolves,
# matched by code to the provisional upload. Keys are doctor_alias() values. Labels only: ABV is unchanged.
RETAIL_DOCTOR_NAMES={
    "Madurai":{"jaianushiya":"Dr Jaianusiya S P00194"},
    "Coimbatore":{"unnimaya":"Dr Unnimaya T P P00185","akhil":"Dr Akhil P00092"},
}


def doctor_labels(rows,roles,unit):
    """Names that identify exactly one doctor on a 3111 bill."""
    from daily_review_retail import doctor_alias, doctor_id
    from collections import defaultdict
    names={doctor_alias(src):display for src,(display,role) in roles.items() if role=="Doctor"}
    names.update({doctor_alias(display):display for display,role in roles.values() if role=="Doctor"})
    # The doctor master does not cover every unit. Fall back to the verified VetBuddy
    # doctors in these rows, and never guess when one alias fits two doctors.
    staff,codes=defaultdict(set),{}
    for row in rows:
        if row["source"]=="Vetbuddy" and row.get("role")=="Doctor":
            code=doctor_id(row["doctor"])
            codes.setdefault(code,row["doctor"])
            for name in (row["doctor"],row.get("raw_doctor")):
                if name and (alias:=doctor_alias(name)):staff[alias].add(code)
    for alias,found in staff.items():
        if len(found)==1:names.setdefault(alias,codes[next(iter(found))])
    names.update(RETAIL_DOCTOR_NAMES.get(unit,{}))
    return names


def bill_label(lines,ref,names):
    gross=sum(decimal(r["revenue"]) for r in lines)
    qty=sum(decimal(r["qty"]) for r in lines)
    if not ref or abs(gross-sum(v for _,v,_ in ref))>Decimal(".01") or qty!=sum(q for _,_,q in ref):return "Unreconciled"
    aliases={n for n,_,_ in ref}
    if len(aliases)>1:return "Mixed doctors"
    name=next(iter(aliases))
    if name=="walkin":return "Walk-in"
    return "Unassigned" if name in ("","0","doctor") else names.get(name,"Unmapped doctor")


def doctor_product_rows(rows,reference,roles,unit,first,last,finance):
    """Medicines billed per doctor label: quantity and value before GST and returns.

    Uses the same bill check as billing_rows, so a product is credited to a doctor
    only when 3111 and 3123 agree on the whole bill. Nothing else is guessed.
    """
    from collections import defaultdict
    names=doctor_labels(rows,roles,unit)
    medicines={r[4] for r in finance.get("cost_lines",[]) if r[2]=="Product" and r[3] in MEDICINE_GROUPS}
    # Coimbatore rows carry the item code only, so take the name from the same 3123 lines.
    titles={r[2]:r[3] for r in finance.get("product_sales",[])}
    buckets=defaultdict(list)
    for row in rows:
        if (row["source"]=="GoFrugal" and not row.get("vow_violation") and not row.get("manual_adjustment")
                and first<=row["date"]<=last):
            buckets[row["date"],row["bill"]].append(row)
    totals=defaultdict(lambda:[Decimal(0),Decimal(0)])
    for (day,bill),lines in buckets.items():
        label=bill_label(lines,reference.get((day,bill),[]),names)
        for row in lines:
            if str(row["item"]) in medicines:
                t=totals[str(day),label,str(row["item"]),titles.get(str(row["item"]),"")]
                t[0]+=decimal(row["qty"]);t[1]+=decimal(row["revenue"])
    # Hold the whole list if any medicine sold that day is missing from it.
    sold=defaultdict(Decimal)
    for day,u,code,_,_,value in finance.get("product_sales",[]):
        if u==unit and code in medicines and str(first)<=day<=str(last):sold[day]+=decimal(value)
    for (day,*_),(_,value) in totals.items():sold[day]-=value
    if any(abs(v)>Decimal(".01") for v in sold.values()):return []
    return [[d,unit,label,code,name,str(q),str(v)] for (d,label,code,name),(q,v) in sorted(totals.items())]


# Doctors who mainly work for Vet on Wheels, as named by the owner on 24 Dec 2026.
# Aliases are doctor_alias() values of the spellings used in GoFrugal and VetBuddy.
VOW_DOCTORS={
    "Madurai":{"P00194":("Dr Jaianusiya S P00194",("jaianushiya","jaianusiya","jaianusiyas"))},
    "Coimbatore":{"P00185":("Dr Unnimaya T P P00185",("unnimaya","unnimayatp"))},
}


def vow_untagged_rows(rows,reference,unit,first,last):
    """Retail bills to review: a VOW doctor's bill counted in unit sales, with no VOW
    tag, on a day that doctor has no clinical line in the unit. A flag, not a finding.

    Zero-value clinical lines such as Prescription Rx count as a visit.
    """
    from daily_review_retail import doctor_alias, doctor_id
    from collections import defaultdict
    doctors=VOW_DOCTORS.get(unit,{})
    names={alias:label for label,aliases in doctors.values() for alias in aliases}
    seen,buckets=set(),defaultdict(list)
    for row in rows:
        if row.get("vow_violation") or not first<=row["date"]<=last:continue
        if row["source"]=="Vetbuddy" and row.get("category")=="Clinical":
            code=doctor_id(row["doctor"])
            found={names.get(doctor_alias(name)) for name in (row["doctor"],row.get("raw_doctor")) if name}
            if code in doctors:found.add(doctors[code][0])
            seen.update((row["date"],label) for label in found if label)
        elif row["source"]=="GoFrugal" and not row.get("manual_adjustment"):
            buckets[row["date"],row["bill"]].append(row)
    labels,totals={label for label,_ in doctors.values()},defaultdict(lambda:[0,Decimal(0)])
    for (day,bill),lines in buckets.items():
        label=bill_label(lines,reference.get((day,bill),[]),names)
        if label in labels and (day,label) not in seen:
            t=totals[str(day),label];t[0]+=1;t[1]+=sum(decimal(r["revenue"]) for r in lines)
    return [[d,unit,"vow_untagged",label,n,str(v)] for (d,label),(n,v) in sorted(totals.items())]


def billing_rows(rows,reference,roles,unit,first,last,finance):
    from collections import defaultdict
    names=doctor_labels(rows,roles,unit)
    buckets=defaultdict(list)
    totals=defaultdict(lambda:[0,Decimal(0)])
    for row in rows:
        if row["source"]!="GoFrugal" or row.get("vow_violation") or not first<=row["date"]<=last:continue
        if row.get("manual_adjustment"):
            totals[str(row["date"]),"VOW adjustment"][1]+=decimal(row["revenue"])
        else:buckets[row["date"],row["bill"]].append(row)
    for (day,bill),lines in buckets.items():
        gross=sum(decimal(r["revenue"]) for r in lines)
        label=bill_label(lines,reference.get((day,bill),[]),names)
        t=totals[str(day),label];t[0]+=1;t[1]+=gross
    for stamp,u,gross,ret in finance["daily"]:
        if u!=unit or not str(first)<=stamp<=str(last):continue
        actual=sum(v for (d,_),(n,v) in totals.items() if d==stamp)
        if abs(actual-decimal(gross))>Decimal(".01"):return []
        if decimal(ret):totals[stamp,"Retail returns"][1]-=decimal(ret)
    return [[d,unit,label,n,str(v)] for (d,label),(n,v) in sorted(totals.items())]


def verified_snapshot(root, first, last, *, include_costs=False, include_billing=False):
    import daily_sales_dashboard as dashboard
    from cloud_master_config import decrypt_bundle
    from daily_review_retail import prepare_clinical_inputs
    from coimbatore_daily_reports import prepare_review_sources
    from daily_sales_rules import roles_file

    historical = os.environ.get("PORTAL_BACKFILL") == "1"
    masters = root / "Masters"
    decrypt_bundle(Path(__file__).with_name("encrypted") / "cloud-masters.fernet",
                   os.environ["SANCHU_CLOUD_MASTER_KEY"], root)
    roles = roles_file(masters / "doctor_master.csv")
    indexes, madurai_vet, source_exports = [], [], []
    start = first
    while start <= last:
        end = min(start + 27 * DAY, last)
        if historical:
            import uuid
            files = retrieve(f"VetBuddy {start}",lambda: vet_exports(root / uuid.uuid4().hex,start,end))
        else:
            files = vet_exports(root / start.isoformat(), start, end)
        indexes.append(vet_index(files, start, end, roles, include_grooming=True))
        source_exports.append((files, start, end))
        madurai_vet.append(files["VetBuddy_Madurai.xls"])
        start = end + DAY

    returns, coimbatore_returns = [], []
    from sales_mis_finance import vet_vow_phones

    vow_phones = {unit: set() for unit in UNITS}
    for files, start, end in source_exports:
        phones = vet_vow_phones({unit: files[f"VetBuddy_{unit}.xls"] for unit in UNITS}, start, end)
        for unit in UNITS:
            vow_phones[unit].update(phones[unit])
    product_costs = {} if include_costs else None
    def pull_retail():
        returns.clear()
        coimbatore_returns.clear()
        if product_costs is not None:
            product_costs.clear()
        folder = root / uuid.uuid4().hex if historical else root
        folder.mkdir(exist_ok=True)
        return retail_exports(folder, first, last, vow_phones=vow_phones,
                              include_costs=include_costs, review_returns=returns, product_costs=product_costs,
                              coimbatore_returns=coimbatore_returns)
    files, finance = retrieve(f"GoFrugal {first}",pull_retail) if historical else pull_retail()
    audit = {}
    with patch.object(dashboard, "MASTERS", masters):
        records, _, _, _, _ = dashboard.load_sources(
            madurai_vet, [files["GoFrugal_3123_Sales.csv"]], review_phone_audit=audit
        )
    data = aggregate(indexes, first, last, set(days(first, last)), finance)
    madurai = finance["units"]["Madurai"]
    adjustments = defaultdict(Decimal)
    for row in records:
        if row.get("manual_adjustment") and first <= row["date"] <= last:
            adjustments[row["date"].isoformat()] += decimal(row["revenue"])
    adjustment = sum(adjustments.values(), Decimal(0))
    if adjustments and "daily" in finance:
        daily = {(day, unit): [decimal(sold), decimal(returned)]
                 for day, unit, sold, returned in finance["daily"]}
        for day, amount in adjustments.items():
            daily.setdefault((day, "Madurai"), [Decimal(0), Decimal(0)])[0] += amount
        finance["daily"] = [[*key, str(sold), str(returned)] for key, (sold, returned) in sorted(daily.items())]
    for field in ("sales_before_gst", "net_retail_before_gst"):
        madurai[field] = str(decimal(madurai[field]) + adjustment)

    coimbatore_rows, coimbatore_audit = coimbatore_sources(source_exports, files["GoFrugal_3123_Sales.csv"], masters)
    data["doctors"] = []
    data["unit_abv"] = []
    data.update(departments=[], bands=[], conversions=[], groom_sales=[], targets={},billing=[],doctor_products=[],highlights=[],wastage=finance.get("wastage",[]))
    start = first
    while start <= last:
        next_month = (start.replace(day=28) + 4 * DAY).replace(day=1)
        end = min(next_month - DAY, last)
        for unit in UNITS:
            target = dashboard.target_data(start, unit=unit, prefer_local=False)["current_monthly"]
            if target is not None:
                data["targets"][unit + "|" + start.strftime("%Y-%m")] = str(target)
        mdu, cbe = shared_bills(root,start,end) if historical or include_billing else (None,None)
        review_rows, retail, hidden, _, phones = prepare_clinical_inputs(
            records, madurai_vet, audit, returns, roles, start, end, verified_bills=mdu
        )
        add_clinical_abv(data, "Madurai", review_rows, retail, start, end, hidden=hidden,
                         audit=audit, returns=returns, phones=phones)
        rows, linked, roster = prepare_review_sources(coimbatore_rows, coimbatore_audit,
                                                       coimbatore_returns, roles, start, end, require_activity=False, verified_bills=cbe)
        add_clinical_abv(data, "Coimbatore", rows, linked, start, end, roster=roster,
                         audit=coimbatore_audit, returns=coimbatore_returns, phones=coimbatore_audit.get("hospital_phones", {}))
        if include_billing:
            data["billing"].extend(billing_rows(review_rows,mdu,roles,"Madurai",start,end,finance))
            data["billing"].extend(billing_rows(rows,cbe,roles,"Coimbatore",start,end,finance))
            data["doctor_products"].extend(doctor_product_rows(review_rows,mdu,roles,"Madurai",start,end,finance))
            data["doctor_products"].extend(doctor_product_rows(rows,cbe,roles,"Coimbatore",start,end,finance))
            data["highlights"].extend(vow_untagged_rows(review_rows,mdu,"Madurai",start,end))
            data["highlights"].extend(vow_untagged_rows(rows,cbe,"Coimbatore",start,end))
            # Lets the portal tell "nothing to flag" from "not checked".
            data["highlight_rules"]=["vow_untagged"]
        start = end + DAY
    data["doctor_sources"] = {unit: "VetBuddy and attributed GoFrugal (3123 and 3111)" for unit in UNITS}
    finance["includes_costs"] = include_costs
    finance["product_costs"] = [[*key, str(amount)] for key, amount in sorted(product_costs.items())] if product_costs is not None else None
    return data


def render(data, output):
    # A report label can contain HTML. Preserve the JSON while preventing tags from ending the script element.
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    html = (TEMPLATE / "portal.html").read_text(encoding="utf-8")
    html = html.replace("/* PORTAL_CSS */", (TEMPLATE / "portal.css").read_text(encoding="utf-8"))
    script = (TEMPLATE / "portal.js").read_text(encoding="utf-8")
    script += "\n" + (TEMPLATE / "reports.js").read_text(encoding="utf-8")
    script += "\n" + (TEMPLATE / "explore.js").read_text(encoding="utf-8")
    html = html.replace("// PORTAL_JS", script)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(html.replace("PORTAL_DATA", payload), encoding="utf-8")


def close_range(today):
    last = today - DAY
    return date(last.year - int(last.month < 4), 4, 1), last


def periods(first, last):
    while first <= last:
        following = (first.replace(day=28) + 4 * DAY).replace(day=1)
        end = min(last, following - DAY, first + 27 * DAY)
        yield first, end
        first = end + DAY


def combine_snapshots(parts):
    """Combine contiguous disjoint extracts only. Never append a stale MTD."""
    from collections import Counter
    from copy import deepcopy

    result = None
    for part in parts:
        start, end = map(date.fromisoformat, part["window"])
        finance = part["finance"]
        if (set(part["coverage"]) != {str(d) for d in days(start, end)}
                or [finance["from"], finance["to"]] != part["window"]
                or set(finance["units"]) != set(UNITS)):
            raise ValueError("Incomplete report coverage")
        if result is None:
            result = deepcopy(part)
            continue
        prior = result["finance"]
        if (date.fromisoformat(result["window"][1]) + DAY != start
                or prior["includes_costs"] != finance["includes_costs"]):
            raise ValueError("Overlapping or incompatible snapshots")
        result["window"][1] = prior["to"] = str(end)
        for key in ("coverage", "traffic", "missing_visits", "items", "doctors", "services",
                    "categories", "vet_finance", "grooming", "vow_reviews", "unit_abv",
                    "departments", "bands", "conversions", "groom_sales"):
            result[key].extend(part[key])
        result.setdefault("okr_events", []).extend(part.get("okr_events", []))
        for key in ("billing","doctor_products","highlights","wastage"):result.setdefault(key,[]).extend(part.get(key,[]))
        # A rule counts as checked only when every extract ran it.
        result["highlight_rules"]=[r for r in result.get("highlight_rules",[]) if r in part.get("highlight_rules",[])]
        result["targets"].update(part["targets"])
        if "cost_lines" in finance or "cost_lines" in prior:
            if "cost_lines" not in finance or "cost_lines" not in prior:
                raise ValueError("Incompatible cost coverage")
            prior["cost_lines"].extend(finance["cost_lines"])
        for key in ("daily", "product_costs"):
            prior[key].extend(finance[key])
        for unit in UNITS:
            dest = prior["units"][unit]
            for key, value in finance["units"][unit].items():
                if key == "review":
                    dest[key] = dict(Counter(dest[key]) + Counter(value))
                elif key == "vow_violation_bills":
                    dest[key] += value
                else:
                    dest[key] = str(decimal(dest[key]) + decimal(value))
    if result is None:
        raise ValueError("Empty refresh")
    return result


def rebuild(first, last, costs):
    def batches():
        if os.environ.get("PORTAL_BACKFILL") == "1":
            pivot=first+14*DAY
            for start,end in [(first,pivot),(pivot+DAY,last)]:
                with TemporaryDirectory(prefix="mis-portal-verified-",ignore_cleanup_errors=True) as temp:
                    yield retrieve(f"Snapshot {start}",lambda:verified_snapshot(Path(temp),start,end,include_costs=costs),1)
            return
        for start, end in periods(first, last):
            with TemporaryDirectory(prefix="mis-portal-verified-") as temp:
                yield verified_snapshot(Path(temp), start, end, include_costs=costs)
    if first.month == last.month and first.year == last.year:
        return combine_snapshots(batches())
    from itertools import groupby
    months = [combine_snapshots(group) for _, group in groupby(batches(),key=lambda x:x["window"][0][:7])]
    combined = combine_snapshots(months)
    combined["month_totals"] = {m["window"][0][:7]:m["finance"]["units"] for m in months}
    return combined


def attach_close(current, token):
    """Read only the matching scheduled close produced on private main."""
    from io import BytesIO
    from zipfile import ZipFile
    from github_scorecard import request

    first = date.fromisoformat(current["window"][0])
    if first.day != 1 or first.month == 4:
        return current
    expected = list(map(str, close_range(first)))
    name = "Sales-MIS-Fiscal-Close"
    artifacts = request(f"/actions/artifacts?name={name}&per_page=12", token)["artifacts"]
    for item in artifacts:
        if item["name"] != name or item["expired"]:
            continue
        ref = item["workflow_run"]
        if ref["head_branch"] != "main" or ref["head_repository_id"] != ref["repository_id"]:
            continue
        run = request(f"/actions/runs/{ref['id']}", token)
        if (run["event"] != "schedule" or run["conclusion"] != "success"
                or run["path"].split("@")[0] != ".github/workflows/sales-mis-portal.yml"
                or datetime.fromisoformat(run["created_at"]).astimezone(IST).date() != first):
            continue
        archive = request(f"/actions/artifacts/{item['id']}/zip", token, binary=True)
        with ZipFile(BytesIO(archive)) as z:
            entry = z.getinfo("Sales-MIS-Portal.html")
            if entry.file_size > 150_000_000:
                raise ValueError("Close exceeds portal size limit")
            raw = z.read(entry).split(b'id="portal-data">', 1)[1].split(b'</script>', 1)[0]
        history = json.loads(raw)
        if history["window"] != expected or history["units"] != current["units"]:
            raise ValueError("Unexpected fiscal close")
        history.pop("reports", None)
        combined = combine_snapshots([history, current])
        # Keep the advanced finance card on MTD. Daily sales and costs span the FY.
        combined["finance"]["units"] = current["finance"]["units"]
        combined["finance"]["summary_from"] = str(first)
        return combined
    return current


def refresh_with_retry(first, last, costs, *, retry=True):
    from time import sleep
    try:
        return rebuild(first, last, costs)
    except Exception as exc:
        # Playwright has a separate TimeoutError class. Do not retry verification failures.
        if not retry or type(exc).__name__ != "TimeoutError":
            raise
    sleep(60)
    return rebuild(first, last, costs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--start", type=date.fromisoformat)
    parser.add_argument("--end", type=date.fromisoformat)
    parser.add_argument("--finance", action="store_true")
    parser.add_argument("--fiscal-close", action="store_true")
    args = parser.parse_args()
    last = args.end or datetime.now(IST).date() - DAY
    first = args.start or last.replace(day=1)
    if args.fiscal_close:
        if args.start or args.end or datetime.now(IST).day != 1:
            parser.error("Fiscal refresh runs after the last day of a month.")
        first, last = close_range(datetime.now(IST).date())
    if first > last or last >= datetime.now(IST).date():
        parser.error("Use an ordered range containing completed IST report dates.")
    os.umask(0o077)
    with open(os.devnull, "w") as quiet:
        try:
            with redirect_stdout(quiet):
                data = refresh_with_retry(first, last, args.finance, retry=not args.fiscal_close)
        except Exception as exc:
            raise SystemExit(f"Portal verification stopped ({type(exc).__name__}).") from None
    token = os.environ.get("PORTAL_ACTIONS_TOKEN")
    if token:
        from sales_mis_portal_reports import collect_reports

        if not args.fiscal_close and not args.start and not args.end and args.finance:
            try:
                data = attach_close(data, token)
            except Exception as exc:
                print(f"Prior close unavailable ({type(exc).__name__}). Keeping verified MTD only.")
        data["reports"] = collect_reports(last, token)
    staged = args.output.with_suffix(".staging")
    render(data, staged)
    staged.replace(args.output)
    print(f"Private portal created for {first} through {last} with verified sales and clinical ABV.")
    if args.finance:
        print("GoFrugal COGS was verified for the selected range.")


if __name__ == "__main__":
    main()




