#!/usr/bin/env python3
"""Local Madurai delivery trial; recipient pinned, expiry enforced in IST."""
import argparse
import fcntl
import hashlib
import json
import os
import subprocess
import sys
import time
from datetime import date,datetime,timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import whatsapp_image_test as wa
from automation_policy import START, END

ROOT=Path(__file__).resolve().parent
PRIVATE=ROOT/'.whatsapp-private'
CONFIG=PRIVATE/'delivery-recipient.json'
LEDGER=PRIVATE/'delivery-ledger.json'
PREPARED=PRIVATE/'prepared.json'
# Created locally from the already verified recipient during deployment.
# This pin stays outside GitHub alongside the existing protected state.
TARGET=PRIVATE/'delivery-target.json'
_target=json.loads(TARGET.read_text(encoding='utf-8')) if TARGET.exists() else {}
PHONE=_target.get('phone','')
EXPECTED_NAME=_target.get('name','')
IST=ZoneInfo('Asia/Kolkata')
SEND_STEP='starting'


def progress(message):
    global SEND_STEP
    SEND_STEP=message
    print('WHATSAPP STEP: '+message,flush=True)


def now():return datetime.now(IST)


def active(day):return START<=day<=END


def allowed():
    if not active(now().date()):raise wa.StopRun('PAUSED: delivery window ends after '+END.strftime('%d %B %Y')+' IST. No further send permitted.')


def load(path):return json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}


def recipient():
    config=load(CONFIG)
    if not PHONE or not EXPECTED_NAME or config.get('phone')!=PHONE or config.get('header')!=EXPECTED_NAME or not config.get('verified_at_IST'):
        raise wa.StopRun('Recipient not verified. Run bash configure_daily_delivery.sh first.')
    return config


HEADER_CHECK=r"""expected => {
  const clean=s=>String(s||'').replace(/\s+/g,' ').trim();
  const visible=el=>!!el.getClientRects().length&&getComputedStyle(el).visibility!=='hidden';
  // WhatsApp may repeat the same name in several nested/titled spans, or
  // render the name without title at all. Count matching HEADER containers,
  // not name spans. Never match a name in the chat list or message body.
  const main=Array.from(document.querySelectorAll('#main header')).filter(visible);
  const headers=main.length?main:Array.from(document.querySelectorAll('header,[role=banner]')).filter(visible);
  const matching=headers.filter(head=>Array.from(head.querySelectorAll('[title],[aria-label],span,div')).some(el=>
    visible(el) && [el.getAttribute('title'),el.getAttribute('aria-label'),el.textContent].some(s=>clean(s)===expected)));
  // Nested header/banner wrappers around the SAME target are one header.
  const outer=matching.filter(head=>!matching.some(other=>other!==head&&other.contains(head)));
  return outer.length===1?expected:null;
}"""


def header(page):
    wa.trusted(page)
    deadline=time.monotonic()+5
    while time.monotonic()<deadline:
        value=page.evaluate(HEADER_CHECK,EXPECTED_NAME)
        if value:return value
        page.wait_for_timeout(200)
    raise wa.StopRun('Cannot confirm the pinned recipient in one visible chat header. No upload or send accepted.')


def open_chat(context):
    progress('opening the explicitly configured recipient')
    page=context.new_page()
    for old in list(context.pages):
        if old!=page:old.close()
    # Explicit number, never contact-name search or whichever chat was restored.
    page.goto('https://web.whatsapp.com/send?phone='+PHONE,wait_until='domcontentloaded',timeout=90000)
    progress('waiting for the visible chat message box')
    wait_composer(page)
    wa.trusted(page)
    return page


def visible_composer(page):
    # The observed chat has a visible contenteditable textbox even when
    # WhatsApp's internal conversation-compose-box-input ID is absent.
    items=[x for x in page.locator('footer [role="textbox"][contenteditable="true"]').all() if x.is_visible()]
    if len(items)>1:raise wa.StopRun('Multiple visible chat-footer message boxes. No upload accepted.')
    return items[0] if items else None


def wait_composer(page,seconds=90):
    deadline=time.monotonic()+seconds
    while time.monotonic()<deadline:
        wa.trusted(page)
        item=visible_composer(page)
        if item is not None:return item
        page.wait_for_timeout(250)
    raise wa.StopRun('Chat message box did not become ready. No upload or send accepted.')


