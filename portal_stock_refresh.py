"""Capture exactly yesterday's 3434 stock report, aggregate by SKU and outlet."""
import csv,os,re,sys
from collections import defaultdict
from datetime import datetime,timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from traceback import extract_tb
from urllib.error import HTTPError
import portal_feed as pf

UNITS={'sanchu madurai':'Madurai','sanchu coimbatore':'Coimbatore'}
def aggregate(path,day):
    from closing_stock_validation import label,number
    rows=csv.reader(path.open(encoding='utf-8-sig',newline=''))
    titles=[]
    for i,row in enumerate(rows):
        if {'OUTLET NAME','Itemcode','Closing Qty','Stk Val WithoutTax'}<=set(row):
            header=row;break
        if i>=10:raise ValueError('Missing stock report headers')
        titles.extend(row)
    else:raise ValueError('Missing stock report headers')
    title=' '.join(titles)
    if not re.search(r'\bAs\s+On\s+'+day.strftime('%d-%m-%Y')+r'\b',title,re.I) or 'All Shop Name' not in title:
        raise ValueError('Wrong snapshot date or outlet scope')
    def col(*names,optional=False):
        match=[i for i,h in enumerate(header) if re.sub(r'[^a-z0-9]','',h.casefold()) in names]
        if len(match)==1:return match[0]
        if optional and not match:return None
        raise ValueError('Missing or ambiguous stock field')
    outlet=col('outletname');code=col('itemcode');name=col('itemname');qty=col('closingqty');val=col('stkvalwithouttax')
    cat=col('category','categoryname','itemcategory','itemcategoryname','kom',optional=True)
    merged=defaultdict(lambda:[Decimal(0),Decimal(0)])
    seen=set();meta={}
    for row in rows:
        if not any(x.strip() for x in row):continue
        if len(row)!=len(header):raise ValueError('Stock export row length differs')
        u=UNITS.get(label(row[outlet]).casefold())
        if not u:continue
        c,n=label(row[code]),label(row[name])
        if not c or not n:raise ValueError('Stock detail lacks SKU identity')
        q,v=number(row[qty],'Closing Qty'),number(row[val],'Stk Val WithoutTax')
        seen.add(u)
        if not q and not v:continue
        k=u,c;category=label(row[cat]) if cat is not None else 'Unclassified'
        if k in meta and meta[k]!=(n,category):raise ValueError('Inconsistent SKU metadata')
        meta[k]=n,category
        merged[k][0]+=q;merged[k][1]+=v
    if seen!=set(UNITS.values()) or not merged:raise ValueError('Missing unit detail')
    data=dict(window=[str(day),str(day)],coverage=[str(day)],units=list(UNITS.values()),stock=[[u,c,*meta[u,c],str(q),str(v)] for (u,c),(q,v) in sorted(merged.items()) if q or v])
    if not all(any(r[0]==u for r in data['stock']) for u in UNITS.values()):raise ValueError('Unit stock missing')
    return data

def download(day,path):
    import gofrugal_download as gf
    import closing_stock_download as stock
    from cloud_credentials import browser_options
    from playwright.sync_api import sync_playwright
    with TemporaryDirectory(prefix='portal-stock-') as tmp,sync_playwright() as p:
        gf.ROOT=gf.PRIVATE=Path(tmp);gf.AUTH_SUBMITTED=False
        ctx=p.chromium.launch_persistent_context(tmp,channel='chrome',headless=False,accept_downloads=True,**browser_options())
        try:
            ctx.set_default_timeout(15000)
            tab=ctx.pages[0] if ctx.pages else ctx.new_page()
            for attempt in range(3):
                try:
                    frame=stock.open_report(gf,ctx,tab,'3434')
                    stock.set_stock_date(gf,frame,day,immediate_apply=attempt>0)
                    stock.select_all_shops(gf,frame,'3434')
                    gf.apply_and_wait(frame,gf.ExportBudget(300))
                    stock.exclude_zero_stock(frame)
                    gf.apply_and_wait(frame,gf.ExportBudget(300))
                    stock.export(gf,frame,path,gf.ExportBudget(300))
                    return
                except Exception as e:
                    print('Stock attempt',attempt+1,type(e).__name__,[(Path(t.filename).name,t.lineno) for t in extract_tb(e.__traceback__)[-4:]],flush=True)
                    if attempt==2:raise
                    path.unlink(missing_ok=True)
        finally:ctx.close()

def main():
    if os.environ.get('GITHUB_REPOSITORY')!=pf.REPO or os.environ.get('GITHUB_REF')!='refs/heads/main':raise ValueError('Unexpected scope')
    now=datetime.now(pf.IST).date();day=now-timedelta(days=1)
    if day<datetime.fromisoformat('2026-12-22').date():raise ValueError('Unexpected report date')
    branch='portal-stock-current'
    try:
        ref=pf.api('/git/ref/heads/'+branch)['object']['sha']
        commit=pf.api('/commits/'+ref)['commit']['message']
        if commit=='Verified MTD '+str(day):
            print('Stock already verified',day);return
    except HTTPError as e:
        if e.code!=404:raise
    with TemporaryDirectory(prefix='portal-stock-source-') as folder:
        path=Path(folder)/'3434.csv'
        download(day,path)
        data=aggregate(path,day)
        if datetime.now(pf.IST).date()!=now:raise ValueError('Run crossed midnight')
        pf.publish(data,branch,allow_public_aggregates=True)
        print('Verified stock SKU lines',len(data['stock']),'as of',day,flush=True)
if __name__=='__main__':
    os.umask(0o077)
    try:main()
    except Exception as e:
        print('Stock held',type(e).__name__,[(Path(t.filename).name,t.lineno) for t in extract_tb(e.__traceback__)[-5:]],flush=True)
        sys.exit(1)
