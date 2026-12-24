#!/usr/bin/env python3
"""GoFrugal HQ 3123 browser CSV download. Python 3.9+, local Chrome session."""
import argparse
import csv
import fcntl
import hashlib
import json
import os
import re
import signal
import sys
import tempfile
import time
from datetime import date,datetime,timedelta
from decimal import Decimal,InvalidOperation
from pathlib import Path
from urllib.parse import urlsplit,unquote
from zoneinfo import ZoneInfo
from contextlib import contextmanager

ROOT=Path(__file__).resolve().parent
PRIVATE=ROOT/'.gofrugal-private'
OUT=ROOT/'Downloads'/'GoFrugal'
HOST='sanchuhq.gofrugal.com'
PORTAL_URL='https://'+HOST+'/RayMedi_HQ/index.do'
REPORT_ID='3123'
REPORT_URL='https://'+HOST+'/RayMedi_HQ/mainIndex.do?page=%2Fsmartreport%2Findex.html%23%2Freports%3FreportId%3D'+REPORT_ID+'%26productId%3D4'
IST=ZoneInfo('Asia/Kolkata')
STEP='starting'
AUTH_SUBMITTED=False


class StopRun(Exception):pass


def progress(text):
    global STEP
    STEP=text;print('STEP: '+text,flush=True)


