#!/usr/bin/env python3
"""Local Vetbuddy XLS exporter for Madurai. Python 3.9+."""
import argparse
import fcntl
import hashlib
import json
import os
import re
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
HOME_URL = 'https://sanchu.thevetbuddy.com/home_dashboard.html'
HOST = 'sanchu.thevetbuddy.com'
CLINIC = 'Sanchu Animal Hospital - Madurai (Division of CKR Retail Pvt Ltd)'
REPORT_URL = 'https://'+HOST+'/sanchu/sales_by_planitem.php'
HOME_CLINIC = CLINIC  # Clinic opened after sign-in. CLINIC is swapped for Coimbatore exports.
CLINIC_PAGE = '/user_clinic_selection.html'
MENU_WAIT = 60  # Seconds for Business Intelligence to list its reports.
PRIVATE = ROOT / '.vetbuddy-private'
OUT = ROOT / 'Downloads' / 'Vetbuddy'
CURRENT_STEP = 'starting'
AUTH_SUBMITTED = False


def progress(message):
    global CURRENT_STEP
    CURRENT_STEP = message
    print('STEP: '+message,flush=True)


SELECT_JS = r"""(el, spec) => {
 const clean=x=>String(x||'').replace(/\s+/g,' ').trim();
 const options=Array.from(el.options);
 const matches=spec.label === null ? options.slice(0,1) :
   options.filter(x=>clean(x.textContent)===spec.label);
 if(matches.length!==1) return 'missing or ambiguous option';
 const option=matches[0];
 if(el.disabled||option.disabled) return 'disabled control or option';
 if(el.value!==option.value) {
   el.value=option.value;
   el.dispatchEvent(new Event('input',{bubbles:true}));
   el.dispatchEvent(new Event('change',{bubbles:true}));
 }
 return el.selectedOptions.length===1 && el.selectedOptions[0]===option ? 'ok' : 'selection did not stick';
}"""


TEXT_JS = r"""(el, value) => {
 if(el.disabled) return 'disabled control';
 if(el.value!==value) {
   const setter=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set;
   setter.call(el,value);
   el.dispatchEvent(new Event('input',{bubbles:true}));
   el.dispatchEvent(new Event('change',{bubbles:true}));
   el.dispatchEvent(new Event('blur',{bubbles:true}));
 }
 return el.value===value ? 'ok' : 'value did not stick';
}"""


def set_select(page, selector, description, label=None):
    progress(description)
    result = page.locator(selector).evaluate(SELECT_JS,{'label':label})
    if result != 'ok':
        raise StopRun(description+': '+result+'. No export accepted.')


def set_text(page, selector, value, description):
    progress(description)
    result = page.locator(selector).evaluate(TEXT_JS,value)
    if result != 'ok':
        raise StopRun(description+': '+result+'. No export accepted.')


class StopRun(Exception):
    pass


def chunks(start, end):
    if end < start:
        raise ValueError('The end date is earlier than the start date.')
    while start <= end:
        last = min(end, start + timedelta(days=29))
        yield start, last
        start = last + timedelta(days=1)


def write_json(path, data):
    temp = path.with_suffix(path.suffix + '.tmp')
    temp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    os.chmod(temp, 0o600)
    os.replace(temp, path)


# Read checkbox/radio descriptors even when custom styling hides the underlying
# input. Never read passwords, text-entry values, patient tables or session data.
TOGGLES_JS = r"""() => Array.from(document.querySelectorAll('input[type=checkbox],input[type=radio]')).map((el,index)=>{
 const clean=x=>String(x||'').replace(/\s+/g,' ').trim().slice(0,240);
 let labels=Array.from(el.labels||[]).map(x=>clean(x.textContent));
 for(let n=el.nextSibling,i=0;n&&i<3;n=n.nextSibling,i++) {
   if(n.nodeType===3&&clean(n.textContent)) labels.push(clean(n.textContent));
   if(n.nodeType===1&&['LABEL','SPAN'].includes(n.tagName)) labels.push(clean(n.textContent));
 }
 let parent=el.parentElement;
 for(let i=0;parent&&i<4;i++,parent=parent.parentElement){
   if(parent.querySelectorAll('input,select,button').length===1&&parent.textContent.length<240)
     labels.push(clean(parent.textContent));
 }
 return {index,type:el.type,id:clean(el.id),name:clean(el.name),
   value:clean(el.value),checked:el.checked,disabled:el.disabled,
   labels:Array.from(new Set(labels.filter(Boolean)))};
})"""


# Exact names/values confirmed by Andy's Vetbuddy_Filter_Check.json. The custom
# UI omits accessible labels on most inputs, so label matching cannot find them.
FILTERS = (
    ('Goods', 'checkbox', 'chkgoods', 'chkgoods', True),
    ('Service', 'checkbox', 'chkservice', 'service', True),
    ('All Patients', 'radio', 'chkcomment', 'All', True),
    ('Different performed/billed clinic only', 'checkbox', 'chkcrossclinic', 'true', False),
    ('Show Payment Type', 'checkbox', 'chkpaymenttype', 'True', False),
)


def find_toggle(items, label, kind, name, value):
    matches = [x for x in items if x.get('type') == kind and
               x.get('name') == name and x.get('value') == value]
    if len(matches) != 1:
        raise StopRun('Could not uniquely identify the ' + label + ' filter. '
                      'Attach Vetbuddy_Filter_Check.json so its custom controls can be mapped.')
    return matches[0]