def media_chooser(page,expected_header):
    from playwright.sync_api import TimeoutError as BrowserTimeout
    # No files have been selected here and no Send action is possible. React
    # can replace/close the menu between a visibility check and .all(). Use a
    # live locator click, with one bounded menu reopen if that click times out.
    for attempt in (1,2):
        ensure_header(page,expected_header);wa.trusted(page)
        media=page.get_by_role('menuitem',name='Photos & videos',exact=True)
        try:
            if not media.is_visible():
                progress('opening Attach menu (attempt '+str(attempt)+')')
                page.locator('footer').get_by_role('button',name='Attach',exact=True).click(timeout=15000)
            progress('opening Photos & videos chooser with a live click (attempt '+str(attempt)+')')
            with page.expect_file_chooser(timeout=20000) as selected:
                media.click(timeout=15000)
            return selected.value
        except BrowserTimeout:
            if attempt==2:break
            progress('attachment menu changed before selection; retrying once before any upload')
            page.wait_for_timeout(300)
    raise wa.StopRun('Attachment menu/file chooser did not settle after two bounded attempts. No file uploaded and no Send clicked. Attach WhatsApp_Send_Check.json.')


OUTGOING_IMAGES=r"""expectedCaption => {
  // A grouped outgoing message may have no tail-out or message-out marker.
  // The Nov14 capture has two such image rows with explicit Read receipts.
  const chat = document.querySelector('#main') || document;
  const roots = new Map();
  for (const marker of chat.querySelectorAll('[data-icon="tail-out"],.message-out')) {
    const row = marker.closest('[data-id]') || marker.querySelector('[data-id]');
    if (row) roots.set(row.getAttribute('data-id'), row);
  }
  for (const row of chat.querySelectorAll('[data-id][data-testid^="conv-msg-"]')) {
    roots.set(row.getAttribute('data-id'), row);
  }
  const result = [];
  for (const [id, row] of roots) {
    if (!id) continue;
    const labels = Array.from(row.querySelectorAll('[aria-label],[title]'))
      .flatMap(el => [el.getAttribute('aria-label'), el.getAttribute('title')])
      .filter(Boolean).map(s => s.trim().toLowerCase());
    const has = word => labels.includes(word) || labels.includes('message ' + word);
    const receipt = has('read') ? 'read' : has('delivered') ? 'delivered' :
      has('sent') ? 'sent' : has('pending') ? 'pending' : 'unknown';
    const marked = row.matches('.message-out') ||
      !!row.querySelector('[data-icon="tail-out"],.message-out');
    if (!marked && receipt === 'unknown') continue;
    const image = Array.from(row.querySelectorAll('img')).some(img => {
      const box = img.getBoundingClientRect();
      return box.width >= 100 && box.height >= 100 &&
        !!(img.currentSrc || img.src) && getComputedStyle(img).visibility !== 'hidden';
    });
    if (!image) continue;
    if (expectedCaption && !String(row.textContent || '').includes(expectedCaption)) continue;
    result.push({id, image: true, receipt, direction_evidence: marked ? 'outgoing_marker' : 'explicit_receipt'});
  }
  return result;
}"""


def outgoing(page, expected_caption=None):
    wa.trusted(page)
    return page.evaluate(OUTGOING_IMAGES, expected_caption)


def observed_image(rows,baseline):
    # Multiple new image messages cannot be attributed safely to this click.
    new=[row for row in rows if row['id'] not in baseline]
    return new[0] if len(new)==1 else None


def wait_transmitted_image(page, baseline, expected_caption, expected_header, seconds=180):
    """A pending bubble is not a transmitted image. Never click Send again."""
    deadline = time.monotonic() + seconds
    last = None
    while time.monotonic() < deadline:
        page.wait_for_timeout(500)
        ensure_header(page, expected_header)
        observed = observed_image(outgoing(page, expected_caption), baseline)
        if observed is not None:
            last = observed
            if observed.get('receipt') in ('sent', 'delivered', 'read'):
                return observed, True
    return last, False


def check_confirmation():
    """Inspect existing messages only; never update delivery history or send."""
    from playwright.sync_api import sync_playwright
    config=recipient()
    with (PRIVATE/'browser.lock').open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise wa.StopRun('WhatsApp profile is in use.')
        with sync_playwright() as p:
            ctx=p.chromium.launch_persistent_context(str(PRIVATE/'chrome-profile'),channel='chrome',headless=False,no_viewport=True)
            try:
                page=open_chat(ctx);ensure_header(page,config['header'])
                page.wait_for_timeout(1500)
                rows=outgoing(page)
                if not rows:raise wa.StopRun('No existing outgoing image detected. No message sent.')
                print('CONFIRMATION CHECK PASSED: '+str(len(rows))+' existing outgoing image messages detected.',flush=True)
                print('Visible receipt states: '+', '.join(sorted({row['receipt'] for row in rows})),flush=True)
                print('Images recognised by explicit receipt without a tail: '+str(sum(row.get('direction_evidence')=='explicit_receipt' for row in rows)),flush=True)
                print('Read-only check complete. No upload/send, ledger change or schedule change.',flush=True)
            finally:ctx.close()


