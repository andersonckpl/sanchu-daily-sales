"""Explicit one-day provisional delivery. No workflow artifacts or address logging."""
import os,sys,subprocess,io,hashlib,json,zipfile,base64,tempfile,time
from pathlib import Path
from datetime import date
from urllib.error import HTTPError
from PIL import Image
from cloud_delivery_policy import india_now, pilot_verified, send_allowed
from portal_feed import api, REPO
import green_api_daily_sales as g
import coimbatore_daily_reports as c

today=date(2026,12,23)
report=date(2026,12,22)
hashes=["c959d045eba26b9af4faadf1cf59dcadf53934bb552cab81097f1a5f8760452e","fd18d5de862899c8c9666e601e6903dc3fd50704d9c0ffc6c6798409df482b7b","886950caac6ba35673240fceddb835e1588cef511bd69f79949f9288a8e74bdc","ff579fe7e5071be2a02d62df4ae4ae1b1348d742d1bac148f0abfff57a2b5267"]
tmp=Path(os.environ['RUNNER_TEMP'])
run=os.environ['GITHUB_RUN_ID']+'-'+os.environ['GITHUB_RUN_ATTEMPT']
out=tmp/'dec23-approved.zip'
key=tmp/'dec23-session.key'
token=os.environ['GH_TOKEN']

def guard():
    now=india_now()
    if (os.environ['GITHUB_REPOSITORY']!=REPO or os.environ['GITHUB_REF']!='refs/heads/main'
        or now.date()!=today or now.hour<9 or not send_allowed(now,True)):
        raise ValueError('Outside authorized date')

def images():
    result=[]
    with zipfile.ZipFile(out) as archive:
        if len(archive.infolist())!=4: raise ValueError()
        for i,h in enumerate(hashes):
            info=archive.getinfo(str(i)+'.png')
            if info.file_size>10000000: raise ValueError()
            b=archive.read(info)
            if hashlib.sha256(b).hexdigest()!=h: raise ValueError()
            with Image.open(io.BytesIO(b)) as im:
                if im.format!='PNG' or min(im.size)<1000: raise ValueError()
                im.verify()
            result.append(b)
    return result

def receive():
    cert=tmp/'session.crt'
    subprocess.run(['openssl','req','-new','-x509','-newkey','rsa:3072','-nodes','-days','1','-subj','/CN=delivery-'+run,'-keyout',key,'-out',cert],check=True,stderr=subprocess.DEVNULL)
    # Only the ephemeral public certificate is published. The key never leaves this runner.
    tree=api('/git/trees',{'tree':[dict(path='receiver.crt',type='blob',mode='100644',content=cert.read_text())]})
    commit=api('/git/commits',{'tree':tree['sha'],'parents':[],'message':'Public recipient certificate '+run})
    api('/git/refs',{'ref':'refs/heads/receiver-'+run,'sha':commit['sha']})
    print('Ready for encrypted payload',run,flush=True)
    for _ in range(120):
        guard()
        try:
            parts=api('/git/trees/packet-'+run)['tree']
            break
        except HTTPError as exc:
            if exc.code!=404:raise
        time.sleep(10)
    else:raise TimeoutError()
    if not 1<=len(parts)<=48 or sum(p['size'] for p in parts)>6000000:raise ValueError()
    raw=b''.join(base64.b64decode(api('/git/blobs/'+p['sha'])['content']) for p in sorted(parts,key=lambda p:p['path']))
    subprocess.run(['openssl','cms','-decrypt','-binary','-inform','DER','-inkey',key,'-recip',cert,'-out',out],check=True,input=raw,stderr=subprocess.DEVNULL)
    key.unlink()
    images()
    print('All four approved provisional PNGs match the 22 Dec manifest.')

def deliver():
    files=images()
    commit=os.environ['GITHUB_SHA']
    if not pilot_verified(token):raise ValueError()
    recipients=g.madurai_priority_recipients(is_pilot=False)
    if len(set(recipients))!=2 or not any(x.endswith('4392') for x in recipients) or any(x.endswith('7979') for x in recipients):raise ValueError()
    runo=g.setting('GREEN_API_RUNO_COIMBATORE_NUMBER',g.PHONE_PATTERN)
    if runo in recipients:raise ValueError()
    addr=g.endpoint('GREEN_API_URL')
    media=g.endpoint('GREEN_API_MEDIA_URL')
    instance=g.setting('GREEN_API_INSTANCE_ID',r'[0-9]+')
    secret=g.setting('GREEN_API_TOKEN',r'[A-Za-z0-9_-]+')
    root=f'{addr}/waInstance{instance}'
    if g.green_request(f'{root}/getStateInstance/{secret}').get('stateInstance')!='authorized':raise ValueError()
    outstanding=c.pending_reports(report,token)
    receipts=[]
    for i,content in enumerate(files):
        unit='Coimbatore' if i%2 else 'Madurai'
        kind='review' if i>=2 else 'sales'
        if i%2 and kind not in outstanding:
            print(unit,kind,'prior claim; no retry');continue
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/f'{unit}-{kind}-{report}-provisional.png'
            path.write_bytes(content)
            for num in ([runo] if i%2 else recipients):
                tag='Runo' if i%2 else 'replacement' if num.endswith('4392') else 'retained'
                guard()
                claimed=(g.create_tag(token,commit,c.attempt_tag(kind,report)) if i%2 else
                         g.claim_delivery(token,commit,today,num,secret,review=i>=2))
                if not claimed:
                    print(unit,kind,tag,'prior claim; no retry');continue
                guard()
                chat=num+'@c.us'
                try:
                    response=g.green_request(f'{media}/waInstance{instance}/sendFileByUpload/{secret}',
                         ['--form-string','chatId='+chat,'--form',f'file=@{path};type=image/png'])
                    mid=response.get('idMessage')
                    if not mid:raise ValueError()
                    print(unit,kind,tag,'Green API accepted',india_now().isoformat(timespec='seconds'),flush=True)
                    receipts.append((unit,kind,tag,chat,mid))
                except Exception:
                    print(unit,kind,tag,'acceptance uncertain; claim retained',flush=True)
    accepted=len(receipts)
    for _ in range(12):
        for item in list(receipts):
            unit,kind,tag,chat,mid=item
            try:
                msg=g.green_request(f'{root}/getMessage/{secret}', ['--header','Content-Type: application/json','--data',json.dumps(dict(chatId=chat,idMessage=mid))],timeout=10)
                if (msg.get('chatId')==chat and msg.get('idMessage')==mid and msg.get('type')=='outgoing'
                    and msg.get('sendByApi') is True and msg.get('statusMessage') in ('read','delivered')):
                    print(unit,kind,tag,'receipt',msg['statusMessage'],india_now().isoformat(timespec='seconds'),flush=True)
                    receipts.remove(item)
            except Exception:pass
        if not receipts:break
        time.sleep(10)
    print('Accepted',accepted,'receipts confirmed',accepted-len(receipts))
    if accepted!=6 or receipts:raise RuntimeError()

if __name__=='__main__':
    try:
        os.umask(0o077)
        guard()
        if sys.argv[1]=='receive': receive()
        elif sys.argv[1]=='send':deliver()
    except Exception as exc:
        import traceback
        print('Stopped',type(exc).__name__,[f.lineno for f in traceback.extract_tb(exc.__traceback__) if f.filename==__file__])
        raise SystemExit(1) from None
