import json,sys
from datetime import datetime,date
from urllib.request import urlopen
from cloud_delivery_policy import india_now
import green_api_daily_sales as g

def check():
    now=india_now()
    if now.date()!=date(2026,12,23):raise ValueError()
    recipients=g.madurai_priority_recipients(is_pilot=False)
    runo=g.setting('GREEN_API_RUNO_COIMBATORE_NUMBER',g.PHONE_PATTERN)
    if len(set(recipients))!=2 or not any(x.endswith('4392') for x in recipients) or any(x.endswith('7979') for x in recipients) or runo in recipients:raise ValueError()
    addr=g.endpoint('GREEN_API_URL')
    instance=g.setting('GREEN_API_INSTANCE_ID',r'[0-9]+')
    secret=g.setting('GREEN_API_TOKEN',r'[A-Za-z0-9_-]+')
    root=f'{addr}/waInstance{instance}'
    start=now.replace(hour=15,minute=47,second=40,microsecond=0)
    minutes=max(10,int((now-start).total_seconds()/60)+2)
    with urlopen(f'{root}/lastOutgoingMessages/{secret}?minutes={minutes}',timeout=35) as f:
        history=json.load(f)
    if not isinstance(history,list):raise ValueError()
    seen=set()
    for num in [*recipients,runo]:
        tag='Runo' if num==runo else 'replacement' if num.endswith('4392') else 'retained'
        unit='Coimbatore' if num==runo else 'Madurai'
        rows=sorted([r for r in history if r.get('chatId')==num+'@c.us' and r.get('type')=='outgoing' and r.get('typeMessage')=='imageMessage' and r.get('sendByApi') and start.timestamp()<=r['timestamp']<=start.timestamp()+65],key=lambda r:r['timestamp'])
        print(unit,tag,'matching images',len(rows))
        if len(rows)!=2:continue
        for r,kind in zip(rows,['sales','review']):
            stamp=datetime.fromtimestamp(r['timestamp'],now.tzinfo)
            mid=r.get('idMessage')
            if not mid or mid in seen:continue
            status=r.get('statusMessage',r.get('status'))
            if status not in ['sent','delivered','read','pending','failed','noAccount']:status='unknown'
            named=r.get('fileName')==f'{unit}-{kind}-2026-12-22-provisional.png'
            print(unit,kind,tag,'image',stamp.isoformat(),'filename match',named,'status',status,'checked',india_now().isoformat(timespec='seconds'))
            if status in ('delivered','read'):seen.add(mid)
    print('Confirmed image receipts',len(seen))
    return len(seen)==6

try:
    ok=check()
except Exception as exc:
    print('Stopped',type(exc).__name__)
    ok=False
sys.exit(0 if ok else 1)
