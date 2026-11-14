#!/usr/bin/env python3
"""Interactive first scorecard send to the user's own WhatsApp chat only."""
import argparse
import fcntl
import hashlib
import io
import json
import os
import sys
import time
from datetime import date,datetime
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

ROOT=Path(__file__).resolve().parent
PRIVATE=ROOT/'.whatsapp-private'
CHECK=ROOT/'WhatsApp_Send_Check.json'
STATE=PRIVATE/'self-test-sends.json'


class StopRun(Exception):pass


def stamp():return datetime.now(ZoneInfo('Asia/Kolkata')).isoformat()


def write_json(path,data):
    temp=path.with_suffix('.json.tmp')
    temp.write_text(json.dumps(data,indent=2)+'\n',encoding='utf-8')
    os.chmod(temp,0o600);os.replace(temp,path)


def validated_image(day):
    stem='Daily Sales Madurai '+str(day)
    image=ROOT/'Output'/(stem+'.png');meta=ROOT/'Output'/(stem+'.json')
    if not image.is_file() or not meta.is_file():raise StopRun('Generate this date using run_daily_sales.sh first; image/metrics file missing.')
    data=json.loads(meta.read_text(encoding='utf-8'))
    if data.get('date')!=str(day) or data.get('ready_for_delivery') is not True or data.get('issues'):
        raise StopRun('This scorecard is not cleared for delivery. Review its analysis output first.')
    if image.read_bytes()[:8]!=b'\x89PNG\r\n\x1a\n':raise StopRun('Expected a PNG scorecard.')
    return image,hashlib.sha256(image.read_bytes()).hexdigest()


def trusted(page):
    address=urlsplit(page.url)
    if address.scheme!='https' or address.hostname!='web.whatsapp.com' or address.port not in (None,443):
        raise StopRun('Unexpected browser destination. No send attempted.')


def one(locator,label):
    items=[x for x in locator.all() if x.is_visible()]
    if len(items)!=1:raise StopRun('Expected one visible '+label+'; found '+str(len(items))+'.')
    return items[0]


def arrow_point(image,css_width,css_height):
    """Locate the single dark circular preview arrow shown in Andy's capture.

    No fixed screen coordinate: work in CSS pixels and restrict to the lower
    right corner. Reject missing/ambiguous shapes. Only called after SEND.
    """
    from PIL import Image
    im=image.convert('RGB').resize((css_width,css_height))
    x0=max(int(css_width*.85),css_width-180)
    y0=max(int(css_height*.80),css_height-180)
    crop=im.crop((x0,y0,css_width,css_height));pixels=crop.load()
    w,h=crop.size
    dark={(x,y) for y in range(h) for x in range(w) if max(pixels[x,y])<65}
    candidates=[]
    while dark:
        seed=dark.pop();stack=[seed];points=[seed]
        while stack:
            x,y=stack.pop()
            for q in ((x-1,y),(x+1,y),(x,y-1),(x,y+1)):
                if q in dark:dark.remove(q);stack.append(q);points.append(q)
        if len(points)<650:continue
        a=min(x for x,y in points);b=max(x for x,y in points)
        c=min(y for x,y in points);d=max(y for x,y in points)
        width=b-a+1;height=d-c+1
        if not (40<=width<=110 and 40<=height<=110 and .85<=width/height<=1.15):continue
        if not .58<=len(points)/(width*height)<=.87:continue
        cx=(a+b)/2;cy=(c+d)/2;radius=min(width,height)/2
        # White right-facing arrow must exist inside the dark circle. The
        # white exterior corners are excluded from this test.
        ink=[(x,y) for y in range(c,d+1) for x in range(a,b+1)
             if (x-cx)**2+(y-cy)**2<(radius*.62)**2 and min(pixels[x,y])>210]
        if not .015<=len(ink)/(width*height)<=.18:continue
        ix=[x for x,y in ink];iy=[y for x,y in ink]
        if max(ix)-min(ix)<width*.22 or max(iy)-min(iy)<height*.13:continue
        # The arrow tapers towards the right; distinguish it from a plus or
        # other circular toolbar control, not just any dark round object.
        left=sum(x<cx-width*.10 for x,y in ink)
        right=sum(x>cx+width*.10 for x,y in ink)
        if left<=right:continue
        candidates.append((x0+cx,y0+cy))
    if len(candidates)!=1:raise StopRun('Preview arrow could not be uniquely identified visually. No send clicked.')
    return candidates[0]


