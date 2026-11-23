#!/usr/bin/env python3
"""Madurai sales analysis. Python 3.9+. Local files only."""
import calendar
import csv
import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

MONEY = '#,##0.00;(#,##0.00);"–"'
INTEGER = '#,##0;(#,##0);"–"'
PERCENT = '0.0%;(0.0%);"–"'
CLINIC = 'Sanchu Animal Hospital - Madurai (Division of CKR Retail Pvt Ltd)'
PRICE_DATE = date(2026, 11, 6)
WALKINS_RULE_VERSION = "pet-day-all-plan-categories-2026-11-17"


def text(v):
    if v is None:return ''
    if isinstance(v, float) and v.is_integer():return str(int(v))
    return str(v).strip()


def amount(v):
    if v in (None, ''):return 0.0
    try:d=Decimal(str(v).replace(',', '').strip())
    except InvalidOperation:raise ValueError('Invalid numeric source value: '+str(v))
    if not d.is_finite():raise ValueError('Non-finite source value')
    return float(d)


def total(rows):
    return float(sum((Decimal(str(r['revenue'])) for r in rows), Decimal(0)))


def days(a,b):
    return [a+timedelta(days=i) for i in range((b-a).days+1)]


def month_before(d):
    return (d.replace(day=1)-timedelta(days=1)).replace(day=1)


def previous_range(end):
    start=month_before(end)
    # Compare an equal number of calendar days when the prior month is shorter.
    n=min(end.day,calendar.monthrange(start.year,start.month)[1])
    return start,start.replace(day=n),end.replace(day=1),end.replace(day=n)


def excel_rows(path):
    if path.suffix.lower()=='.xls':
        import xlrd
        wb=xlrd.open_workbook(str(path),on_demand=True)
        if len(wb.sheet_names())!=1:raise ValueError('Vetbuddy input must have one report sheet.')
        s=wb.sheet_by_index(0);rows=[]
        for i in range(s.nrows):
            row=[]
            for j in range(s.ncols):
                c=s.cell(i,j)
                row.append(xlrd.xldate_as_datetime(c.value,wb.datemode) if c.ctype==xlrd.XL_CELL_DATE else c.value)
            rows.append(row)
        wb.release_resources();return rows
    from openpyxl import load_workbook
    wb=load_workbook(path,read_only=True,data_only=True)
    try:
        if len(wb.sheetnames)!=1:raise ValueError('Vetbuddy input must have one report sheet.')
        return [list(r) for r in wb.worksheets[0].iter_rows(values_only=True)]
    finally:wb.close()


def period_vb(rows):
    s=' '.join(text(v) for r in rows[:5] for v in r)
    m=re.search(r'From\s+([A-Za-z]+\s+\d{1,2},\s*\d{4})\s+To\s+([A-Za-z]+\s+\d{1,2},\s*\d{4})',s)
    if not m:raise ValueError('Vetbuddy report From/To dates not found.')
    if CLINIC.casefold() not in s.casefold():raise ValueError('Vetbuddy report heading is not the Madurai billed unit.')
    return tuple(datetime.strptime(x,'%b %d, %Y').date() for x in m.groups())


def read_master(path):
    result={}
    with path.open(encoding='utf-8-sig',newline='') as f:
        rd=csv.DictReader(f)
        if not {'Item Code','Generic','KOM','Generic Category'}.issubset(rd.fieldnames or []):raise ValueError('Item master schema changed.')
        for r in rd:
            k=text(r['Item Code']);v=(text(r['Generic']),text(r['KOM']),text(r['Generic Category']))
            if k in result and result[k]!=v:raise ValueError('Conflicting item master code: '+k)
            result[k]=v
    return result


def roles_file(path):
    if not path.exists():return {}
    with path.open(encoding='utf-8-sig',newline='') as f:
        return {text(r['Source name']):(text(r['Display name']),text(r['Role'])) for r in csv.DictReader(f)}


def service_group(cat,sub):
    key=re.sub(r'\s+\d+(?:\.\d+)?%','',text(cat)).strip().casefold()
    return {'treatment':'Clinical','spa and saloon':'Saloon','boarding':'Boarding',
            'vaccination':'Vaccination','diagnostics':'Diagnostic','laboratory':'Diagnostic'}.get(key,'Other / '+(text(cat) or 'Unmapped'))