def ensure_header(page,expected):
    if header(page)!=expected:raise wa.StopRun('Recipient header differs from the verified target. No send accepted.')


def delivery_key(today,test=False):
    prefix='final-e2e-test:' if test=='final' else 'e2e-test:' if test else ''
    return prefix+str(today)+':'+PHONE


def send(day,interactive=False,skip_fresh=False,test=False):
    allowed()
    image,digest=wa.validated_image(day)
    today=now().date();key=delivery_key(today,test)
    ledger=load(LEDGER)
    if key in ledger:raise wa.StopRun('A delivery attempt already exists for today. Check the other phone before any retry.')
    if not skip_fresh:
        prep=load(PREPARED)
        if prep.get('delivery_date')!=str(today) or prep.get('report_date')!=str(day) or prep.get('image_sha256')!=digest:
            raise wa.StopRun('No matching fresh prepared image for today. Delivery held.')
    config=None if interactive else recipient()
    from playwright.sync_api import sync_playwright
    with (PRIVATE/'browser.lock').open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise wa.StopRun('WhatsApp profile is in use.')
        with sync_playwright() as p:
            ctx=p.chromium.launch_persistent_context(str(PRIVATE/'chrome-profile'),channel='chrome',headless=False,no_viewport=True)
            clicked=False
            try:
                ctx.set_default_timeout(20000);page=open_chat(ctx)
                if interactive:
                    print('Target: +'+PHONE+'. Confirm the number in the opened chat/contact info.',flush=True)
                    print('Do not change chats. This verification test sends the displayed scorecard to that number.',flush=True)
                    answer=input('After checking the recipient, type the complete target number including +91: ').strip()
                    if answer!='+'+PHONE:raise wa.StopRun('Recipient not confirmed. Nothing uploaded.')
                    config={'phone':PHONE,'header':header(page)}
                progress('verifying the configured recipient header')
                ensure_header(page,config['header'])
                composer=wait_composer(page,seconds=30)
                if composer.evaluate('el=>!!el.textContent.trim()'):raise wa.StopRun('An unsent draft exists. Clear it manually first.')
                baseline=set(page.locator('#main [data-id]').evaluate_all("els=>els.map(el=>el.getAttribute('data-id'))"))
                choice=media_chooser(page,config['header'])
                progress('uploading the validated scorecard PNG')
                wa.trusted(page);choice.set_files(str(image))
                page.wait_for_timeout(1000)
                if interactive:
                    print('Review the recipient and image preview in Chrome.',flush=True)
                    if input('Type SEND to send this one test image: ').strip()!='SEND':raise wa.StopRun('Cancelled before sending.')
                progress('waiting for image preview readiness')
                action=wa.wait_send_action(page)
                caption='Daily Sales Madurai | '+str(day)
                page.get_by_role('textbox',name='Type a message',exact=True).fill(caption)
                action=wa.wait_send_action(page)
                progress('verifying recipient again before Send')
                ensure_header(page,config['header'])
                baseline.update(page.locator('#main [data-id]').evaluate_all("els=>els.map(el=>el.getAttribute('data-id'))"))
                allowed() # Recheck after waits/user interaction, including midnight.
                if now().date()!=today:raise wa.StopRun('Delivery date changed during preparation. Stopped.')
                ledger[key]={'report_date':str(day),'image_sha256':digest,'status':'attempt_started','at_IST':wa.stamp(),'test':test}
                wa.write_json(LEDGER,ledger)
                progress('clicking Send once; attempt recorded')
                action() # One click. Never retry an uncertain send.
                clicked=True
                ledger[key]['status']='clicked_unconfirmed';wa.write_json(LEDGER,ledger)
                progress('waiting up to 180 seconds for the dated image to leave pending')
                observed, transmitted=wait_transmitted_image(page,baseline,caption,config['header'])
                seen=transmitted
                ledger[key]['status']='outgoing_image_sent' if transmitted else 'outcome_uncertain'
                if observed is not None:
                    ledger[key]['receipt_state']=observed['receipt']
                    ledger[key]['observed_message_id']=observed['id']
                    ledger[key]['observed_at_IST']=wa.stamp()
                wa.write_json(LEDGER,ledger)
                if interactive:
                    print('Check the OTHER phone for the correct image. A send click alone is not receipt.',flush=True)
                    if input('Type RECEIVED after verifying it arrived there: ').strip()=='RECEIVED':
                        ledger[key]['status']='confirmed_by_user';wa.write_json(LEDGER,ledger)
                        config['verified_at_IST']=wa.stamp();wa.write_json(CONFIG,config)
                        print('VERIFIED: other-number delivery and recipient saved locally.',flush=True)
                    else:raise wa.StopRun('Receipt not confirmed. Recipient not enabled for scheduling; do not repeat blindly.')
                elif not seen:raise wa.StopRun('Send outcome uncertain. Check the recipient phone; no automatic resend.')
                else:
                    print('SENT: new image with the exact report-date caption has a sent/delivered/read receipt.',flush=True)
                    print('WHATSAPP RECEIPT: '+observed['receipt']+'. Only an explicit delivered/read receipt confirms that state.',flush=True)
            except Exception as exc:
                print('WHATSAPP FAILED: '+SEND_STEP+'; '+type(exc).__name__+'; send click completed='+str(clicked),flush=True)
                try:wa.check(page,'failed: '+SEND_STEP)
                except Exception:pass
                raise
            finally:ctx.close()