def verify_toggles(page):
    snapshot = page.evaluate(TOGGLES_JS)
    # Safe diagnostic retained locally in case custom control markup differs.
    write_json(ROOT / 'Vetbuddy_Filter_Check.json', {'purpose':'checkbox/radio labels only', 'controls':snapshot})
    for label, kind, name, value, desired in FILTERS:
        item = find_toggle(page.evaluate(TOGGLES_JS), label, kind, name, value)
        control = page.locator('input[type=checkbox],input[type=radio]').nth(item['index'])
        if item['checked'] != desired:
            if item['disabled']:
                raise StopRun('A required filter is disabled. Attach Vetbuddy_Filter_Check.json.')
            # Native input click dispatches the normal change handlers for
            # custom-styled controls, including inputs hidden by their skin.
            control.evaluate('(el) => el.click()')
        if control.is_checked() != desired:
            raise StopRun('Could not set a required filter. Attach Vetbuddy_Filter_Check.json.')
    # Verify all again: handlers on one filter must not undo another.
    snapshot = page.evaluate(TOGGLES_JS)
    for label, kind, name, value, desired in FILTERS:
        if find_toggle(snapshot, label, kind, name, value)['checked'] != desired:
            raise StopRun('Filter states changed unexpectedly. No export accepted.')
    radios = [x for x in snapshot if x.get('type') == 'radio' and x.get('name') == 'chkcomment']
    if any(x.get('checked') and x.get('value') != 'All' for x in radios):
        raise StopRun('An IPD/OPD restriction is still selected. No export accepted.')


