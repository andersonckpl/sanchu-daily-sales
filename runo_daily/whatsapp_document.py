"""Send only the verified Runo workbook to a locally pinned WhatsApp recipient."""
import argparse
from datetime import datetime, timedelta
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sys
import time
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
SALES = Path.home() / 'Library/Application Support/SanchuDailySalesWhatsApp'
PRIVATE = ROOT / '.whatsapp-runo'
CONFIG = PRIVATE / 'recipient.json'
LEDGER = PRIVATE / 'delivery-ledger.json'
IST = ZoneInfo('Asia/Kolkata')


def read(path):
    return json.loads(path.read_text()) if path.exists() else {}


def write(path, data):
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text(json.dumps(data, indent=2) + '\n')
    temporary.chmod(0o600)
    os.replace(temporary, path)


def trusted(page):
    url = urlsplit(page.url)
    if url.scheme != 'https' or url.hostname != 'web.whatsapp.com' or url.port not in (None, 443):
        raise RuntimeError('Unexpected browser destination.')


def checked_header(page, name):
    trusted(page)
    matched = page.evaluate('''expected => {
      const clean = s => String(s || '').replace(/\\s+/g, ' ').trim();
      const visible = el => !!el.getClientRects().length && getComputedStyle(el).visibility !== 'hidden';
      const heads = Array.from(document.querySelectorAll('#main header')).filter(visible);
      const found = heads.filter(h => Array.from(h.querySelectorAll('[title],[aria-label],span,div')).some(el =>
        visible(el) && [el.getAttribute('title'),el.getAttribute('aria-label'),el.textContent].some(s => clean(s) === expected)));
      return found.filter(h => !found.some(other => other !== h && other.contains(h))).length === 1;
    }''', name)
    if not matched:
        raise RuntimeError('Pinned Runo recipient name not uniquely visible in chat header.')


def workbook(root, day):
    # Both cloud output files must still match the verified download marker.
    try:
        from .mac_download import already_downloaded
    except ImportError:
        from mac_download import already_downloaded
    if not already_downloaded(root, day):
        raise RuntimeError('Runo download marker or file checksums do not validate.')
    path = root / 'Output' / ('Daily Runo Analysis ' + str(day) + '.xlsx')
    if path.is_symlink() or not path.is_file():
        raise RuntimeError('Expected a regular Runo workbook.')
    marker = read(root / ('downloaded-' + str(day) + '.json'))
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != marker['files'][path.name]['sha256']:
        raise RuntimeError('Runo workbook checksum changed.')
    return path, digest


def message_rows(page, filename):
    trusted(page)
    return page.evaluate('''filename => {
      const chat = document.querySelector('#main');
      if (!chat) return [];
      const roots = new Map();
      for (const el of chat.querySelectorAll('[data-id]')) {
        const id = el.getAttribute('data-id');
        if (!id || !String(el.textContent || '').includes(filename)) continue;
        const labels = Array.from(el.querySelectorAll('[aria-label],[title]')).flatMap(x =>
          [x.getAttribute('aria-label'),x.getAttribute('title')]).filter(Boolean).map(x => x.trim().toLowerCase());
        const has = word => labels.includes(word) || labels.includes('message ' + word);
        const icons = Array.from(el.querySelectorAll('[data-icon]')).map(x => x.getAttribute('data-icon'));
        const failed = icons.some(x => /error|alert/.test(x)) || has('retry') || has('resend');
        const receipt = failed ? 'failed' : has('read') ? 'read' : has('delivered') ? 'delivered' :
          has('sent') ? 'sent' : has('pending') ? 'pending' : 'unknown';
        const marked = el.matches('.message-out') || !!el.querySelector('.message-out,[data-icon="tail-out"]');
        if (!marked && !['sent','delivered','read','pending','failed'].includes(receipt)) continue;
        roots.set(id, {id,receipt});
      }
      return Array.from(roots.values());
    }''', filename)


def new_document(rows, baseline):
    new = [row for row in rows if row['id'] not in baseline]
    return new[0] if len(new) == 1 else None


