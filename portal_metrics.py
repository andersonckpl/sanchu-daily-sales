"""Build aggregate-only dimensions for the private portal."""
from collections import defaultdict
from decimal import Decimal

from daily_sales_rules import appointment_rule, canonical


def traffic(indexes, first, last):
    visits = defaultdict(set)
    services = defaultdict(lambda: [Decimal(0), Decimal(0)])
    missing = set()
    breakdown = defaultdict(lambda: Decimal(0))
    pet_groups = defaultdict(set)
    for index in indexes:
        for day, unit, _, _, name, category, subcategory, qty, sold, returned, vow, _, *extra in index["service_lines"]:
            if vow or not first <= day <= last:
                continue
            dept = category or "Unclassified"
            kind = {"night consultation": "Night", "ip boarding": "IP",
                    "holiday boarding": "Holiday"}.get(" ".join(str(subcategory).lower().split()))
            if kind:
                breakdown[day, unit, kind] += Decimal(str(sold)) - Decimal(str(returned))
                if len(extra) >= 2 and extra[1] and extra[0]:
                    pet_groups[day, unit, kind].add(extra[0])
            line = services[day, unit, dept, name]
            line[0] += Decimal(str(sold)) - Decimal(str(returned))
            line[1] += Decimal(str(qty))
            if len(extra) < 2 or (extra[1] and not extra[0]):
                missing.add((day, unit))
            elif extra[1]:
                category = appointment_rule(dict(source="Vetbuddy", visit=True, category=dept, name=name))[2]
                if category:
                    visits[day, unit, category].add(extra[0])
                visits[day, unit, "All"].add(extra[0])
    events = []
    for d, u in sorted({(d, u) for d, u, k in visits} | {(d, u) for d, u, k in breakdown}):
        for k in ("Night", "IP", "Holiday"):
            events.append([d,u,k,str(breakdown[d,u,k]),len(pet_groups[d,u,k])])
        for k in ("Clinical", "Vaccination"):
            events.append([d,u,"Grooming to "+k,"0",len(visits.get((d,u,"Saloon"),set()) & visits.get((d,u,k),set()))])
    return {
        "okr_events": events,
        "traffic": [[day, unit, dept, len(pets), len(pets & visits.get((day, unit, "Clinical"), set()))]
                    for (day, unit, dept), pets in visits.items()],
        "missing_visits": sorted(missing),
        "items": [[*key, str(net), str(qty)] for key, (net, qty) in services.items()],
    }


def decimal_net(row):
    return Decimal(str(row["sales"])) - Decimal(str(row["returns"]))


def people(data, unit, rows, retail, day, labels, hidden, roster, audit, returns, phones):
    from daily_review_retail import doctor_id, invoice_mix_and_conversions
    from daily_review_scorecard import GROOMERS, REGISTRATION, VACCINE_ADD_ONS, grooming_identity

    lines = [r for r in rows if r["date"] == day and r["source"] == "Vetbuddy"]
    vaccines = {r["bill"] for r in lines if r["category"] == "Vaccination" and r["bill"]}
    groups = defaultdict(lambda: defaultdict(Decimal))
    eligible = {code: name for code, name in labels.items() if code not in hidden}
    daily = [dict(r, revenue=r.get("revenue", decimal_net(r)), subcategory=r.get("subcategory", ""))
             for r in lines]
    daily.extend(r for r in rows if r["date"] == day and r["source"] == "GoFrugal")
    metrics = invoice_mix_and_conversions(daily, phones, {"GoFrugal": audit.get("GoFrugal", {}),
                                           "Vetbuddy": audit.get("Vetbuddy", set())},
                                          returns, day, band_doctors=eligible)
    for code, counts in metrics["bands"]["daily"].items():
        if any(counts):
            data["bands"].append([str(day), unit, labels[code], *counts])
    for code, pair in metrics["doctor_boarding"]["daily"].items():
        linked = metrics["doctor_retail_conversion"]["daily"][code]
        if pair[1] or linked[1]:
            data["conversions"].append([str(day), unit, labels.get(code, "Unassigned"), *pair, *linked])
    grooming = defaultdict(Decimal)
    baths = defaultdict(set)
    for row in lines:
        name = canonical(row["name"]).replace("-", " ")
        net = decimal_net(row)
        dept = row["category"]
        pet = str(row.get("patient_id") or "").strip()
        if dept == "Saloon":
            if roster is None:
                code = row["doctor"].partition("-")[0].strip()
                if code not in GROOMERS:
                    code = row.get("raw_doctor", "").partition("-")[0].strip()
                staff = GROOMERS.get(code)
            else:
                staff = roster[1].get(grooming_identity(row))
            if staff:
                grooming[staff] += net
                if pet and row["qty"] > 0 and "bath" in name:
                    for kind in ("aloe", "oatmeal", "neem", "medicated"):
                        if kind in name:
                            baths[staff, kind].add(pet)
                            baths[staff, "any"].add(pet)
            continue
        if row["role"] != "Doctor" or not pet or name == REGISTRATION:
            continue
        code = doctor_id(row["doctor"])
        if code in hidden or code not in labels:
            continue
        if row["bill"] in vaccines and name in VACCINE_ADD_ONS:
            dept = "Vaccination"
        if dept in ("Clinical", "Diagnostic"):
            groups[code, "Hospital clinical"][pet] += net

        groups[code, dept][pet] += net
    for (code, stamp, pet), amount in retail.items():
        if stamp == day and code in labels and code not in hidden:
            groups[code, "Linked pharmacy"][pet] += amount
    for code in eligible:
        clinical = groups.get((code, "Clinical"), {})
        pharmacy = groups.get((code, "Linked pharmacy"), {})
        for pet, amount in clinical.items():
            if amount:
                groups[code, "Without diagnostics"][pet] = amount + pharmacy.get(pet, 0)
    for (code, dept), values in groups.items():
        amounts = [v for v in values.values() if v]
        if amounts:
            data["departments"].append([str(day), unit, labels[code], dept, str(sum(amounts)), len(amounts)])
    for staff, amount in grooming.items():
        data["groom_sales"].append([str(day), unit, staff, str(amount),
                                    *[len(baths[staff, k]) for k in ("any", "aloe", "oatmeal", "neem", "medicated")]])
