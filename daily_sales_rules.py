#!/usr/bin/env python3
"""Madurai sales analysis. Python 3.9+. Local files only."""
import argparse
import calendar
import csv
import json
import os
import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

from daily_sales_november_vow import GOFRUGAL_EXCLUSION, VETBUDDY_INVOICES, VOW_ADJUSTMENT_DATE

MONEY = '#,##0.00;(#,##0.00);"–"'
INTEGER = '#,##0;(#,##0);"–"'
PERCENT = '0.0%;(0.0%);"–"'
CLINIC = 'Sanchu Animal Hospital - Madurai (Division of CKR Retail Pvt Ltd)'
PRICE_DATE = date(2026, 11, 6)
WALKINS_RULE_VERSION = "pet-day-all-plan-categories-2026-11-17"
RETAIL_PHONE_COLUMNS = ('Telephone', 'Phone1', 'Mobile No/SMS Alerts', 'Mobile2')


def text(v):
    if v is None:return ''
    if isinstance(v, float) and v.is_integer():return str(int(v))
    return str(v).strip()


def normalized_phone(value):
    digits = re.sub(r'[^0-9]', '', text(value))
    for prefix in ('0091', '091', '91', '0'):
        if len(digits) == 10 + len(prefix) and digits.startswith(prefix):
            digits = digits[len(prefix):]
            break
    if re.fullmatch(r'[6-9][0-9]{9}', digits) and len(set(digits)) > 1:
        return digits
    return None


def retail_phones(row):
    return {phone for column in RETAIL_PHONE_COLUMNS
            if (phone := normalized_phone(row.get(column)))}


def po_number_header(headers):
    matches = [header for header in headers
               if re.sub(r'[^a-z0-9]', '', text(header).casefold()) in {'pono', 'ponumber'}]
    if len(matches) != 1:
        raise ValueError('GoFrugal 3123 must have one PO No column to separate Vet on Wheels sales.')
    return matches[0]


def has_vow_po(value):
    return 'vow' in text(value).casefold()


def vow_violation_bill_count(records):
    return len({(row['date'], row['bill']) for row in records if row.get('vow_violation')})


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


# Items sold before the encrypted item master includes them. The master always wins.
ITEM_KOM_ADDITIONS = {
    '7469': 'MEDICINE',  # DOCMYCIN - L 100 MG TAB 10S, first held the 23 Dec 2026 scorecard.
}


def read_master(path):
    result={}
    with path.open(encoding='utf-8-sig',newline='') as f:
        rd=csv.DictReader(f)
        if not {'Item Code','Generic','KOM','Generic Category'}.issubset(rd.fieldnames or []):raise ValueError('Item master schema changed.')
        for r in rd:
            k=text(r['Item Code']);v=(text(r['Generic']),text(r['KOM']),text(r['Generic Category']))
            if k in result and result[k]!=v:raise ValueError('Conflicting item master code: '+k)
            result[k]=v
    # The master's own spelling is reused. Without a matching KOM the item stays unmapped and is held.
    spelling={canonical(kom):kom for _,kom,_ in result.values()}
    for k,kom in ITEM_KOM_ADDITIONS.items():
        if k not in result and canonical(kom) in spelling:result[k]=('',spelling[canonical(kom)],'')
    return result


def roles_file(path):
    if not path.exists():return {}
    with path.open(encoding='utf-8-sig',newline='') as f:
        return {text(r['Source name']):(text(r['Display name']),text(r['Role'])) for r in csv.DictReader(f)}


EMERGENCY_CONSULTATION = 'Emergency Consultation'
NIGHT_CONSULTATION_SUBCATEGORIES = frozenset({'night consultation', 'emergency consultation'})


def is_emergency_consultation(*values):
    return any(canonical(value) == 'emergency consultation' for value in values)


def service_group(cat, sub, name=None):
    if is_emergency_consultation(cat, sub, name):
        return 'Clinical'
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


