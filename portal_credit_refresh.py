"""Validate both VetBuddy AR workbooks and send named rows to the owner-private Site.

The public feed gets totals, plus a first name and amount per debtor (owner's decision, 24 December 2026).
Family names, phone numbers and email addresses are never published.
"""
from datetime import date, datetime, timedelta
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import tempfile
import unicodedata
from urllib.parse import urlsplit, urljoin
from urllib.error import HTTPError
from zoneinfo import ZoneInfo

import xlrd

FIRST = date(2024, 4, 1)
UNITS = ('Madurai', 'Coimbatore')
BRANCH = 'portal-credit-current'
REPO = 'andersonckpl/sanchu-daily-sales'

def money(v):
    n=Decimal(str(v or 0))
    if not n.is_finite() or n != n.quantize(Decimal('0.01')) or n < 0:
        raise ValueError('Invalid amount')
    return n.quantize(Decimal('0.01'))

def parse(path, unit, day):
    b=xlrd.open_workbook(path, on_demand=True)
    try:
        s=b.sheet_by_index(0)
        if s.cell_value(0,0)!='Accounts Receivable (A/R) by period w/contact details':
            raise ValueError('Wrong report')
        h=s.row_values(1)
        if h[0]!='From' or h[2]!='To' or xlrd.xldate_as_datetime(h[1],b.datemode).date()!=FIRST or xlrd.xldate_as_datetime(h[3],b.datemode).date()!=day:
            raise ValueError('Incorrect date filters')
        if not re.fullmatch(r'Clinic Sanchu Animal Hospital\s*-\s*'+unit+r'\s*\(Division of CKR Retail Pvt Ltd\)', h[4].strip()):
            raise ValueError('Wrong clinic')
        match=re.fullmatch(r'Search Result \((\d+)\)',s.cell_value(3,0))
        if not match: raise ValueError('Missing result count')
        count=int(match[1])
        if s.nrows != 7+count+bool(count): raise ValueError('Unexpected result rows')
        if count and s.row_values(4)!=['First Name','Last Name','Home-Phone','Email','Amount']:
            raise ValueError('Unexpected report columns')
        rows=[]
        for i in range(5,5+count):
            first,last,_,_,due=s.row_values(i)
            if not isinstance(first,str) or not isinstance(last,str) or not (first.strip() or last.strip()):
                raise ValueError('Invalid name')
            if len(first)>250 or len(last)>250 or not money(due):
                raise ValueError('Unexpected debtor')
            rows.append([first.strip(),last.strip(),str(money(due))])
        t=s.nrows-3
        if not s.cell_value(t,0).startswith('Total Accounts Receivable (In Certain Period)') or not s.cell_value(t+2,0).startswith('Total Accounts Receivable (Until Date of)'):
            raise ValueError('Missing totals')
        total=sum((money(r[2]) for r in rows),Decimal('0.00'))
        if total!=money(s.cell_value(t,4)) or total!=money(s.cell_value(t+2,4)) or money(s.cell_value(t+1,4)):
            raise ValueError('Receivables do not reconcile')
        return rows
    finally: b.release_resources()

TITLES = {'mr', 'mrs', 'ms', 'miss', 'dr', 'sri', 'smt', 'master', 'baby'}
NO_NAME = 'Name not recorded'

def first_name(first, last=''):
    """One word from the name, without titles, initials or anything holding a digit."""
    for part in re.split(r'[\s.,()/&@_-]+', unicodedata.normalize('NFKC', f'{first} {last}')):
        word = ''.join(c for c in part if unicodedata.category(c)[0] in 'LM' or c == "'")
        if len(word) >= 2 and not re.search(r'\d', part) and word.casefold() not in TITLES:
            return word[:20]
    return NO_NAME

def public_names(detail):
    """Unit rows of first name and amount, largest first. Stops if anything else would get out."""
    units = {u: sorted(([first_name(r[0], r[1]), r[2]] for r in detail['units'][u]), key=lambda r: -Decimal(r[1])) for u in UNITS}
    for name, due in (r for u in UNITS for r in units[u]):
        if name != NO_NAME and not re.fullmatch(r"[^\W\d_][^\d\s@._-]{1,19}", name) or not re.fullmatch(r'\d{1,12}\.\d{2}', due):
            raise ValueError('Name is not masked')
    return {'through': detail['through'], 'units': units}

def prepare(paths, day):
    detail={u:parse(paths[u],u,day) for u in UNITS}
    common={'from':FIRST.isoformat(),'through':day.isoformat()}
    summary={**common,'units':{u:{'count':len(detail[u]),'amount':str(sum((money(r[2]) for r in detail[u]),Decimal('0.00')))} for u in UNITS}}
    return summary,{**common,'units':detail}