def preview_ready(page):
    trusted(page)
    # Other WhatsApp panels/banners can expose their own Close button.
    # Close is only a presence guard, never the target of a click here.
    closes=[x for x in page.get_by_role('button',name='Close',exact=True).all() if x.is_visible()]
    if not closes:raise StopRun('Image-preview Close control is not visible. No send clicked.')
    one(page.get_by_role('textbox',name='Type a message',exact=True),'preview caption box')


def wait_send_action(page,seconds=30):
    print('STEP: waiting for image preview and Send control to finish loading',flush=True)
    deadline=time.monotonic()+seconds
    last='Image preview not ready.'
    while time.monotonic()<deadline:
        trusted(page)
        try:return send_action(page)
        except StopRun as exc:last=str(exc)
        page.wait_for_timeout(300)
    check(page,'preview_wait_timeout')
    raise StopRun('Image preview did not become ready within '+str(seconds)+' seconds. '+last+' Attach WhatsApp_Send_Check.json; no send clicked.')


def send_action(page):
    labelled=[x for x in page.get_by_role('button',name='Send',exact=True).all() if x.is_visible()]
    if len(labelled)==1:return lambda:labelled[0].click(timeout=15000)
    if labelled:raise StopRun('Multiple Send buttons found. No send attempted.')
    preview_ready(page)
    from PIL import Image
    size=page.evaluate('() => ({width:innerWidth,height:innerHeight})')
    point=arrow_point(Image.open(io.BytesIO(page.screenshot())),size['width'],size['height'])
    # Verify the circle is an actual pointer control, not a picture or text.
    hit=page.evaluate(r"""p=>{
      const el=document.elementFromPoint(p.x,p.y);
      if(!el)return false;
      return getComputedStyle(el).cursor==='pointer' &&
        !['IMG','CANVAS','VIDEO','IFRAME'].includes(el.tagName);
    }""",{'x':point[0],'y':point[1]})
    if not hit:raise StopRun('Preview arrow is obscured or not interactive. No send clicked.')
    print('STEP: using the visible bottom-right preview arrow',flush=True)
    def click_once():
        preview_ready(page)
        if page.evaluate('() => ({width:innerWidth,height:innerHeight})')!=size:
            raise StopRun('Browser size changed before Send. No send clicked.')
        current=arrow_point(Image.open(io.BytesIO(page.screenshot())),size['width'],size['height'])
        if abs(current[0]-point[0])>3 or abs(current[1]-point[1])>3:
            raise StopRun('Preview moved before Send. Check the chat before retrying.')
        page.mouse.click(*current)
    return click_once