def report_date(value,context='Report date'):
    if isinstance(value,datetime):return value.date()
    if isinstance(value,date):return value
    raw=text(value)
    try:return datetime.fromisoformat(raw.replace('Z','+00:00')).date()
    except ValueError:pass
    for fmt in ('%d-%m-%Y','%d/%m/%Y','%d-%m-%Y %H:%M:%S','%d/%m/%Y %H:%M:%S'):
        try:return datetime.strptime(raw,fmt).date()
        except ValueError:pass
    raise ValueError(context+': unsupported or invalid date '+repr(raw)+'. Expected YYYY-MM-DD or DD-MM-YYYY (DD/MM/YYYY is also accepted).')


def parse(vb,gf,master,roles):
    flags=[];vrows=excel_rows(vb);va,vb_end=period_vb(vrows)
    hi=next((i for i,r in enumerate(vrows[:15]) if 'Sr No.' in r and 'Invoice #' in r),None)
    if hi is None:raise ValueError('Vetbuddy headers not found.')
    headers=[text(v) for v in vrows[hi]]
    required={'Date','Client ID','Invoice #','Services and Goods','Net Sales','Net Return','Qty','Doctor','Plan Category','Plan SubCategory','Patient'}
    if not required.issubset(headers):raise ValueError('Missing Vetbuddy fields: '+str(sorted(required-set(headers))))
    records=[];seen_ids=set();missing_clients=0
    for n,row in enumerate(vrows[hi+1:],hi+2):
        r=dict(zip(headers,row));sr=r.get('Sr No.')
        if not isinstance(sr,(int,float)) or sr<=0:continue
        if sr in seen_ids:raise ValueError('Duplicate Vetbuddy source serial '+str(sr))
        seen_ids.add(sr)
        dt=r['Date']
        if not isinstance(dt,datetime):
            try:dt=datetime.fromisoformat(text(dt))
            except ValueError:raise ValueError('Invalid Vetbuddy date at row '+str(n))
        if not va<=dt.date()<=vb_end:raise ValueError('Vetbuddy transaction outside report coverage.')
        bill=text(r['Invoice #']);raw_client=text(r['Client ID']);client=raw_client
        parts=re.fullmatch(r'(\d+)\s*\((\d+)\)',raw_client)
        patient_id=parts.group(2) if parts else ''
        if parts:client=parts.group(1)
        if not bill:raise ValueError('Missing Vetbuddy invoice at row '+str(n))
        if not client:client='UNKNOWN-INVOICE:'+bill;missing_clients+=1
        source_name=text(r['Doctor']);display,role=roles.get(source_name,(source_name or 'Unassigned','Doctor' if re.match(r'^Dr\.?\s',source_name,re.I) else 'Staff' if source_name else 'Unassigned'))
        if role not in ('Doctor','Staff','Unassigned'):raise ValueError('Invalid role in doctor master: '+role)
        clinic=text(r.get('Performed/Carted Clinic'))
        if clinic and clinic!=CLINIC:flags.append(['INFO','Performed clinic differs',str(n),'Retained under Madurai billed unit: '+clinic])
        records.append(dict(source='Vetbuddy',date=dt.date(),time=dt.strftime('%H:%M:%S'),hour=dt.hour,
            client=client,bill=bill,patient=text(r['Patient']),patient_id=patient_id,raw_client=raw_client,item=text(r.get('SKU')),name=text(r['Services and Goods']),
            category=service_group(r['Plan Category'],r['Plan SubCategory']),subcategory=text(r['Plan SubCategory']) or 'Unspecified',
            broad=text(r['Plan Category']),doctor=display,role=role,qty=amount(r['Qty']),revenue=amount(r['Net Sales'])-amount(r['Net Return']),
            sales=amount(r['Net Sales']),returns=amount(r['Net Return']),discount=amount(r.get('Discount')),row=n,
            visit=amount(r['Qty'])>0,raw_category=text(r['Plan Category']),raw_doctor=source_name))
    if missing_clients:flags.append(['REVIEW','Missing hospital customer IDs',str(missing_clients),'Invoice used as provisional customer key; check walk-ins.'])
    with gf.open(encoding='utf-8-sig',newline='') as f:grows=list(csv.reader(f))
    gh=next((i for i,r in enumerate(grows[:15]) if {'Outlet Name','Bill No','ItemCode'}.issubset(r)),None)
    if gh is None:raise ValueError('GoFrugal 3123 headers not found.')
    date_pattern=r'(\d{4}-\d{2}-\d{2}|\d{2}[-/]\d{2}[-/]\d{4})'
    cover=' '.join(' '.join(r) for r in grows[:gh]);match=re.search(r'from\s+'+date_pattern+r'\s+(?:to\s+)?'+date_pattern,cover,re.I)
    if not match:raise ValueError('GoFrugal report From/To dates not found.')
    ga,gb=(report_date(x,'GoFrugal report coverage') for x in match.groups())
    head=grows[gh];req={'Customer Code','Bill Dt.','Item Name','Item Amt BeforeGST','Sold Qty'}
    if not req.issubset(head):raise ValueError('GoFrugal input is not the expected 3123 format.')
    unknown=Counter();gf_count=0
    for n,row in enumerate(grows[gh+1:],gh+2):
        if not row or not text(row[0]):continue # Printed report total, never a transaction.
        if len(row)!=len(head):raise ValueError('Malformed GoFrugal row '+str(n))
        r=dict(zip(head,row))
        if text(r['Outlet Name'])!='Sanchu Madurai':continue
        dt=report_date(r['Bill Dt.'],'GoFrugal Bill Dt. at source row '+str(n))
        if not ga<=dt<=gb:raise ValueError('GoFrugal transaction outside report coverage.')
        k=text(r['ItemCode']);broad,cat,sub=master.get(k,('Unmapped','Unmapped','Unmapped'))
        if k not in master:unknown[k]+=1
        client=text(r['Customer Code']);bill=text(r['Bill No'])
        if not bill:raise ValueError('Missing GoFrugal bill at row '+str(n))
        if not client:client='UNKNOWN-INVOICE:'+bill;flags.append(['REVIEW','Missing retail customer ID',str(n),'Invoice used as provisional customer key.'])
        q=amount(r['Sold Qty']);rev=amount(r['Item Amt BeforeGST'])
        if q<0 and rev>0:flags.append(['REVIEW','Return sign needs review',str(n),'Negative quantity with positive pre-GST amount; source amount retained.'])
        records.append(dict(source='GoFrugal',date=dt,time='',hour=None,client=client,bill=bill,patient='',patient_id='',raw_client=client,item=k,
            name=text(r['Item Name']),category=cat or 'Unmapped',subcategory=sub or 'Unmapped',broad=broad,
            doctor='Not available',role='Not available',qty=q,revenue=rev,sales=rev,returns=0,discount=amount(r.get('Item Disc'))+amount(r.get('Bill Disc'))+amount(r.get('Item Offer Disc')),
            row=n,visit=q>0,raw_category=cat,raw_doctor=''))
        gf_count+=1
    if not gf_count or not seen_ids:raise ValueError('One input contains no Madurai transactions.')
    for k,count in unknown.items():flags.append(['REVIEW','Unmapped item',k,str(count)+' rows retained in Unmapped category. Update master.'])
    records = exclude_vow_invoices(records, flags)
    return records,flags,dict(vb_start=va,vb_end=vb_end,gf_start=ga,gf_end=gb)



