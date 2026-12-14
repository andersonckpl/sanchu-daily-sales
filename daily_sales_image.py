"""Compact, data-driven 30-second sales scorecard; no AI or browser renderer."""
from datetime import date,datetime,timedelta
from pathlib import Path
from PIL import Image,ImageDraw,ImageFont


def render(data,target):
    from daily_sales_dashboard import money,number,delta
    scale=2
    canvas=Image.new('RGB',(2400,4200),'#eef3f5');draw=ImageDraw.Draw(canvas)
    regular=next((x for x in ['/System/Library/Fonts/Supplemental/Arial.ttf','/Library/Fonts/Arial.ttf','/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'] if Path(x).exists()),None)
    bold=next((x for x in ['/System/Library/Fonts/Supplemental/Arial Bold.ttf','/Library/Fonts/Arial Bold.ttf','/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'] if Path(x).exists()),regular)
    if not regular:raise RuntimeError('Arial or DejaVu Sans font is required.')
    fonts={}
    def font(size,heavy=False):
        if (size,heavy) not in fonts:fonts[(size,heavy)]=ImageFont.truetype(bold if heavy else regular,size*scale)
        return fonts[(size,heavy)]
    def box(x,y,w,h,fill,radius=0):
        draw.rounded_rectangle((x*scale,y*scale,(x+w)*scale,(y+h)*scale),radius=radius*scale,fill=fill)
    def text(x,y,value,size=21,fill='#19333e',heavy=False,right=False,width=None):
        value=str(value).replace('\u20b9','Rs. ');f=font(size,heavy)
        if width:
            while draw.textlength(value,font=f)>width*scale and size>13:size-=1;f=font(size,heavy)
            if draw.textlength(value,font=f)>width*scale:raise ValueError('Scorecard text too wide: '+value)
        if right:x-=draw.textlength(value,font=f)/scale
        draw.text((int(x*scale),int(y*scale)),value,font=f,fill=fill)
    def note(value,y,colour='#5b727d'):
        line=''
        for word in value.split():
            trial=(line+' '+word).strip()
            if line and draw.textlength(trial,font=font(13))>1110*scale:
                text(42,y,line,13,colour);y+=20;line=word
            else:line=trial
        if line:text(42,y,line,13,colour);y+=20
        return y
    day=date.fromisoformat(data['date']);left=34;right=1166;edges=[34,470,702,934,1166]
    box(left,28,1132,117,'#153643',17)
    text(58,47,'30-SEC SALE REVIEW',31,'#ffffff',True)
    text(58,94,data.get('unit_label','MADURAI'),22,'#9bd9d1',True)
    text(1140,58,day.strftime('%d %B %Y'),24,'#ffffff',right=True)
    text(1140,99,'Sales before GST',15,'#bdd1d8',right=True)
    y=165
    box(left,y,1132,70,'#dfeaec',10)
    text(54,y+25,data.get('unit_label','MADURAI'),21,heavy=True)
    labels=['Yesterday','Previous day sale','Previous weekday sale']
    for i,column in enumerate(data['daily_comparison']):
        when=date.fromisoformat(column['date'])
        text(edges[i+2]-17,y+12,labels[i],16,'#4f6873',True,True,width=210)
        stamp=when.strftime('%a %d %b %Y') if i==2 else when.strftime('%d %b %Y')
        text(edges[i+2]-17,y+39,stamp,17,right=True,width=210)
    y+=76
    row_index=0
    def row(label,values,y,kind='number',emphasis=False,target_row=False,compact=False):
        nonlocal row_index
        height=49 if emphasis or target_row else 42
        fill='#dfeeea' if emphasis or target_row else '#ffffff' if row_index%2==0 else '#f7fafb'
        box(left,y,1132,height,fill)
        text(54,y+12,label,21,heavy=emphasis or target_row,width=315 if compact else 400)
        positions=[600,810,960,1166] if compact else edges[2:]
        for i,value in enumerate(values):
            formatted=money(value) if kind=='money' else number(value) if kind=='number' else value
            text(positions[i]-17,y+12,formatted,20 if compact else 22,heavy=emphasis or target_row,right=True,width=(135 if i==2 else 190) if compact else 210)
        row_index+=1
        return y+height
    def daily_values(key):return [column['metrics'][key] if column['metrics'] is not None else None for column in data['daily_comparison']]
    y=row('Total Sales',daily_values('revenue'),y,'money',True)
    y=row('Vetbuddy',daily_values('hospital_revenue'),y,'money')
    review=data.get('vetbuddy_vow_review',{})
    if review.get('bills'):
        count=review['bills']
        label='bill' if count==1 else 'bills'
        services=review['services']
        names=', '.join(name if len(name)<=48 else name[:45]+'...' for name in services[:3])
        if len(services)>3:
            names+=f' (+{len(services)-3} more)'
        y=note(f'VetBuddy VOW review - {count} {label}: {names}. Check Home Visit billing.', y+4, '#8c6527')
    y=row('GoFrugal (Unit)',daily_values('retail_revenue'),y,'money')
    violations=data.get('gofrugal_vow_violation_bills',0)
    if violations:
        label='Bill' if violations==1 else 'Bills'
        y+=4
        y=note(f'VOW Violations - {violations} {label} excluded. Enter VOW in the GoFrugal PO No column.', y, '#8c6527')
    y+=10;y=row('Pet Walk-ins',daily_values('walkins'),y,emphasis=True)
    y+=12;box(left,y,1132,37,'#dae6eb');text(54,y+8,'Category-wise Activity',19,heavy=True);y+=37
    for label,key in [('Consultation / Review (incl. Night)','consultations'),('Vaccination Walk-ins','vaccination'),('Grooming Walk-ins','grooming'),('Boarding Count','boarding'),('Day-Care Count','daycare'),('Pet Store Bills (Nos)','pet_store_bills'),('Night Walk-ins','night')]:
        y=row(label,daily_values(key),y)
    y+=19
    box(left,y,1132,69,'#dfeaec',10)
    text(54,y+24,'MTD Data',22,heavy=True)
    targets=data.get('targets',{});remaining=targets.get('remaining_days',0)
    remaining_label=(day+timedelta(days=1)).strftime('%d')+'–'+str(day.day+remaining)+' '+day.strftime('%b') if remaining else 'Month closed'
    for i,(label,value) in enumerate([('MTD',data['aligned_current_period']),('LMTD',data['aligned_previous_period']),('Change',''),('Required ADS',remaining_label)]):
        edge=[600,810,960,1166][i]
        text(edge-17,y+10,label,16,heavy=True,right=True,width=190)
        if value:text(edge-17,y+39,value,13,'#526d77',right=True,width=190)
    y+=74
    cur=data['aligned_current'];prev=data['aligned_previous'];days=data['aligned_days']
    for label,key in [('Revenue','revenue'),('ADS','ads'),('Walk-ins','walkins')]:
        a=(cur['revenue']/days if key=='ads' else cur[key]) if cur else None
        b=(prev['revenue']/days if key=='ads' else prev[key]) if prev else None
        values=[money(a),money(b),delta(a,b)] if key!='walkins' else [number(a),number(b),delta(a,b)]
        y=row(label,values+[''],y,'text',label=='Revenue',compact=True)
    y+=8
    y=row('Monthly Revenue Target',[money(targets.get('current_monthly')),money(targets.get('previous_monthly')),'',''],y,'text',target_row=True,compact=True)
    y=row('MTD ADS – Target',[money(targets.get('current_ads')),money(targets.get('previous_ads')),'—',money(targets.get('required_ads'))],y,'text',target_row=True,compact=True)
    y+=21
    y=note('Pet walk-ins count unique pets per day. Categories can overlap. Consultation / Review counts billed units.',y)
    y=note('Boarding/day-care: unique pets billed for those services, not occupancy. Pet Store Bills: GoFrugal sale bills, counted separately.',y)
    y=note('GoFrugal Unit sales exclude bills tagged VOW in PO No and bills matching VetBuddy VOW phone numbers.',y)
    if data.get('gofrugal_returns_verified'):
        y=note('GoFrugal net sales deduct report 3126 returns before GST on the return date.',y)
        unmatched=data.get('gofrugal_unmatched_return_lines_mtd',0)
        if unmatched:
            y=note(f'MTD includes {unmatched} GoFrugal return lines whose original bills were outside the available sales data or unmatched.',y,'#8c6527')
    if data.get('november_vow_adjustment'):
        y=note('November MTD deducts the remaining balance of the approved 2 Nov GoFrugal VOW adjustment.',y)
    if targets.get('current_monthly') is None:y=note('Monthly revenue target not supplied; target shown as a dash.',y,'#8c6527')
    else:y=note('ADS target = monthly revenue target / calendar days in its month.',y)
    y=note('Required ADS = remaining target after full MTD sales / remaining calendar days ('+str(remaining)+').',y)
    if targets.get('status')=='month_closed':y=note('Month closed: no remaining days to calculate Required ADS.',y)
    generated=datetime.fromisoformat(data['generated_at_IST']).strftime('%d %b %Y %I:%M %p IST')
    stamps=[]
    for source in ['Vetbuddy','GoFrugal']:
        matching=[r for r in data['sources'] if r['source']==source and r['from']<=data['date']<=r['to']]
        stamp=matching[-1].get('downloaded_at_IST') if matching else None
        if stamp:stamps.append(source+': '+datetime.fromisoformat(stamp).strftime('%d %b %I:%M %p'))
    y=note('Generated '+generated+'. '+('Sources refreshed '+'; '.join(stamps)+' IST.' if len(stamps)==2 else 'Source download times not recorded in these sample files.'),y)
    for issue in data['issues']:y=note('Review: '+issue,y,'#8c6527')
    canvas.crop((0,0,2400,int((y+19)*scale))).save(target,optimize=True)