def wait_document(page, filename, baseline, name, seconds=180):
    deadline = time.monotonic() + seconds
    observed = None
    while time.monotonic() < deadline:
        page.wait_for_timeout(500)
        checked_header(page, name)
        observed = new_document(message_rows(page, filename), baseline)
        if observed and observed['receipt'] in ('sent', 'delivered', 'read', 'failed'):
            break
    return observed, bool(observed and observed['receipt'] in ('sent', 'delivered', 'read'))


def one_visible(locator, label):
    items = [item for item in locator.all() if item.is_visible()]
    if len(items) != 1:
        raise RuntimeError('Expected one visible ' + label + '; found ' + str(len(items)) + '.')
    return items[0]


def document_preview_visible(page, filename):
    trusted(page)
    names = [x for x in page.get_by_text(filename, exact=True).all() if x.is_visible()]
    closes = [x for x in page.get_by_role('button', name='Close', exact=True).all() if x.is_visible()]
    sheets = [x for x in page.locator('[data-icon="preview-sheet"]').all() if x.is_visible()]
    captions = [x for x in page.locator('[data-testid="media-caption-input-container"]').all() if x.is_visible()]
    return bool(names and closes and len(sheets) == 1 and len(captions) == 1)


def visual_arrow(page):
    # Reuse the existing, reviewed Sales arrow-shape detector, without changing
    # its sender, policy, recipient or delivery ledger.
    from PIL import Image
    sys.path.insert(0, str(SALES))
    try:
        from whatsapp_image_test import arrow_point
    finally:
        sys.path.pop(0)
    size = page.evaluate('() => ({width:innerWidth,height:innerHeight})')
    point = arrow_point(Image.open(io.BytesIO(page.screenshot())), size['width'], size['height'])
    hit = page.evaluate('''p => {
      const el = document.elementFromPoint(p.x,p.y);
      return !!el && getComputedStyle(el).cursor === 'pointer' &&
        !['IMG','CANVAS','VIDEO','IFRAME'].includes(el.tagName);
    }''', {'x': point[0], 'y': point[1]})
    if not hit:
        raise RuntimeError('Document Send arrow is obscured or not an interactive control.')
    return size, point


class VisualDocumentSend:
    def __init__(self, page, filename):
        self.page, self.filename = page, filename
        self.size, self.point = visual_arrow(page)

    def click(self, timeout=15000):
        if not document_preview_visible(self.page, self.filename):
            raise RuntimeError('Document preview changed before Send. No click.')
        size, point = visual_arrow(self.page)
        if size != self.size or any(abs(a - b) > 3 for a, b in zip(point, self.point)):
            raise RuntimeError('Document Send arrow moved before click. No click.')
        self.page.mouse.click(*point)  # A single freshly verified pointer click.


def preview_send(page, filename, seconds=30):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        trusted(page)
        # The actual filename must be in the visible preview before any click.
        names = [x for x in page.get_by_text(filename, exact=True).all() if x.is_visible()]
        closes = [x for x in page.get_by_role('button', name='Close', exact=True).all() if x.is_visible()]
        buttons = [x for x in page.get_by_role('button', name='Send', exact=True).all() if x.is_visible()]
        if names and closes and len(buttons) == 1:
            return buttons[0]
        # Some current WhatsApp versions label only the nested send icon.
        icons = [x for x in page.locator('[data-icon="send"]').all() if x.is_visible()]
        if names and closes and not buttons and len(icons) == 1:
            button = icons[0].locator('xpath=ancestor::*[self::button or @role="button"][1]')
            if button.count() == 1 and button.is_visible():
                return button
        if not buttons and not icons and document_preview_visible(page, filename):
            print('RUNO WHATSAPP: document preview verified; using the visible Send arrow.', flush=True)
            return VisualDocumentSend(page, filename)
        page.wait_for_timeout(300)
    raise RuntimeError('Document preview filename or unique Send button not verified. Nothing sent.')