VOW_EXCLUSION_START = date(2026, 11, 17)
VOW_SERVICE_KEYS = frozenset({
    'homevisitchargesi', 'homevisitchargesii',
    'homevisitchargesiii', 'homevisitchargesiv',
    'homevisitingcharge', 'consultationvow',
})


def is_vow_service(name):
    # Exact service names after case/spacing/punctuation normalization.
    # Do not exclude unrelated names merely containing "home" or "consultation".
    key = re.sub(r'[^a-z0-9]', '', text(name).casefold())
    return key in VOW_SERVICE_KEYS


def exclude_vow_invoices(records, flags):
    """Remove complete Madurai Vetbuddy invoice-days from VOW launch onward."""
    triggers = {}
    for row in records:
        if (row['source'] == 'Vetbuddy' and row['date'] >= VOW_EXCLUSION_START
                and is_vow_service(row['name'])):
            # Include all pets and clients on the invoice; do not key by pet.
            key = (row['date'], row['bill'])
            if not text(row['bill']):
                raise ValueError('VOW service has no invoice number; cannot safely exclude its invoice.')
            triggers.setdefault(key, set()).add(text(row['name']))
    if not triggers:
        return records
    kept, excluded = [], {key: [] for key in triggers}
    for row in records:
        key = (row['date'], row['bill'])
        if row['source'] == 'Vetbuddy' and key in triggers:
            excluded[key].append(row)
        else:
            kept.append(row)
    for key in sorted(excluded):
        rows = excluded[key]
        removed = total(rows)
        detail = (str(len(rows)) + ' source lines; excluded net pre-GST revenue ' +
                  format(removed, '.2f') + '; trigger: ' + ', '.join(sorted(triggers[key])) +
                  '; source rows: ' + ', '.join(str(row['row']) for row in rows) +
                  '. Complete invoice excluded from hospital revenue, walk-ins and ABV; source file retained.')
        flags.append(['INFO', 'VOW invoice excluded', str(key[0]) + ' / ' + str(key[1]), detail])
    return kept