def private_site(path, payload=None):
    import requests
    token=os.environ['PORTAL_AR_SITE_SERVICE']
    # Dedicated owner-private Site, fixed URL. No redirects, response bodies or secrets printed.
    response=requests.request('GET' if payload is None else 'POST',
        'https://sanchu-credit-manager.ckr-retail-p-7520.chatgpt.site'+path,
        headers={'OAI-Sites-Authorization':'Bearer '+token},json=payload,
        allow_redirects=False,timeout=45)
    if response.status_code!=200: raise ValueError('Restricted site request failed')
    d=response.json()
    if set(d)!={'from','through','units'} or d['from']!=FIRST.isoformat() or set(d['units'])!=set(UNITS) or not re.fullmatch(r'\d{4}-\d\d-\d\d',d['through']):
        raise ValueError('Unexpected restricted site response')
    for u in UNITS:
        row=d['units'][u]
        if set(row)!={'count','amount'} or type(row['count']) is not int or row['count']<0 or not isinstance(row['amount'],str) or not re.fullmatch(r'\d{1,12}\.\d{2}',row['amount']):
            raise ValueError('Invalid restricted summary')
    return d

def export(context,unit,day,destination):
    import vetbuddy_download as v
    import time
    tab=context.new_page()
    def forms():
        return [f for f in v.trusted_frames(context) if f.locator('input[name=datefrom]').count()==1]
    def wait_for(find,seconds):
        until=time.monotonic()+seconds
        while time.monotonic()<until:
            v.pump(context)
            found=find()
            if found:return found
        return []
    def links():
        return [l for f in v.trusted_frames(context) for l in f.locator('[data-ajax-url*="datewise_invoice_outstanding.php"]').all()]
    try:
        response=tab.goto(v.HOME_URL,wait_until='domcontentloaded',timeout=90000)
        v.recover_login(context,tab)
        def menu_shown():
            return any(f.get_by_text(x,exact=True).first.is_visible() for f in v.trusted_frames(context) for x in ('Settings','Business Intelligence'))
        if not wait_for(menu_shown,15):
            # Fixed marker names and counts only, never page text. Then one fresh load; the password is never sent twice.
            body=tab.locator('body').inner_text(timeout=5000).lower()
            print('VetBuddy home not ready: HTTP',response.status if response else None,'path',urlsplit(tab.url).path,'text length',len(body),
                'user boxes',tab.locator('input[name="userid"]').count(),'password boxes',tab.locator('input[type="password"]').count(),
                'markers',[m for m in ('sign in','login','loading','maintenance','error','choose clinic','select clinic','session','too many','captcha','verify','blocked') if m in body])
            tab.goto(v.HOME_URL,wait_until='domcontentloaded',timeout=90000)
            v.recover_login(context,tab)
        tab.wait_for_load_state('load',timeout=30000)
        # VetBuddy signs a direct report address out. Go through its own menu, as the daily sales download does.
        v.progress('opening Business Intelligence menu')
        if not v.click_menu_text(context,'Business Intelligence',seconds=2):
            if not v.click_menu_text(context,'Settings') or not v.click_menu_text(context,'Business Intelligence'):
                raise ValueError('Business Intelligence menu unavailable')
        v.progress('waiting for the AR report link')
        found=wait_for(links,45)
        candidates=[]
        if found:
            v.progress('opening the AR report')
            # The link can sit in a closed menu section, so use its own click handler.
            found[-1].evaluate('el => el.click()')
            candidates=wait_for(forms,60)
        if not candidates:
            # Fixed marker names and counts only, never page text.
            frames=v.trusted_frames(context)
            print(f'AR report unavailable: links {len(found)}; frames {len(frames)}; menu {any(urlsplit(f.url).path.endswith("/business_menu.php") for f in frames)}; signed out {v.login_frame(context) is not None}')
        if len(candidates)!=1:raise ValueError('AR report form unavailable')
        tabform=candidates[0]
        v.set_text(tabform,'input[name=datefrom]',f'{FIRST:%m/%d/%Y}','AR opening date')
        v.set_text(tabform,'input[name=dateto]',f'{day:%m/%d/%Y}','AR closing date')
        options=tabform.locator('select[name=selclinic] option').all_text_contents()
        labels=[x for x in options if re.fullmatch(r'Sanchu Animal Hospital\s*-\s*'+unit+r'\s*\(Division of CKR Retail Pvt Ltd\)',x.strip())]
        if len(labels)!=1: raise ValueError('Clinic option not verified')
        v.set_select(tabform,'select[name=selclinic]','AR clinic',' '.join(labels[0].split()))
        form=tabform.locator('form:has(input[name=datefrom]):has([name=cmdxls])')
        if not form.evaluate("""(f, host) => {const a=new URL(f.action);const b=f.querySelector('[name=cmdxls]');if(a.protocol!=='https:'||a.hostname!==host||a.port||!a.pathname.endsWith('/datewise_invoice_outstanding.php')||f.method.toLowerCase()!=='post'||b.hasAttribute('formaction'))return false; f.target='_self';if(b.hasAttribute('formtarget'))b.formTarget='_self';return true;}""",v.HOST):
            raise ValueError('Unexpected report submission')
        # VetBuddy either offers a link to the workbook or sends the file straight away.
        direct=[]
        for page in context.pages: page.on('download',lambda file:direct.append(file))
        context.on('page',lambda page:page.on('download',lambda file:direct.append(file)))
        # A "Click here" already on the page belongs to something else. A reloaded page loses this mark.
        for _,old in v.export_links(context): old.evaluate("el => el.setAttribute('data-before-export','1')")
        def fresh_links():
            return [(f,l) for f,l in v.export_links(context) if l.get_attribute('data-before-export') is None]
        tabform.locator('[name=cmdxls]').click()
        v.progress('waiting for the AR workbook')
        ready=wait_for(lambda:direct or fresh_links(),180)
        if len(ready)!=1:
            # Fixed marker names and counts only, never page text.
            for f in v.trusted_frames(context):
                body=f.locator('body').inner_text(timeout=5000).lower()
                print('AR export page: path',urlsplit(f.url).path,'markers',[m for m in ('xls file created','click here','search result','no record','total accounts receivable','error','please select','loading','sign in') if m in body])
            raise ValueError('AR download link not found')
        def trusted(address):
            url=urlsplit(address.removeprefix('blob:'))
            if url.scheme!='https' or url.hostname!=v.HOST or url.port not in (None,443): raise ValueError('Unexpected download origin')
        if not direct:
            f,link=ready[0]
            trusted(urljoin(f.url,link.get_attribute('href') or ''))
            v.progress('opening the AR workbook link')
            link.click()
            # The file can arrive through another tab, so watch every page.
            if not wait_for(lambda:direct,120):
                print('AR workbook did not download: pages',len(context.pages),'link type',urlsplit(link.get_attribute('href') or '').path.rpartition('.')[2][:5] if link.count() else 'gone')
                raise ValueError('AR workbook download did not start')
        trusted(direct[0].url)
        direct[0].save_as(destination)
        parse(destination,unit,day)
    finally:
        # The menu can open the report in another tab. Close both, so the next hospital starts clean.
        for page in list(context.pages): page.close()

