"""Aggregate-only portal refresh. Never send WhatsApp or upload raw artifacts."""
import base64,gzip,hashlib,json,os,re,sys,traceback
from collections import Counter,defaultdict
from contextlib import redirect_stdout,redirect_stderr
from datetime import date,datetime,timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from concurrent.futures import ThreadPoolExecutor
import portal_feed as pf
from portal_feed import IST
from appointment_providers import UNCLEAR,groomer_names,provider_kind,provider_lines,shape

UNITS=("Madurai","Coimbatore")
DAY=timedelta(days=1)
TEST=os.environ.get("TEST_ONLY")=="true"
def guard():
    if os.environ.get("GITHUB_REPOSITORY")!=pf.REPO or os.environ.get("GITHUB_REF")!="refs/heads/main":
        raise ValueError("Wrong repository or branch")
    now=datetime.now(IST).date()
    if TEST:
        return now-DAY
    if now<date(2026,12,24):
        raise ValueError("December 23 data cannot publish today")
    return now-DAY

def dates(first,last):
    return [str(first+timedelta(days=i)) for i in range((last-first).days+1)]

def read(branch):
    try:
        parent=pf.api('/git/ref/heads/'+branch)['object']['sha']
    except HTTPError as exc:
        if exc.code==404:return None
        raise
    def part(name):
        return base64.b64decode(pf.api('/contents/'+name+'?ref='+parent)['content'])
    meta=json.loads(part('latest.json'))
    if not 1<=meta['count']<=64:raise ValueError("Invalid manifest")
    raw=base64.b64decode(b''.join(part('part-%d.txt'%i) for i in range(meta['count'])))
    if hashlib.sha256(raw).hexdigest()!=meta['sha256']:raise ValueError("Incomplete prior snapshot")
    data=json.loads(gzip.decompress(raw))
    if data['window'][1]!=meta['through']:raise ValueError("Invalid prior date")
    return data

def finish(data,branch,expected):
    if data['window'][1]!=str(expected) or set(data['units'])!=set(UNITS):
        raise ValueError("Incorrect aggregate period")
    if TEST:
        pf.validate_public_aggregate(data,branch)
        print("Dry run verified through",expected,branch,flush=True)
    else:
        guard()
        pf.publish(data,branch,allow_public_aggregates=True)

def build_finance(lo,hi):
    # Reuse the existing bounded clean-directory retry path for all finance runs.
    os.environ["PORTAL_BACKFILL"]="1"
    from sales_mis_portal import verified_snapshot
    with TemporaryDirectory(prefix="portal-finance-") as folder,open(os.devnull,"w") as quiet:
        with redirect_stdout(quiet),redirect_stderr(quiet):
            data=verified_snapshot(Path(folder),lo,hi,include_costs=True,include_billing=True)
            data['reports']=[]
            result=pf.feed(data,hi)
    print("Finance validated",lo,hi,flush=True)
    # Counts only, so a held medicine list is visible in the log.
    for unit in UNITS:
        rows=[r for r in result.get("doctor_products",[]) if r[1]==unit]
        print("Medicines by doctor",unit,"rows",len(rows),"value",sum((Decimal(r[6]) for r in rows),Decimal(0)),flush=True)
        rows=[r for r in result.get("highlights",[]) if r[1]==unit and r[2]=="vow_untagged"]
        print("VOW doctor bills to review",unit,"bills",sum(r[4] for r in rows),"value",sum((Decimal(r[5]) for r in rows),Decimal(0)),flush=True)
    return result

def history_branch(month):
    # The portal reads April to October from portal-archive and later closed
    # months from portal-history. Keep November on the branch it already requests.
    if re.fullmatch(r"2026-(0[4-9]|10)",month):return "portal-archive-"+month
    if month=="2026-11":return "portal-history-"+month
    raise ValueError("Select a closed April–November 2026 month")