def metrics(rows):
    visits={(r['client'],r['date']) for r in rows if r['visit']}
    pets={pet_day(r) for r in rows if r['source']=='Vetbuddy' and r['visit']}
    bills={(r['bill'],r['date']) for r in rows if r['visit']}
    return total(rows),len(visits),len(pets),len(bills)


def canonical(v):
    return re.sub(r'\s+',' ',text(v)).casefold()


def enrich(records,path,flags):
    with path.open(encoding='utf-8-sig',newline='') as f:
        master={canonical(r['Service name']):r for r in csv.DictReader(f)}
    unknown=Counter()
    for r in records:
        r['service_walkins']=0.0;r['clinical_anchor']=0.0;r['extra_anchor']=0.0
        r['pbi_plan']='';r['pbi_sub']='';r['count_rule']='Retail: customer-days'
        if r['source']!='Vetbuddy':continue
        entry=master.get(canonical(r['name']))
        if entry:
            r['pbi_plan']=entry['PowerBI plan'] or '(Blank)';r['pbi_sub']=entry['PowerBI subcategory']
            r['service_walkins']=max(0,r['qty'])*int(entry['Count as service walk-in'])
            r['count_rule']='PowerBI service master: '+('count quantity' if r['service_walkins'] else 'add-on / no primary count')
        else:
            sub=canonical(r['subcategory']);name=canonical(r['name']);cat=r['category']
            is_anchor=(cat=='Clinical' and sub in ('consultation','night consultation','review')) or cat=='Vaccination' or (cat=='Saloon' and sub in ('bathing','haircut','free bathing','free haircut') and name!='combo') or (cat=='Boarding' and sub in ('holiday boarding','ip boarding','day care - grooming')) or cat=='Diagnostic'
            r['extra_anchor']=max(0,r['qty']) if is_anchor else 0.0
            r['service_walkins']=r['extra_anchor'];r['pbi_plan']='(Not in reference master)'
            r['count_rule']='Unmapped service: '+('source subcategory anchor fallback' if is_anchor else 'treated as add-on; review mapping')
            unknown[r['name']]+=1
        # Clinical's main visit trigger excludes surgery/procedures/medication add-ons.
        clinical=r['pbi_sub'] in ('Consultation','Night Consultation','Review','Vaccination') or r['pbi_plan']=='Free Review Visit'
        if not entry:clinical=r['category'] in ('Clinical','Vaccination') and r['service_walkins']>0
        if clinical:r['clinical_anchor']=max(0,r['qty'])
    for r in records:
        r['appointment_eligible'],r['eligibility_reason'],r['walkin_category']=appointment_rule(r)
    for name,n in unknown.items():flags.append(['REVIEW','Service absent from PowerBI master',name,str(n)+' source lines; eligibility fallback is shown in Visit workings.'])


def appointment_rule(r):
    """Count every positive billed pet visit, using its source Plan Category."""
    if r['source'] != 'Vetbuddy':
        return False, 'Retail customer-days; no pet walk-in count', ''
    if not r['visit']:
        return False, 'No positive billed quantity', ''
    return True, 'Billed pet-day; camp, review and add-on-only visits included', r['category']


def visits(rows):
    if not rows:return 0
    sources={r['source'] for r in rows}
    if len(sources)>1:raise ValueError('Do not combine hospital and retail walk-in counts.')
    return len({pet_day(r) for r in rows if r['appointment_eligible']}) if 'Vetbuddy' in sources else metrics(rows)[1]


def category_visits(rows):
    return visits(rows)


