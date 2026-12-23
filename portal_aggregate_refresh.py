"""Aggregate-only portal refresh. Never send WhatsApp or upload raw artifacts."""
import base64,gzip,hashlib,json,os,re,sys,traceback
from collections import Counter,defaultdict
from contextlib import redirect_stdout,redirect_stderr
from datetime import date,datetime,timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from concurrent.futures import ThreadPoolExecutor
import portal_feed as pf
from portal_feed import IST

UNITS=("Madurai","Coimbatore")
DAY=timedelta(days=1)
TEST=os.environ.get("TEST_ONLY")=="true"
def guard():
    if os.environ.get("GITHUB_REPOSITORY")!=pf.REPO or os.environ.get("GITHUB_REF")!="refs/heads/main":
        raise ValueError("Wrong repository or branch")
    now=datetime.now(IST).date()
    if TEST:
        return date(2026,12,22)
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

def finance(last):
    from sales_mis_portal import verified_snapshot
    previous=read(pf.BRANCH)
    if not TEST and previous and previous['window'][1]>=str(last):
        print("Finance already current through",previous['window'][1]);return
    # MTD is rebuilt as a whole so original-sale adjustments and linked ABV
    # can be reconciled across 28-day VetBuddy source intervals.
    first=last.replace(day=1)
    def build(lo,hi):
        with TemporaryDirectory(prefix="portal-finance-") as folder,open(os.devnull,"w") as quiet:
            with redirect_stdout(quiet),redirect_stderr(quiet):
                data=verified_snapshot(Path(folder),lo,hi,include_costs=True,include_billing=True)
                data['reports']=[]
                result=pf.feed(data,hi)
        print("Finance validated",lo,hi,flush=True)
        return result
    if not TEST and previous and previous['window'][1][:7]!=str(last)[:7]:
        prev_end=first-DAY
        hist="portal-history-"+str(prev_end)[:7]
        old=read(hist)
        if not old or old['window'][1]!=str(prev_end):
            finish(build(prev_end.replace(day=1),prev_end),hist,prev_end)
    result=build(first,last)
    if (last+DAY).day==1:
        finish(result,"portal-history-"+str(last)[:7],last)
    finish(result,pf.BRANCH,last)

def operations(last):
    from runo_daily.api_check import get,users_map,canonical
    from runo_daily.reference_check import fetch_rows
    from runo_daily.cloud_build import phone_calls
    from appointment_noshow_match import summarize
    from vetbuddy_appointments_export import validate,CLINICS
    import xlrd
    import subprocess
    first=last.replace(day=1)
    prior=read('portal-ops-mtd-data')
    if not TEST and prior and prior['window'][1]>=str(last) and all([stamp,u] in prior['runo_coverage'] and [stamp,u] in prior['appointment_coverage'] for u in UNITS for stamp in dates(first,last)):
        print("Operations already current");return
    data=dict(window=[str(first),str(last)],coverage=dates(first,last),units=list(UNITS),runo=[],runo_coverage=[],appointments=[],appointment_coverage=[],follow=[],follow_coverage=[])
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
            except Exception:
                return stamp,None
        with ThreadPoolExecutor(max_workers=3) as pool:
            for stamp,rows in pool.map(one,data['coverage']):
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
        print("Runo verified unit-days",len(data['runo_coverage']),"of",len(data['coverage'])*2,flush=True)
    except Exception as exc:
        print("Runo held",type(exc).__name__,flush=True)
    try:
        with TemporaryDirectory(prefix='portal-appointments-') as folder:
            groups=defaultdict(list);seen=set()
            lo=first
            while lo<=last:
                hi=min(lo+timedelta(days=13),last)
                file=Path(folder)/f'{lo}.xls'
                result=subprocess.run([sys.executable,'vetbuddy_appointments_export.py',str(file),'--date',str(lo),'--through',str(hi)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=240)
                if result.returncode:raise ValueError("Appointment source not verified")
                validate(file,lo,hi)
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
                        aid=str(row[c['Appointment ID']])
                        if aid in seen:raise ValueError("Duplicate appointment")
                        seen.add(aid);groups[m[1].title(),stamp].append((row,c))
                finally:wb.release_resources()
                lo=hi+DAY
            for stamp in data['coverage']:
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
                    if [stamp,u] in data['runo_coverage']:
                        calls=out[u,stamp];src={k:([],0,'Runo') for k in UNITS};src[u]=(calls,len(calls),'Runo')
                        res=summarize(ns,date.fromisoformat(stamp),src)['customers']
                        data['follow'].append([stamp,u,len(res),sum(bool(r[9]) for r in res),sum(bool(r[10]) for r in res),sum(r[9] is None for r in res)])
                        data['follow_coverage'].append([stamp,u])
        print("Appointments verified unit-days",len(data['appointment_coverage']),flush=True)
    except Exception as exc:
        print("Appointments held",type(exc).__name__,flush=True)
        for k in ('appointments','appointment_coverage','follow','follow_coverage'):data[k]=[]
    complete=len(data['coverage'])*2
    all_ok=len(data['runo_coverage'])==complete and len(data['appointment_coverage'])==complete
    # Retain successful older month and per-day data if a subsequent source fails.
    # A coverage row with no activity is an explicitly verified zero.
    if prior:
        for field,coverage in [('runo','runo_coverage'),('appointments','appointment_coverage'),('follow','follow_coverage')]:
            new={tuple(r) for r in data[coverage]}
            for row in prior.get(coverage,[]):
                if row[0]<=str(last) and tuple(row) not in new:data[coverage].append(row)
            data[field]+=[r for r in prior.get(field,[]) if r[0]<=str(last) and tuple(r[:2]) not in new]
        data['window'][0]=min(data['window'][0],prior['window'][0])
        data['coverage']=dates(date.fromisoformat(data['window'][0]),last)
    if not data['runo_coverage'] and not data['appointment_coverage']:raise ValueError("No operations verified")
    finish(data,'portal-ops-mtd-data',last)
    if not all_ok:raise ValueError("One or more source dates remain unverified")

if __name__=='__main__':
    os.umask(0o077)
    try:
        last=guard()
        {'finance':finance,'operations':operations}[sys.argv[1]](last)
    except Exception as exc:
        print("Refresh held",type(exc).__name__,[(Path(t.filename).name,t.lineno) for t in traceback.extract_tb(exc.__traceback__)[-5:]])
        if sys.argv[1]=='finance':
            import vetbuddy_download as vb
            print("Last VetBuddy stage",str(vb.CURRENT_STEP)[:160])
        raise SystemExit(1) from None