def closed_month_totals(data):
    """Reconcile one closed month to its own totals. Never publish on a gap."""
    finance=data["finance"]
    def add(rows,unit,column,keep=lambda row:True):
        return sum((Decimal(str(r[column])) for r in rows if r[1]==unit and keep(r)),Decimal(0))
    totals={}
    for unit in UNITS:
        summary={k:Decimal(str(v)) for k,v in finance["units"][unit].items() if k!="review"}
        hospital=add(data["vet_finance"],unit,2)-add(data["vet_finance"],unit,3)
        gross,returned=add(finance["daily"],unit,2),add(finance["daily"],unit,3)
        # The approved 2 November VOW balance has no bill or item, so product
        # rows exceed unit retail sales by exactly that amount.
        adjustment=add(data["billing"],unit,4,lambda r:r[2]=="VOW adjustment")
        costs=finance["cost_lines"]
        checks={
            "hospital items":(add(data["items"],unit,4),hospital),
            "hospital categories":(add(data["categories"],unit,3),hospital),
            "retail sales":(gross,summary["sales_before_gst"]),
            "retail returns":(returned,summary["returns_wot"]),
            "net retail":(gross-returned,summary["net_retail_before_gst"]),
            "retail billing":(add(data["billing"],unit,4),gross-returned),
            "product sales":(add(finance["product_sales"],unit,5)+adjustment,gross),
            "product cost":(add(costs,unit,6,lambda r:r[2]=="Product"),summary["product_cost_wot_as_exported"]),
            "clinical cost":(add(costs,unit,6,lambda r:r[2]=="Clinical"),summary["consultation_cogs"]),
        }
        for name,(detail,total) in checks.items():
            if abs(detail-total)>Decimal(".01"):
                raise ValueError(f"{unit} {name} do not reconcile")
        totals[unit]=dict(hospital_net=hospital,retail_net=gross-returned,retail_returns=returned,
            clinical_abv_revenue=add(data["unit_abv"],unit,2),clinical_pet_days=add(data["unit_abv"],unit,3),
            product_cost=summary["product_cost_wot_as_exported"],clinical_cost=summary["consultation_cogs"])
    return totals

def history(last):
    month=os.environ.get("HISTORY_MONTH","")
    branch=history_branch(month)
    first=date.fromisoformat(month+"-01")
    end=(first.replace(day=28)+timedelta(days=4)).replace(day=1)-DAY
    if end>=last:raise ValueError("Historical month not closed")
    data=build_finance(first,end)
    for unit,totals in closed_month_totals(data).items():
        print("Reconciled",month,unit,*(f"{k}={v:.2f}" for k,v in totals.items()),flush=True)
    finish(data,branch,end)

def finance(last):
    previous=read(pf.BRANCH)
    if not TEST and previous and previous['window'][1]>=str(last):
        print("Finance already current through",previous['window'][1]);return
    # MTD is rebuilt as a whole so original-sale adjustments and linked ABV
    # can be reconciled across 28-day VetBuddy source intervals.
    first=last.replace(day=1)
    if not TEST and previous and previous['window'][1][:7]!=str(last)[:7]:
        prev_end=first-DAY
        hist="portal-history-"+str(prev_end)[:7]
        old=read(hist)
        if not old or old['window'][1]!=str(prev_end):
            finish(build_finance(prev_end.replace(day=1),prev_end),hist,prev_end)
    result=build_finance(first,last)
    if (last+DAY).day==1:
        finish(result,"portal-history-"+str(last)[:7],last)
    finish(result,pf.BRANCH,last)

def validate_operations_complete(data,month):
    expected={(stamp,u) for stamp in month for u in UNITS}
    for field in ("runo_coverage","appointment_coverage","follow_coverage"):
        observed={tuple(row) for row in data[field]}
        if not expected.issubset(observed):
            raise ValueError("Incomplete combined operations coverage; previous snapshot retained")

PROVIDERS_FROM=date(2026,11,1)
BACKFILL_DAYS=8

def appointment_rows(folder,requested,seen):
    """One day of the All Clinics export, by unit and day. None when VetBuddy did not deliver it."""
    import subprocess
    import xlrd
    from vetbuddy_appointments_export import validate,CLINICS
    day=date.fromisoformat(requested)
    file=Path(folder)/f'{day}.xls'
    result=subprocess.run([sys.executable,'vetbuddy_appointments_export.py',str(file),'--date',str(day),'--daily-only'],capture_output=True,text=True,timeout=240)
    if result.returncode:
        for line in result.stdout.splitlines():
            if line.startswith('Appointment export failed ('):
                print(line[:220],flush=True)
        return None
    validate(file,day,day,allow_extra_days=True)
    groups=defaultdict(list)
    wb=xlrd.open_workbook(file,on_demand=True)
    try:
        sheet=wb.sheet_by_name('Sheet1')
        found=re.search(r'\((\d+)\)',sheet.cell_value(5,0))
        if sheet.nrows>=65536 or not found or int(found[1])!=sheet.nrows-7:
            raise ValueError("Appointment export truncated")
        c={n:i for i,n in enumerate(sheet.row_values(6))}
        for i in range(7,sheet.nrows):
            row=sheet.row_values(i);m=CLINICS.fullmatch(row[c['Clinic']].strip())
            if not m:continue
            stamp=datetime.strptime(row[c['Appointment Time']][:11],'%b %d %Y').date().isoformat()
            if stamp!=requested:continue
            aid=str(row[c['Appointment ID']])
            if aid in seen:raise ValueError("Duplicate appointment")
            seen.add(aid);groups[m[1].title(),stamp].append((row,c))
    finally:wb.release_resources()
    return groups

