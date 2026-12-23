"""One approved recovery day. Only aggregate historical feeds leave the job via GitHub."""
import io, json, os, re, sys, zipfile
from pathlib import Path
from datetime import date, timedelta
from contextlib import redirect_stdout, redirect_stderr
from cloud_delivery_policy import india_now, pilot_verified
import portal_feed as feed

task = os.environ['TASK']
today = date(2026, 12, 23)
day = today - timedelta(days=1)
temp = Path(os.environ['RUNNER_TEMP'])
historical = bool(re.fullmatch(r'2026-(0[4-9]|10)',task))
if historical:
    first = date.fromisoformat(task+'-01')
    last = (first.replace(day=28)+timedelta(days=4)).replace(day=1)-timedelta(days=1)


def guard():
    if (india_now().date()!=today or os.environ['GITHUB_REPOSITORY']!=feed.REPO
        or os.environ['GITHUB_REF']!='refs/heads/main' or
        not (historical or task in ('madurai','coimbatore'))):
        raise ValueError('Outside recovery scope')


def gate():
    token=os.environ['GH_TOKEN']
    run=True
    if task=='madurai':
        if not pilot_verified(token):
            raise ValueError('Unverified pilot')
    elif task=='coimbatore':
        from coimbatore_daily_reports import pending_reports
        pending=pending_reports(day,token)
        run=bool(pending)
        with open(os.environ['GITHUB_ENV'],'a') as f:
            print('REVIEW_ONLY='+str(pending==['review']).lower(),file=f)
    elif historical:
        from urllib.error import HTTPError
        try:
            feed.api('/git/ref/heads/portal-archive-'+task)
            run=False
        except HTTPError as error:
            if error.code!=404: raise
    with open(os.environ['GITHUB_OUTPUT'],'a') as f:
        print('run='+('yes' if run else 'no'),file=f)


def build():
    if task=='madurai':
        import cloud_prepare
        os.environ['SANCHU_CLOUD_PILOT_VERIFIED']='true'
        if cloud_prepare.main()!=0: raise RuntimeError('Preparation failed')
    elif task=='coimbatore':
        import coimbatore_daily_reports as c
        sys.argv=['coimbatore_daily_reports.py','prepare']
        c.main()
    elif historical:
        import sales_mis_portal as p
        from sales_mis_archive import coverage,days,retail_exports,index_cipher
        from decimal import Decimal
        archive=Path('historical-data')
        covered=coverage(archive)
        if not set(days(first,last))<=covered: raise ValueError('Missing dates')
        indexes=[]
        for source in sorted((archive/'2026'/task[-2:]).glob('*.fernet')):
            indexes.append(json.loads(index_cipher().decrypt(source.read_bytes())))
        widths=sorted({len(r) for idx in indexes for r in idx['service_lines']})
        print('Validated archive intervals',len(indexes),'schema widths',widths,file=sys.__stdout__,flush=True)
        data=p.aggregate(indexes,first,last,covered)
        if len(data['vet_finance'])!=last.day*2: raise ValueError('Unit coverage')
        data.update(doctors=[],unit_abv=[],departments=[],bands=[],conversions=[],groom_sales=[],targets={},doctor_sources={u:'Archived VetBuddy' for u in data['units']})
        for d,u,*_ in data['vet_finance']: data['unit_abv'].append([d,u,None,None])
        # Retail PO tags can be verified from 3123. The archive has no customer contact fields.
        costs={}
        folder=temp/'retail'
        folder.mkdir()
        try:
            _,finance=retail_exports(folder,first,last,vow_phones={u:set() for u in data['units']},product_costs=costs)
            finance.update(includes_costs=True,product_costs=[[*k,str(v)] for k,v in costs.items()])
            data['finance']=finance
        except Exception as e:
            print('Retail held',type(e).__name__,re.findall(r'3123|3126|3218|13033|opening report|validating export|loading results|downloading XLS|selecting calendar dates',str(e)),file=sys.__stdout__)
            data['finance']=dict(includes_costs=False,daily=[],product_costs=[],cost_lines=[],units={},to=str(last),**{'from':str(first)})
        
        data['reports']=[]
        (temp/'aggregate.json').write_text(json.dumps(data))


