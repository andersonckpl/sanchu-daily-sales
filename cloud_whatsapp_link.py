"""Phone-approved cloud WhatsApp link and cold-profile check. Never sends."""
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import sys
import time
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from automation_policy import START, END
from cloud_wa_state import cipher, pack, unpack


def work():
    return Path(os.environ['SANCHU_WHATSAPP_WORK'])


def status(phase, **values):
    root = work()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = root / 'status.json'
    data = {'phase': phase, 'no_message_sent': True, **values}
    temporary = target.with_suffix('.tmp')
    temporary.write_text(json.dumps(data, indent=2) + '\n')
    temporary.replace(target)
    print('Cloud WhatsApp: ' + phase, flush=True)


def read_status():
    try:
        return json.loads((work() / 'status.json').read_text())
    except FileNotFoundError:
        return {}


def guard():
    if os.environ.get('GITHUB_ACTIONS') != 'true' or sys.platform != 'linux':
        raise RuntimeError('This command requires the GitHub cloud runner.')
    if not START <= datetime.now(ZoneInfo('Asia/Kolkata')).date() <= END:
        raise RuntimeError('Outside the authorized India-time window.')
    key = os.environ.get('SANCHU_CLOUD_MASTER_KEY', '').strip()
    if not key:
        raise RuntimeError('Cloud encryption key is unavailable.')
    return key


def trusted(page):
    url = urlsplit(page.url)
    if url.scheme != 'https' or url.hostname != 'web.whatsapp.com' or url.port not in (None, 443):
        raise RuntimeError('Unexpected WhatsApp origin.')


def linked(page):
    trusted(page)
    # Check presence only. Never read contact names or messages.
    return page.locator('#pane-side').count() == 1 and page.locator('#pane-side').is_visible()


def qr_control(page):
    controls = page.locator('div[data-ref] canvas')
    visible = [item for item in controls.all() if item.is_visible()]
    return visible[0] if len(visible) == 1 else None


def one_visible(locator):
    values = [item for item in locator.all() if item.is_visible()]
    return values[0] if len(values) == 1 else None


def phone_link_start(page, key):
    import re
    token = (Path(__file__).resolve().parent / 'encrypted/whatsapp-link-phone.fernet').read_bytes()
    config = json.loads(cipher(key).decrypt(token))
    number = config.get('national_number', '')
    if config.get('purpose') != 'cloud-whatsapp-phone-link' or not re.fullmatch(r'[6-9]\d{9}', number):
        raise RuntimeError('Phone-link configuration is invalid.')
    deadline = time.monotonic() + 65
    choice = None
    while time.monotonic() < deadline:
        trusted(page)
        # The live page has TWO different phone-link buttons. Prefer the
        # observed main login control rather than matching both as ambiguity.
        choice = one_visible(page.get_by_role('button', name=re.compile(r'^Log in with phone number', re.I)))
        choice = choice or one_visible(page.get_by_role('button', name=re.compile(r'^Link with phone number instead', re.I)))
        if choice is not None:
            break
        page.wait_for_timeout(1000)
    if choice is None:
        raise RuntimeError('Phone-number linking option is unavailable.')
    choice.click(timeout=10000)
    # The live landing panel can remain visible briefly after the click.
    # Wait for the observed phone form rather than a fixed one-second pause.
    page.get_by_role('textbox', name='Type your phone number to log in to WhatsApp', exact=True).wait_for(
        state='visible', timeout=30000)
    india = one_visible(page.get_by_role('button', name=re.compile(r'^India', re.I)))
    if india is None:
        picker = one_visible(page.get_by_role('button', name=re.compile(r'country|United States', re.I)))
        picker = picker or one_visible(page.get_by_text('United States', exact=True))
        if picker is None:
            raise RuntimeError('Country selector could not be identified safely.')
        picker.click(timeout=10000)
        india = page.get_by_role('listitem', name=re.compile(r'^Selected country: India\.', re.I))
        for _ in range(18):
            option = one_visible(india)
            if option is not None:
                option.click(timeout=10000)
                break
            rows = page.get_by_role('listitem')
            if rows.count() == 0:
                raise RuntimeError('Country options are unavailable.')
            moved = rows.first.evaluate("""el=>{
              for(let p=el.parentElement;p;p=p.parentElement){
                if(p.scrollHeight>p.clientHeight+100){p.scrollBy(0,-600);return true;}
              }
              return false;
            }""")
            if not moved:
                raise RuntimeError('India country option is unavailable.')
            page.wait_for_timeout(200)
        else:
            raise RuntimeError('India was not found in the bounded country-list scroll.')
    india = page.get_by_role('button', name=re.compile(r'^India', re.I))
    india.wait_for(state='visible', timeout=10000)
    box = one_visible(page.get_by_role('textbox', name=re.compile('phone', re.I)))
    box = box or one_visible(page.locator('input[type=tel]'))
    if box is None:
        candidates = [x for x in page.locator('input[type=text]').all() if x.is_visible()]
        box = candidates[0] if len(candidates) == 1 else None
    if box is None:
        raise RuntimeError('Phone number input is ambiguous.')
    trusted(page)
    prefix = re.sub(r'\D', '', box.input_value())
    if prefix not in ('', '91'):
        raise RuntimeError('Unexpected prefilled phone field; no account number entered.')
    box.fill(('91' if prefix else '') + number, timeout=10000)
    if one_visible(india) is None:
        raise RuntimeError('Country changed after typing; phone-link submission held.')
    button = one_visible(page.get_by_role('button', name=re.compile(r'^Next$', re.I)))
    if button is None:
        raise RuntimeError('Phone-link Next control is ambiguous.')
    button.click(timeout=10000)