def validate_xls(path, start, end):
    import xlrd
    try:
        wb = xlrd.open_workbook(str(path), on_demand=True)
    except Exception:
        raise StopRun('The downloaded file is not a readable XLS workbook. No report accepted.')
    try:
        ws = wb.sheet_by_index(0)
        top = ' '.join(str(ws.cell_value(r,c)) for r in range(min(5,ws.nrows)) for c in range(ws.ncols))
        clean = re.sub(r'\s+', ' ', top)
        expected = 'From ' + start.strftime('%b %d, %Y') + ' To ' + end.strftime('%b %d, %Y')
        if expected not in clean or CLINIC not in clean:
            raise StopRun('Downloaded report dates or clinic differ from the requested range. No report accepted.')
        if 'Showing Goods and Service' not in clean or 'All Patient' not in clean:
            raise StopRun('Downloaded workbook does not confirm Goods + Service and All Patients.')
        header = None
        for r in range(min(12, ws.nrows)):
            values = [str(ws.cell_value(r,c)).strip() for c in range(ws.ncols)]
            if {'Client ID','Date','Invoice #','Plan Category','Plan SubCategory','Patient'}.issubset(values):
                header = r
                date_col = values.index('Date')
                serial_col = values.index('Sr No.') if 'Sr No.' in values else values.index('Sr No')
                break
        if header is None:
            raise StopRun('Expected transaction headings were not found in the XLS.')
        count = 0
        for r in range(header+1, ws.nrows):
            serial = str(ws.cell_value(r,serial_col)).strip()
            if not re.fullmatch(r'\d+(?:\.0+)?', serial):
                continue
            raw = ws.cell_value(r,date_col)
            try:
                if ws.cell_type(r,date_col) == xlrd.XL_CELL_DATE:
                    day = xlrd.xldate_as_datetime(raw,wb.datemode).date()
                else:
                    raw = re.sub(r'\s+', ' ', str(raw)).strip()
                    match = re.match(r'([A-Za-z]{3}\s+\d{1,2},\s+\d{4})',raw)
                    if not match:
                        raise ValueError('Unknown transaction date format')
                    day = datetime.strptime(match.group(1),'%b %d, %Y').date()
            except (ValueError,TypeError):
                raise StopRun('A transaction date could not be validated. No report accepted.')
            if not start <= day <= end:
                raise StopRun('The downloaded XLS contains a transaction outside the requested dates.')
            count += 1
        return {'transaction_lines':count,'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}
    finally:
        wb.release_resources()


def pump(context):
    for tab in list(context.pages):
        if not tab.is_closed():
            tab.wait_for_timeout(150)
            return


def trusted_frames(context):
    return [frame for tab in list(context.pages) for frame in tab.frames
            if urlsplit(frame.url).hostname == HOST and urlsplit(frame.url).scheme == 'https']


def find_report(context):
    pump(context)  # Discover popups queued while Terminal input blocked events.
    matches = []
    for frame in trusted_frames(context):
        try:
            if (frame.locator('#from').is_visible() and
                    frame.locator('button[name=cmdxls]').is_visible()):
                matches.append(frame)
        except Exception:
            continue
    if len(matches) > 1:
        raise StopRun('Multiple report tabs are open. Close the extra report tabs and retry.')
    return matches[0] if matches else None


def menu_pattern(text):
    # Match the agreed label, tolerating wrapping/NBSP and '&' versus 'and'.
    words=text.split()
    return re.compile(r'^\s*'+r'\s+'.join(r'(?:&|and)' if word=='&' else re.escape(word) for word in words)+r'\s*$',re.I)


def menu_diagnostic(context):
    states=[]
    for frame in trusted_frames(context):
        try:
            items=frame.locator('a,button,[role=link],[role=button]').evaluate_all(r"""els=>els
              .filter(el=>el.getClientRects().length)
              .map(el=>({tag:el.tagName,role:el.getAttribute('role'),
                label:(el.textContent||'').replace(/\s+/g,' ').trim()}))
              .filter(x=>/^(Settings|Business Intelligence)$/i.test(x.label)||/^Detailed\s+Goods\s*(?:&|and)\s*Services\s+usage\s+by\s+Patients$/i.test(x.label))
            """)
            states.append({'path':urlsplit(frame.url).path,'known_menu_controls':items})
        except Exception:continue
    write_json(ROOT/'Vetbuddy_Menu_Check.json',{'purpose':'known report-menu labels only; no page body, credentials or session URLs',
        'step':CURRENT_STEP,'frames':states})


def menu_choice(frame,text):
    pattern=menu_pattern(text)
    # Prefer the clickable link over a nested span matching the same label.
    for locator in [frame.get_by_role('link',name=pattern),frame.get_by_role('button',name=pattern),frame.get_by_text(pattern)]:
        items=[x for x in locator.all() if x.is_visible()]
        if len(items)==1:return items[0]
        if len(items)>1:
            # Identical links to the same route can be repeated by the menu.
            hrefs=[x.get_attribute('href') for x in items]
            if all(hrefs) and len(set(hrefs))==1:return items[0]
    return None


def click_menu_text(context, text, seconds=30):
    deadline = time.monotonic()+seconds
    while time.monotonic() < deadline:
        pump(context)
        # A BI click can open a new tab. Prefer its fresh frame rather than
        # treating labels still visible in the home page as ambiguity.
        for frame in reversed(trusted_frames(context)):
            try:
                choice=menu_choice(frame,text)
                if choice is not None:
                    choice.click(timeout=15000)
                    return True
            except Exception:
                continue
    menu_diagnostic(context)
    return False


def login_frame(context):
    for frame in trusted_frames(context):
        if (frame.locator('input[name="userid"]').is_visible() and
                frame.locator('input[name="passwd"][type="password"]').is_visible()):
            return frame
    return None


def automatic_login(frame):
    global AUTH_SUBMITTED
    from vetbuddy_keychain import credentials,KeychainError
    if AUTH_SUBMITTED:raise StopRun('Vetbuddy requested login again after one attempt. No repeated password submissions.')
    def trusted():
        url=urlsplit(frame.url)
        if url.scheme!='https' or url.hostname!=HOST or url.port not in (None,443):
            raise StopRun('Vetbuddy login origin changed. No credentials submitted.')
    trusted()
    user=frame.locator('input[name="userid"]')
    password=frame.locator('input[name="passwd"][type="password"]')
    submit=frame.locator('button[name="login"][type="submit"]').filter(has_text=re.compile(r'^\s*Sign in\s*$',re.I))
    if user.count()!=1 or password.count()!=1 or submit.count()!=1 or not submit.is_visible():
        raise StopRun('Vetbuddy login controls changed. No credentials submitted.')
    action=password.evaluate('el => el.form ? el.form.action : location.href')
    dest=urlsplit(action)
    if dest.scheme!='https' or dest.hostname!=HOST or dest.port not in (None,443):
        raise StopRun('Unexpected Vetbuddy login destination. No credentials submitted.')
    progress('restoring Vetbuddy login from Mac Keychain')
    try:secret=credentials()
    except KeychainError as exc:raise StopRun(str(exc)) from None
    try:
        trusted();user.fill(secret['username'],timeout=10000)
        trusted();password.fill(secret['password'],timeout=10000)
        trusted();AUTH_SUBMITTED=True;submit.click(timeout=15000)
    except StopRun:raise
    except Exception:raise StopRun('Vetbuddy automatic login could not complete. Credentials omitted from diagnostics.') from None
    finally:secret.clear()


def settled_after_login(context,tab,quiet=3,limit=30):
    # The sign-in form disappears before Vetbuddy finishes its own redirects.
    # Leaving early skips its clinic page, so wait until the address stays put.
    deadline=time.monotonic()+limit
    since,last=time.monotonic(),None
    while time.monotonic()<deadline:
        pump(context)
        try:state=(tab.url,tab.evaluate('document.readyState'))
        except Exception:state=None  # A navigation is in progress.
        if state is None or state[1]!='complete' or state!=last or login_frame(context) is not None:
            since,last=time.monotonic(),state
        elif time.monotonic()-since>=quiet:return True
    return False


def on_clinic_page(tab):
    url=urlsplit(tab.url)
    return url.scheme=='https' and url.hostname==HOST and url.path==CLINIC_PAGE


def choose_clinic(context,tab,seconds=30):
    # After sign-in Vetbuddy asks for the current clinic. Without one the session
    # has no clinics and an empty Business Intelligence menu. Any clinic opens
    # the reports; each export still sets and verifies its own clinic filter.
    if not on_clinic_page(tab):return False
    # TEST BRANCH ONLY: same staff account as in the owner's screenshots? Yes/no only.
    progress('same staff account as the owner: '+('yes' if re.search(r'[?&]staffid=61(?:&|$)',tab.url) else 'no'))
    progress('choosing the current clinic')
    pattern=re.compile(r'^\s*'+r'\s*'.join(map(re.escape,HOME_CLINIC.split()))+r'\s*$',re.I)
    deadline=time.monotonic()+seconds
    names=[]
    while time.monotonic()<deadline and not names:
        pump(context)
        names=[x for x in tab.get_by_text(pattern).all() if x.is_visible()]
    if len(names)!=1:raise StopRun(f'Expected one Madurai clinic on the Vetbuddy clinic page, found {len(names)}.')
    # The whole card may be clickable, or only its arrow. The arrow is used only
    # when it belongs to a card that names this one clinic.
    arrow=names[0].locator("xpath=ancestor::*[.//button or .//a or .//*[@onclick] or .//*[@role='button']][1]")
    def click_arrow():
        if arrow.count()!=1 or len(re.findall(r'Animal\s+Hospital\s*-',arrow.inner_text(),re.I))!=1:return
        control=arrow.locator('button,a,[onclick],[role=button]')
        if control.count()==1:control.click(timeout=10000)
    for click in (lambda:names[0].click(timeout=10000),click_arrow):
        try:click()
        except Exception:pass  # The page can leave while the click is finishing.
        until=time.monotonic()+seconds/2
        while time.monotonic()<until:
            pump(context)
            if not on_clinic_page(tab):
                progress('clinic chosen; waiting for the dashboard')
                settled_after_login(context,tab)
                progress('dashboard greets the owner by name: '+('yes' if re.search(r'Welcome back,\s*Anderson Finance',tab.locator('body').inner_text(),re.I) else 'no'))  # TEST BRANCH ONLY
                # Stay on the dashboard Vetbuddy opens, as a person would.
                if urlsplit(tab.url).path!=urlsplit(HOME_URL).path:
                    tab.goto(HOME_URL,wait_until='domcontentloaded',timeout=90000)
                return True
    raise StopRun('Vetbuddy did not accept the clinic choice.')


def clinic_list_ready(context,frame,seconds=20):
    # The form can appear before its clinic list is usable.
    until=time.monotonic()+seconds
    while time.monotonic()<until:
        pump(context)
        try:
            names=frame.locator('select[name=selclinic]:not([disabled]) option').all_text_contents()
            if [' '.join(x.split()) for x in names].count(HOME_CLINIC)==1:return True
        except Exception:continue
    return False


def open_direct_report(context,seconds=20):
    # In the cloud browser the menu can stay empty even with a clinic chosen.
    # Open the page its report entry leads to, then the report form inside it:
    # Vetbuddy accepts the form address only after the full page was requested.
    wrapper='https://'+HOST+'/sales_by_planitem.phtml'
    menu='https://'+HOST+'/business_menu.phtml'
    for kind,url,referer in (('page',wrapper,menu),('form',REPORT_URL,wrapper)):
        page=context.new_page()
        try:page.goto(url,referer=referer,wait_until='domcontentloaded',timeout=90000)
        except Exception:
            page.close();progress(f'report {kind} did not load');continue
        until=time.monotonic()+seconds
        while time.monotonic()<until and login_frame(context) is None:
            frame=find_report(context)
            if frame is not None:
                if clinic_list_ready(context,frame):
                    progress(f'report {kind} opened by its own address')
                    return frame
                break
        menu_facts(context,'direct '+kind)  # TEST BRANCH ONLY
        progress(f'report {kind} not usable'+(', asked for sign-in' if login_frame(context) is not None else ''))
        page.close()
    return None


def menu_facts(context,label):
    # TEST BRANCH ONLY: wording of the almost empty report menu page (no patient
    # data there), without digits, addresses or the login name; and clinic counts.
    name=os.environ.get('VETBUDDY_USERNAME','')
    def safe(text):
        if name:text=re.sub(re.escape(name),'[login]',text,flags=re.I)
        return re.sub(r'\s+',' ',re.sub(r"\S*[@/]\S*|[^A-Za-z .,:;?!'()&-]",' ',text)).strip()[:300]
    for frame in trusted_frames(context):
        path=urlsplit(frame.url).path
        try:
            if '/business_menu.p' in path:
                text=frame.evaluate('document.body.innerText')
                buttons=frame.locator('button,input[type=button],input[type=submit]').evaluate_all('els=>els.map(e=>(e.getClientRects().length?"shown ":"hidden ")+(e.innerText||e.value||e.getAttribute("aria-label")||e.className))')
                parts=frame.evaluate('[...document.querySelectorAll("[id]")].map(e=>e.id).slice(0,30)')
                if len(text)<600:progress(f'menu wording {label}: '+json.dumps([len(text),safe(text),[safe(x) for x in buttons[:6]],[safe(x) for x in parts]]))
                else:progress(f'menu wording {label}: {len(text)} characters, not shown')
            elif path.endswith('/sales_by_planitem.php'):
                n=frame.locator('select[name=selclinic] option').count()
                progress(f'form {label}: {n} clinic entries, from field {frame.locator("#from").count()}, sign-in {frame.locator("input[type=password]").count()}')
            elif path=='/home_dashboard.html':
                progress(f'home {label}: names Madurai '+str(bool(re.search('madurai',frame.evaluate('document.body.innerText'),re.I))))
        except Exception:progress(f'{label}: a frame could not be read')


def recover_login(context,tab):
    deadline=time.monotonic()+25
    while time.monotonic()<deadline:
        pump(context)
        frame=login_frame(context)
        if frame is not None:
            automatic_login(frame)
            until=time.monotonic()+30
            while time.monotonic()<until:
                pump(context)
                if login_frame(context) is None:break
            else:raise StopRun('Vetbuddy stayed on Sign in after one attempt. Check credentials or any extra verification on the site.')
            progress('login submitted; waiting for Vetbuddy to finish signing in')
            settled_after_login(context,tab)
            if not choose_clinic(context,tab):
                progress('login submitted; opening Vetbuddy home')
                tab.goto(HOME_URL,wait_until='domcontentloaded',timeout=90000)
                choose_clinic(context,tab)
            if login_frame(context) is not None:raise StopRun('Vetbuddy returned to login. Check saved credentials; no retry attempted.')
            return
        if choose_clinic(context,tab):return  # A saved login can also stop at the clinic page.
        for page in trusted_frames(context):
            if page.get_by_text('Settings',exact=True).first.is_visible() or page.get_by_text('Business Intelligence',exact=True).first.is_visible():return


def open_report(context, tab, manual=False):
    # The bare PHP URL was not a working entry point on Andy's Mac. Navigate
    # through the observed home/menu flow so Vetbuddy establishes its own route.
    tab.goto(HOME_URL,wait_until='domcontentloaded',timeout=90000)
    if manual:
        print('Sign in in this Chrome window if asked, then open:',flush=True)
        print('Settings > Business Intelligence > Detailed Goods & Services usage by Patients',flush=True)
        print('Keep only one report tab open. The browser stays open while you do this.',flush=True)
        while True:
            input('When the report filters are visible, return here and press Return: ')
            frame = find_report(context)
            if frame is not None:
                return frame
            print('No report form found yet. Open it in this same setup browser, then retry.',flush=True)
    recover_login(context,tab)
    tab.wait_for_load_state("load",timeout=30000)
    stats = {'responses': [], 'errors': 0}
    def status(response):
        if response.request.resource_type=='document' and urlsplit(response.url).hostname==HOST:
            stats['responses'].append(response.status)
    tab.on('response',status)
    tab.on('pageerror',lambda _:stats.update(errors=stats['errors']+1))
    frame=find_report(context)
    if frame is not None:return frame
    # TEST BRANCH ONLY: which requests the report menu makes. File names and codes only.
    seen=[]
    def name_of(url):
        parts=urlsplit(url);name=parts.path.rsplit('/',1)[-1]
        return ('' if parts.hostname==HOST else 'other-site ')+(name if re.fullmatch(r'[A-Za-z_.-]{1,40}',name) else 'unnamed')
    tab.on('response',lambda r:seen.append(f'{r.status} {r.request.resource_type} {name_of(r.url)}') if r.request.resource_type in ('document','xhr','fetch') or r.status>=400 else None)
    tab.on('requestfailed',lambda r:seen.append('failed '+name_of(r.url)))
    tab.on('pageerror',lambda e:seen.append('error '+re.sub(r"https?://\S+|'[^']*'|\"[^\"]*\"|[^A-Za-z .$_()]",'',str(e))[:80]))
    for frame in trusted_frames(context):
        try:
            links=frame.locator('a').evaluate_all("els=>els.filter(e=>/^\\s*(business (intelligence|menu)|settings)\\s*$/i.test(e.textContent)).map(e=>[e.textContent.trim(),e.getAttribute('href')||'',e.getAttribute('target')||'',!!e.getClientRects().length])")
            progress('menu links: '+json.dumps([[t,name_of('https://'+HOST+'/'+h.split('?')[0]),bool('?' in h),g,v] for t,h,g,v in links][:8]))
        except Exception:progress('menu links: unreadable')
    # Business Intelligence may already be visible, otherwise expand Settings.
    progress('opening Business Intelligence menu')
    if not click_menu_text(context,'Business Intelligence',seconds=2):
        if not click_menu_text(context,'Settings') or not click_menu_text(context,'Business Intelligence'):
            raise StopRun('Could not reach Business Intelligence automatically. '
                          'Attach Vetbuddy_Menu_Check.json from the scheduled runtime.')
    progress('waiting for BI report link in current or new tab')
    label = 'Detailed Goods & Services usage by Patients'
    found=False
    for wait in (5,25,60):  # TEST BRANCH ONLY: note the menu wording as it loads.
        found=click_menu_text(context,label,seconds=min(wait,MENU_WAIT))
        if found:break
        menu_facts(context,f'after {wait}s more')
    progress('menu requests: '+'; '.join(seen[:40]))  # TEST BRANCH ONLY
    if not found:
        # Wait for the shell to finish mounting its authenticated modules.
        prior=len(trusted_frames(context))
        prior_matches=sum(f.get_by_text(menu_pattern(label)).count() for f in trusted_frames(context))
        progress('menu entry missing; opening the report by its own address')
        frame=open_direct_report(context)
        if frame is not None:return frame
        progress('reopening authenticated Business Intelligence dashboard')
        tab.goto('https://'+HOST+'/business_menu.phtml',wait_until='domcontentloaded',timeout=90000)
        if login_frame(context) is not None:
            raise StopRun('The BI session is no longer signed in.')
        if not click_menu_text(context,label,seconds=16):
            menu_facts(context,'full page')  # TEST BRANCH ONLY
            frames=trusted_frames(context)
            is_menu=any(urlsplit(f.url).path.endswith('/business_menu.php') for f in frames)
            count=sum(f.get_by_text(menu_pattern(label)).count() for f in frames)
            body=tab.locator('body').inner_text(timeout=3000).lower()
            flags=[term for term in ('access denied','not authorized','invalid','expired','login','maintenance','forbidden','sign in','permission','loading','security','error','captcha','settings','business intelligence','password','blocked','server') if term in body]
            progress(f'frames {prior}/{len(frames)}, matches {prior_matches}/{count}, HTTP {stats["responses"][-7:]}, errors {stats["errors"]}, visible {len(body)}, markers {flags}')
            raise StopRun('BI report unavailable.')
    progress('report link clicked; waiting for report filters')
    deadline = time.monotonic()+60
    while time.monotonic() < deadline:
        frame = find_report(context)
        if frame is not None:
            return frame
    menu_diagnostic(context)
    raise StopRun('The report form did not open. Attach Vetbuddy_Menu_Check.json from the scheduled runtime.')


def save_session_cookies(context):
    cookies = [x for x in context.cookies() if
               x.get('domain','').lstrip('.') in (HOST,'thevetbuddy.com')]
    write_json(PRIVATE/'session-cookies.json',cookies)


def configure(page, start, end):
    set_select(page,'select[name=selclinic]','confirming Madurai Clinic Group',CLINIC)
    for name in ['selprovider','selsalestype','lstscheduledrug']:
        set_select(page,'select[name="'+name+'"]','clearing '+name+' restriction')
    set_text(page,'input[name=txtstockitem]','','clearing Goods & Service item filter')
    set_text(page,'#txtclient','','clearing Client filter')
    # Run all handlers before verifying final filter states.
    progress('verifying Goods, Service, All Patients and exclusion checkboxes')
    verify_toggles(page)
    for selector, day in [('#from',start),('#to',end)]:
        set_text(page,selector,day.strftime('%m/%d/%Y'),'setting '+selector+' date to '+day.isoformat())
    progress('checking final clinic, dates and filter values')
    for selector, day in [('#from',start),('#to',end)]:
        if page.locator(selector).input_value() != day.strftime('%m/%d/%Y'):
            raise StopRun('Vetbuddy changed a requested date. No export accepted.')
    selected = page.locator('select[name=selclinic]').evaluate("el => el.selectedOptions[0].textContent.replace(/\\s+/g,' ').trim()")
    if selected != CLINIC:
        raise StopRun('The selected clinic is not Madurai.')
    for name in ['selprovider','selsalestype','lstscheduledrug']:
        if page.locator('select[name="'+name+'"]').evaluate('el => el.selectedIndex') != 0:
            raise StopRun('An unintended dropdown restriction is still selected: '+name)
    for selector in ['input[name=txtstockitem]','#txtclient']:
        if page.locator(selector).input_value() != '':
            raise StopRun('An unintended item or client restriction is still selected.')
    verify_toggles(page)


def export_links(context):
    found = []
    for frame in trusted_frames(context):
        try:
            for link in frame.locator('a').filter(has_text=re.compile(r'^\s*Click\s*Here\b',re.I)).all():
                if link.is_visible():
                    found.append((frame,link))
        except Exception:
            continue
    return found


def export_button(frame):
    # The results wrapper can use an INPUT submit control rather than the
    # BUTTON/name combination on the original PHP form. Use the observed label.
    matches = [x for x in frame.get_by_role('button',name=re.compile(
        r'^Extract\s+XLS\s+Report$',re.I)).all() if x.is_visible()]
    if len(matches)!=1:
        raise StopRun('Expected one visible Extract XLS Report control on the results page. '
                      'Attach Vetbuddy_Export_Check.json.')
    return matches[0]


def result_signature(frame):
    try:
        title=frame.get_by_text(re.compile(r'^Search\s+Result\s*\(\d+\)',re.I)).first
        if title.is_visible():
            return title.inner_text().strip()
    except Exception:
        pass
    return None


def results_match_dates(frame, start, end):
    try:
        return (frame.locator('#from').input_value(timeout=1000)==start.strftime('%m/%d/%Y') and
                frame.locator('#to').input_value(timeout=1000)==end.strftime('%m/%d/%Y'))
    except Exception:
        return False


def search_results(source, start, end, seconds=180):
    context=source.page.context
    pump(context)
    baseline={frame:(frame.url,result_signature(frame)) for frame in trusted_frames(context)}
    navigated=set()
    attached=[]

    def navigation(frame):
        navigated.add(frame)

    def attach(tab):
        if tab not in attached:
            tab.on('framenavigated',navigation)
            attached.append(tab)

    for tab in list(context.pages):
        attach(tab)
    context.on('page',attach)
    try:
        button=source.get_by_role('button',name='Search',exact=True)
        new_window=button.evaluate("el => (el.form?.target || '').toLowerCase()==='_blank'")
        progress('filters confirmed; clicking Search')
        button.click(timeout=30000)
        progress('finding the newly generated Search Result page')
        deadline=time.monotonic()+seconds
        while time.monotonic()<deadline:
            pump(context)
            candidates=[]
            for frame in trusted_frames(context):
                signature=result_signature(frame)
                if signature is None:
                    continue
                fresh=(frame not in baseline or frame in navigated or
                       baseline[frame]!=(frame.url,signature))
                # A _blank form must yield fresh results elsewhere. Never
                # mistake an old table on the source form for that result.
                if not fresh and (new_window or frame!=source):
                    continue
                if not results_match_dates(frame,start,end):
                    continue
                try:
                    export_button(frame)
                except StopRun:
                    continue
                candidates.append(frame)
            if len(candidates)==1:
                progress('new Search Result page selected for export')
                return candidates[0]
            if len(candidates)>1:
                export_check(context)
                raise StopRun('Multiple fresh results pages appeared. Attach Vetbuddy_Export_Check.json.')
        export_check(context)
        raise StopRun('Could not identify a fresh Search Result page for the requested dates. '
                      'Attach Vetbuddy_Export_Check.json and the STEP lines.')
    finally:
        context.remove_listener('page',attach)
        for tab in attached:
            tab.remove_listener('framenavigated',navigation)


def export_check(context):
    """Safe form diagnostics, excluding patients, hidden values and URL queries."""
    frames = []
    for frame in trusted_frames(context):
        try:
            buttons = frame.locator('button,input[type=submit],input[type=button]').evaluate_all(r"""els => els
              .filter(el=>/^(Search|Extract\s+XLS\s+Report)$/i.test((el.textContent||el.value||'').trim()))
              .map(el => ({
                tag:el.tagName,name:el.name,type:el.type,text:el.textContent.trim(),value:el.value,
                disabled:el.disabled,has_click_handler:!!el.getAttribute('onclick'),
                click_handler:/cookie|token|password|session|storage/i.test(el.getAttribute('onclick')||'') ?
                  '[omitted]' : (el.getAttribute('onclick')||'').slice(0,2000),
                form_method:el.form?.method || '', form_target:el.form?.target || '',
                form_action_path:el.form ? new URL(el.form.action,location.href).pathname : ''
            }))""")
            frames.append({'path':urlsplit(frame.url).path,'buttons':buttons,
                'search_result':result_signature(frame)})
        except Exception:
            continue
    write_json(ROOT/'Vetbuddy_Export_Check.json',{'purpose':'export form controls only',
        'step':CURRENT_STEP,'frames':frames})


def collect_export(page, seconds=180):
    context = page.page.context
    downloads = []
    attached = []

    def received(download):
        downloads.append(download)

    def attach(tab):
        if tab not in attached:
            tab.on('download',received)
            attached.append(tab)

    for tab in list(context.pages):
        attach(tab)
    context.on('page',attach)
    try:
        # Observe all dedicated-profile pages before clicking: the export may
        # download directly, or generate a link in another page/frame.
        baseline = {(frame,link.get_attribute('href')) for frame,link in export_links(context)}
        progress('clicking Extract XLS Report')
        try:
            page.page.bring_to_front()
            export_button(page).click(timeout=30000)
        except Exception:
            if not downloads:
                raise
        progress('waiting for export link or direct download in any report tab/frame')
        deadline = time.monotonic()+seconds
        clicked = False
        while time.monotonic() < deadline:
            pump(context)
            if downloads:
                return downloads[0]
            if clicked:
                continue
            links = [(frame,link) for frame,link in export_links(context)
                     if (frame,link.get_attribute('href')) not in baseline]
            if len(links)>1:
                export_check(context)
                raise StopRun('Multiple new export links appeared. Attach Vetbuddy_Export_Check.json.')
            if len(links)==1:
                progress('clicking generated Excel link')
                try:
                    links[0][1].click(timeout=30000)
                except Exception:
                    if not downloads:
                        raise
                clicked=True
                progress('waiting for XLS download')
        export_check(context)
        raise StopRun('No XLS download completed after the export click. '
                      'Attach Vetbuddy_Export_Check.json and the Terminal STEP lines.')
    finally:
        context.remove_listener('page',attach)
        for tab in attached:
            tab.remove_listener('download',received)


def export_one(page, start, end, target):
    configure(page,start,end)
    results=search_results(page,start,end)
    download = collect_export(results)
    progress('saving downloaded XLS')
    part = target.with_suffix('.part.xls')
    try:
        download.save_as(str(part))
        progress('validating downloaded XLS dates, clinic and transaction rows')
        details = validate_xls(part,start,end)
        os.replace(part,target)
        return details
    finally:
        if part.exists():
            part.unlink()


def run(args, ranges):
    os.environ.pop('DEBUG',None)
    os.environ.pop('PWDEBUG',None)
    from playwright.sync_api import sync_playwright
    os.umask(0o077)
    PRIVATE.mkdir(mode=0o700,exist_ok=True)
    if not (PRIVATE / 'chrome-profile').exists():
        raise StopRun('Saved Vetbuddy login not found in this folder. Run bash setup_vetbuddy.sh first.')
    OUT.mkdir(parents=True,exist_ok=True)
    with (PRIVATE / 'download.lock').open('a') as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise StopRun('Another Vetbuddy download is already running.')
        with sync_playwright() as p:
            try:
                if os.environ.get('SANCHU_CLOUD_DOWNLOAD_TEST') == '1':
                    from cloud_credentials import browser_options
                    sizing = browser_options()
                else:
                    sizing = {'no_viewport': True}
                ctx = p.chromium.launch_persistent_context(str(PRIVATE/'chrome-profile'),
                    channel='chrome',headless=args.headless,accept_downloads=True,**sizing)
            except Exception:
                raise StopRun('Could not open the saved browser. Close the setup Chrome window and retry.')
            try:
                ctx.set_default_timeout(10000)
                page = ctx.new_page()
                # This is the dedicated automation profile only. Clear its old
                # tabs so a restored report cannot be mistaken for this run's.
                for old_tab in list(ctx.pages):
                    if old_tab != page:
                        old_tab.close()
                cookie_file = PRIVATE/'session-cookies.json'
                if args.test_relogin:
                    progress('test: clearing dedicated Vetbuddy browser login')
                    ctx.clear_cookies()
                    page.goto('https://'+HOST+'/vet_index.html',wait_until='domcontentloaded',timeout=90000)
                    page.evaluate('() => { localStorage.clear(); sessionStorage.clear(); }')
                    ctx.clear_cookies()
                if cookie_file.exists() and not args.login and not args.test_relogin:
                    cookies = json.loads(cookie_file.read_text(encoding='utf-8'))
                    if any(x.get('domain','').lstrip('.') not in (HOST,'thevetbuddy.com') for x in cookies):
                        raise StopRun('Local session cookie file has an unexpected domain. Re-run setup.')
                    ctx.add_cookies(cookies)
                report = None
                for start,end in ranges:
                    target = OUT / ('Vetbuddy_Madurai_'+start.isoformat()+'_to_'+end.isoformat()+'.xls')
                    if target.exists() and not args.refresh:
                        details = validate_xls(target,start,end)
                        print('VALID EXISTING:',target.name,'| lines:',details['transaction_lines'])
                        continue
                    print('Downloading:',start.isoformat(),'to',end.isoformat(),flush=True)
                    if report is None:
                        progress('opening report')
                        report = open_report(ctx,page,manual=args.login)
                        if args.test_relogin and not AUTH_SUBMITTED:
                            raise StopRun('Test did not encounter the Vetbuddy login form; automatic re-login is not proven.')
                        # Save session cookies too: a persistent browser profile
                        # alone may not retain a session-only login on restart.
                        progress('report found; saving local login session')
                        save_session_cookies(ctx)
                    else:
                        # Reuse the route actually opened by Vetbuddy, including
                        # any required query context, without logging/storing it.
                        report.goto(report.url,wait_until='domcontentloaded',timeout=90000)
                        if login_frame(ctx) is not None:
                            report=open_report(ctx,page,manual=args.login)
                    details = export_one(report,start,end,target)
                    write_json(target.with_suffix('.json'),dict(details,clinic=CLINIC,
                        from_date=start.isoformat(),to_date=end.isoformat(),
                        downloaded_at_IST=datetime.now(ZoneInfo('Asia/Kolkata')).isoformat()))
                    print('SAVED:',target,'| transaction lines:',details['transaction_lines'],flush=True)
                    save_session_cookies(ctx)
            finally:
                ctx.close()
    print('Completed. No WhatsApp message sent; no schedule installed.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--from',dest='start',type=date.fromisoformat)
    parser.add_argument('--to',dest='end',type=date.fromisoformat)
    parser.add_argument('--plan',action='store_true',help='Only print export date ranges')
    parser.add_argument('--headless',action='store_true',help='Use after the visible browser test succeeds')
    parser.add_argument('--login',action='store_true',help='Keep browser open for manual sign-in/report navigation')
    parser.add_argument('--refresh',action='store_true',help='Re-export an existing date range')
    parser.add_argument('--test-relogin',action='store_true',help='Clear dedicated session and prove Keychain re-login before download')
    args = parser.parse_args()
    if args.login and args.headless:
        parser.error('--login needs a visible browser; omit --headless.')
    if args.test_relogin and (args.login or not args.refresh or args.plan):
        parser.error('--test-relogin requires --refresh, without --login or --plan.')
    print('Vetbuddy downloader v8 — BI menu/tab waits, Keychain and validated XLS export',flush=True)
    if bool(args.start) != bool(args.end):
        parser.error('Supply both --from and --to, or neither for yesterday in India.')
    yesterday = datetime.now(ZoneInfo('Asia/Kolkata')).date()-timedelta(days=1)
    start,end = (args.start,args.end) if args.start else (yesterday,yesterday)
    if end > yesterday:
        parser.error('Use dates through yesterday only; today is incomplete.')
    if end < start:
        parser.error('--to must not be earlier than --from.')
    ranges = list(chunks(start,end))
    if args.plan:
        for a,b in ranges:
            print(a.isoformat(),'to',b.isoformat(),'('+str((b-a).days+1)+' days)')
        return
    run(args,ranges)


if __name__ == '__main__':
    try:
        main()
    except (KeyboardInterrupt,EOFError):
        print('Stopped.',file=sys.stderr)
        sys.exit(130)
    except StopRun as exc:
        print('STOP:',str(exc),file=sys.stderr)
        sys.exit(1)
    except Exception as exc:
        # Browser tracebacks can contain session/download URLs. Keep them local
        # and out of logs shared in chat; report only the error class.
        print('STOP: '+type(exc).__name__+' during '+CURRENT_STEP+'. Attach the Terminal output and '
              'Vetbuddy_Filter_Check.json if present. No schedule installed.',file=sys.stderr)
        sys.exit(1)
