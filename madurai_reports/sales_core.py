"""Excel presentation for the shared Madurai Daily Sales rules."""
import calendar
import re
from collections import Counter, defaultdict
from datetime import date, timedelta

from daily_sales_dashboard import is_daycare, summary
from daily_sales_rules import (
    days, is_unit_abv_tracking_line, is_zero_value_line, metrics, month_before,
    pet_day, previous_range, total, visits,
)

MONEY = '#,##0.00;(#,##0.00);"–"'
INTEGER = '#,##0;(#,##0);"–"'
PERCENT = '0.0%;(0.0%);"–"'
PRICE_DATE = date(2026, 11, 6)


def col(n):
    result=''
    while n:n,i=divmod(n-1,26);result=chr(65+i)+result
    return result


def generate(records,flags,coverage,asof,mode,source_files,reference,*,periods=None,retail_vow=()):
    ps,pe,cs,ce=periods or previous_range(asof)
    completed_month = mode == 'last_month'
    period_label = 'Full month' if completed_month else 'MTD'
    start=max(coverage['vb_start'],coverage['gf_start']);end=min(coverage['vb_end'],coverage['gf_end'],asof)
    if not start<=asof<=min(coverage['vb_end'],coverage['gf_end']):raise ValueError('--as-of must lie inside both report periods.')
    if ps<start:raise ValueError('Both exports must include the previous month from day 1.')
    if periods is None and ce!=asof:flags.append(['INFO','Equal-day MTD cutoff',str(ce),'Both comparison windows stop at day '+str(ce.day)+'; history still covers '+str(asof)+'.'])
    previous_days=(pe-ps).days+1;current_days=(ce-cs).days+1;sheets=[]
    note=f'Previous: {ps:%d %b}–{pe:%d %b %Y} ({previous_days} days); Current: {cs:%d %b}–{ce:%d %b %Y} ({current_days} days). Revenue in rupees, before GST and after recorded net returns.'
    def select(a,b,source=None):return [r for r in records if a<=r['date']<=b and (source is None or r['source']==source)]
    def new(name,title,subtitle):
        s=dict(name=name,title=title,subtitle=subtitle,blocks=[]);sheets.append(s);return s
    def block(s,title,headers,rows,formats=None,widths=None):
        pos=4 if not s['blocks'] else s['blocks'][-1]['start']+len(s['blocks'][-1]['rows'])+4
        b=dict(start=pos,title=title,headers=headers,rows=rows,formats=formats or {},widths=widths or {})
        s['blocks'].append(b);return b
    def table(name,title,headers,rows,formats=None,widths=None,subtitle=None):
        s=new(name,title,subtitle if subtitle is not None else note);block(s,'',headers,rows,formats,widths);return s
    prior=select(ps,pe);current=select(cs,ce)
    pv=[r for r in prior if r['source']=='Vetbuddy'];cv=[r for r in current if r['source']=='Vetbuddy']
    pg=[r for r in prior if r['source']=='GoFrugal'];cg=[r for r in current if r['source']=='GoFrugal']
    pmet=metrics(pv);cmet=metrics(cv)
    previous_summary, current_summary = summary(prior), summary(current)
    pwalk, cwalk = previous_summary['walkins'], current_summary['walkins']
    dashboard=[]
    def add(label,a,b,kind='money'):
        row=5+len(dashboard);dashboard.append([label,a,b,f'=C{row}-B{row}',f'=IF(B{row}=0,"",D{row}/B{row})']);return row
    add('Combined revenue',previous_summary['revenue'],current_summary['revenue']);add('ADS — combined / calendar days',previous_summary['revenue']/previous_days,current_summary['revenue']/current_days)
    add('Hospital revenue',previous_summary['hospital_revenue'],current_summary['hospital_revenue']);add('Hospital walk-ins (unique pet-days)',pwalk,cwalk)
    add('Hospital ABV / eligible pet-day','=IF(B22=0,"",B7/B22)','=IF(C22=0,"",C7/C22)')
    add('Hospital unique customer-days',pmet[1],cmet[1]);add('PBI-style service quantity (diagnostic)',sum(r['service_walkins'] for r in pv),sum(r['service_walkins'] for r in cv));add('Hospital bills',pmet[3],cmet[3])
    add('GoFrugal Unit revenue',previous_summary['retail_revenue'],current_summary['retail_revenue']);add('GoFrugal customer-days',visits(pg),visits(cg))
    add('GoFrugal ABV / customer-day','=IF(B14=0,"",B13/B14)','=IF(C14=0,"",C13/C14)')
    add('GoFrugal bills',metrics(pg)[3],metrics(cg)[3]);add('Clinical + Vaccination (unique)',visits([r for r in pv if r['walkin_category'] in ('Clinical','Vaccination')]),visits([r for r in cv if r['walkin_category'] in ('Clinical','Vaccination')]))
    add('All billed pet-days (incl. add-ons)',len({pet_day(r) for r in pv if r['visit']}),len({pet_day(r) for r in cv if r['visit']}))
    add('Hospital ABV / eligible customer-day','=IF(B23=0,"",B7/B23)','=IF(C23=0,"",C7/C23)')
    add('Clinical walk-ins (unique pets)',visits([r for r in pv if r['walkin_category']=='Clinical']),visits([r for r in cv if r['walkin_category']=='Clinical']))
    add('Vaccination walk-ins (unique pets)',visits([r for r in pv if r['walkin_category']=='Vaccination']),visits([r for r in cv if r['walkin_category']=='Vaccination']))
    add('Unit ABV eligible pet-days',previous_summary['hospital_abv_pet_days'],current_summary['hospital_abv_pet_days'])
    add('Unit ABV eligible customer-days',previous_summary['hospital_abv_customer_days'],current_summary['hospital_abv_customer_days'])
    ds=table('Dashboard',f'Madurai {period_label} business review',['Metric',f'{ps:%d %b}–{pe:%d %b %Y}',f'{cs:%d %b}–{ce:%d %b %Y}','Change','Change %'],dashboard,{1:'money',2:'money',3:'money',4:'percent'},{0:47,1:23,2:23,3:20,4:15})
    ds['integer_rows']=[8,10,11,12,14,16,17,18,20,21,22,23]
    ds['footnote']='Walk-ins count all positive billed pet-days, including camp/free, review and add-on-only visits. Client ID + normalized pet name identifies each pet. Clinical + Vaccination is a union, not a sum. Retail remains customer-days. One Time Pet Registration counts toward overall walk-ins and is excluded from Clinical walk-ins.'
    if mode == 'mtd' and previous_days < current_days:
        _, _, _, aligned_end = previous_range(asof)
        aligned = summary(select(cs, aligned_end))
        aligned_rows = [
            ['Combined revenue', previous_summary['revenue'], aligned['revenue']],
            ['ADS — combined / calendar days', previous_summary['revenue']/previous_days,
             aligned['revenue']/previous_days],
            ['Hospital walk-ins (unique pet-days)', pwalk, aligned['walkins']],
        ]
        section = block(ds, 'Daily Sales matched-day MTD comparison',
                        ['Metric', f'{ps:%d %b}–{pe:%d %b %Y}',
                         f'{cs:%d %b}–{aligned_end:%d %b %Y}'],
                        aligned_rows, {1:'money',2:'money'})
        ds['integer_rows'].append(section['start'] + 3)
    def category_key(row, field):
        category = row[field]
        if row['source'] == 'Vetbuddy' and category == 'Boarding' and is_daycare(row):
            category = 'Day-Care'
        return row['source'], category

    def comparison(name,keys,title,source=None,role=None):
        rr=[r for r in prior+current if (not source or r['source']==source) and (not role or (r['role']=='Doctor')==role)]
        # role=False is handled explicitly by caller through the staff source list.
        if name=='Staff and unassigned':rr=[r for r in rr if r['role']!='Doctor']
        def revenue_key(row):
            return category_key(row, 'category') if name == 'Categories' else tuple(row[k] for k in keys)

        keys_seen={revenue_key(r) for r in rr};out=[];k=len(keys)
        if name=='Categories':keys_seen|={category_key(r, 'walkin_category') for r in rr if r['walkin_category']}
        for key in keys_seen:
            a=[r for r in rr if ps<=r['date']<=pe and revenue_key(r)==key];b=[r for r in rr if cs<=r['date']<=ce and revenue_key(r)==key]
            ac=[r for r in pv if category_key(r, 'walkin_category')==key] if name=='Categories' and key[0]=='Vetbuddy' else a
            bc=[r for r in cv if category_key(r, 'walkin_category')==key] if name=='Categories' and key[0]=='Vetbuddy' else b
            out.append((key,total(a),total(b),visits(ac),visits(bc)))
        out.sort(key=lambda x:x[2]-x[1]);rows=[]
        for key,a,b,av,bv in out:
            row=5+len(rows);A=lambda j:col(j+1)
            rows.append(list(key)+[a,b,f'={A(k+1)}{row}-{A(k)}{row}',f'=IF({A(k)}{row}=0,"",{A(k+2)}{row}/{A(k)}{row})',av,bv,f'=IF({A(k+4)}{row}=0,"",{A(k)}{row}/{A(k+4)}{row})',f'=IF({A(k+5)}{row}=0,"",{A(k+1)}{row}/{A(k+5)}{row})'])
        labels={'source':'Source','category':'Category','doctor':'Attributed person','role':'Role'}
        category_note = (' Boarding and Day-Care use the Daily Sales subcategory split for revenue and walk-ins.'
                         ' Clinical walk-ins are unique pet-days. Daily Sales consultation/review is billed units.'
                         if name == 'Categories' else '')
        return table(name,title,[labels.get(x,x) for x in keys]+['Previous revenue','Current revenue','Change','Change %','Previous walk-ins','Current walk-ins','Previous ABV','Current ABV'],rows,{**{i:'money' for i in [k,k+1,k+2,k+6,k+7]},k+3:'percent',k+4:'integer',k+5:'integer'},{**{i:28 for i in range(k)},**{i:23 for i in range(k,k+8)}},note+' Hospital walk-ins count positive billed pets once per client, pet and date within each group. Revenue uses the source Plan Category.'+category_note+' A pet can appear in multiple groups. Retail counts are customer-days.')
    cat=comparison('Categories',['source','category'],'Category revenue and unique pet walk-ins')
    comparison('Doctors',['doctor'],'Doctor-attributed revenue and ABV per pet-day','Vetbuddy',True)
    comparison('Staff and unassigned',['role','doctor'],'Staff and unassigned attribution','Vetbuddy')
    # Quantity-first product/service detail, with revenue retained for context.
    for source,name,title,keys in [('GoFrugal','Product breakup','GoFrugal products — quantity comparison',['category','subcategory','item','name']),('Vetbuddy','Service breakup','Vetbuddy services — quantities and add-ons',['category','subcategory','name'])]:
        rr=[r for r in prior+current if r['source']==source];out=[];k=len(keys)
        for key in {tuple(r[t] for t in keys) for r in rr}:
            a=[r for r in rr if ps<=r['date']<=pe and tuple(r[t] for t in keys)==key];b=[r for r in rr if cs<=r['date']<=ce and tuple(r[t] for t in keys)==key]
            out.append((key,sum(r['qty'] for r in a),sum(r['qty'] for r in b),total(a),total(b),visits(a),visits(b)))
        out.sort(key=lambda x:x[2]-x[1]);rows=[]
        for key,a,b,ar,br,av,bv in out:
            row=5+len(rows);A=lambda j:col(j+1)
            rows.append(list(key)+[a,b,f'={A(k+1)}{row}-{A(k)}{row}',f'=IF({A(k)}{row}=0,"",{A(k+2)}{row}/{A(k)}{row})',ar,br,av,bv])
        table(name,title,[{'category':'Category','subcategory':'Subcategory','item':'Item code','name':'Item / service'}[x] for x in keys]+['Previous quantity','Current quantity','Quantity change','Qty change %','Previous revenue','Current revenue','Previous walk-ins','Current walk-ins'],rows,{k:'quantity',k+1:'quantity',k+2:'quantity',k+3:'percent',k+4:'money',k+5:'money',k+6:'integer',k+7:'integer'},{**{i:25 for i in range(k)},k-1:48,**{i:23 for i in range(k,k+8)}},note+' Quantities are source quantities; add-on services remain visible. GoFrugal exports do not identify a salesperson.')
    # Precompute daily totals, including declared zero-sales days.
    daily={d:(select(d,d,'Vetbuddy'),select(d,d,'GoFrugal')) for d in days(start,end)}
    daily_abv={d:summary(a)['hospital_abv'] for d,(a,_) in daily.items()}
    dvalue={d:(total(a+b),total(a),visits(a),metrics(a)[1],visits(b)) for d,(a,b) in daily.items()}
    rows=[]
    for day in range(1,max(previous_days,current_days)+1):
        a=ps.replace(day=day) if day<=previous_days else None
        b=cs.replace(day=day) if day<=current_days else None
        av=dvalue[a] if a else (None,)*5
        bv=dvalue[b] if b else (None,)*5
        row=5+len(rows)
        rows.append([a.isoformat() if a else None,a.strftime('%a') if a else None,
                     b.isoformat() if b else None,b.strftime('%a') if b else None,
                     av[0],bv[0],f'=F{row}-E{row}' if a and b else None,av[2],bv[2],av[3],bv[3]])
    table('Daily comparison',f'Same calendar-day {period_label} comparison',['Previous date','Weekday','Current date','Weekday','Previous revenue','Current revenue','Revenue change','Hospital pet walk-ins prev','Hospital pet walk-ins current','Unique customers prev','Unique customers current'],rows,{4:'money',5:'money',6:'money'},{0:18,2:18,**{i:23 for i in range(4,11)}})
    rows=[]
    for d in days(cs,ce):
        refs=[d-timedelta(days=7*i) for i in range(1,5) if d-timedelta(days=7*i) in daily];last=d-timedelta(days=7);a=dvalue[d];b=dvalue.get(last);row=5+len(rows)
        rows.append([d.isoformat(),d.strftime('%A'),a[0],a[2],last.isoformat(),b[0] if b else None,b[2] if b else None,len(refs),sum(dvalue[t][0] for t in refs)/len(refs) if refs else None,f'=IF(I{row}="","",C{row}-I{row})'])
    table('Same weekdays','Daily comparison to preceding weekdays',['Current date','Weekday','Combined revenue','Hospital pet walk-ins','Previous week date','Previous week revenue','Previous week pet walk-ins','Earlier weekdays used','Prior 4 weekday mean revenue','Revenue change vs mean'],rows,{2:'money',5:'money',8:'money',9:'money'},subtitle=note+' Prior mean uses the previous four same weekdays available before each current date.')
    # Requested 21-week matrix: latest COMPLETE Monday–Sunday week first.
    last_sunday=asof-timedelta(days=(asof.weekday()+1)%7);last_monday=last_sunday-timedelta(days=6)
    headers=['Weekday']+[(('Last Week' if i==0 else 'Week -'+str(i))+'\n'+(last_monday-timedelta(days=7*i)).strftime('%d %b')+'–'+(last_sunday-timedelta(days=7*i)).strftime('%d %b %Y')) for i in range(21)]
    sw=new('Weekly comparison','Weekday comparison across 21 complete weeks',f'As of {asof:%d %b %Y}. Last Week = {last_monday:%d %b}–{last_sunday:%d %b %Y}. Blank = outside common export coverage; zero = observed no activity.')
    for metric,title in [('rev','Total revenue — Vetbuddy + GoFrugal; rupees/day'),('abv','ABV — hospital revenue / eligible pet-days; rupees/pet-day'),('walk','Walk-ins — unique hospital pets per day')]:
        rows=[]
        for weekday in range(7):
            out=[calendar.day_name[weekday]]
            for i in range(21):
                d=last_monday-timedelta(days=7*i)+timedelta(days=weekday);v=dvalue.get(d)
                out.append(None if v is None else v[0] if metric=='rev' else v[2] if metric=='walk' else daily_abv[d])
            rows.append(out)
        block(sw,title,headers,rows,{i:'integer' if metric=='walk' else 'money' for i in range(1,22)},{0:18,**{i:21 for i in range(1,22)}})
    # Weekday MTD averages have explicit exposure counts.
    rows=[]
    for wd in range(7):
        aa=[d for d in days(ps,pe) if d.weekday()==wd];bb=[d for d in days(cs,ce) if d.weekday()==wd];row=5+len(rows)
        ar=sum(dvalue[d][0] for d in aa);br=sum(dvalue[d][0] for d in bb);av=sum(dvalue[d][2] for d in aa);bv=sum(dvalue[d][2] for d in bb)
        rows.append([calendar.day_name[wd],len(aa),len(bb),ar,br,f'=IF(B{row}=0,"",D{row}/B{row})',f'=IF(C{row}=0,"",E{row}/C{row})',av,bv,f'=IF(B{row}=0,"",H{row}/B{row})',f'=IF(C{row}=0,"",I{row}/C{row})'])
    table('Weekday pattern',f'{period_label} weekday averages and exposure',['Weekday','Previous days','Current days','Previous revenue total','Current revenue total','Previous revenue/day','Current revenue/day','Previous pet walk-ins','Current pet walk-ins','Previous pets/day','Current pets/day'],rows,{3:'money',4:'money',5:'money',6:'money',9:'decimal',10:'decimal'})
    first={}
    first_abv={}
    for r in select(start,end,'Vetbuddy'):
        if r['appointment_eligible']:
            key=pet_day(r);first[key]=min(first.get(key,'99:99:99'),r['time'])
            if not is_unit_abv_tracking_line(r):
                first_abv[key]=min(first_abv.get(key,'99:99:99'),r['time'])
    month_periods=[];m=start.replace(day=1)
    while m<=end:
        last=m.replace(day=calendar.monthrange(m.year,m.month)[1]);a=max(m,start);b=min(last,end)
        month_periods.append((a,b,m.strftime('%b %Y')+(' MTD' if b<last else '')));m=last+timedelta(days=1)
    months=[p[2] for p in month_periods]
    mh=new('Monthly history','Monthly business comparison — months across columns',f'Common coverage {start:%d %b %Y}–{end:%d %b %Y}. Partial months are labelled MTD; ADS uses observed calendar days.')
    mheaders=['Metric']+months;mrows=[]
    month_metrics=[]
    for a,b,_ in month_periods:
        v=select(a,b,'Vetbuddy');g=select(a,b,'GoFrugal');vm=metrics(v)
        abv=summary(v)
        month_metrics.append([(b-a).days+1,total(v),total(g),None,visits(v),vm[1],sum(r['service_walkins'] for r in v),visits(g),None,None,None,sum(r['extra_anchor'] for r in v),abv['hospital_abv_pet_days'],abv['hospital_abv_customer_days']])
    labels=['Calendar days','Hospital revenue','GoFrugal revenue','Combined revenue','Hospital walk-ins (unique pet-days)','Hospital unique customer-days','PBI-style service quantity (diagnostic)','GoFrugal customer-days','Hospital ABV / unique pet-day','Hospital ABV / customer-day','Combined ADS','Extra PBI quantity (diagnostic)']
    labels.extend(['Unit ABV eligible pet-days','Unit ABV eligible customer-days'])
    for i,label in enumerate(labels):
        row=5+i;values=[label]
        for j,mm in enumerate(month_metrics,2):
            C=col(j)
            formulas={3:f'={C}6+{C}7',8:f'=IF({C}17=0,"",{C}6/{C}17)',9:f'=IF({C}18=0,"",{C}6/{C}18)',10:f'={C}8/{C}5'}
            values.append(formulas.get(i,mm[i]))
        mrows.append(values)
    block(mh,'',mheaders,mrows,{i:'money' for i in range(1,len(months)+1)},{0:43,**{i:23 for i in range(1,len(months)+1)}})
    mh['integer_rows']=[5,9,10,11,12,16,17,18]
    for label,categories in [('Clinical unique pet-days',('Clinical',)),('Vaccination unique pet-days',('Vaccination',)),('Clinical + Vaccination (union)',('Clinical','Vaccination'))]:
        mrows.append([label]+[visits([r for r in select(a,b,'Vetbuddy') if r['walkin_category'] in categories]) for a,b,_ in month_periods])
        mh['integer_rows'].append(4+len(mrows))
    # Hourly views: same hours down rows and periods across columns; all bases explicit.
    def hourly_sheet(name,title,periods):
        desc=f'Vetbuddy only | Billing dates {periods[0][0]:%d %b %Y}–{periods[-1][1]:%d %b %Y}. Each column shows its exact dates and calendar-day denominator. Billing time is not arrival time.'
        s=new(name,title,desc);s['footnote']='Vetbuddy billing time only. Pets are deduplicated per date; each pet-day is assigned to its first positive billed line hour. ABV uses the first eligible billed line after removing approved zero-value tracking items.'
        hs=['Billing hour']+[f'{label}\n{a:%d %b}–{b:%d %b %Y}\n{(b-a).days+1} calendar days' for a,b,label in periods];cache=[]
        for a,b,_ in periods:
            vv=select(a,b,'Vetbuddy');rr=[]
            for hour in range(24):
                lines=[r for r in vv if r['hour']==hour];cnt=sum(a<=d<=b and int(t[:2])==hour for key,t in first.items() for d in [key[-1]])
                abv_count=sum(a<=key[-1]<=b and int(t[:2])==hour for key,t in first_abv.items())
                rr.append((total(lines),cnt,abv_count))
            cache.append(rr)
        revenue_block=None;count_block=None
        for which,title in [(0,'Revenue — SUM in each billing hour (rupees)'),(1,'Walk-ins — unique pets, first bill per pet-day'),(4,'Unit ABV eligible pet-days by first eligible billing hour'),(2,'ABV — hourly revenue / eligible pet-days'),(3,'Unique first-billed pet-days — mean per day')]:
            rows=[]
            for h in range(24):
                vals=[f'{h:02d}:00–{h:02d}:59']
                for j,(a,b,_) in enumerate(periods):
                    if which==0:v=cache[j][h][0]
                    elif which==1:v=cache[j][h][1]
                    elif which==4:v=cache[j][h][2]
                    elif which==2:
                        C=col(j+2);v=f'=IF({C}{count_block["start"]+1+h}=0,"",{C}{revenue_block["start"]+1+h}/{C}{count_block["start"]+1+h})'
                    else:v=cache[j][h][1]/((b-a).days+1)
                    vals.append(v)
                rows.append(vals)
            bb=block(s,title,hs,rows,{i:'integer' if which in (1,4) else 'decimal' if which==3 else 'money' for i in range(1,len(periods)+1)},{0:22,**{i:24 for i in range(1,len(periods)+1)}})
            totalrow=['All hours']
            for j in range(2,len(periods)+2):
                C=col(j)
                if which==2:val=f'=IF({C}{count_block["start"]+25}=0,"",{C}{revenue_block["start"]+25}/{C}{count_block["start"]+25})'
                else:val=f'=SUM({C}{bb["start"]+1}:{C}{bb["start"]+24})'
                totalrow.append(val)
            bb['rows'].append(totalrow)
            if which==0:revenue_block=bb
            if which==4:count_block=bb
        return s
    hourly_sheet('Hourly MTD',f'Hourly {period_label} — exact comparison periods',[(ps,pe,ps.strftime('%b %Y')+' '+period_label),(cs,ce,cs.strftime('%b %Y')+' '+period_label)])
    hourly_sheet('Hourly history','Hourly history — months side by side',month_periods)
    dh=new('Doctor history','Monthly doctor and staff comparison',f'Common coverage {start:%d %b %Y}–{end:%d %b %Y}. Line attribution only; counts can overlap across people. Months are columns.')
    who=sorted({(r['role'],r['doctor']) for r in select(start,end,'Vetbuddy')});drows=[]
    for role,person in who:
        for metric in ('Revenue','Unique pet-days','Clinical-trigger pet-days','ABV / pet-day'):
            vals=[role,person,metric];row=5+len(drows)
            for j,(a,b,_) in enumerate(month_periods,4):
                rs=[r for r in select(a,b,'Vetbuddy') if r['role']==role and r['doctor']==person]
                val=total(rs) if metric=='Revenue' else visits(rs) if metric=='Unique pet-days' else visits([r for r in rs if r['clinical_anchor']])
                if metric=='ABV / pet-day':val=f'=IF({col(j)}{row-2}=0,"",{col(j)}{row-3}/{col(j)}{row-2})'
                vals.append(val)
            drows.append(vals)
    block(dh,'',['Role','Attributed person','Metric']+months,drows,{i:'money' for i in range(3,len(months)+3)},{0:16,1:38,2:23,**{i:22 for i in range(3,len(months)+3)}})
    dh['metric_rows']=True
    # Independent PowerBI snapshots, checked only over identical report periods.
    recon=[];ref_total={}
    for rr in reference:
        a=date.fromisoformat(rr['Period start']);b=date.fromisoformat(rr['Period end'])
        if a<start or b>end or rr['PowerBI category']!='ALL':continue
        ref_total[(a,rr['Metric'])]=rr
    for a,b,label in month_periods:
        refs=[ref_total.get((a,k)) for k in ('Revenue','Walk-ins','ABV')]
        if not all(refs) or any(date.fromisoformat(x['Period end'])!=b for x in refs):continue
        vr=select(a,b,'Vetbuddy');net=total(vr);walk=sum(r['service_walkins'] for r in vr);extra=sum(r['extra_anchor'] for r in vr);row=5+len(recon)
        recon.append([label,a.isoformat(),b.isoformat(),net,float(refs[0]['Value']),f'=E{row}-D{row}',walk,float(refs[1]['Value']),f'=H{row}-G{row}',extra,f'=IF(G{row}=0,"",D{row}/G{row})',float(refs[2]['Value']),f'=L{row}-K{row}',refs[0]['Source file']+' row '+refs[0]['Source row']])
    rec=table('PowerBI reconciliation','PowerBI comparison — legacy quantities, not pet walk-ins',['Period','From','Through','Vetbuddy net revenue','PowerBI revenue','PBI minus source revenue','Source legacy service quantity','PowerBI legacy service count','PBI minus source count','Extra source anchors','Source revenue / PBI-style quantity','PowerBI ABV','PBI minus source ABV','Reference'],recon,{3:'money',4:'money',5:'money',6:'integer',7:'integer',8:'integer',9:'integer',10:'money',11:'money',12:'money'},{0:18,1:18,2:18,**{i:25 for i in range(3,13)},13:45},'PowerBI filter: Updated Clinic is Madurai. November cutoff is inferred as 10-Nov-2026 because its revenue equals the supplied source through that date. Compare only matching complete periods; no estimates or Growth% used.')
    rh=['Metric']+[r[0] for r in recon];rr=[]
    for label,index in [('From',1),('Through',2),('Vetbuddy net revenue',3),('PowerBI revenue',4),('PBI minus source revenue',5),('Source legacy service quantity',6),('PowerBI legacy service count',7),('PBI minus source count',8),('Extra source anchors',9),('Source revenue / PBI-style quantity',10),('PowerBI ABV',11),('PBI minus source ABV',12),('Reference',13)]:
        values=[label]
        for j,x in enumerate(recon,2):
            C=col(j);formulas={5:f'=ROUND({C}8-{C}7,2)',8:f'={C}11-{C}10',10:f'=IF({C}10=0,"",{C}7/{C}10)',12:f'=ROUND({C}15-{C}14,2)'}
            values.append(formulas.get(index,x[index]))
        rr.append(values)
    rec['blocks'][0].update(headers=rh,rows=rr,formats={i:'money' for i in range(1,len(rh))},widths={0:36,**{i:24 for i in range(1,len(rh))}})
    rec['integer_rows']=[10,11,12,13]
    findings=[['Confirmed','PowerBI counts are service quantities','PowerBI totals include selected service quantities; they are not distinct customers. Clinical triggers: Consultation, Emergency Consultation (Night Consultation in historical data), Review and Vaccination.'],['Confirmed','Mapping differs','Presentation uses the requested raw Plan Category mapping. PowerBI uses service master groups: Services, Surgery, Diagnostics, Laboratory etc. These category totals need a mapping bridge.'],['Review','May revenue +495 in PowerBI','Five 30-May grooming lines are 99 each with matching Net Return. Source net is lower by 495; PowerBI item totals remain higher for those services.'],['Review','September revenue +625 in PowerBI','26-Sep CBC line has Net Sales 625 and Net Return 625. PowerBI CBC total is higher by 625. Not all returns differ this way; investigate refresh/measure logic.'],['Review','November missing bathing count','Itching Relief Bath Camp has service quantity 7 and revenue 2093. These are not seven additional unique pets; pet-day counts deduplicate it with every other service.'],['Review','November blank category 8219','PowerBI blank category = Doxycycline 6126 + Itching Relief Bath Camp 2093. Raw Plan Category assigns the first to Clinical and the second to Saloon.'],['Scope','Reference cutoff','PowerBI file has month labels and clinic filter, but no explicit export cutoff. November comparison assumes 1–10 November from exact revenue agreement.'],['Method','Pet walk-in definition','Main and category walk-ins count all positive billed pets, including camp/free, review and add-on-only visits, before Client ID + pet name + date deduplication. Source PowerBI service quantities remain diagnostic only and are not used as walk-in or ABV denominators.']]
    table('PowerBI findings','PowerBI reconciliation — findings and interpretation',['Status','Finding','Evidence / consequence'],findings,{}, {0:16,1:42,2:115},'Read with PowerBI reconciliation and Visit workings. Findings concern the supplied May–November 2026 reference exports.')
    # Return source rows provide concrete investigation points, not a claim about DAX internals.
    return_rows=[[r['date'].isoformat(),r['row'],r['bill'],r['name'],r['qty'],r['sales'],r['returns'],r['revenue']] for r in select(start,end,'Vetbuddy') if r['returns']]
    table('Return review','Returned source lines — check against PowerBI drill-through',['Date','Source row','Invoice','Service','Quantity','Net Sales','Net Return','Net revenue'],return_rows,{5:'money',6:'money',7:'money'},{0:18,1:16,2:20,3:60,4:16,5:20,6:20,7:20})
    # Explicit count-rule evidence for each service in the compared MTD windows.
    vrows=[]
    for a,b in [(ps,pe),(cs,ce)]:
        for key in sorted({(r['category'],r['pbi_plan'],r['pbi_sub'],r['name'],r['count_rule']) for r in select(a,b,'Vetbuddy')}):
            rr=[r for r in select(a,b,'Vetbuddy') if (r['category'],r['pbi_plan'],r['pbi_sub'],r['name'],r['count_rule'])==key]
            vrows.append([f'{a:%d %b}–{b:%d %b %Y}']+list(key[:4])+[sum(r['qty'] for r in rr),sum(r['service_walkins'] for r in rr),visits(rr),int(any(r['appointment_eligible'] for r in rr)),rr[0]['eligibility_reason']])
    table('Visit workings','Billed services and unique pet counts',['Period','Presentation category','PowerBI service group','PowerBI subcategory','Service','Source quantity','Legacy PBI quantity','Unique billed pet-days','Positive billed line (1/0)','Eligibility reason'],vrows,{5:'quantity',6:'integer',7:'integer',8:'integer'},{0:28,1:25,2:28,3:28,4:60,5:20,6:24,7:26,8:22,9:74},note+' All positive billed services count before Client ID + pet name + date deduplication. Revenue categories remain unchanged. PowerBI service mappings do not gate walk-ins.')
    detail=[[r['source'],r['row'],r['date'].isoformat(),r['time'],r['bill'],r['client'],r.get('patient_id',''),r['name'],r['raw_category'],r['category'],r['subcategory'],r['doctor'],r['role'],r['qty'],r['sales'],r['returns'],r['revenue'],r['service_walkins'],r['clinical_anchor'],r['count_rule']] for r in (select(start,end) if mode=='history' else prior+current)]
    table('Source detail','Normalised transaction detail',['Source','Source row','Billing date','Billing time','Invoice','Customer ID','Patient ID','Item / service','Raw Plan Category','Presentation category','Source subcategory','Attributed person','Role','Quantity','Pre-GST sales','Net returns','Net revenue','PBI-style service quantity','Clinical trigger quantity','Legacy service count rule'],detail,{13:'quantity',14:'money',15:'money',16:'money',17:'integer',18:'integer'},{7:55,8:28,9:25,10:28,11:40,19:75},note+' The detail includes both comparison periods.' if mode!='history' else note+' Detail covers the full common export period.')
    for row,r in zip(detail,select(start,end) if mode=='history' else prior+current):row.extend([int(r['appointment_eligible']),r['eligibility_reason'],r['walkin_category']])
    sheets[-1]['blocks'][0]['headers'].extend(['Appointment eligible (1/0)','Eligibility reason','Walk-in category'])
    sheets[-1]['blocks'][0]['widths'].update({20:24,21:75,22:25})
    vow_sheet = new('GoFrugal VOW', 'Madurai GoFrugal sales excluded from Unit results',
                    'A PO No containing VOW classifies the whole bill as Vet on Wheels. The 2 November legacy adjustment appears in Checks and definitions.')
    vow_periods = [(ps, pe), (cs, ce)]
    vow_summary = []
    for period_start, period_end in vow_periods:
        bills = [row for row in retail_vow if period_start <= row['date'] <= period_end]
        vow_summary.append([period_start, period_end, len(bills), total(bills)])
    block(vow_sheet, '', ['From', 'Through', 'Tagged bills', 'Excluded sales before GST'], vow_summary,
          {2:'integer', 3:'money'}, {0:18, 1:18, 2:20, 3:28, 4:28, 5:42})
    vow_detail = [[row['date'], row['bill'], ', '.join(row['po_numbers']), row['qty'], row['revenue'],
                   ', '.join(str(number) for number in row['source_rows'])] for row in retail_vow
                  if any(period_start <= row['date'] <= period_end for period_start, period_end in vow_periods)]
    detail_block = block(vow_sheet, 'Excluded GoFrugal bills',
                         ['Date', 'Bill No', 'PO No', 'Net quantity', 'Sales before GST', 'Source CSV rows'],
                         vow_detail, {3:'quantity', 4:'money'})
    detail_block['text_columns'] = {2, 3}
    delta=total(current)-total(prior);ins=[['Revenue',f'Combined revenue changed by {delta:,.2f}; see category and quantity breakups.'],['Counting change',f'Hospital walk-ins: {pwalk:,.0f} to {cwalk:,.0f} unique pet-days. Owner/customer-days: {pmet[1]} to {cmet[1]}. No category sums or service quantities enter the hospital pet count.'],['PowerBI reconciliation','May +495 and September +625 revenue differences trace to returned source services. PowerBI counts are service quantities; their differences must not be interpreted as extra unique pets.'],['Product action','Product breakup is sorted by quantity change. Attribution to a team member needs a salesperson field or roster; the current GoFrugal export has neither.']]
    if cs<=PRICE_DATE<=ce:ins.append(['Price interpretation','Coimbatore alignment starts 06-Nov-2026; boarding and zero trimming are exceptions. The current period mixes before/after pricing.'])
    last_month=month_before(cs);last_end=cs-timedelta(days=1)
    if start<=last_month:
        mid=[d for d in days(last_month,last_end) if d.weekday() in (1,2,3)];weekend=[d for d in days(last_month,last_end) if d.weekday() in (5,6)]
        mm=sum(dvalue[d][2] for d in mid)/len(mid);wm=sum(dvalue[d][2] for d in weekend)/len(weekend)
        ins.append(['Midweek hypothesis',f'{last_month:%b %Y}: Tue–Thu unique hospital pet-days/day {mm:.2f}; Sat–Sun {wm:.2f}. Counts each pet once per date across all categories.'])
    nc=sum(cs<=d<=ce for key in first for d in [key[-1]]);ev=sum(cs<=d<=ce and 17<=int(t[:2])<22 for key,t in first.items() for d in [key[-1]])
    if nc:ins.append(['Evening hypothesis',f'{ev} of {nc} current first-billed pet-days ({ev/nc:.1%}) are in 17:00–21:59. Billing is a proxy; no Chennai comparison is inferred.'])
    table('Insights','Evidence and actions',['Topic','Observation'],ins,widths={0:30,1:115},subtitle=note+' Observations are regenerated on each run.')
    checks=[['INFO','Period',note],['INFO','Category mapping','Treatment -> Clinical; Spa and Saloon -> Saloon; BOARDING -> Boarding; Vaccination -> Vaccination; Diagnostics and Laboratory -> Diagnostic. Tax suffix removed first.'],['INFO','Counting','Main walk-ins count all positive billed pets once per Client ID + normalized pet name + date across all Plan Categories. Category, doctor and item walk-ins are deduplicated within each group. Service quantities are separate PowerBI diagnostics.'],['INFO','Clinical add-ons','Revenue uses raw Plan Category. Walk-in category uses the original Plan Category mapping. Pre-check and add-on-only pets count once per day, including camp/free services. One Time Pet Registration counts toward overall walk-ins and is excluded from Clinical. Clinical + Vaccination is a deduplicated union.'],['INFO','Reference scope','PowerBI source snapshots are historical checks, not additional daily inputs. November cutoff is inferred, not stated in the exports.'],['INFO','Hourly','Every hourly block states SUM, ABV ratio or daily average, and the exact period/calendar-day denominator.'],['INFO','Source files',' | '.join(source_files)],['INFO','Raw detail','Snapshot groupings and distinct counts are computed by Python; regenerate after editing inputs or masters. Ratios and deltas are Excel formulas.']]
    for label,actual,expected in [('Previous category revenue',sum(r[2] for r in cat['blocks'][0]['rows']),total(prior)),('Current category revenue',sum(r[3] for r in cat['blocks'][0]['rows']),total(current))]:
        if abs(actual-expected)>.005:raise ValueError(label+' failed to reconcile')
        checks.append(['PASS',label,'Difference '+format(actual-expected,'.2f')])
    checks.append(['INFO','Unit ABV eligibility','Approved zero-value tracking lines are removed before pet-day or customer-day deduplication. Revenue and headline walk-ins use their existing definitions.'])
    def other_zero_items(rows):
        return Counter(r['name'] for r in rows if r['appointment_eligible']
                       and is_zero_value_line(r) and not is_unit_abv_tracking_line(r))

    previous_zero, current_zero = other_zero_items(pv), other_zero_items(cv)
    for item in sorted(previous_zero.keys() | current_zero.keys(),
                       key=lambda item: (-current_zero[item], -previous_zero[item], item)):
        checks.append(['REVIEW', 'Zero-value Vetbuddy item / '+item,
                       f'{previous_zero[item]} previous period lines and {current_zero[item]} current period lines. Retained in the ABV calculation pending review.'])
    checks += [[f[0],f[1]+' / '+str(f[2]),f[3]] for f in flags]
    table('Checks and definitions','Checks, coverage and definitions',['Status','Check','Detail'],checks,widths={0:15,1:48,2:120},subtitle=f'Common source coverage: {start:%d %b %Y}–{end:%d %b %Y}. Requested cutoff: {asof:%d %b %Y}.')
    petrows=[]
    buckets=defaultdict(list)
    for r in select(start,end,'Vetbuddy'):
        if r['visit']:buckets[pet_day(r)].append(r)
    for key,rr in sorted(buckets.items(),key=lambda kv:(kv[0][-1],str(kv[0][1]))):
        eligible=[r for r in rr if r['appointment_eligible']]
        firsttime=min((r['time'] for r in eligible),default='')
        petrows.append([rr[0]['date'].isoformat(),rr[0]['patient_id'],rr[0]['patient'],rr[0]['client'],firsttime,', '.join(sorted({r['category'] for r in rr})),len({r['bill'] for r in rr}),len(rr),total(rr),int(bool(eligible)),', '.join(str(r['row']) for r in rr),', '.join(sorted({r['walkin_category'] for r in eligible})),'' if eligible else '; '.join(sorted({r['eligibility_reason'] for r in rr}))])
    table('Pet day workings','Pet-day walk-in ledger',['Date','Pet ID','Pet name','Customer ID','First billed time','Billed categories','Invoices','Source lines','Net billed revenue','Walk-in count (1/0)','Source rows','Billed walk-in categories','Exclusion reason'],petrows,{6:'integer',7:'integer',8:'money',9:'integer'},{0:18,1:18,2:24,3:20,4:22,5:52,6:16,7:16,8:23,9:22,10:65,11:48,12:75},f'Full coverage {start:%d %b %Y}–{end:%d %b %Y}. Sum Walk-in count, not row count. All positive billed pet-days have flag 1, including add-on/pre-check-only visits.')
    combined=[]
    for d in days(start,end):
        vr=select(d,d,'Vetbuddy');cl=visits([r for r in vr if r['walkin_category']=='Clinical']);va=visits([r for r in vr if r['walkin_category']=='Vaccination']);union=visits([r for r in vr if r['walkin_category'] in ('Clinical','Vaccination')]);row=5+len(combined)
        combined.append([d.isoformat(),d.strftime('%A'),cl,va,f'=C{row}+D{row}-F{row}',union,visits(vr),len({pet_day(r) for r in vr if r['visit']}),f'=H{row}-G{row}'])
    table('Clinical and vaccination','Daily Clinical and Vaccination walk-ins',['Date','Weekday','Clinical unique pets','Vaccination unique pets','Pets in both','Clinical + Vaccination union','Hospital unique pets','All billed pets','Uncounted billed pets (check)'],combined,{i:'integer' for i in range(2,9)},{0:18,1:18,**{i:26 for i in range(2,9)}},f'{start:%d %b %Y}–{end:%d %b %Y}. Clinical and Vaccination remain separate. Combined count is a pet/date union; Pets in both explains overlap. Revenue uses original Plan Category mapping.')
    freeze={'Categories':2,'Doctors':1,'Staff and unassigned':2,'Daily comparison':4,'Same weekdays':2,'Product breakup':4,'Service breakup':3,'Doctor history':3,'Source detail':3,'Visit workings':2,'Pet day workings':3,'Return review':3,'Clinical and vaccination':2,'PowerBI findings':2,'Checks and definitions':2}
    for sh in sheets:
        sh['freeze_cols']=freeze.get(sh['name'],1)
    # All multi-block comparison sheets share their first header row; Excel has
    # one fixed pane boundary, not independent sticky headers for each block.
    order=['Dashboard','Insights','Categories','Clinical and vaccination','PowerBI reconciliation','PowerBI findings','Return review','Pet day workings','Visit workings','Doctors','Staff and unassigned','Daily comparison','Weekly comparison','Same weekdays','Weekday pattern','Hourly MTD','Product breakup','Service breakup','Monthly history','Hourly history','Doctor history','Source detail','GoFrugal VOW','Checks and definitions']
    if mode=='history':order=['Monthly history','Weekly comparison','Hourly history','Doctor history']+[x for x in order if x not in ('Monthly history','Weekly comparison','Hourly history','Doctor history')]
    sheets.sort(key=lambda s:order.index(s['name']))
    return dict(sheets=sheets,asof=asof.isoformat(),mode=mode,controls=dict(previous_revenue=total(prior),current_revenue=total(current),hospital_previous_visits=pwalk,hospital_current_visits=cwalk,previous_customers=pmet[1],current_customers=cmet[1]),flags=flags)