def publish(summary, names=None):
    from portal_feed import api
    if os.environ['GITHUB_REPOSITORY']!=REPO: raise ValueError('Unexpected repository')
    parent=api('/git/ref/heads/'+BRANCH)['object']['sha']
    prev=api('/commits/'+parent)['commit']['message']
    if not re.fullmatch(r'Verified AR \d{4}-\d\d-\d\d',prev): raise ValueError('Unexpected AR history')
    if prev.split()[-1]>=summary['through']:
        print('A snapshot at least as recent is already published.');return
    files={'summary.json':summary}
    if names:
        if names['through']!=summary['through']: raise ValueError('Names and totals are from different days')
        files['names.json']=names
    tree=api('/git/trees',{'tree':[dict(path=k,mode='100644',type='blob',content=json.dumps(v,separators=(',',':'))) for k,v in files.items()]})
    commit=api('/git/commits',{'message':'Verified AR '+summary['through'],'tree':tree['sha'],'parents':[parent]})
    api('/git/refs/heads/'+BRANCH,{'sha':commit['sha'],'force':False},'PATCH')
    print('Verified AR snapshot published through '+summary['through'])

def main():
    os.umask(0o077)
    for k in ('DEBUG','PWDEBUG'):os.environ.pop(k,None)
    day=datetime.now(ZoneInfo('Asia/Kolkata')).date()-timedelta(days=1)
    test=os.environ.get('AR_TEST_ONLY')=='true'
    status=private_site('/api/status')
    print('Restricted Site authorization and summary verified through '+status['through'])
    if not test and status['through']>=day.isoformat():
        # Recover a pending anonymous publish independently, without exposing names.
        if status['through']==day.isoformat():publish(status)
        print('Already current; no source download needed.');return
    from playwright.sync_api import sync_playwright
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        browser=pw.chromium.launch(channel='chrome',headless=False,args=['--window-size=1600,1000'])
        try:
            context=browser.new_context(accept_downloads=True,viewport={'width':1600,'height':1000})
            paths={u:Path(tmp)/(u+'.xls') for u in UNITS}
            for u in UNITS: export(context,u,day,paths[u])
            summary,detail=prepare(paths,day)
        finally: browser.close()
    print('Both clinics reconciled for '+day.isoformat())
    masked=public_names(detail)
    print('Masked debtor rows '+', '.join(f"{u} {len(masked['units'][u])}" for u in UNITS))
    if not test:
        saved=private_site('/api/refresh',detail)
        if saved!=summary or private_site('/api/status')!=summary:
            raise ValueError('Restricted write/readback mismatch')
        publish(summary,masked)
    else: print('Dry run; nothing published.')

if __name__=='__main__':
    try:main()
    except Exception as e:
        import traceback
        print('AR refresh stopped at',[(Path(x.filename).name,x.lineno) for x in traceback.extract_tb(e.__traceback__)[-3:]])
        # StopRun messages are fixed wording from vetbuddy_download, never page text.
        reason=': '+str(e)[:160] if type(e).__name__=='StopRun' else ''
        print('AR refresh failed safely ('+type(e).__name__+reason+'); previous snapshot retained.')
        raise SystemExit(1) from None
