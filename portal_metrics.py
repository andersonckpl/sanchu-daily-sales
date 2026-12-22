"""Build aggregate-only dimensions for the private portal."""
from collections import defaultdict
from decimal import Decimal

from daily_sales_rules import canonical


def traffic(indexes, first, last):
    visits = defaultdict(set)
    services = defaultdict(lambda: [Decimal(0), Decimal(0)])
    missing = set()
    for index in indexes:
        for day, unit, _, _, name, category, _, qty, sold, returned, vow, _, *extra in index["service_lines"]:
            if vow or not first <= day <= last:
                continue
            dept = category or "Unclassified"
            line = services[day, unit, dept, name]
            line[0] += Decimal(str(sold)) - Decimal(str(returned))
            line[1] += Decimal(str(qty))
            if len(extra) < 2 or (extra[1] and not extra[0]):
                missing.add((day, unit))
            elif extra[1]:
                visits[day, unit, dept].add(extra[0])
                visits[day, unit, "All"].add(extra[0])
    return {
        "traffic": [[day, unit, dept, len(pets), len(pets & visits.get((day, unit, "Clinical"), set()))]
                    for (day, unit, dept), pets in visits.items()],
        "missing_visits": sorted(missing),
        "items": [[*key, str(net), str(qty)] for key, (net, qty) in services.items()],
    }


def people(data, unit, rows, retail, day, labels, hidden, roster):
    from daily_review_retail import doctor_id
    from daily_review_scorecard import GROOMERS, REGISTRATION, VACCINE_ADD_ONS, grooming_identity

    lines = [r for r in rows if r["date"] == day and r["source"] == "Vetbuddy"]
    vaccines = {r["bill"] for r in lines if r["category"] == "Vaccination" and r["bill"]}
    groups = defaultdict(lambda: defaultdict(Decimal))
    bills = defaultdict(lambda: defaultdict(Decimal))
    grooming = defaultdict(Decimal)
    baths = defaultdict(set)
    for row in lines:
        name = canonical(row["name"]).replace("-", " ")
        net = Decimal(str(row["sales"])) - Decimal(str(row["returns"]))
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
            if row["bill"]:
                bills[code][row["bill"]] += net
        groups[code, dept][pet] += net
    for (code, stamp, pet), amount in retail.items():
        if stamp == day and code in labels and code not in hidden:
            groups[code, "Linked pharmacy"][pet] += amount
    for (code, dept), values in groups.items():
        amounts = [v for v in values.values() if v]
        if amounts:
            data["departments"].append([str(day), unit, labels[code], dept, str(sum(amounts)), len(amounts)])
    for code, values in bills.items():
        buckets = [0] * 4
        for net in values.values():
            if net > 0:
                buckets[sum(net > level for level in (1000, 2000, 4000))] += 1
        data["bands"].append([str(day), unit, labels[code], *buckets])
    for staff, amount in grooming.items():
        data["groom_sales"].append([str(day), unit, staff, str(amount),
                                    *[len(baths[staff, k]) for k in ("any", "aloe", "oatmeal", "neem", "medicated")]])
