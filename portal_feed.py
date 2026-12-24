"""Publish the latest completed MTD to a dedicated private data branch."""
import base64
import gzip
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

BRANCH = "portal-mtd-data"
REPO = "andersonckpl/sanchu-daily-sales"
IST = timezone(timedelta(hours=5, minutes=30))


def feed(data, last):
    start = last.replace(day=1).isoformat()
    end = last.isoformat()
    expected = [(last - timedelta(days=i)).isoformat() for i in reversed(range(last.day))]
    if data["window"][1] != end or data["coverage"][-last.day:] != expected:
        raise ValueError("Not a complete MTD")
    def scoped(rows):
        return [r for r in rows if start <= r[0] <= end]
    result = {k: scoped(data[k]) for k in (
        "traffic", "missing_visits", "items", "doctors", "services", "categories", "vet_finance",
        "grooming", "vow_reviews", "unit_abv", "departments", "bands", "conversions", "groom_sales")}
    result["okr_events"] = scoped(data.get("okr_events", []))
    for key in ("billing","doctor_products","highlights","wastage"):
        if key in data:result[key]=scoped(data[key])
    if "highlight_rules" in data:result["highlight_rules"]=data["highlight_rules"]
    for unit in data["units"]:
        if sorted(row[0] for row in result["unit_abv"] if row[1] == unit) != expected:
            raise ValueError("Incomplete unit coverage")
    f = data["finance"]
    if not f["includes_costs"] or f.get("summary_from", f["from"]) != start or f["to"] != end:
        raise ValueError("Missing MTD finance verification")
    result.update(version=data["version"], units=data["units"], window=[start, end], coverage=expected,
                  targets={k: v for k, v in data["targets"].items() if k.endswith(end[:7])},
                  doctor_sources=data["doctor_sources"], reports=[])
    result["finance"] = {"from": start, "to": end, "units": f["units"], "includes_costs": True,
                         **{k: scoped(f[k]) for k in ("daily", "product_costs", "cost_lines")},
                         **{k: scoped(f[k]) for k in ("product_sales","product_coverage") if k in f}}
    for source in data.get("reports", []):
        # Keep private source links and only the call fields used for counts.
        report = {k: source[k] for k in ("id","label","date","workflow","run") if k in source}
        report["sheets"] = []
        for sheet in source.get("sheets", []):
            if sheet["name"] != "MTD Call Details" or not source["id"].endswith("-runo"):
                continue
            rows = [["", "Call start (IST)", "Call type", "Employee"]]
            idx = None
            for row in sheet["rows"]:
                if row and row[0].startswith("Unavailable source dates:"):
                    rows.append(["Unavailable source dates: " + " ".join(re.findall(r"\d{4}-\d\d-\d\d", row[0]))])
                if len(row) < 3:
                    continue
                if row[1] == "Call start (IST)":
                    idx = next((i for i, x in enumerate(row) if x.lower().strip() in
                                ("employee", "employee name", "agent", "agent name", "user name")), None)
                elif start <= row[1][:10] <= end and row[2].lower() in ("incoming","missed","outgoing","outbound"):
                    employee = row[idx] if idx is not None and idx < len(row) else ""
                    rows.append(["", row[1][:13]+":00", row[2], employee if not re.search(r"\d{6}",employee) else ""])
            report["sheets"].append(dict(name=sheet["name"], complete=sheet["complete"], rows=rows))
        result["reports"].append(report)
    return result


def api(path, payload=None, method=None):
    req = Request("https://api.github.com/repos/"+REPO+path, headers={
        "Authorization": "Bearer "+os.environ["GH_TOKEN"], "Content-Type":"application/json",
        "Accept":"application/vnd.github+json"}, method=method,
        data=None if payload is None else json.dumps(payload).encode())
    with urlopen(req, timeout=45) as r:
        return json.load(r)