def publish():
    if not historical: raise ValueError()
    data=json.loads((temp/'aggregate.json').read_text())
    if data['reports'] or set(data['units'])!={'Madurai','Coimbatore'} or data['window']!=[str(first),str(last)]:
        raise ValueError()
    retail=data['finance']['includes_costs']
    if data['coverage']!=[(first+timedelta(days=i)).isoformat() for i in range(last.day)]: raise ValueError()
    if retail: data=feed.feed(data,last)
    data['archive_only']=True
    data['retail_verified']=retail
    print('Archive checked. Retail coverage:',retail)
    data['unit_abv']=[]
    data['vow_reviews']=[]
    data['finance']['units']={u:{} for u in data['units']}
    if re.search(r'\d{10,}|@|https?://',json.dumps(data)):
        raise ValueError('Unexpected identifiers')
    import base64,gzip,hashlib
    raw=gzip.compress(json.dumps(data,separators=(',',':')).encode(),mtime=0)
    encoded=base64.b64encode(raw).decode()
    chunks=[encoded[i:i+45000] for i in range(0,len(encoded),45000)]
    if not 1<=len(chunks)<=64: raise ValueError()
    meta=dict(through=str(last),count=len(chunks),sha256=hashlib.sha256(raw).hexdigest(),updated=india_now().isoformat())
    files={'latest.json':json.dumps(meta),**{f'part-{i}.txt':v for i,v in enumerate(chunks)}}
    tree=feed.api('/git/trees',{'tree':[dict(path=k,mode='100644',type='blob',content=v) for k,v in files.items()]})
    commit=feed.api('/git/commits',{'message':'Verified MTD '+str(last),'tree':tree['sha'],'parents':[]})
    guard()
    feed.api('/git/refs',{'ref':'refs/heads/portal-archive-'+task,'sha':commit['sha']})
    print('Published verified month',task)


def local_bundle(stamp,token,*,review=False):
    guard()
    if stamp!=today: raise ValueError()
    folder=Path('cloud-review-output' if review else 'cloud-output')
    import github_scorecard as score
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,'w') as z:
        for name in (score.image_filename(day,review=review),'cloud-prepare-result.json'):
            z.write(folder/name,name)
    image,meta=score.validate_bundle(buf.getvalue(),day,review=review)
    return image,meta,{'github_run_id':os.environ['GITHUB_RUN_ID']}


def send():
    if task=='coimbatore':
        import coimbatore_daily_reports as c
        sys.argv=['coimbatore_daily_reports.py','deliver']
        c.main()
    elif task=='madurai':
        import green_api_daily_sales as m
        numbers=m.madurai_priority_recipients(is_pilot=False)
        if not any(n.endswith('4392') for n in numbers) or any(n.endswith('7979') for n in numbers):
            raise ValueError('Routing')
        print('Madurai approved roster checked',len(numbers))
        m.scorecard.download=local_bundle
        failed=False
        for review in (False,True):
            print('Daily Review' if review else 'Daily Sales',day,flush=True)
            try:
                m.main(review=review)
            except Exception as exc:
                print('Held',type(exc).__name__)
                failed=True
        if failed: raise RuntimeError()


if __name__=='__main__':
    try:
        os.umask(0o077)
        guard()
        if sys.argv[1]=='build':
            with open(os.devnull,'w') as quiet,redirect_stdout(quiet),redirect_stderr(quiet):
                build()
        else:
            {'gate':gate,'publish':publish,'send':send}[sys.argv[1]]()
    except Exception as exc:
        import traceback
        print('Stopped',task,type(exc).__name__,[(Path(f.filename).name,f.lineno) for f in traceback.extract_tb(exc.__traceback__)[-6:]])
        if sys.argv[1] in ('build','prepare'):
            import vetbuddy_download as vb
            print('Last VetBuddy stage',vb.CURRENT_STEP[:225])
        raise SystemExit(1) from None