def pairing_code(page):
    trusted(page)
    return page.evaluate(r"""() => {
      const visible=el=>!!el.getClientRects().length;
      const codes=new Set();
      for(const el of document.querySelectorAll('[data-link-code]')){
        const value=(el.getAttribute('data-link-code')||'').replace(/[^A-Z0-9]/gi,'').toUpperCase();
        if(visible(el)&&/^[A-Z0-9]{8}$/.test(value))codes.add(value);
      }
      for(const el of document.querySelectorAll('div,span')){
        if(!visible(el))continue;
        const value=(el.textContent||'').replace(/[\s-]/g,'');
        if(!/^[A-Z0-9]{8}$/.test(value))continue;
        const cells=Array.from(el.querySelectorAll('span')).filter(x=>
          visible(x)&&/^[A-Z0-9]$/.test((x.textContent||'').trim()));
        if(cells.length===8)codes.add(value);
      }
      return codes.size===1?Array.from(codes)[0]:null;
    }""")


def link_diagnostic(page):
    # Fixed public login labels and form attributes only; never entered values,
    # data-ref, link codes, page body, messages or contact names.
    return page.evaluate(r"""() => {
      const visible=el=>!!el.getClientRects().length;
      // This runs only on the fresh, unauthenticated phone-link form.
      // Permit short public control labels, excluding phone/code digit strings.
      const safe=value=>{
        value=(value||'').replace(/\s+/g,' ').trim();
        return value.length>0&&value.length<96&&!/\d{4}/.test(value)?value:null;
      };
      const controls=Array.from(document.querySelectorAll('input,button,[role=button],[role=combobox]'))
        .filter(visible).slice(0,25).map(el=>({tag:el.tagName,role:el.getAttribute('role'),
          type:el.getAttribute('type'),label:safe(el.getAttribute('aria-label')),
          placeholder:safe(el.getAttribute('placeholder')),text:safe(el.textContent),
          inputmode:el.getAttribute('inputmode'),autocomplete:el.getAttribute('autocomplete')}));
      const empty=Array.from(document.querySelectorAll('input[type=text],input[type=tel]')).every(el=>!el.value);
      const excerpt=empty&&!document.querySelector('#pane-side')?
        (document.body.innerText||'').slice(0,4500):null;
      return {controls,empty_public_login_excerpt:excerpt};
    }""")


def launch(playwright, profile):
    return playwright.chromium.launch_persistent_context(
        str(profile), channel='chrome', headless=True,
        viewport={'width': 1440, 'height': 1000},
        args=['--window-size=1440,1000', '--password-store=basic'],
    )