def parse(vb,gf,master,roles,*,phone_audit=None):
    flags=[];vrows=excel_rows(vb);va,vb_end=period_vb(vrows)
    hi=next((i for i,r in enumerate(vrows[:15]) if 'Sr No.' in r and 'Invoice #' in r),None)
    if hi is None:raise ValueError('Vetbuddy headers not found.')
    headers=[text(v) for v in vrows[hi]]
    required={'Date','Client ID','Invoice #','Services and Goods','Net Sales','Net Return','Qty','Doctor','Plan Category','Plan SubCategory','Patient'}
    if phone_audit is not None:required.add('Primary Phone')
    if not required.issubset(headers):raise ValueError('Missing Vetbuddy fields: '+str(sorted(required-set(headers))))
    records=[];seen_ids=set();missing_clients=0
    hospital_phones = defaultdict(set)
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
        if phone_audit is not None and (phone := normalized_phone(r['Primary Phone'])):
            hospital_phones[dt.date(), bill].add(phone)
        if not client:client='UNKNOWN-INVOICE:'+bill;missing_clients+=1
        source_name=text(r['Doctor']);display,role=roles.get(source_name,(source_name or 'Unassigned','Doctor' if re.match(r'^Dr\.?\s',source_name,re.I) else 'Staff' if source_name else 'Unassigned'))
        if role not in ('Doctor','Staff','Unassigned'):raise ValueError('Invalid role in doctor master: '+role)
        clinic=text(r.get('Performed/Carted Clinic'))
        if clinic and clinic!=CLINIC:flags.append(['INFO','Performed clinic differs',str(n),'Retained under Madurai billed unit: '+clinic])
        records.append(dict(source='Vetbuddy',date=dt.date(),time=dt.strftime('%H:%M:%S'),hour=dt.hour,
            client=client,bill=bill,patient=text(r['Patient']),patient_id=patient_id,raw_client=raw_client,item=text(r.get('SKU')),name=text(r['Services and Goods']),
            category=service_group(r['Plan Category'], r['Plan SubCategory'], r['Services and Goods']),subcategory=text(r['Plan SubCategory']) or 'Unspecified',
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
    po_header = po_number_header(head)
    if phone_audit is not None and not set(RETAIL_PHONE_COLUMNS).intersection(head):
        raise ValueError('GoFrugal 3123 is missing phone columns for the VOW audit.')
    retail_rows = []
    vow_po_numbers = defaultdict(set)
    for n,row in enumerate(grows[gh+1:],gh+2):
        if not row or not text(row[0]):continue # Printed report total, never a transaction.
        if len(row)!=len(head):raise ValueError('Malformed GoFrugal row '+str(n))
        r=dict(zip(head,row))
        if text(r['Outlet Name'])!='Sanchu Madurai':continue
        dt=report_date(r['Bill Dt.'],'GoFrugal Bill Dt. at source row '+str(n))
        if not ga<=dt<=gb:raise ValueError('GoFrugal transaction outside report coverage.')
        bill = text(r['Bill No'])
        if not bill:raise ValueError('Missing GoFrugal bill at row '+str(n))
        po_number = text(r[po_header])
        if has_vow_po(po_number):
            vow_po_numbers[dt, bill].add(po_number)
        retail_rows.append((n, dt, bill, r))

    unknown = Counter()
    vow_lines = defaultdict(list)
    untagged_phones = defaultdict(set)
    for n, dt, bill, r in retail_rows:
        q=amount(r['Sold Qty']);rev=amount(r['Item Amt BeforeGST'])
        if (dt, bill) in vow_po_numbers:
            vow_lines[dt, bill].append(dict(row=n, qty=q, revenue=rev))
            continue
        if phone_audit is not None:
            untagged_phones[dt, bill].update(retail_phones(r))
        k=text(r['ItemCode']);broad,cat,sub=master.get(k,('Unmapped','Unmapped','Unmapped'))
        if k not in master:unknown[k]+=1
        client=text(r['Customer Code'])
        if not client:client='UNKNOWN-INVOICE:'+bill;flags.append(['REVIEW','Missing retail customer ID',str(n),'Invoice used as provisional customer key.'])
        if q<0 and rev>0:flags.append(['REVIEW','Return sign needs review',str(n),'Negative quantity with positive pre-GST amount; source amount retained.'])
        records.append(dict(source='GoFrugal',date=dt,time='',hour=None,client=client,bill=bill,patient='',patient_id='',raw_client=client,item=k,
            name=text(r['Item Name']),category=cat or 'Unmapped',subcategory=sub or 'Unmapped',broad=broad,
            doctor='Not available',role='Not available',qty=q,revenue=rev,sales=rev,returns=0,discount=amount(r.get('Item Disc'))+amount(r.get('Bill Disc'))+amount(r.get('Item Offer Disc')),
            row=n,visit=q>0,raw_category=cat,raw_doctor=''))
    retail_vow = [dict(date=day, bill=bill, po_numbers=sorted(vow_po_numbers[day, bill]),
                       revenue=total(lines), qty=sum(row['qty'] for row in lines),
                       source_rows=[row['row'] for row in lines])
                  for (day, bill), lines in sorted(vow_lines.items())]
    if not retail_rows or not seen_ids:raise ValueError('One input contains no Madurai transactions.')
    for k,count in unknown.items():flags.append(['REVIEW','Unmapped item',k,str(count)+' rows retained in Unmapped category. Update master.'])
    if va <= VOW_ADJUSTMENT_DATE <= vb_end:
        for bill, expected in VETBUDDY_INVOICES.items():
            matching = [row for row in records if row['source'] == 'Vetbuddy'
                        and row['date'] == VOW_ADJUSTMENT_DATE and row['bill'] == bill]
            if (not matching and expected) or abs(total(matching) - expected) > 0.005:
                raise ValueError('The 2 November Vetbuddy VOW invoice amounts require review.')
    excluded_bills = set() if phone_audit is not None else None
    records = exclude_vow_invoices(records, flags, excluded_bills=excluded_bills)
    if phone_audit is not None:
        phone_audit['Vetbuddy'] = {(day, phone) for day, bill in excluded_bills
                                  for phone in hospital_phones.get((day, bill), ())}
        phone_audit['GoFrugal'] = untagged_phones
    if ga <= VOW_ADJUSTMENT_DATE <= gb:
        # The historical exclusion has no bill IDs. Credit the net tagged sales
        # on that date towards the approved amount before applying its balance.
        tagged = total(row for row in retail_vow if row['date'] == VOW_ADJUSTMENT_DATE)
        remaining = float(Decimal(GOFRUGAL_EXCLUSION) - Decimal(str(max(0, min(tagged, GOFRUGAL_EXCLUSION)))))
        if remaining:
            retail_day = [row for row in records if row['source'] == 'GoFrugal'
                          and row['date'] == VOW_ADJUSTMENT_DATE]
            if total(retail_day) < remaining:
                raise ValueError('The 2 November Madurai GoFrugal adjustment requires review.')
            records.append(dict(
                source='GoFrugal', date=VOW_ADJUSTMENT_DATE, time='', hour=None,
                client='', bill='', patient='', patient_id='', raw_client='', item='',
                name='2 November VOW revenue exclusion', category='VOW adjustment',
                subcategory='Untagged retail sales', broad='VOW adjustment',
                doctor='Not available', role='Not available', qty=0, revenue=-remaining,
                sales=-remaining, returns=0, discount=0, row=0, visit=False,
                raw_category='VOW adjustment', raw_doctor='', manual_adjustment=True,
            ))
        flags.append(['INFO', 'VOW revenue adjustment', str(VOW_ADJUSTMENT_DATE),
                      f'GoFrugal: {tagged:.2f} tagged VOW sales and {remaining:.2f} legacy adjustment before GST. '
                      f'The legacy adjustment covers the balance of the approved {GOFRUGAL_EXCLUSION:.2f} and affects revenue only.'])
    return records,flags,dict(vb_start=va,vb_end=vb_end,gf_start=ga,gf_end=gb),retail_vow



VOW_EXCLUSION_START = date(2026, 11, 17)
VOW_VACCINE = 'Nobivac DHPPI+L+ARV'
VOW_VACCINE_VIOLATION = 'VOW vaccine missing Mobile Veterinary or Home Visit'
VOW_SERVICE_KEYS = frozenset({
    'homevisitchargesi', 'homevisitchargesii',
    'homevisitchargesiii', 'homevisitchargesiv',
    'homevisitingcharge', 'consultationvow',
})


def is_vow_vaccine(name):
    return re.sub(r'\s+', '', canonical(name)) == VOW_VACCINE.replace(' ', '').casefold()


def vow_vaccine_missing_visit(names):
    return (any(is_vow_vaccine(name) for name in names)
            and not any(marker in canonical(name) for name in names
                        for marker in ('mobile veterinary', 'home visit')))


def is_vow_service(name):
    # Exact service names after case/spacing/punctuation normalization.
    # Do not exclude unrelated names merely containing "home" or "consultation".
    key = re.sub(r'[^a-z0-9]', '', text(name).casefold())
    return key in VOW_SERVICE_KEYS or is_vow_vaccine(name)


def exclude_vow_invoices(records, flags, *, excluded_bills=None):
    """Exclude known trial invoices and later Vetbuddy VOW invoices."""
    triggers = {}
    for row in records:
        if row['source'] != 'Vetbuddy':
            continue
        historical_invoice = (row['date'] == VOW_ADJUSTMENT_DATE and row['bill'] in VETBUDDY_INVOICES)
        if (historical_invoice or is_vow_vaccine(row['name'])
                or (row['date'] >= VOW_EXCLUSION_START and is_vow_service(row['name']))):
            # Include all pets and clients on the invoice; do not key by pet.
            key = (row['date'], row['bill'])
            if not text(row['bill']):
                raise ValueError('VOW service has no invoice number; cannot safely exclude its invoice.')
            triggers.setdefault(key, set()).add('2 November VOW invoice reconciliation' if historical_invoice else text(row['name']))
    if excluded_bills is not None:
        excluded_bills.update(triggers)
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
        if vow_vaccine_missing_visit([row['name'] for row in rows]):
            flags.append(['REVIEW', VOW_VACCINE_VIOLATION, str(key[0]), str(key[1])])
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
        if is_emergency_consultation(r['name'], r['subcategory'], r.get('raw_category')):
            r['pbi_plan'] = 'Services'
            r['pbi_sub'] = EMERGENCY_CONSULTATION
            r['service_walkins'] = max(0, r['qty'])
            r['clinical_anchor'] = r['service_walkins']
            r['count_rule'] = 'Approved Emergency Consultation mapping'
            continue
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
        clinical = (canonical(r['pbi_sub']) in NIGHT_CONSULTATION_SUBCATEGORIES
                    or r['pbi_sub'] in ('Consultation', 'Review', 'Vaccination')
                    or r['pbi_plan'] == 'Free Review Visit')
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
    if r['category'] == 'Clinical' and re.sub(r'[^a-z0-9]', '', canonical(r['name'])) == 'onetimepetregistration':
        return True, 'Registration counts toward overall walk-ins; excluded from Clinical', ''
    return True, 'Billed pet-day; camp, review and add-on-only visits included', r['category']


def visits(rows):
    if not rows:return 0
    sources={r['source'] for r in rows}
    if len(sources)>1:raise ValueError('Do not combine hospital and retail walk-in counts.')
    return len({pet_day(r) for r in rows if r['appointment_eligible']}) if 'Vetbuddy' in sources else metrics(rows)[1]


def category_visits(rows):
    return visits(rows)


UNIT_ABV_TRACKING_ITEMS = frozenset({
    'prescriptionrx', 'prescriptionvow', 'prescriptionrxvow',
    'groomingprehealthcheckup', 'diagnosticconsentform',
    'diagnosticconsentdeclarationform',
})


def is_zero_value_line(row):
    return row['revenue'] == 0 and row['sales'] == 0 and row['returns'] == 0


def is_unit_abv_tracking_line(row):
    name = re.sub(r'[^a-z0-9]', '', canonical(row['name']))
    return name in UNIT_ABV_TRACKING_ITEMS and is_zero_value_line(row)


def unit_abv_rows(vetbuddy_rows):
    return [row for row in vetbuddy_rows if not is_unit_abv_tracking_line(row)]


def pet_day(r):
    """One Client ID + normalized pet name per calendar date; not per invoice."""
    client = canonical(r.get('raw_client') or r.get('client'))
    patient = canonical(r.get('patient'))
    if client and not client.startswith('unknown-invoice:') and patient:
        return ('NAME', client, patient, r['date'])
    raise ValueError('Cannot identify pet at Vetbuddy source row ' + str(r['row']) +
                     '. Client ID and pet name are required for walk-ins.')