def prepare():
    allowed();today=now().date();day=today-timedelta(days=1)
    subprocess.run([sys.executable,str(ROOT/'run_daily_sales.py'),'--date',str(day)],cwd=str(ROOT),check=True)
    image,digest=wa.validated_image(day)
    allowed()
    wa.write_json(PREPARED,{'delivery_date':str(today),'report_date':str(day),'image_sha256':digest,'prepared_at_IST':wa.stamp()})
    print('PREPARED: yesterday scorecard; no message sent.',flush=True)


def full_run(test=False):
    allowed();recipient();today=now().date()
    if delivery_key(today,test) in load(LEDGER):
        raise wa.StopRun('This '+('full-test' if test else 'daily')+' send already has an attempt for today. No repeat run/send.')
    print('FINAL FULL TEST STARTED: fresh downloads to WhatsApp; one additional final test image.' if test=='final' else
          'FULL TEST STARTED: fresh downloads to WhatsApp; one extra test image permitted today.' if test else
          'DAILY RUN STARTED: fresh downloads; sending immediately after preparation.',flush=True)
    prepare() # An exception here prevents sending.
    send(today-timedelta(days=1),test=test)
    print('FINAL FULL TEST COMPLETED: outgoing image observed; confirm receipt on the other phone.' if test=='final' else
          'FULL TEST COMPLETED: outgoing image observed; check receipt on your other phone.' if test else
          'DAILY RUN COMPLETED: outgoing image observed.',flush=True)


def resume_test_send():
    allowed();recipient()
    print('TEST SEND RESUME: using today\'s matching prepared scorecard; no downloads repeated.',flush=True)
    send(now().date()-timedelta(days=1),test=True)
    print('FULL TEST SEND COMPLETED: outgoing image observed; confirm actual receipt on the other phone.',flush=True)


def resume_final_test_send():
    allowed();recipient()
    print('FINAL TEST SEND RESUME: same final-test guard and prepared image; no downloads repeated.',flush=True)
    send(now().date()-timedelta(days=1),test='final')
    print('FINAL FULL TEST SEND COMPLETED: outgoing image observed; confirm actual phone receipt.',flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode',choices=['verify','prepare','deliver','run','test-run','test-send','final-test-run','final-test-send','check-confirmation','status']);args=p.parse_args()
    os.umask(0o077);os.environ.pop('DEBUG',None);os.environ.pop('PWDEBUG',None)
    PRIVATE.mkdir(mode=0o700,exist_ok=True)
    if args.mode=='status':
        print(json.dumps({'trial_active':active(now().date()),'pause_after_IST':str(END),
                          'recipient_verified':bool(load(CONFIG).get('verified_at_IST')),'schedule':'daily 10:10 IST start; send immediately after successful preparation'},indent=2));return
    if args.mode!='check-confirmation' and not active(now().date()):print('PAUSED: no preparation or sending outside the authorized window ending '+str(END)+' IST.');return
    with (PRIVATE/'daily-delivery.lock').open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise wa.StopRun('Another daily delivery stage is running. Held; not duplicated.')
        if args.mode=='check-confirmation':check_confirmation()
        elif args.mode=='verify':
            if not sys.stdin.isatty():raise wa.StopRun('Recipient verification requires interactive Terminal.')
            send(now().date()-timedelta(days=1),interactive=True,skip_fresh=True)
        elif args.mode=='prepare':recipient();prepare()
        elif args.mode in ('run','test-run'):full_run(test=args.mode=='test-run')
        elif args.mode=='final-test-run':full_run(test='final')
        elif args.mode=='test-send':resume_test_send()
        elif args.mode=='final-test-send':resume_final_test_send()
        else:
            recipient()
            send(now().date()-timedelta(days=1))


if __name__=='__main__':
    try:main()
    except (KeyboardInterrupt,EOFError):print('Stopped. If a send was attempted, inspect the other phone before retrying.');sys.exit(130)
    except wa.StopRun as exc:print('HOLD: '+str(exc),file=sys.stderr);sys.exit(1)
    except Exception as exc:print('HOLD: '+type(exc).__name__+'. Review local logs; no blind retry.',file=sys.stderr);sys.exit(1)