def fill_providers(data,last,groomers):
    """Add the clinical or grooming split to a few earlier days per run. Returns the days added."""
    first=max(PROVIDERS_FROM,(last.replace(day=1)-DAY).replace(day=1))
    covered={tuple(r) for r in data['appointment_lines_coverage']}
    waiting=[d for d in reversed(dates(first,last)) if any((d,u) not in covered for u in UNITS)]
    added=0
    try:
        with TemporaryDirectory(prefix='portal-providers-') as folder:
            for requested in waiting[:BACKFILL_DAYS]:
                rows=appointment_rows(folder,requested,set())
                if rows is None:break
                for u in UNITS:
                    if (requested,u) in covered:continue
                    data['appointment_lines']+=provider_lines(requested,u,rows[u,requested],groomers)
                    data['appointment_lines_coverage'].append([requested,u])
                added+=1
    except Exception as exc:
        print("Provider split held",type(exc).__name__,flush=True)
    print("Provider split added for days",added,"of",len(waiting),"waiting",flush=True)
    return added

def operations(last):
    from runo_daily.api_check import get,users_map,canonical
    from runo_daily.reference_check import fetch_rows
    from runo_daily.cloud_build import phone_calls
    from appointment_noshow_match import summarize
    first=last.replace(day=1)
    prior=read('portal-ops-mtd-data')
    seed=read('portal-fy-supplement-20261222')
    base=dict(window=[str(first),str(last)],coverage=dates(first,last),units=list(UNITS),runo=[],runo_coverage=[],appointments=[],appointment_coverage=[],follow=[],follow_coverage=[],appointment_lines=[],appointment_lines_coverage=[])
    fields=[('runo','runo_coverage'),('appointments','appointment_coverage'),('appointment_lines','appointment_lines_coverage'),('follow','follow_coverage')]
    def absorb(target,source):
        if not source:return
        for field,coverage in fields:
            covered={tuple(r) for r in target[coverage]}
            incoming=source.get(coverage,[[r[0],r[1]] for r in source.get(field,[])] if field=='follow' else [])
            target[coverage]+=[r for r in incoming if r[0]<=str(last) and tuple(r) not in covered]
            target[field]+=[r for r in source.get(field,[]) if r[0]<=str(last) and tuple(r[:2]) not in covered]
        target['window'][0]=min(target['window'][0],source['window'][0])
        target['coverage']=dates(date.fromisoformat(target['window'][0]),last)
    absorb(base,prior)
    absorb(base,seed)
    month=dates(first,last)
    def pending(field):
        return [stamp for stamp in month if any([stamp,u] not in base[field] for u in UNITS) or (TEST and stamp==str(last))]
    call_days=pending('runo_coverage')
    appt_days=sorted(set(pending('appointment_coverage')+pending('follow_coverage')))
    # Obtain fresh calls again for dates whose appointment follow-up may need reconciliation.
    call_days=sorted(set(call_days+appt_days))
    if not call_days and not appt_days:
        print("Operations already current")
        if fill_providers(base,last,groomer_names(read(pf.BRANCH))):finish(base,'portal-ops-mtd-data',last)
        return
    groomers=groomer_names(read(pf.BRANCH))
    data=dict(window=[str(first),str(last)],coverage=month,units=list(UNITS),runo=[],runo_coverage=[],appointments=[],appointment_coverage=[],follow=[],follow_coverage=[],appointment_lines=[],appointment_lines_coverage=[])
    out=defaultdict(list)
    keys={canonical(f'Sanchu {u}{suffix}'):(u,f'Sanchu {u}{suffix}') for u in UNITS for suffix in ('',' Petstore')}
    api_key=os.environ.get('RUNO_API_KEY','').strip()
    try:
        users=users_map(get('/user',api_key))
        counts=Counter(canonical(user['name']) for user in users.values())
        if any(counts[k]!=1 for k in keys):raise ValueError("Runo lines unverified")
        def one(stamp):
            day=date.fromisoformat(stamp)
            try:
                rows=fetch_rows(day,users,lambda path,query:get(path,api_key,query),include_phones=True)
                rows=[dict(r,selected=True) for r in rows if canonical(r['name']) in keys]
                rows,_=phone_calls(rows,allow_missing_outbound_customer=True)
                return stamp,rows
            except Exception as exc:
                reason=str(exc) if re.fullmatch(r"[a-z_]{1,80}",str(exc)) else type(exc).__name__
                print("Runo date held",stamp,reason,flush=True)
                return stamp,None
        with ThreadPoolExecutor(max_workers=3) as pool:
            for stamp,rows in pool.map(one,call_days):
                if rows is None:continue
                agg=defaultdict(Counter)
                for r in rows:
                    u,line=keys[canonical(r['name'])]
                    stamp2=datetime.fromtimestamp(r['start'],IST).replace(tzinfo=None)
                    if stamp2.date().isoformat()!=stamp:raise ValueError("Wrong call date")
                    agg[u,line,stamp2.strftime('%H:00')][r['type']]+=1
                    if r['type']=='outgoing':
                        out[u,stamp].append((r['id'],line,r['customer'],stamp2,r['tag'],r['duration']))
                data['runo'] += [[stamp,*k,v['incoming'],v['missed'],v['outgoing']] for k,v in agg.items()]
                data['runo_coverage'] += [[stamp,u] for u in UNITS]
        print("Runo verified unit-days",len(data['runo_coverage']),"of",len(call_days)*2,flush=True)
    except Exception as exc:
        print("Runo held",type(exc).__name__,flush=True)
    try:
        with TemporaryDirectory(prefix='portal-appointments-') as folder:
            groups=defaultdict(list);seen=set()
            for requested in appt_days:
                rows=appointment_rows(folder,requested,seen)
                if rows is None:continue
                groups.update(rows)
                for stamp in [requested]:
                    for u in UNITS:
                        counts=defaultdict(Counter);ns=[]
                        for row,c in groups[u,stamp]:
                            kind=row[c['Appointment Type']].strip() or 'Unspecified';status=row[c['Status']].strip().casefold()
                            counts[kind][status]+=1
                            def ident(field):
                                found=re.search(r'\((\d+)\)',row[c[field]])
                                return found[1] if found else ''
                            if status=='no show':ns.append((u,str(row[c['Appointment ID']]),row[c['Appointment Time']][11:],row[c['Phone']],ident('Client'),ident('Patient')))
                        for kind,v in counts.items():
                            n=sum(v.values());done=v['check out / completed'];absent=v['no show'];cancel=v['cancel']
                            data['appointments'].append([stamp,u,kind,n,done,absent,cancel,n-done-absent-cancel])
                        data['appointment_coverage'].append([stamp,u])
                        lines=provider_lines(stamp,u,groups[u,stamp],groomers)
                        data['appointment_lines']+=lines
                        data['appointment_lines_coverage'].append([stamp,u])
                        if TEST:
                            # Counts and hidden layouts only. The staff field is never printed.
                            tally=Counter()
                            for r in lines:tally[r[2],r[3]]+=r[4]
                            print("Provider split",stamp,u,dict(tally),flush=True)
                            unclear=Counter(shape(row[c['Resource Details']]) for row,c in groups[u,stamp] if provider_kind(row[c['Resource Details']],groomers)==UNCLEAR)
                            print("Unclear layouts",unclear.most_common(8),flush=True)
                        if [stamp,u] in data['runo_coverage']:
                            calls=out[u,stamp];src={k:([],0,'Runo') for k in UNITS};src[u]=(calls,len(calls),'Runo')
                            res=summarize(ns,date.fromisoformat(stamp),src)['customers']
                            data['follow'].append([stamp,u,len(res),sum(bool(r[9]) for r in res),sum(bool(r[10]) for r in res),sum(r[9] is None for r in res)])
                            data['follow_coverage'].append([stamp,u])
        print("Appointments verified unit-days",len(data['appointment_coverage']),flush=True)
    except Exception as exc:
        print("Appointments held",type(exc).__name__,flush=True)
        # Keep only dates already validated; unverified dates are not marked complete.
    all_ok=all([stamp,u] in data['runo_coverage'] for stamp in call_days for u in UNITS) and all([stamp,u] in data['appointment_coverage'] and [stamp,u] in data['follow_coverage'] for stamp in appt_days for u in UNITS)
    if not data['runo_coverage'] and not data['appointment_coverage']:
        raise ValueError("No fresh operations verified")
    # A production combined operations manifest date means all three coverage
    # sets are verified. Do not advance it when any newly requested source fails.
    if not all_ok:
        raise ValueError("One or more source dates remain unverified; previous operations snapshot retained")
    absorb(data,base)
    validate_operations_complete(data,month)
    finish(data,'portal-ops-mtd-data',last)
    # The day itself is published first, so a slow or failed catch-up never holds it back.
    if not TEST and fill_providers(data,last,groomers):finish(data,'portal-ops-mtd-data',last)

if __name__=='__main__':
    os.umask(0o077)
    try:
        last=guard()
        {'finance':finance,'operations':operations,'history':history}[sys.argv[1]](last)
    except Exception as exc:
        print("Refresh held",type(exc).__name__,[(Path(t.filename).name,t.lineno) for t in traceback.extract_tb(exc.__traceback__)[-5:]])
        if sys.argv[1] in ('finance','history'):
            import vetbuddy_download as vb
            print("Last VetBuddy stage",str(vb.CURRENT_STEP)[:160])
        raise SystemExit(1) from None