def inspect_preview(page, filename):
    """Capture control structure only, never messages, contacts or credentials."""
    trusted(page)
    detail = page.evaluate(r'''filename => {
      const visible = el => !!el.getClientRects().length && getComputedStyle(el).visibility !== 'hidden';
      const safe = s => /^(send|close|back|cancel|document|attach|type a message|add a caption)$/i.test((s || '').trim()) ? s.trim() : null;
      const ident = s => /^[a-z][a-z0-9_-]{0,90}$/.test(s || '') ? s : null;
      return {
        filename_in_visible_text: Array.from(document.querySelectorAll('span,div')).some(el => visible(el) && (el.textContent || '').trim() === filename),
        controls: Array.from(document.querySelectorAll('button,[role=button],[contenteditable=true],[data-icon]')).filter(visible).map(el => ({
          tag: el.tagName.toLowerCase(), role: el.getAttribute('role'),
          label: safe(el.getAttribute('aria-label')), title: safe(el.getAttribute('title')),
          icon: ident(el.getAttribute('data-icon')), testid: ident(el.getAttribute('data-testid')),
          editable: el.getAttribute('contenteditable') === 'true',
          parent_tag: el.parentElement ? el.parentElement.tagName.toLowerCase() : null,
          parent_role: el.parentElement ? el.parentElement.getAttribute('role') : null
        })).filter(x => x.label || x.title || x.icon || x.editable).slice(0,180)
      };
    }''', filename)
    target = ROOT / 'Runo_WhatsApp_Document_Check.json'
    write(target, {'purpose': 'document preview controls only; no send',
                   'captured_at_IST': datetime.now(IST).isoformat(), **detail})
    print('CHECK: ' + str(target), flush=True)
    print('DIAGNOSTIC PAUSE: nothing will be sent. Take a screenshot of the document preview.', flush=True)
    input('After capturing the preview, press Return to close Chrome: ')