def check(page,stage):
    trusted(page)
    # Only known control labels and structural metadata. No message text,
    # input values, contact names/numbers, screenshots, cookies or QR codes.
    detail=page.evaluate(r"""() => {
      const visible=el=>!!el.getClientRects().length&&getComputedStyle(el).visibility!=='hidden';
      const safe=s=>/^(send|close|cancel|attach|photos & videos|document|add a caption|type a message)$/i.test((s||'').trim())?(s||'').trim():null;
      return {
        controls:Array.from(document.querySelectorAll('button,[role=button],[role=menuitem],[contenteditable=true],[data-icon]'))
          .filter(visible).map(el=>({tag:el.tagName.toLowerCase(),role:el.getAttribute('role'),
            aria_label:safe(el.getAttribute('aria-label')),title:safe(el.getAttribute('title')),
            testid:/^[a-z][a-z0-9_-]{0,80}$/.test(el.getAttribute('data-testid')||'')?el.getAttribute('data-testid'):null,
            icon:/^[a-z][a-z0-9-]{0,70}$/.test(el.getAttribute('data-icon')||'')?el.getAttribute('data-icon'):null,
            editable:el.getAttribute('contenteditable')==='true'}))
          .filter(el=>el.aria_label||el.title||el.icon||el.editable).slice(0,250),
        file_inputs:Array.from(document.querySelectorAll('input[type=file]')).map(el=>({accept:el.accept,multiple:el.multiple})),
        visible_footer_textboxes:Array.from(document.querySelectorAll('footer [role=textbox][contenteditable=true]')).filter(visible).length,
        visible_legacy_compose_boxes:Array.from(document.querySelectorAll('footer [data-testid="conversation-compose-box-input"]')).filter(visible).length
      };
    }""")
    write_json(CHECK,{'purpose':'send control metadata only','stage':stage,'captured_at_IST':stamp(),**detail})


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--date',type=date.fromisoformat,required=True)
    args=parser.parse_args()
    if not sys.stdin.isatty():raise StopRun('First send test requires interactive Terminal.')
    os.umask(0o077);os.environ.pop('DEBUG',None);os.environ.pop('PWDEBUG',None)
    if not (PRIVATE/'chrome-profile').is_dir():raise StopRun('Run setup_whatsapp.sh first.')
    image,digest=validated_image(args.date)
    from playwright.sync_api import sync_playwright
    with (PRIVATE/'browser.lock').open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise StopRun('Another WhatsApp automation is using this profile.')
        history=json.loads(STATE.read_text(encoding='utf-8')) if STATE.exists() else {}
        key='self-test:'+str(args.date)+':'+digest
        if key in history:raise StopRun('This image already has a send attempt recorded ('+history[key]['status']+'). Check your own chat; do not retry blindly.')
        with sync_playwright() as p:
            try:context=p.chromium.launch_persistent_context(str(PRIVATE/'chrome-profile'),channel='chrome',headless=False,no_viewport=True)
            except Exception:raise StopRun('Close the previous WhatsApp automation Chrome window and retry.') from None
            attempted=False
            try:
                context.set_default_timeout(15000)
                page=context.new_page()
                for old in list(context.pages):
                    if old!=page:old.close()
                page.goto('https://web.whatsapp.com/',wait_until='domcontentloaded',timeout=90000)
                print('WhatsApp image test v2 — preview-arrow fallback; your own chat only.',flush=True)
                print('Open your own Message yourself chat in this window. Verify its header yourself.',flush=True)
                print('Do not open the BH chat yet. Keep the message box empty.',flush=True)
                if input('Type SELF after confirming your own chat is open: ').strip()!='SELF':
                    raise StopRun('Self-chat not confirmed. Nothing attached or sent.')
                page.wait_for_timeout(300);trusted(page)
                composer=one(page.locator('footer [data-testid="conversation-compose-box-input"][contenteditable=true]'),'message box')
                if composer.evaluate('el => !!el.textContent.trim()'):raise StopRun('Message box has a draft. Clear it manually, then retry.')
                print('STEP: attaching '+image.name+' as a photo',flush=True)
                one(page.locator('footer').get_by_role('button',name='Attach',exact=True),'Attach button').click()
                with page.expect_file_chooser(timeout=15000) as chosen:
                    one(page.get_by_role('menuitem',name='Photos & videos',exact=True),'Photos & videos option').click()
                trusted(page);chosen.value.set_files(str(image))
                page.wait_for_timeout(500)
                check(page,'image_preview')
                print('Review the image, its sales date and the recipient in Chrome.',flush=True)
                print('This test sends only the PNG. It does not attach the private CSV or JSON.',flush=True)
                if input('If it is your own chat and the preview is correct, type SEND: ').strip()!='SEND':
                    raise StopRun('Send cancelled. No send clicked; preview draft may remain in WhatsApp.')
                trusted(page)
                # Re-resolve after the user's preview check; no generic Enter key.
                send=send_action(page)
                history[key]={'date':str(args.date),'image_sha256':digest,'recipient':'self-chat confirmed interactively',
                              'status':'attempt_started','attempted_at_IST':stamp()}
                write_json(STATE,history);attempted=True
                print('STEP: clicking Send once',flush=True)
                send()
                # A disappeared preview alone does not prove receipt. Ask the
                # user to verify the actual image in their own chat/phone.
                history[key]['status']='clicked_unconfirmed';write_json(STATE,history)
                check(page,'after_send_click')
                print('Check your own WhatsApp chat/phone for the image.',flush=True)
                reply=input('Type RECEIVED only if the correct image has arrived: ').strip()
                if reply=='RECEIVED':
                    history[key].update(status='confirmed_by_user',confirmed_at_IST=stamp())
                    write_json(STATE,history)
                    print('CONFIRMED: image receipt verified by you. No BH message or schedule installed.',flush=True)
                else:print('UNCONFIRMED: one send click recorded. Do not repeat before checking your chat.',flush=True)
                print('Attach ONLY WhatsApp_Send_Check.json and the Terminal result here.',flush=True)
            except Exception:
                try:check(page,'failed_after_attempt' if attempted else 'failed_before_send')
                except Exception:pass
                if attempted:print('A send attempt is recorded. Check the chat before any retry.',flush=True)
                raise
            finally:context.close()


if __name__=='__main__':
    try:main()
    except (KeyboardInterrupt,EOFError):print('Stopped. If Send was clicked, check the chat before retrying.');sys.exit(130)
    except StopRun as exc:print('STOP: '+str(exc),file=sys.stderr);sys.exit(1)
    except Exception as exc:
        print('STOP: '+type(exc).__name__+'. Attach WhatsApp_Send_Check.json and Terminal output, not private session files.',file=sys.stderr)
        sys.exit(1)