def link(phone=False):
    key = guard()
    root = work()
    profile = root / 'profile'
    if profile.exists():
        raise RuntimeError('A new link requires an empty cloud profile.')
    (root / 'qr').mkdir(mode=0o700, parents=True, exist_ok=True)
    status('opening_link_page')
    from playwright.sync_api import sync_playwright
    ready = False
    with sync_playwright() as p:
        context = launch(p, profile)
        try:
            page = context.pages[0]
            page.goto('https://web.whatsapp.com/', wait_until='domcontentloaded', timeout=90000)
            if phone:
                try:
                    phone_link_start(page, key)
                except Exception as exc:
                    reason = str(exc) if type(exc) is RuntimeError else 'Phone form control did not settle.'
                    status('phone_link_controls_unavailable', reason=reason, controls=link_diagnostic(page))
                    raise
            deadline = time.monotonic() + 420
            last_ref = None
            stable = 0
            while time.monotonic() < deadline:
                guard()
                if linked(page):
                    stable += 1
                    if stable >= 5:
                        ready = True
                        break
                else:
                    stable = 0
                    if phone:
                        code = pairing_code(page)
                        if code:
                            directory = root / 'phone'
                            directory.mkdir(mode=0o700, exist_ok=True)
                            path = directory / 'pair-code.txt'
                            if not path.exists() or path.read_text().strip() != code:
                                path.write_text(code + '\n')
                                status('pair_code_ready')
                        page.wait_for_timeout(1000)
                        continue
                    qr = qr_control(page)
                    if qr is not None:
                        # The login token is never logged. Only its QR is cropped.
                        current_ref = qr.locator('xpath=ancestor::div[@data-ref][1]').get_attribute('data-ref')
                        if current_ref != last_ref:
                            temporary = root / 'qr/qr-next.png'
                            qr.screenshot(path=str(temporary))
                            temporary.replace(root / 'qr/qr.png')
                            status('qr_ready', qr_updated_at_IST=datetime.now(ZoneInfo('Asia/Kolkata')).isoformat())
                            last_ref = current_ref
                page.wait_for_timeout(1000)
            if not ready:
                raise RuntimeError('Phone linking did not finish within seven minutes.')
            status('phone_link_confirmed')
        finally:
            context.close()
    # Snapshot only after Chrome closes and flushes its databases.
    guard()
    details = pack(profile, root / 'export/session.fernet', key)
    status('linked_and_encrypted', **details)
    return 0


def wait_ready():
    deadline = time.monotonic() + 110
    while time.monotonic() < deadline:
        phase = read_status().get('phase')
        if phase == 'failed':
            return 1
        if phase == 'qr_ready' and (work() / 'qr/qr.png').is_file():
            return 0
        if phase == 'pair_code_ready' and (work() / 'phone/pair-code.txt').is_file():
            return 0
        time.sleep(1)
    print('QR did not become ready; no login token or screenshot was logged.')
    return 1


def wait_chunk():
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        if read_status().get('phase') in ('failed', 'linked_and_encrypted'):
            break
        time.sleep(1)
    if os.environ.get('GITHUB_OUTPUT'):
        with open(os.environ['GITHUB_OUTPUT'], 'a') as output:
            output.write('phase=' + read_status().get('phase', 'starting') + '\n')
    return 0


def require_link():
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        phase = read_status().get('phase')
        if phase == 'linked_and_encrypted':
            return 0
        if phase == 'failed':
            return 1
        time.sleep(1)
    print('Phone link is not complete. No message sent.')
    return 1


def restore():
    key = guard()
    root = work()
    profile = root / 'restored-profile'
    unpack(root / 'received/session.fernet', profile, key)
    from playwright.sync_api import sync_playwright
    status('checking_restored_session_on_new_runner')
    with sync_playwright() as p:
        context = launch(p, profile)
        try:
            page = context.pages[0]
            page.goto('https://web.whatsapp.com/', wait_until='domcontentloaded', timeout=90000)
            deadline = time.monotonic() + 120
            while time.monotonic() < deadline:
                guard()
                if linked(page):
                    status('restored_session_verified', fresh_runner=True)
                    return 0
                if qr_control(page) is not None:
                    raise RuntimeError('Restored session requires a new phone link.')
                page.wait_for_timeout(1000)
            raise RuntimeError('Restored chat list did not become ready.')
        finally:
            context.close()


if __name__ == '__main__':
    os.umask(0o077)
    for name in ('DEBUG', 'PWDEBUG'):
        os.environ.pop(name, None)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['link', 'phone-link', 'wait-ready', 'wait-chunk', 'require-link', 'restore'])
    args = parser.parse_args()
    try:
        code = {'link': link, 'phone-link': lambda: link(phone=True), 'wait-ready': wait_ready, 'wait-chunk': wait_chunk,
                'require-link': require_link, 'restore': restore}[args.command]()
    except Exception as exc:
        previous = read_status()
        diagnostic = {name: previous[name] for name in ('controls', 'reason') if name in previous}
        status('failed', error_type=type(exc).__name__, **diagnostic)
        code = 1
    sys.exit(code)