FORMATS={'money':MONEY,'integer':INTEGER,'percent':PERCENT,'decimal':'0.00;[Black](0.00);"–"','quantity':'#,##0.##;(#,##0.##);"–"'}


def write_excel(spec,target):
    """Portable Excel writer used on the user's Mac; Excel recalculates ratios."""
    from openpyxl import Workbook
    from openpyxl.styles import Font,PatternFill,Alignment
    from openpyxl.chart import BarChart,LineChart,Reference
    wb=Workbook();wb.remove(wb.active)
    for t in spec['sheets']:
        s=wb.create_sheet(t['name']);s.sheet_view.showGridLines=False
        s['A1']=t['title'];s['A1'].font=Font(name='Arial',size=15,bold=True,color='17324D')
        s['A2']=t['subtitle'];s['A2'].font=Font(name='Arial',size=10,color='555555')
        for j,w in t['blocks'][0]['widths'].items():s.column_dimensions[col(int(j)+1)].width=w
        for j in range(len(t['blocks'][0]['headers'])):
            if j not in t['blocks'][0]['widths']:s.column_dimensions[col(j+1)].width=24
        for bb in t['blocks']:
            start=bb['start']
            if bb['title']:
                c=s.cell(start-1,1,bb['title']);c.font=Font(name='Arial',size=11,bold=True,color='17324D')
            for j,h in enumerate(bb['headers'],1):
                c=s.cell(start,j,h);c.font=Font(name='Arial',size=10,bold=True,color='FFFFFF');c.fill=PatternFill('solid',fgColor='17324D');c.alignment=Alignment(wrap_text=True,vertical='center')
            s.row_dimensions[start].height=60 if t['name'].startswith('Hourly') else 46 if t['name']=='Weekly comparison' else 36
            for i,row in enumerate(bb['rows'],start+1):
                for j,v in enumerate(row,1):
                    source_text = j in bb.get('text_columns', ())
                    if not source_text and isinstance(v,str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}',v):v=date.fromisoformat(v)
                    c=s.cell(i,j,v);c.font=Font(name='Arial',size=10)
                    if source_text:c.data_type='s'
                    kind=bb['formats'].get(j-1)
                    if kind:c.number_format=FORMATS[kind]
                    if isinstance(v,date):c.number_format='dd-mmm-yyyy'
                s.row_dimensions[i].height=23
                if t['name'] in ('Insights','Checks and definitions','PowerBI findings'):
                    for c in s[i]:c.alignment=Alignment(wrap_text=True,vertical='top')
                    s.row_dimensions[i].height=52
                if len(bb['headers'])==8 and bb['headers'][0]=='Date':
                    s.cell(i,4).alignment=Alignment(wrap_text=True,vertical='top');s.row_dimensions[i].height=44
            if len(t['blocks'])==1:
                s.auto_filter.ref=f'A{start}:{col(len(bb["headers"]))}{max(start+1,start+len(bb["rows"]))}'
        for i in t.get('integer_rows',[]):
            for row in s.iter_rows(min_row=i,max_row=i,min_col=2,max_col=4 if t['name']=='Dashboard' else len(t['blocks'][0]['headers'])):
                for c in row:c.number_format=INTEGER
        if t.get('metric_rows'):
            for i,row in enumerate(t['blocks'][0]['rows'],5):
                if row[2] in ('Unique pet-days','Clinical-trigger pet-days'):
                    for c in s[i][3:]:c.number_format=INTEGER
        if t['name'].startswith('Hourly'):
            s.merge_cells(start_row=2,start_column=1,end_row=2,end_column=len(t['blocks'][0]['headers']));s['A2'].alignment=Alignment(wrap_text=True,vertical='top');s.row_dimensions[2].height=42
        if t['name']=='PowerBI reconciliation':
            for c in s[17]:c.alignment=Alignment(wrap_text=True,vertical='top')
            s.row_dimensions[17].height=45
        if t.get('footnote'):
            end=t['blocks'][-1]['start']+len(t['blocks'][-1]['rows'])+2;s.cell(end,1,t['footnote'])
        s.freeze_panes=col(t.get('freeze_cols',1)+1)+str(t['blocks'][0]['start']+1)
        if t['name']=='Dashboard':
            ch=BarChart();ch.title='Combined revenue';ch.add_data(Reference(s,min_col=2,max_col=3,min_row=5,max_row=5),from_rows=True);ch.set_categories(Reference(s,min_col=2,max_col=3,min_row=4,max_row=4));ch.height=8;ch.width=17;s.add_chart(ch,'G4')
        if t['name']=='Monthly history':
            k=len(t['blocks'][0]['headers']);ch=LineChart();ch.title='Monthly combined revenue';ch.add_data(Reference(s,min_col=2,max_col=k,min_row=8,max_row=8),from_rows=True);ch.set_categories(Reference(s,min_col=2,max_col=k,min_row=4,max_row=4));ch.height=8;ch.width=18;s.add_chart(ch,'J4')
    wb.calculation.fullCalcOnLoad=True;wb.calculation.forceFullCalc=True;wb.calculation.calcMode='auto';wb.save(target)