def send(day, config, interactive=False, diagnose=False):
    now = datetime.now(IST)
    if day != now.date() - timedelta(days=1):
        raise RuntimeError('Runo sends yesterday only; no backlog or November cutoff.')
    path, digest = workbook(ROOT, day)
    if not re.fullmatch(r'[1-9][0-9]{9,14}', config.get('phone', '')) or not config.get('name'):
        raise RuntimeError('Runo recipient is incomplete.')
    key = str(day) + ':' + config['phone']
    ledger = read(LEDGER)
    if key in ledger:
        print('RUNO WHATSAPP HELD: report already has a send attempt. No automatic resend.', flush=True)
        return False
    from playwright.sync_api import sync_playwright
    # Same lock/profile as Sales: never run two browsers on this profile.
    with (SALES / '.whatsapp-private/browser.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print('RUNO WHATSAPP WAITING: WhatsApp profile is busy. No send attempted.', flush=True)
            return False
        with sync_playwright() as p:
            ctx = p.chromium.launch_persistent_context(str(SALES / '.whatsapp-private/chrome-profile'),
                    channel='chrome', headless=False, no_viewport=True)
            try:
                page = ctx.new_page()
                for old in list(ctx.pages):
                    if old != page:
                        old.close()
                page.goto('https://web.whatsapp.com/send?phone=' + config['phone'],
                          wait_until='domcontentloaded', timeout=90000)
                page.locator('footer [role="textbox"][contenteditable="true"]').wait_for(state='visible', timeout=90000)
                checked_header(page, config['name'])
                composer = one_visible(page.locator('footer [role="textbox"][contenteditable="true"]'), 'composer')
                if composer.inner_text().strip():
                    raise RuntimeError('An existing message draft is present. Nothing attached.')
                if interactive:
                    print('Verify the opened contact is ' + config['name'] + ' at +' + config['phone'] + '.', flush=True)
                    if input('Type the complete number including + after checking the contact: ').strip() != '+' + config['phone']:
                        raise RuntimeError('Recipient not confirmed. Nothing attached.')
                baseline = set(page.locator('#main [data-id]').evaluate_all("els => els.map(el => el.getAttribute('data-id'))"))
                one_visible(page.locator('footer').get_by_role('button', name='Attach', exact=True), 'Attach button').click()
                with page.expect_file_chooser(timeout=20000) as chosen:
                    one_visible(page.get_by_role('menuitem', name='Document', exact=True), 'Document menu option').click()
                trusted(page)
                chosen.value.set_files(str(path))
                if diagnose:
                    page.wait_for_timeout(1500)
                    inspect_preview(page, path.name)
                    raise RuntimeError('Diagnostic finished before any Send action. Attach the check JSON and preview screenshot')
                preview_send(page, path.name)
                if interactive:
                    print('One test sends ONLY ' + path.name + ' to the verified Runo recipient.', flush=True)
                    if input('Check the document preview, then type SEND: ').strip() != 'SEND':
                        raise RuntimeError('Cancelled before Send. Clear any preview manually before another attempt.')
                checked_header(page, config['name'])
                action = preview_send(page, path.name)
                baseline.update(page.locator('#main [data-id]').evaluate_all("els => els.map(el => el.getAttribute('data-id'))"))
                if datetime.now(IST).date() != now.date() or workbook(ROOT, day)[1] != digest:
                    raise RuntimeError('Date or workbook changed during preview. Nothing sent.')
                ledger[key] = {'report_date': str(day), 'image_or_file_sha256': digest,
                               'status': 'attempt_started', 'at_IST': datetime.now(IST).isoformat()}
                write(LEDGER, ledger)
                action.click(timeout=15000)  # Exactly once; record precedes the click.
                ledger[key]['status'] = 'clicked_unconfirmed'
                write(LEDGER, ledger)
                print('RUNO WHATSAPP: Send clicked once; waiting up to 180 seconds for sent receipt.', flush=True)
                observed, success = wait_document(page, path.name, baseline, config['name'])
                ledger[key].update(status='document_sent' if success else 'outcome_uncertain',
                                   receipt_state=observed['receipt'] if observed else 'unknown')
                write(LEDGER, ledger)
                if not success:
                    raise RuntimeError('Document transmission not confirmed. Existing attempt retained; no retry.')
                print('RUNO DOCUMENT SENT: ' + str(day) + '; receipt=' + observed['receipt'] +
                      '. Sent alone does not confirm recipient delivery.', flush=True)
                return True
            finally:
                ctx.close()


def send_if_configured(day):
    config = read(CONFIG)
    if config.get('enabled') is not True or not config.get('verified_at_IST'):
        return
    PRIVATE.mkdir(mode=0o700, exist_ok=True)
    with (PRIVATE / 'send.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print('RUNO WHATSAPP HELD: another Runo sender is active.', flush=True)
            return
        send(day, config)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--configure', action='store_true')
    parser.add_argument('--phone')
    parser.add_argument('--name')
    parser.add_argument('--diagnose', action='store_true', help='Pause at document preview; never click Send')
    args = parser.parse_args()
    if args.diagnose and not args.configure:
        raise RuntimeError('Diagnostic mode requires --configure and never runs an automatic send.')
    if sys.platform != 'darwin':
        raise RuntimeError('Runo WhatsApp delivery runs on the existing Mac.')
    os.umask(0o077)
    PRIVATE.mkdir(mode=0o700, exist_ok=True)
    day = datetime.now(IST).date() - timedelta(days=1)
    if args.configure:
        if not sys.stdin.isatty() or not args.phone or not args.name:
            raise RuntimeError('Configure in Terminal with --phone and --name.')
        phone = args.phone.strip().removeprefix('+')
        config = {'name': args.name.strip(), 'phone': phone}
        existing = read(CONFIG)
        if existing.get('enabled') and (existing.get('phone'), existing.get('name')) != (phone, config['name']):
            raise RuntimeError('A different Runo recipient is already enabled. Nothing changed.')
        with (PRIVATE / 'send.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if not send(day, config, interactive=True, diagnose=args.diagnose):
                raise RuntimeError('Initial live send not confirmed; automatic sending not enabled.')
            if input('Type RECEIVED after ' + config['name'] + ' confirms the correct workbook arrived: ').strip() != 'RECEIVED':
                raise RuntimeError('Recipient receipt unconfirmed. Attempt retained; automatic sending not enabled.')
            config.update(enabled=True, verified_at_IST=datetime.now(IST).isoformat())
            write(CONFIG, config)
        print('RUNO WHATSAPP ENABLED: yesterday workbook once per day after verified download; no November cutoff.', flush=True)
    else:
        send_if_configured(day)


if __name__ == '__main__':
    try:
        main()
    except (Exception, KeyboardInterrupt) as error:
        print('RUNO WHATSAPP HOLD: ' + (str(error) if isinstance(error, RuntimeError) else type(error).__name__) +
              '. No automatic resend after an attempt.', file=sys.stderr)
        raise SystemExit(1)