def pet_day(r):
    """One Client ID + normalized pet name per calendar date; not per invoice."""
    client = canonical(r.get('raw_client') or r.get('client'))
    patient = canonical(r.get('patient'))
    if client and not client.startswith('unknown-invoice:') and patient:
        return ('NAME', client, patient, r['date'])
    raise ValueError('Cannot identify pet at Vetbuddy source row ' + str(r['row']) +
                     '. Client ID and pet name are required for walk-ins.')


def col(n):
    result=''
    while n:n,i=divmod(n-1,26);result=chr(65+i)+result
    return result


def generate(records,flags,coverage,asof,mode,source_files,reference,*,periods=None):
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
    pmet=metrics(pv);cmet=metrics(cv);pwalk=visits(pv);cwalk=visits(cv)
    dashboard=[]
    def add(label,a,b,kind='money'):
        row=5+len(dashboard);dashboard.append([label,a,b,f'=C{row}-B{row}',f'=IF(B{row}=0,"",D{row}/B{row})']);return row
    add('Combined revenue',total(prior),total(current));add('ADS — combined / calendar days',total(prior)/previous_days,total(current)/current_days)
    add('Hospital revenue',pmet[0],cmet[0]);add('Hospital walk-ins (unique pet-days)',pwalk,cwalk)
    add('Hospital ABV / unique pet-day','=IF(B8=0,"",B7/B8)','=IF(C8=0,"",C7/C8)')
    add('Hospital unique customer-days',pmet[1],cmet[1]);add('PBI-style service quantity (diagnostic)',sum(r['service_walkins'] for r in pv),sum(r['service_walkins'] for r in cv));add('Hospital bills',pmet[3],cmet[3])
    add('GoFrugal revenue',total(pg),total(cg));add('GoFrugal customer-days',visits(pg),visits(cg))
    add('GoFrugal ABV / customer-day','=IF(B14=0,"",B13/B14)','=IF(C14=0,"",C13/C14)')
    add('GoFrugal bills',metrics(pg)[3],metrics(cg)[3]);add('Clinical + Vaccination (unique)',visits([r for r in pv if r['walkin_category'] in ('Clinical','Vaccination')]),visits([r for r in cv if r['walkin_category'] in ('Clinical','Vaccination')]))
    add('All billed pet-days (incl. add-ons)',len({pet_day(r) for r in pv if r['visit']}),len({pet_day(r) for r in cv if r['visit']}))
    add('Hospital ABV / unique customer-day','=IF(B10=0,"",B7/B10)','=IF(C10=0,"",C7/C10)')
    add('Clinical walk-ins (unique pets)',visits([r for r in pv if r['walkin_category']=='Clinical']),visits([r for r in cv if r['walkin_category']=='Clinical']))
    add('Vaccination walk-ins (unique pets)',visits([r for r in pv if r['walkin_category']=='Vaccination']),visits([r for r in cv if r['walkin_category']=='Vaccination']))
    ds=table('Dashboard',f'Madurai {period_label} business review',['Metric',f'{ps:%d %b}–{pe:%d %b %Y}',f'{cs:%d %b}–{ce:%d %b %Y}','Change','Change %'],dashboard,{1:'money',2:'money',3:'money',4:'percent'},{0:47,1:23,2:23,3:20,4:15})
    ds['integer_rows']=[8,10,11,12,14,16,17,18,20,21]
    ds['footnote']='Walk-ins count all positive billed pet-days, including camp/free, review and add-on-only visits. Client ID + normalized pet name identifies each pet. Clinical + Vaccination is a union, not a sum. Retail remains customer-days.'
    def comparison(name,keys,title,source=None,role=None,clinical_counts=False):
        rr=[r for r in prior+current if (not source or r['source']==source) and (not role or (r['role']=='Doctor')==role)]
        # role=False is handled explicitly by caller through the staff source list.
        if name=='Staff and unassigned':rr=[r for r in rr if r['role']!='Doctor']
        keys_seen={tuple(r[k] for k in keys) for r in rr};out=[];k=len(keys);v=category_visits if clinical_counts else visits
        if name=='Categories':keys_seen|={('Vetbuddy',r['walkin_category']) for r in rr if r['appointment_eligible']}
        for key in keys_seen:
            a=[r for r in rr if ps<=r['date']<=pe and tuple(r[t] for t in keys)==key];b=[r for r in rr if cs<=r['date']<=ce and tuple(r[t] for t in keys)==key]
            ac=[r for r in rr if ps<=r['date']<=pe and r['source']=='Vetbuddy' and r['walkin_category']==key[1]] if name=='Categories' and key[0]=='Vetbuddy' else a
            bc=[r for r in rr if cs<=r['date']<=ce and r['source']=='Vetbuddy' and r['walkin_category']==key[1]] if name=='Categories' and key[0]=='Vetbuddy' else b
            out.append((key,total(a),total(b),v(ac),v(bc)))
        out.sort(key=lambda x:x[2]-x[1]);rows=[]
        for key,a,b,av,bv in out:
            row=5+len(rows);A=lambda j:col(j+1)
            rows.append(list(key)+[a,b,f'={A(k+1)}{row}-{A(k)}{row}',f'=IF({A(k)}{row}=0,"",{A(k+2)}{row}/{A(k)}{row})',av,bv,f'=IF({A(k+4)}{row}=0,"",{A(k)}{row}/{A(k+4)}{row})',f'=IF({A(k+5)}{row}=0,"",{A(k+1)}{row}/{A(k+5)}{row})'])
        labels={'source':'Source','category':'Category','doctor':'Attributed person','role':'Role'}
        return table(name,title,[labels.get(x,x) for x in keys]+['Previous revenue','Current revenue','Change','Change %','Previous walk-ins','Current walk-ins','Previous ABV','Current ABV'],rows,{**{i:'money' for i in [k,k+1,k+2,k+6,k+7]},k+3:'percent',k+4:'integer',k+5:'integer'},{**{i:28 for i in range(k)},**{i:23 for i in range(k,k+8)}},note+' Hospital walk-ins = all positive billed pets, deduplicated by Client ID + pet name + date within each source Plan Category group. Revenue retains the raw Plan Category mapping. A pet can appear in multiple categories or people; hospital totals are deduplicated independently. Retail counts = customer-days.')
    cat=comparison('Categories',['source','category'],'Category revenue and unique pet walk-ins',clinical_counts=True)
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
    dvalue={d:(total(a)+total(b),total(a),visits(a),metrics(a)[1],visits(b)) for d,(a,b) in daily.items()}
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
    for metric,title in [('rev','Total revenue — Vetbuddy + GoFrugal; rupees/day'),('abv','ABV — hospital revenue / unique pet-days; rupees/pet-day'),('walk','Walk-ins — unique hospital pets per day')]:
        rows=[]
        for weekday in range(7):
            out=[calendar.day_name[weekday]]
            for i in range(21):
                d=last_monday-timedelta(days=7*i)+timedelta(days=weekday);v=dvalue.get(d)
                out.append(None if v is None else v[0] if metric=='rev' else v[2] if metric=='walk' else (v[1]/v[2] if v[2] else None))
            rows.append(out)
        b=block(sw,title,headers,rows,{i:'integer' if metric=='walk' else 'money' for i in range(1,22)},{0:18,**{i:21 for i in range(1,22)}})
        if metric=='abv':
            for j in range(1,22):
                for k in range(7):
                    d=last_monday-timedelta(days=7*(j-1))+timedelta(days=k);v=dvalue.get(d)
                    if v: b['rows'][k][j]=f'=IF({col(j+1)}{b["start"]+12+k}=0,"",{v[1]}/{col(j+1)}{b["start"]+12+k})'
    # Weekday MTD averages have explicit exposure counts.
    rows=[]
    for wd in range(7):
        aa=[d for d in days(ps,pe) if d.weekday()==wd];bb=[d for d in days(cs,ce) if d.weekday()==wd];row=5+len(rows)
        ar=sum(dvalue[d][0] for d in aa);br=sum(dvalue[d][0] for d in bb);av=sum(dvalue[d][2] for d in aa);bv=sum(dvalue[d][2] for d in bb)
        rows.append([calendar.day_name[wd],len(aa),len(bb),ar,br,f'=IF(B{row}=0,"",D{row}/B{row})',f'=IF(C{row}=0,"",E{row}/C{row})',av,bv,f'=IF(B{row}=0,"",H{row}/B{row})',f'=IF(C{row}=0,"",I{row}/C{row})'])
    table('Weekday pattern',f'{period_label} weekday averages and exposure',['Weekday','Previous days','Current days','Previous revenue total','Current revenue total','Previous revenue/day','Current revenue/day','Previous pet walk-ins','Current pet walk-ins','Previous pets/day','Current pets/day'],rows,{3:'money',4:'money',5:'money',6:'money',9:'decimal',10:'decimal'})
    first={}
    for r in select(start,end,'Vetbuddy'):
        if r['appointment_eligible']:
            key=pet_day(r);first[key]=min(first.get(key,'99:99:99'),r['time'])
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
        month_metrics.append([(b-a).days+1,total(v),total(g),None,visits(v),vm[1],sum(r['service_walkins'] for r in v),visits(g),None,None,None,sum(r['extra_anchor'] for r in v)])
    labels=['Calendar days','Hospital revenue','GoFrugal revenue','Combined revenue','Hospital walk-ins (unique pet-days)','Hospital unique customer-days','PBI-style service quantity (diagnostic)','GoFrugal customer-days','Hospital ABV / unique pet-day','Hospital ABV / customer-day','Combined ADS','Extra PBI quantity (diagnostic)']
    for i,label in enumerate(labels):
        row=5+i;values=[label]
        for j,mm in enumerate(month_metrics,2):
            C=col(j)
            formulas={3:f'={C}6+{C}7',8:f'=IF({C}9=0,"",{C}6/{C}9)',9:f'=IF({C}10=0,"",{C}6/{C}10)',10:f'={C}8/{C}5'}
            values.append(formulas.get(i,mm[i]))
        mrows.append(values)
    block(mh,'',mheaders,mrows,{i:'money' for i in range(1,len(months)+1)},{0:43,**{i:23 for i in range(1,len(months)+1)}})
    mh['integer_rows']=[5,9,10,11,12,16]
    for label,categories in [('Clinical unique pet-days',('Clinical',)),('Vaccination unique pet-days',('Vaccination',)),('Clinical + Vaccination (union)',('Clinical','Vaccination'))]:
        mrows.append([label]+[visits([r for r in select(a,b,'Vetbuddy') if r['walkin_category'] in categories]) for a,b,_ in month_periods])
        mh['integer_rows'].append(4+len(mrows))
    # Hourly views: same hours down rows and periods across columns; all bases explicit.
    def hourly_sheet(name,title,periods):
        desc=f'Vetbuddy only | Billing dates {periods[0][0]:%d %b %Y}–{periods[-1][1]:%d %b %Y}. Each column shows its exact dates and calendar-day denominator. Billing time is not arrival time.'
        s=new(name,title,desc);s['footnote']='Vetbuddy billing time only. Pets are deduplicated per date; each pet-day is assigned to its first positive billed line hour. Billing time is not arrival time.'
        hs=['Billing hour']+[f'{label}\n{a:%d %b}–{b:%d %b %Y}\n{(b-a).days+1} calendar days' for a,b,label in periods];cache=[]
        for a,b,_ in periods:
            vv=select(a,b,'Vetbuddy');rr=[]
            for hour in range(24):
                lines=[r for r in vv if r['hour']==hour];cnt=sum(a<=d<=b and int(t[:2])==hour for key,t in first.items() for d in [key[-1]])
                rr.append((total(lines),cnt,cnt))
            cache.append(rr)
        revenue_block=None;count_block=None
        for which,title in [(0,'Revenue — SUM in each billing hour (rupees)'),(1,'Walk-ins — unique pets, first bill per pet-day'),(2,'ABV — hourly revenue / first-billed pet-days'),(3,'Unique first-billed pet-days — mean per day')]:
            rows=[]
            for h in range(24):
                vals=[f'{h:02d}:00–{h:02d}:59']
                for j,(a,b,_) in enumerate(periods):
                    if which==0:v=cache[j][h][0]
                    elif which==1:v=cache[j][h][1]
                    elif which==2:
                        C=col(j+2);v=f'=IF({C}{count_block["start"]+1+h}=0,"",{C}{revenue_block["start"]+1+h}/{C}{count_block["start"]+1+h})'
                    else:v=cache[j][h][2]/((b-a).days+1)
                    vals.append(v)
                rows.append(vals)
            bb=block(s,title,hs,rows,{i:'integer' if which==1 else 'decimal' if which==3 else 'money' for i in range(1,len(periods)+1)},{0:22,**{i:24 for i in range(1,len(periods)+1)}})
            totalrow=['All hours']
            for j in range(2,len(periods)+2):
                C=col(j)
                if which==2:val=f'=IF({C}{count_block["start"]+25}=0,"",{C}{revenue_block["start"]+25}/{C}{count_block["start"]+25})'
                else:val=f'=SUM({C}{bb["start"]+1}:{C}{bb["start"]+24})'
                totalrow.append(val)
            bb['rows'].append(totalrow)
            if which==0:revenue_block=bb
            if which==1:count_block=bb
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
    findings=[['Confirmed','PowerBI counts are service quantities','PowerBI totals include selected service quantities; they are not distinct customers. Clinical triggers: Consultation, Night Consultation, Review and Vaccination.'],['Confirmed','Mapping differs','Presentation uses the requested raw Plan Category mapping. PowerBI uses service master groups: Services, Surgery, Diagnostics, Laboratory etc. These category totals need a mapping bridge.'],['Review','May revenue +495 in PowerBI','Five 30-May grooming lines are 99 each with matching Net Return. Source net is lower by 495; PowerBI item totals remain higher for those services.'],['Review','September revenue +625 in PowerBI','26-Sep CBC line has Net Sales 625 and Net Return 625. PowerBI CBC total is higher by 625. Not all returns differ this way; investigate refresh/measure logic.'],['Review','November missing bathing count','Itching Relief Bath Camp has service quantity 7 and revenue 2093. These are not seven additional unique pets; pet-day counts deduplicate it with every other service.'],['Review','November blank category 8219','PowerBI blank category = Doxycycline 6126 + Itching Relief Bath Camp 2093. Raw Plan Category assigns the first to Clinical and the second to Saloon.'],['Scope','Reference cutoff','PowerBI file has month labels and clinic filter, but no explicit export cutoff. November comparison assumes 1–10 November from exact revenue agreement.'],['Method','Pet walk-in definition','Main and category walk-ins count all positive billed pets, including camp/free, review and add-on-only visits, before Client ID + pet name + date deduplication. Source PowerBI service quantities remain diagnostic only and are not used as walk-in or ABV denominators.']]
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
    checks=[['INFO','Period',note],['INFO','Category mapping','Treatment -> Clinical; Spa and Saloon -> Saloon; BOARDING -> Boarding; Vaccination -> Vaccination; Diagnostics and Laboratory -> Diagnostic. Tax suffix removed first.'],['INFO','Counting','Main walk-ins count all positive billed pets once per Client ID + normalized pet name + date across all Plan Categories. Category, doctor and item walk-ins are deduplicated within each group. Service quantities are separate PowerBI diagnostics.'],['INFO','Clinical add-ons','Revenue uses raw Plan Category. Walk-in category uses the original Plan Category mapping. Registration, pre-check and add-on-only pets count once per day, including camp/free services. Clinical + Vaccination is a deduplicated union.'],['INFO','Reference scope','PowerBI source snapshots are historical checks, not additional daily inputs. November cutoff is inferred, not stated in the exports.'],['INFO','Hourly','Every hourly block states SUM, ABV ratio or daily average, and the exact period/calendar-day denominator.'],['INFO','Source files',' | '.join(source_files)],['INFO','Raw detail','Snapshot groupings and distinct counts are computed by Python; regenerate after editing inputs or masters. Ratios and deltas are Excel formulas.']]
    for label,actual,expected in [('Previous category revenue',sum(r[2] for r in cat['blocks'][0]['rows']),total(prior)),('Current category revenue',sum(r[3] for r in cat['blocks'][0]['rows']),total(current))]:
        if abs(actual-expected)>.005:raise ValueError(label+' failed to reconcile')
        checks.append(['PASS',label,'Difference '+format(actual-expected,'.2f')])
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
    order=['Dashboard','Insights','Categories','Clinical and vaccination','PowerBI reconciliation','PowerBI findings','Return review','Pet day workings','Visit workings','Doctors','Staff and unassigned','Daily comparison','Weekly comparison','Same weekdays','Weekday pattern','Hourly MTD','Product breakup','Service breakup','Monthly history','Hourly history','Doctor history','Source detail','Checks and definitions']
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
                    if isinstance(v,str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}',v):v=date.fromisoformat(v)
                    c=s.cell(i,j,v);c.font=Font(name='Arial',size=10)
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