def validate_public_aggregate(data,branch):
    # Only already-approved aggregate schemas. No reports, links, customer IDs,
    # phone numbers, message contents, names of clients, or raw workbooks.
    common={"window","coverage","units"}
    finance={"version","traffic","missing_visits","items","doctors","services","categories","vet_finance","grooming","vow_reviews","unit_abv","departments","bands","conversions","groom_sales","okr_events","targets","doctor_sources","reports","finance","billing","doctor_products","highlights","highlight_rules","wastage"}
    operations={"runo","runo_coverage","appointments","appointment_coverage","follow","follow_coverage","appointment_lines","appointment_lines_coverage"}
    if branch=="portal-stock-current":
        allowed=common|{"stock"}
    elif branch=="portal-ops-mtd-data":
        allowed=common|operations
    elif branch==BRANCH or re.fullmatch(r"portal-history-20\d\d-(0[1-9]|1[0-2])",branch) or re.fullmatch(r"portal-archive-2026-(0[4-9]|10)",branch):
        allowed=common|finance
    else:raise ValueError("Unapproved aggregate branch")
    if branch.startswith(("portal-archive-","portal-history-")):
        from datetime import date
        start=date.fromisoformat(branch[-7:]+"-01")
        end=(start.replace(day=28)+timedelta(days=4)).replace(day=1)-timedelta(days=1)
        expected=[str(start+timedelta(days=i)) for i in range(end.day)]
        if data["window"]!=[str(start),str(end)] or data["coverage"]!=expected or not data["finance"]["includes_costs"]:
            raise ValueError("Historical replacement must be a fully verified closed month")
        for unit in ("Madurai","Coimbatore"):
            if sorted(r[0] for r in data["unit_abv"] if r[1]==unit and r[2] is not None and r[3] is not None)!=expected:
                raise ValueError("Historical ABV must cover all unit-days")
    if not set(data)<=allowed or data.get("reports"):
        raise ValueError("Unexpected raw or extra data")
    if set(data["units"])!={"Madurai","Coimbatore"}:
        raise ValueError("Unexpected units")
    if re.search(r"\d{10,}|@|https?://",json.dumps(data,ensure_ascii=False)):
        raise ValueError("Possible identifying information")
    if any(not data["window"][0]<=d<=data["window"][1] for d in data["coverage"]):
        raise ValueError("Wrong coverage")

def publish(data, branch=BRANCH, *, allow_public_aggregates=False):
    if allow_public_aggregates:
        validate_public_aggregate(data,branch)
    if os.environ["GITHUB_REPOSITORY"] != REPO or (not allow_public_aggregates and not api("")["private"]):
        raise ValueError("Private portal repository required")
    try:
        parent = api("/git/ref/heads/"+branch)["object"]["sha"]
    except HTTPError as exc:
        if exc.code != 404:
            raise
        parent = None
    if parent:
        previous = api("/commits/"+parent)["commit"]["message"]
        if not previous.startswith("Verified MTD ") or previous.split()[-1] > data["window"][1]:
            raise ValueError("Refusing stale or unrelated update")
    raw = gzip.compress(json.dumps(data, separators=(",",":")).encode(), mtime=0)
    packed = base64.b64encode(raw).decode()
    chunks = [packed[i:i+48000] for i in range(0,len(packed),48000)]
    if not 1 <= len(chunks) <= 64:
        raise ValueError("Unexpected snapshot size")
    meta = dict(through=data["window"][1], count=len(chunks), sha256=hashlib.sha256(raw).hexdigest(),
                updated=datetime.now(IST).isoformat(timespec="seconds"))
    files = {"latest.json": json.dumps(meta), **{f"part-{i}.txt": v for i,v in enumerate(chunks)}}
    tree = api("/git/trees", {"tree":[dict(path=k,mode="100644",type="blob",content=v) for k,v in files.items()]})
    commit = api("/git/commits", {"message":"Verified MTD "+meta["through"],"tree":tree["sha"],
                                  "parents":[parent] if parent else []})
    if parent:
        api("/git/refs/heads/"+branch, {"sha":commit["sha"], "force":False}, "PATCH")
    else:
        api("/git/refs", {"ref":"refs/heads/"+branch, "sha":commit["sha"]})
    print("Verified MTD published through", meta["through"], "parts", len(chunks))


if __name__ == "__main__":
    html = Path(sys.argv[1]).read_text(encoding="utf8")
    data = json.loads(html.split('id="portal-data">',1)[1].split("</script>",1)[0])
    from datetime import date
    if len(sys.argv) == 2:
        publish(feed(data, datetime.now(IST).date()-timedelta(days=1)))
    elif sys.argv[2] == "--closed-months":
        start, last = map(date.fromisoformat, data["window"])
        if start.day != 1 or (last+timedelta(days=1)).day != 1 or last >= datetime.now(IST).date():
            raise ValueError("Only complete months may be archived")
        while start <= last:
            end = (start.replace(day=28)+timedelta(days=4)).replace(day=1)-timedelta(days=1)
            key = start.strftime("%Y-%m")
            if start.isoformat() == data["window"][0] and end == last:
                month = data
            else:
                month = dict(data, window=[str(start), str(end)],
                             coverage=[d for d in data["coverage"] if str(start)<=d<=str(end)],
                             reports=[],finance=dict(data["finance"], **{"from":str(start),"to":str(end),
                                 "units":data["month_totals"][key]}))
            publish(feed(month,end), "portal-history-"+key)
            start=end+timedelta(days=1)
    else:
        raise ValueError("Invalid publication mode")