def write_json(path,data):
    temp=path.with_suffix(path.suffix+'.tmp')
    temp.write_text(json.dumps(data,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
    os.chmod(temp,0o600);os.replace(temp,path)


def trusted_frames(context):
    return [f for tab in list(context.pages) for f in tab.frames
            if urlsplit(f.url).hostname==HOST and urlsplit(f.url).scheme=='https']


def pump(context):
    for tab in list(context.pages):
        if not tab.is_closed():tab.wait_for_timeout(200);return


def visible(locator):return [x for x in locator.all() if x.is_visible()]


def one(locator,label):
    matches=visible(locator)
    if len(matches)!=1:raise StopRun('Expected one visible '+label+'; found '+str(len(matches))+'.')
    return matches[0]


def button(frame,text):
    return one(frame.get_by_role('button',name=re.compile('^'+re.escape(text)+'$',re.I)),text+' button')


def report_frame(context):
    pump(context)
    for frame in trusted_frames(context):
        if urlsplit(frame.url).path=='/smartreport/index.html' and re.search(r'reportid=3123(?:&|$)',unquote(frame.url),re.I):
            if frame.get_by_text('Main Filters',exact=True).first.is_visible():return frame
    return None


def open_report_from_home(context, tab):
    from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

    progress('direct report link did not load; opening GoFrugal Home report search')
    tab.goto(PORTAL_URL, wait_until='domcontentloaded', timeout=45000)
    search = tab.get_by_role('navigation').get_by_role('textbox')
    deadline = time.monotonic() + 45
    while not search.first.is_visible() and time.monotonic() < deadline:
        if login_frame(context) is not None:
            raise StopRun('GoFrugal returned to the login form during report recovery.')
        pump(context)
    if not search.first.is_visible():
        raise StopRun('GoFrugal Home did not show its report search during recovery.')

    one(search, 'GoFrugal report search').fill(REPORT_ID, timeout=10000)
    result = tab.get_by_role('listbox').get_by_role('option')
    try:
        result.first.wait_for(state='visible', timeout=15000)
    except PlaywrightTimeoutError:
        raise StopRun('GoFrugal Home search did not return report 3123.') from None
    one(result, 'GoFrugal report search result').click(timeout=15000)
    progress('search result opened; waiting for report 3123 filters')
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        frame = report_frame(context)
        if frame is not None:
            return frame
    raise StopRun('GoFrugal Home search opened a result, but report 3123 filters did not load.')


def open_report(context,tab,manual):
    progress('opening GoFrugal report 3123')
    tab.goto(REPORT_URL,wait_until='domcontentloaded',timeout=90000)
    if manual:
        print('Sign in if asked. Open Reports > Sales > Item wise > Sales Detail - Customer Itemwise.',flush=True)
        print('Leave Main Filters open. Do not export manually; the script will set the dates.',flush=True)
        while True:
            input('When Main Filters are visible, return here and press Return: ')
            frame=report_frame(context)
            if frame is not None:return frame
            print('Report 3123 Main Filters were not found in this Chrome window yet.',flush=True)
    attempted=False
    deadline=time.monotonic()+90
    while time.monotonic()<deadline:
        frame=report_frame(context)
        if frame is not None:return frame
        login=login_frame(context)
        if login is not None and not attempted:
            attempted=True
            automatic_login(login)
            # Authentication should leave the login form. Do not submit twice.
            end=time.monotonic()+30
            while time.monotonic()<end:
                if login_frame(context) is None:break
                pump(context)
            else:raise StopRun('GoFrugal did not leave the login screen after one login attempt. Check the password using credential setup, or sign in manually if the site requests another step.')
            progress('login submitted; reopening report 3123')
            tab.goto(REPORT_URL,wait_until='domcontentloaded',timeout=60000)
    if login_frame(context) is None:
        return open_report_from_home(context, tab)
    raise StopRun('Report 3123 not ready after login/session recovery. Retry with --login to inspect the site.')


def login_frame(context):
    for frame in trusted_frames(context):
        if visible(frame.locator('input[name="j_username"],input#j_username')) and visible(frame.locator('input[name="j_password"][type="password"],input#j_password[type="password"]')):
            return frame
    return None


def automatic_login(frame):
    global AUTH_SUBMITTED
    from sales_keychain import credentials,KeychainError
    def trusted():
        address=urlsplit(frame.url)
        if address.scheme!='https' or address.hostname!=HOST or address.port not in (None,443):raise StopRun('Login origin changed; credentials were not submitted.')
    trusted()
    user=one(frame.locator('input[name="j_username"],input#j_username'),'GoFrugal username field')
    password=one(frame.locator('input[name="j_password"][type="password"],input#j_password[type="password"]'),'GoFrugal password field')
    submit=one(frame.get_by_role('button',name=re.compile(r'^\s*Login\s*$',re.I)),'GoFrugal Login button')
    # Reject a form explicitly directed to a different host before retrieving secrets.
    action=password.evaluate('el => el.form ? el.form.action : location.href')
    dest=urlsplit(action)
    if dest.scheme!='https' or dest.hostname!=HOST or dest.port not in (None,443):raise StopRun('Unexpected login destination; credentials were not submitted.')
    progress('restoring GoFrugal login from Mac Keychain')
    try:secret=credentials()
    except KeychainError as exc:raise StopRun(str(exc)) from None
    try:
        trusted();user.fill(secret['username'],timeout=10000)
        trusted();password.fill(secret['password'],timeout=10000)
        trusted();AUTH_SUBMITTED=True;submit.click(timeout=15000)
    except StopRun:raise
    except Exception:raise StopRun('Automatic login could not complete. No credentials included in diagnostics.') from None
    finally:
        secret.clear()


def calendar_select(frame,index,label):
    selects=visible(frame.locator('select.dropDown'))
    if len(selects)!=4:raise StopRun('Expected four calendar dropdowns (month/year on each side).')
    select=selects[index]
    current=select.evaluate('el => el.selectedOptions[0].textContent.trim()')
    if current!=label:select.select_option(label=label,timeout=10000)


def pick_day(frame,side,day):
    # Four native dropdowns and td.clickable/.off are present in the capture.
    # Find the nearest calendar container around this side's month control.
    month=visible(frame.locator('select.dropDown'))[side*2]
    root=month.locator('xpath=ancestor::*[.//td[contains(concat(" ",normalize-space(@class)," ")," clickable ")]][1]')
    matches=visible(root.locator('td.clickable:not(.off)').filter(has_text=re.compile(r'^\s*'+str(day)+r'\s*$')))
    if len(matches)!=1:
        tables=[table for table in root.locator('table').all() if table.locator('td.clickable').count()>=20]
        if len(tables)==2:
            matches=visible(tables[side].locator('td.clickable:not(.off)').filter(has_text=re.compile(r'^\s*'+str(day)+r'\s*$')))
    if len(matches)!=1:raise StopRun('Could not uniquely locate day '+str(day)+' in the requested calendar month.')
    matches[0].click(timeout=10000)


def set_calendar_side(frame,side,day):
    progress('setting '+('Start' if side==0 else 'End')+' Date to '+day.isoformat())
    calendar_select(frame,side*2+1,str(day.year))
    calendar_select(frame,side*2,day.strftime('%b'))
    pick_day(frame,side,day.day)


def calendar_order(start,current_end):
    # Past ranges: lower Start before lowering End. For a range wholly after
    # the displayed range, first extend End so Start does not exceed it.
    return (1,0) if start>current_end else (0,1)


def select_calendar_range(frame,start,end):
    headings=visible(frame.locator('.sr-12date'))
    if len(headings)!=2:raise StopRun('Expected Start Date and End Date headings in the calendar.')
    try:
        current_end=datetime.strptime(headings[1].inner_text().strip(),'%d-%m-%Y').date()
    except ValueError:raise StopRun('Could not read the displayed calendar End Date.')
    for side in calendar_order(start,current_end):
        set_calendar_side(frame,side,start if side==0 else end)
    expected=[start.strftime('%d-%m-%Y'),end.strftime('%d-%m-%Y')]
    try:
        frame.wait_for_function(r"""expected => {
            const dates=Array.from(document.querySelectorAll('.sr-12date'))
                .filter(el=>el.getClientRects().length&&getComputedStyle(el).visibility!=='hidden')
                .map(el=>el.textContent.trim());
            return JSON.stringify(dates)===JSON.stringify(expected);
        }""",arg=expected,timeout=3000)
    except Exception:
        displayed=[x.inner_text().strip() for x in visible(frame.locator('.sr-12date'))]
        # Only print recognised dates, never arbitrary page text.
        safe=[x if re.fullmatch(r'\d{2}-\d{2}-\d{4}',x) else '[unreadable]' for x in displayed]
        raise StopRun('Calendar dates did not settle to the request; displayed '+', '.join(safe)+'. No export attempted.')


def date_panel_state(frame):
    # Read only known date controls, never login values or report rows.
    return frame.evaluate(r"""() => {
        const shown=el=>!!el && el.getClientRects().length>0 &&
            getComputedStyle(el).visibility!=='hidden' &&
            el.getBoundingClientRect().width>0 && el.getBoundingClientRect().height>0;
        const fields=Array.from(document.querySelectorAll('.sr-dateFilterName input[readonly]'));
        const links=Array.from(document.querySelectorAll('a')).filter(el=>shown(el)&&/^\s*Date\s*$/i.test(el.textContent));
        const field=fields.length===1?fields[0]:null;
        const panel=field && field.closest('.panel-collapse');
        return {field_count:fields.length,visible_fields:fields.filter(shown).length,
            date_links:links.length,link_expanded:links.length===1?links[0].getAttribute('aria-expanded'):null,
            panel_found:!!panel,panel_open:!!panel&&(panel.classList.contains('in')||panel.classList.contains('show')),
            panel_closed:!!panel&&panel.classList.contains('collapse')&&!panel.classList.contains('in')&&!panel.classList.contains('show'),
            transitioning:!!panel&&panel.classList.contains('collapsing')};
    }""")


def date_panel_mode(state):
    if state['transitioning']:return 'waiting'
    if state['field_count']==1 and state['visible_fields']==1:return 'visible'
    if state['field_count']==1 and state['visible_fields']==0 and state['date_links']==1:
        if state['panel_open'] or state['link_expanded']=='true':return 'waiting'
        if state['panel_closed'] or state['link_expanded']=='false':return 'closed'
    return 'waiting'


def ready_date_field(frame,timeout=30):
    progress('waiting for Bill Dt. section to finish loading')
    deadline=time.monotonic()+timeout
    previous=None;stable_since=time.monotonic()
    while time.monotonic()<deadline:
        state=date_panel_state(frame)
        if state!=previous:previous=state;stable_since=time.monotonic()
        mode=date_panel_mode(state)
        # A report heading alone does not mean Angular's filter panel is ready.
        if mode!='waiting' and time.monotonic()-stable_since>=0.8:
            field=frame.locator('.sr-dateFilterName input[readonly]:visible')
            if mode=='closed':
                progress('expanding the confirmed closed Date section once')
                one(frame.locator('a').filter(has_text=re.compile(r'^\s*Date\s*$',re.I)),'Date filter section').click(timeout=10000)
                try:field.wait_for(state='visible',timeout=30000)
                except Exception:
                    raise StopRun('Date section was clicked once, but Bill Dt. did not become visible. No calendar or export clicked.') from None
            return one(field,'Bill Dt. field')
        frame.wait_for_timeout(200)
    raise StopRun('Bill Dt. section did not reach one stable visible field or a confirmed closed Date panel. No section click or export attempted.')


def date_range(frame,start,end):
    ready_date_field(frame)
    field=frame.locator('.sr-dateFilterName input[readonly]:visible')
    progress('clicking the visible Bill Dt. field once')
    one(field,'Bill Dt. field').click(timeout=15000)
    progress('waiting for Start Date / End Date calendar controls')
    frame.get_by_text('Start Date',exact=True).first.wait_for(state='visible',timeout=30000)
    frame.locator('select.dropDown:visible').nth(3).wait_for(state='visible',timeout=30000)
    select_calendar_range(frame,start,end)
    expected=[start.strftime('%d-%m-%Y'),end.strftime('%d-%m-%Y')]
    progress('applying the date popup')
    one(frame.locator('button.btn-sm').filter(has_text=re.compile(r'^\s*Apply\s*$',re.I)),'calendar Apply').click()
    selected=one(field,'Bill Dt. field').input_value()
    if re.findall(r'\d{2}-\d{2}-\d{4}',selected)!=expected:
        raise StopRun('Applied Bill Dt. range does not match the request. No export attempted.')


def shop_snapshot(frame):
    return frame.locator('.select2-selection--multiple').evaluate_all(r"""els=>els
      .filter(el=>el.getClientRects().length&&getComputedStyle(el).visibility!=='hidden')
      .map(el=>{
        const clean=s=>String(s||'').replace(/[×✕\u200b\ufeff]/g,'').replace(/\s+/g,' ').trim();
        const choices=Array.from(el.querySelectorAll('.select2-selection__choice'));
        return choices.length?choices.map(choice=>{
          const clone=choice.cloneNode(true);
          clone.querySelectorAll('.select2-selection__choice__remove').forEach(x=>x.remove());
          return clean(choice.getAttribute('title')||clone.textContent);
        }):[clean(el.textContent)];
      })""")


def all_shops_confirmed(snapshot):
    return snapshot==[['All Shop Name']]


def shop_scope(frame):
    progress('confirming All Shop Name')
    chips=frame.locator('.select2-selection--multiple')
    if not visible(chips):
        one(frame.locator('a').filter(has_text=re.compile(r'^\s*Standard\s*\*?\s*$',re.I)),'Standard section').click()
    # Opening Standard starts an asynchronous render. v4 checked immediately
    # after click, so an empty/transitional chip could be rejected as restricted.
    progress('waiting for Standard shop selection to finish rendering')
    deadline=time.monotonic()+30
    stable=0
    while time.monotonic()<deadline:
        snapshot=shop_snapshot(frame)
        stable=stable+1 if all_shops_confirmed(snapshot) else 0
        if stable>=3:break
        frame.page.wait_for_timeout(200)
    else:
        write_json(ROOT/'GoFrugal_Shop_Check.json',{'purpose':'selected shop-widget labels only; no input values, table rows, credentials or session URLs',
            'step':STEP,'visible_widget_selections':snapshot})
        raise StopRun('Could not confirm solely All Shop Name after waiting. No export attempted. Attach GoFrugal_Shop_Check.json from the scheduled runtime.')
    restricted=frame.locator('input[placeholder="Enter Value"]:enabled').evaluate_all(
        'els => els.some(el => !!el.value.trim())')
    if restricted:raise StopRun('An Advanced filter value is present. Clear Advanced filters before downloading.')


class ExportBudget:
    def __init__(self,seconds):self.deadline=time.monotonic()+seconds
    def remaining(self):
        seconds=self.deadline-time.monotonic()
        if seconds<=0:raise StopRun('Report loading and downloading exceeded the 5-minute limit.')
        return seconds
    def milliseconds(self):return max(1,int(self.remaining()*1000))


@contextmanager
def limited_save(seconds):
    # macOS main-thread signal also bounds Playwright save_as, which otherwise
    # waits for transfer completion without its own timeout argument.
    def expired(signum,frame):raise StopRun('CSV transfer exceeded the remaining 5-minute export budget.')
    old_handler=signal.signal(signal.SIGALRM,expired)
    old_timer=signal.setitimer(signal.ITIMER_REAL,seconds)
    try:yield
    finally:
        signal.setitimer(signal.ITIMER_REAL,0)
        signal.signal(signal.SIGALRM,old_handler)
        if old_timer[0]:signal.setitimer(signal.ITIMER_REAL,*old_timer)


CSS_PATH_JS=r"""el => {
 const parts=[];
 while(el&&el.nodeType===1){
   if(el.id){parts.unshift('#'+CSS.escape(el.id));break;}
   const tag=el.tagName.toLowerCase();
   const peers=el.parentElement?Array.from(el.parentElement.children).filter(x=>x.tagName===el.tagName):[el];
   parts.unshift(tag+':nth-of-type('+(peers.indexOf(el)+1)+')');el=el.parentElement;
 }
 return parts.join(' > ');
}"""


def csv_panel_button(frame):
    # Exclude the green offline shortcut. Find the CSV row's separate Export
    # button by its visible label and nearest common row ancestor.
    found={}
    labels=visible(frame.get_by_text(re.compile(r'^\s*Export as csv\s*$',re.I)))
    for label in labels:
        if label.evaluate("el => ['BUTTON','INPUT'].includes(el.tagName)"):continue
        row=label.locator('xpath=ancestor::*[.//button or .//input[@type="button"] or .//input[@type="submit"]][1]')
        matches=visible(row.get_by_role('button',name='Export',exact=True))
        if len(matches)==1:
            found[matches[0].evaluate(CSS_PATH_JS)]=matches[0]
    if len(found)>1:raise StopRun('More than one CSV export row is visible. Close extra report panels.')
    return next(iter(found.values()),None)


def discover_export_navigation(frame):
    # Use only Export-labelled attributes/classes actually present in this DOM.
    # No coordinates, guessed menu position, offline shortcut or PDF controls.
    selectors=frame.evaluate(r"""() => {
      const path="""+CSS_PATH_JS+r""";
      // Observed on the fresh cloud profile: #export > a contains this
      // specific normal sidebar icon. Its "export3" class does not match
      // the older generic export-token expression below.
      const menus=Array.from(document.querySelectorAll('#export'))
        .filter(el=>el.getClientRects().length&&el.querySelector('i.icons-export3-icomoon'));
      if(menus.length===1){
        const links=Array.from(menus[0].querySelectorAll(':scope > a'))
          .filter(el=>el.getClientRects().length);
        if(links.length===1)return [path(links[0])];
      }
      const found=new Set();
      for(const el of document.querySelectorAll('a,button,[role=button],li,i,span')){
        if(!el.getClientRects().length)continue;
        const cls=typeof el.className==='string'?el.className:'';
        const title=el.getAttribute('title')||el.getAttribute('aria-label')||el.getAttribute('data-original-title')||'';
        const identified=/^Export$/i.test(title.trim())||/(^|[-_ ])export($|[-_ ])/i.test(cls);
        if(!identified||/offline|mail|pdf|csv|xls|ods/i.test(cls+' '+title))continue;
        const target=el.closest('a,button,[role=button],li');
        if(target&&target.getClientRects().length&&target.textContent.trim().length<30)found.add(path(target));
      }
      return Array.from(found);
    }""")
    return selectors[0] if len(selectors)==1 else None


def open_export_panel(frame,budget,manual):
    progress('identifying normal Export panel control')
    if csv_panel_button(frame) is not None:return
    saved=PRIVATE/'export-navigation.json'
    selector=None
    if saved.exists():selector=json.loads(saved.read_text(encoding='utf-8')).get('selector')
    selector=selector or discover_export_navigation(frame)
    if selector:
        progress('opening the normal Export panel')
        one(frame.locator(selector),'saved Export menu control').click(timeout=budget.milliseconds())
        deadline=min(budget.deadline,time.monotonic()+10)
        while time.monotonic()<deadline:
            pump(frame.page.context)
            if csv_panel_button(frame) is not None:
                write_json(saved,{'selector':selector,'purpose':'normal Export sidebar only'});return
    if not manual:
        if os.environ.get('SANCHU_CLOUD_DOWNLOAD_TEST') == '1':
            controls=frame.evaluate(r"""() => {
              const path="""+CSS_PATH_JS+r""";
              return Array.from(document.querySelectorAll('a,button,[role=button],li'))
                .filter(el=>el.getClientRects().length&&!el.closest('table,tbody,[role=row]')&&el.querySelector('i,svg'))
                .slice(0,70).map(el=>({selector:path(el),tag:el.tagName,
                  classes:typeof el.className==='string'?el.className:'',
                  icons:Array.from(el.querySelectorAll('i,svg')).slice(0,3).map(x=>({tag:x.tagName,
                    classes:typeof x.className==='string'?x.className:'',
                    name:x.getAttribute('data-icon')||null})),
                  export_label:/^Export$/i.test((el.textContent||'').trim()),
                  export_title:/^Export$/i.test(el.getAttribute('title')||el.getAttribute('aria-label')||'')}));
            }""")
            write_json(ROOT/'Cloud_Export_Controls.json',{'controls':controls})
        raise StopRun('Export sidebar control needs one-time mapping. Retry with --login and follow the Export-panel prompt.')
    progress('one-time setup: identifying the normal Export panel control')
    frame.evaluate(r"""() => {
      const path="""+CSS_PATH_JS+r""";
      window.__gofrugalExportSelector=null;
      const record=event=>{
        const target=event.target.closest('a,button,[role=button],li')||event.target.closest('i,svg')||event.target;
        if(target&&!['HTML','BODY'].includes(target.tagName)&&!target.closest('tbody,[role=row]'))window.__gofrugalExportSelector=path(target);
      };
      window.__gofrugalExportRecorder=record;
      document.addEventListener('click',record,true);
    }""")
    print('Open ONLY the Export panel using its left sidebar icon. Do not click CSV Export yet.',flush=True)
    print('This one-time manual setup pause is excluded from the 5-minute automated budget.',flush=True)
    paused=time.monotonic()
    try:
        while True:
            input('When Export as csv and its separate Export button are visible, press Return here: ')
            pump(frame.page.context)
            if csv_panel_button(frame) is not None:break
            print('Normal CSV export row not visible yet. Open the Export panel, not the green CSV shortcut.',flush=True)
        selector=frame.evaluate('() => window.__gofrugalExportSelector')
        if not selector:raise StopRun('Export panel opened, but its click was not captured. Retry --login and click the sidebar icon once.')
        write_json(saved,{'selector':selector,'purpose':'normal Export sidebar only'})
    finally:
        budget.deadline+=time.monotonic()-paused
        frame.evaluate('() => document.removeEventListener("click",window.__gofrugalExportRecorder,true)')


def apply_and_wait(frame,budget):
    progress('applying Main Filters')
    button(frame,'Apply').click(timeout=budget.milliseconds())
    progress('waiting for report results; 5-minute combined load/download limit')
    next_notice=time.monotonic()+20
    while True:
        remaining=budget.remaining();pump(frame.page.context)
        footer=frame.get_by_text(re.compile(r'Total:\s*[\d,]+\s*Record\(s\)',re.I))
        if any(x.is_visible() for x in footer.all()):return
        if time.monotonic()>=next_notice:
            print('Still loading; '+str(int(remaining))+' seconds remain in the export budget.',flush=True)
            next_notice=time.monotonic()+20


def capture_download(frame,budget):
    context=frame.page.context;downloads=[];attached=[]
    def received(item):downloads.append(item)
    def attach(tab):
        if tab not in attached:tab.on('download',received);attached.append(tab)
    for tab in list(context.pages):attach(tab)
    context.on('page',attach)
    try:
        progress('clicking Export beside Export as csv in the normal Export panel')
        frame.page.bring_to_front()
        control=csv_panel_button(frame)
        if control is None:raise StopRun('Normal CSV export row disappeared. No offline shortcut will be used.')
        control.click(timeout=budget.milliseconds())
        progress('waiting for CSV download')
        next_notice=time.monotonic()+20
        while True:
            remaining=budget.remaining()
            pump(context)
            if downloads:return downloads[0]
            if time.monotonic()>=next_notice:
                print('Waiting for CSV; '+str(int(remaining))+' seconds remain.',flush=True)
                next_notice=time.monotonic()+20
    finally:
        context.remove_listener('page',attach)
        for tab in attached:tab.remove_listener('download',received)


def norm(value):return re.sub(r'[^a-z0-9]','',str(value or '').casefold())


def parse_bill_day(value):
    for fmt in ('%d-%m-%Y','%Y-%m-%d','%d/%m/%Y','%Y-%m-%d %H:%M:%S','%d-%m-%Y %H:%M:%S'):
        try:return datetime.strptime(value.strip(),fmt).date()
        except ValueError:pass
    raise StopRun('An unrecognised bill date was found in the CSV.')


def validate_csv_encoding(path,start,end,encoding):
    with path.open(encoding=encoding,newline='') as handle:
        reader=csv.reader(handle);intro=[];header=None
        required={'outletname','billno','billdt','itemcode','soldqty','itemamtbeforegst','customercode'}
        for _ in range(12):
            row=next(reader,None)
            if row is None:break
            keys=[norm(x) for x in row]
            if required.issubset(keys):
                if any(keys.count(key)!=1 for key in required):raise StopRun('Duplicate required CSV headings.')
                header={key:keys.index(key) for key in required};break
            intro.extend(row)
        if header is None:raise StopRun('Expected 3123 CSV headings were not found.')
        title=next((x for x in intro if re.search(r'Sales\s+Detail\s*-\s*Customer\s+Itemwise',x,re.I)),None)
        if title is None:raise StopRun('CSV title does not match report 3123.')
        period=re.compile(r'DATE\s*:\s*from\s+(\d{2}-\d{2}-\d{4})\s+(?:to\s+)?(\d{2}-\d{2}-\d{4})',re.I)
        match=period.search(title)
        if not match or list(match.groups())!=[start.strftime('%d-%m-%Y'),end.strftime('%d-%m-%Y')]:
            raise StopRun('CSV declared period differs from the requested dates.')
        shop=re.compile(r'Shop\s+Name\s*:\s*All\s+Shop\s+Name',re.I)
        if not shop.search(title):raise StopRun('CSV heading does not confirm All Shop Name.')
        remaining=shop.sub('',period.sub('',re.sub(r'Sales\s+Detail\s*-\s*Customer\s+Itemwise','',title,flags=re.I)))
        if remaining.strip(' \n\r\t;,'):raise StopRun('CSV heading contains additional unverified filter information.')
        all_lines=0;madurai_lines=0;amount=Decimal('0');low=None;high=None
        for row in reader:
            if not row or not any(x.strip() for x in row):continue
            if len(row)<=header['outletname']:raise StopRun('A CSV row has no outlet column.')
            outlet=row[header['outletname']].strip()
            if not outlet:continue # Printed total row.
            if len(row)<=max(header.values()):raise StopRun('A CSV transaction row is incomplete.')
            rawday=row[header['billdt']]
            if not rawday.strip() and 'total' in outlet.casefold():continue
            day=parse_bill_day(rawday)
            if not start<=day<=end:raise StopRun('A CSV transaction is outside the requested period.')
            all_lines+=1;low=min(low,day) if low else day;high=max(high,day) if high else day
            if norm(outlet)=='sanchumadurai':
                madurai_lines+=1
                try:amount+=Decimal(row[header['itemamtbeforegst']].replace(',','').strip() or '0')
                except InvalidOperation:raise StopRun('A Madurai sales amount is not numeric.')
                if not amount.is_finite():raise StopRun('A Madurai sales amount is not finite.')
        return {'requested_from':str(start),'requested_to':str(end),'shop_scope':'All Shop Name',
            'all_units_transaction_lines':all_lines,'madurai_transaction_lines':madurai_lines,
            'madurai_sales_before_GST':str(amount.quantize(Decimal('0.01'))),
            'actual_min_bill_date':str(low) if low else None,'actual_max_bill_date':str(high) if high else None,
            'ready_for_dashboard':madurai_lines>0,
            'review_note':None if madurai_lines else 'No Madurai lines: review before reporting zero sales.'}


def validate_csv(path,start,end):
    if path.stat().st_size>50*1024*1024:raise StopRun('CSV exceeds the 50 MB validation limit.')
    for encoding in ('utf-8-sig','cp1252'):
        try:return validate_csv_encoding(path,start,end,encoding)
        except UnicodeDecodeError:continue
    raise StopRun('CSV character encoding could not be read.')


def save_cookies(context):
    cookies=[x for x in context.cookies() if x.get('domain','').lstrip('.') in (HOST,'gofrugal.com')]
    write_json(PRIVATE/'session-cookies.json',cookies)


def diagnostic(context):
    frames=[]
    for frame in trusted_frames(context):
        try:
            fields=frame.locator('input,select,button,.sr-12date').evaluate_all(r"""els=>els.map(el=>({
                tag:el.tagName,type:el.type||'',id:el.id||'',name:el.name||'',classes:typeof el.className==='string'?el.className:'',
                visible:!!el.getClientRects().length,readonly:!!el.readOnly,disabled:!!el.disabled,
                ui_text:/^(Apply|Export as CSV|Login|Start Date|End Date|\d{2}-\d{2}-\d{4})$/i.test((el.textContent||'').trim())?el.textContent.trim():null,
                date_value:/^\d{2}-\d{2}-\d{4}( to \d{2}-\d{2}-\d{4})?$/.test(el.value||'')&&el.type!=='password'?el.value:null
            }))""")
            item={'path':urlsplit(frame.url).path,'controls':fields}
            if urlsplit(frame.url).path=='/smartreport/index.html':
                item['date_panel']=date_panel_state(frame)
            frames.append(item)
        except Exception:continue
    write_json(ROOT/'GoFrugal_Download_Check.json',{'purpose':'UI control metadata only','step':STEP,'frames':frames})


def run(args,start,end):
    # Playwright API debug logging can include values passed to fill().
    os.environ.pop('DEBUG',None)
    os.environ.pop('PWDEBUG',None)
    from playwright.sync_api import sync_playwright
    os.umask(0o077);PRIVATE.mkdir(mode=0o700,exist_ok=True);OUT.mkdir(parents=True,exist_ok=True)
    if not (PRIVATE/'chrome-profile').exists():raise StopRun('Run bash setup_gofrugal.sh in this folder first.')
    base='GoFrugal_3123_'+start.isoformat()+'_to_'+end.isoformat()
    manifest_path=OUT/(base+'.json')
    with (PRIVATE/'download.lock').open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise StopRun('Another GoFrugal download is running.')
        include_returns = getattr(args, 'include_returns', False)
        if manifest_path.exists() and not args.refresh and not include_returns:
            previous=json.loads(manifest_path.read_text(encoding='utf-8'));name=previous['file_name']
            if Path(name).name!=name:raise StopRun('Unexpected existing CSV path.')
            source=OUT/name;validate_csv(source,start,end)
            if hashlib.sha256(source.read_bytes()).hexdigest()!=previous['sha256']:raise StopRun('Existing CSV checksum changed.')
            write_json(OUT/'GoFrugal_Latest.json',previous)
            print('VALID EXISTING:',source);print('Use --refresh to test a fresh browser download.');return
        with sync_playwright() as p:
            try:
                if os.environ.get('SANCHU_CLOUD_DOWNLOAD_TEST') == '1':
                    from cloud_credentials import browser_options
                    sizing = browser_options()
                else:
                    sizing = {'no_viewport': True}
                context=p.chromium.launch_persistent_context(str(PRIVATE/'chrome-profile'),channel='chrome',headless=args.headless,accept_downloads=True,**sizing)
            except Exception:raise StopRun('Could not open GoFrugal Chrome. Close the setup browser and retry.')
            try:
                context.set_default_timeout(10000)
                saved=PRIVATE/'session-cookies.json'
                if args.test_relogin:
                    progress('test: clearing this dedicated GoFrugal browser session')
                    context.clear_cookies()
                    tab=context.new_page()
                    tab.goto('https://'+HOST+'/RayMedi_HQ/index.do',wait_until='domcontentloaded',timeout=60000)
                    tab.evaluate('() => { localStorage.clear(); sessionStorage.clear(); }')
                    tab.close()
                    context.clear_cookies()
                if saved.exists() and not args.login and not args.test_relogin:
                    cookies=json.loads(saved.read_text(encoding='utf-8'))
                    if any(x.get('domain','').lstrip('.') not in (HOST,'gofrugal.com') for x in cookies):raise StopRun('Unexpected domain in local session cookies.')
                    context.add_cookies(cookies)
                tab=context.new_page()
                for old in list(context.pages):
                    if old!=tab:old.close()
                frame=open_report(context,tab,args.login)
                if args.test_relogin and not AUTH_SUBMITTED:raise StopRun('Re-login test did not encounter the login form; automatic login has not been proven.')
                save_cookies(context)
                date_range(frame,start,end);shop_scope(frame)
                budget=ExportBudget(300)
                apply_and_wait(frame,budget)
                open_export_panel(frame,budget,args.login)
                download=capture_download(frame,budget)
                with tempfile.TemporaryDirectory(prefix='gofrugal-',dir=OUT) as temporary:
                    part=Path(temporary)/'download.csv'
                    progress('saving and validating CSV')
                    with limited_save(budget.remaining()):download.save_as(str(part))
                    details=validate_csv(part,start,end)
                    digest=hashlib.sha256(part.read_bytes()).hexdigest()
                    target=OUT/(base+'_'+digest[:12]+'.csv')
                    os.replace(part,target)
                    manifest=dict(details,file_name=target.name,sha256=digest,source='GoFrugal HQ browser report 3123',downloaded_at_IST=datetime.now(IST).isoformat())
                    write_json(manifest_path,manifest);write_json(OUT/'GoFrugal_Latest.json',manifest)
                if include_returns:
                    import gofrugal_daily_returns
                    gofrugal_daily_returns.download(sys.modules[__name__], context, tab, start, end, OUT)
                known_items = getattr(args, 'known_items', None)
                if known_items is not None:
                    import gofrugal_item_master
                    gofrugal_item_master.download(sys.modules[__name__], context, tab, target, known_items, OUT)
                save_cookies(context)
                print('SAVED:',target);print(json.dumps(details,indent=2))
                print('Completed. No WhatsApp message sent; no schedule installed.')
            except Exception:
                try:diagnostic(context)
                except Exception:pass
                if args.diagnose:
                    print('DIAGNOSTIC PAUSE: Chrome stays open at '+STEP+'. Take a screenshot before changing anything.',flush=True)
                    try:input('After capturing it, press Return to close Chrome: ')
                    except (EOFError,KeyboardInterrupt):pass
                raise
            finally:context.close()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--from',dest='start',type=date.fromisoformat)
    parser.add_argument('--to',dest='end',type=date.fromisoformat)
    parser.add_argument('--login',action='store_true')
    parser.add_argument('--headless',action='store_true')
    parser.add_argument('--refresh',action='store_true')
    parser.add_argument('--test-relogin',action='store_true',help='Clear dedicated GoFrugal session and prove Keychain login before download')
    parser.add_argument('--diagnose',action='store_true',help='Keep Chrome open on failure for a screenshot; no retry')
    parser.add_argument('--include-returns', action='store_true', help='Also download and verify GoFrugal sales returns report 3126.')
    parser.add_argument('--validate-file',type=Path)
    args=parser.parse_args()
    if bool(args.start)!=bool(args.end):parser.error('Supply both --from and --to, or neither for yesterday in India.')
    if args.login and args.headless:parser.error('--login requires a visible browser.')
    if args.test_relogin and (args.login or not args.refresh):parser.error('--test-relogin requires --refresh and cannot use --login.')
    yesterday=datetime.now(IST).date()-timedelta(days=1)
    start,end=(args.start,args.end) if args.start else (yesterday,yesterday)
    if end<start or end>yesterday:parser.error('Choose an ordered date range ending no later than yesterday.')
    print('GoFrugal browser downloader v6 — stable Date panel; explicit calendar stages; Keychain',flush=True)
    if args.validate_file:print(json.dumps(validate_csv(args.validate_file,start,end),indent=2));return
    run(args,start,end)


if __name__=='__main__':
    try:main()
    except (KeyboardInterrupt,EOFError):print('Stopped.',file=sys.stderr);sys.exit(130)
    except StopRun as exc:print('STOP: '+str(exc)+' Attach GoFrugal_Download_Check.json if present.',file=sys.stderr);sys.exit(1)
    except Exception as exc:
        print('STOP: '+type(exc).__name__+' during '+STEP+'. Attach GoFrugal_Download_Check.json and the STEP lines.',file=sys.stderr)
        sys.exit(1)
