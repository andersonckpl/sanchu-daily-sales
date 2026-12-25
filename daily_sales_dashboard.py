#!/usr/bin/env python3
"""Dated Madurai daily-sales image. Reuses the agreed sales masters/rules."""
import argparse
import calendar
import csv
import hashlib
import json
from decimal import Decimal
from collections import defaultdict
from datetime import date,datetime,timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import daily_sales_rules as rules
import service_self_check

ROOT=Path(__file__).resolve().parent
MASTERS=ROOT/'Masters'


def money(value):
    if value is None:return '—'
    whole,fraction=format(abs(value),'.2f').split('.')
    tail=whole[-3:];head=whole[:-3];parts=[]
    while head:parts.insert(0,head[-2:]);head=head[:-2]
    return ('−' if value<0 else '')+'₹'+(','.join(parts+[tail]))+'.'+fraction
def number(value):return format(value,',') if value is not None else '—'
def ratio(a,b):return a/b if b else None
def change(a,b):return (a/b-1)*100 if b else None
def delta(a,b):
    value=change(a,b) if a is not None and b is not None else None
    return ('+' if value is not None and value>0 else '')+format(value,'.1f')+'%' if value is not None else '—'
def period(a,b):return a.strftime('%d %b')+'–'+b.strftime('%d %b %Y')


def coverage_days(start,end):
    return {start+timedelta(days=i) for i in range((end-start).days+1)}


def load_sources(vb_files,gf_files,*,review_phone_audit=None):
    master=rules.read_master(MASTERS/'item_master.csv');roles=rules.roles_file(MASTERS/'doctor_master.csv')
    groups={'Vetbuddy':[],'GoFrugal':[]};flags=[]
    for source,paths in [('Vetbuddy',vb_files),('GoFrugal',gf_files)]:
        for path in paths:
            phone_audit = {}
            records,issues,span,vow=rules.parse(path if source=='Vetbuddy' else vb_files[0],
                path if source=='GoFrugal' else gf_files[0],master,roles,phone_audit=phone_audit)
            a,b=(span['vb_start'],span['vb_end']) if source=='Vetbuddy' else (span['gf_start'],span['gf_end'])
            groups[source].append((a,b,[r for r in records if r['source']==source],path,
                                   vow if source=='GoFrugal' else [], phone_audit[source],
                                   [flag for flag in issues if flag[1] == rules.VOW_VACCINE_VIOLATION]))
            flags.extend(flag for flag in issues if flag[1] != rules.VOW_VACCINE_VIOLATION)
    combined=[];coverage={};provenance=[];retail_vow=[]
    vow_phones, untagged_phones = set(), {}
    for source,exports in groups.items():
        # Later explicit inputs replace whole calendar days covered by older
        # reports. No line-level deduplication: identical billed lines may be real.
        owner={}
        for i,(a,b,records,path,_,_,_) in enumerate(exports):
            owner.update({day:i for day in coverage_days(a,b)})
            provenance.append({'source':source,'file':str(path.resolve()),'from':str(a),'to':str(b),
                'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),
                'downloaded_at_IST':download_time(path,source,a,b)})
        coverage[source]=set(owner)
        for i,(_,_,records,_,vow,phones,vaccine_flags) in enumerate(exports):
            combined.extend(r for r in records if owner[r['date']]==i)
            retail_vow.extend(r for r in vow if owner[r['date']]==i)
            if source == 'Vetbuddy':
                vow_phones.update((day, phone) for day, phone in phones if owner[day] == i)
                flags.extend(flag for flag in vaccine_flags if owner[date.fromisoformat(flag[2])] == i)
            else:
                untagged_phones.update((key, values) for key, values in phones.items()
                                       if owner[key[0]] == i)
    violations = {key for key, phones in untagged_phones.items()
                  if any((key[0], phone) in vow_phones for phone in phones)}
    for row in combined:
        if row['source'] == 'GoFrugal' and (row['date'], row['bill']) in violations:
            row['vow_violation'] = True
    if review_phone_audit is not None:
        review_phone_audit.update(Vetbuddy=vow_phones, GoFrugal=untagged_phones)
    flags=list(dict.fromkeys(tuple(x) for x in flags))
    rules.enrich(combined,MASTERS/'service_master.csv',flags)
    service_self_check.resolve(combined,flags)
    return combined,coverage,flags,provenance,retail_vow


def select(records,start,end,source=None):
    return [r for r in records if start<=r['date']<=end and (source is None or r['source']==source)]


def summary(rows):
    vb=[r for r in rows if r['source']=='Vetbuddy'];gf=[r for r in rows if r['source']=='GoFrugal']
    pets=rules.visits(vb)
    abv_rows=rules.unit_abv_rows(vb)
    abv_pets=rules.visits(abv_rows)
    return {'revenue':rules.total(rows),'hospital_revenue':rules.total(vb),'retail_revenue':rules.total(gf),
        'walkins':pets,'hospital_abv':ratio(rules.total(vb),abv_pets),
        'hospital_abv_pet_days':abv_pets,'hospital_abv_customer_days':rules.metrics(abv_rows)[1]}


def covered(coverage,start,end):
    needed=coverage_days(start,end)
    return all(needed.issubset(coverage[source]) for source in ('Vetbuddy','GoFrugal'))


def download_time(path,source,start,end):
    meta=path.with_suffix('.json') if source=='Vetbuddy' else path.parent/('GoFrugal_3123_'+str(start)+'_to_'+str(end)+'.json')
    if meta.exists():
        try:
            value=json.loads(meta.read_text(encoding='utf-8')).get('downloaded_at_IST')
            if value:return datetime.fromisoformat(value).astimezone(ZoneInfo('Asia/Kolkata')).isoformat()
        except (ValueError,OSError):pass
    return None # Do not substitute upload/file modification time for download time.


def is_daycare(row):
    subcategory = rules.canonical(row['pbi_sub'] or row['subcategory'])
    return ''.join(ch for ch in subcategory if ch.isalnum()).startswith('daycare')


def day_score(rows):
    value=summary(rows);vb=[r for r in rows if r['source']=='Vetbuddy'];gf=[r for r in rows if r['source']=='GoFrugal']
    def pet_count(predicate):return rules.visits([r for r in vb if predicate(r)])
    consultation_subcategories = {'consultation', 'review', 'review night', 'night review'} | rules.NIGHT_CONSULTATION_SUBCATEGORIES
    consultations = sum(
        r['qty'] for r in vb
        if r['walkin_category'] == 'Clinical'
        and r['appointment_eligible']
        and (rules.canonical(r['pbi_sub'] or r['subcategory']) in consultation_subcategories
             or rules.canonical(r['pbi_plan']) == 'free review visit')
    )
    value.update(consultations=consultations,
        clinical=pet_count(lambda r:r['walkin_category']=='Clinical'),
        vaccination=pet_count(lambda r:r['walkin_category']=='Vaccination'),
        grooming=pet_count(lambda r:r['walkin_category']=='Saloon'),
        boarding=pet_count(lambda r:r['walkin_category']=='Boarding' and not is_daycare(r)),
        daycare=pet_count(lambda r:r['walkin_category']=='Boarding' and is_daycare(r)),
        night=pet_count(lambda r: r['walkin_category'] == 'Clinical'
                        and rules.canonical(r['pbi_sub'] or r['subcategory']) in rules.NIGHT_CONSULTATION_SUBCATEGORIES),
        pet_store_bills=len({(r['bill'],r['date']) for r in gf if r['visit']}))
    return value


def target_data(asof,monthly_target=None,*,unit='Madurai',prefer_local=True):
    defaults_path=Path(__file__).with_name('daily_sales_targets.json')
    defaults=json.loads(defaults_path.read_text(encoding='utf-8')) if defaults_path.exists() else {}
    path=ROOT/'scorecard_targets.json'
    config=json.loads(path.read_text(encoding='utf-8')) if unit=='Madurai' and path.exists() else {'monthly_revenue_targets':{}}
    local_targets=config['monthly_revenue_targets']
    if monthly_target is not None:
        amount=Decimal(str(monthly_target))
        if not amount.is_finite() or amount<=0:raise ValueError('Monthly revenue target must be positive and finite.')
        local_targets[asof.strftime('%Y-%m')]=str(amount)
        temp=path.with_suffix('.json.tmp');temp.write_text(json.dumps(config,indent=2)+'\n',encoding='utf-8');temp.replace(path)
    unit_targets=defaults.get(unit,{})
    targets={**unit_targets,**local_targets} if prefer_local else {**local_targets,**unit_targets}
    def read(month):
        value=targets.get(month.strftime('%Y-%m'))
        if value is None:return None
        amount=Decimal(str(value))
        if not amount.is_finite() or amount<=0:raise ValueError('Configured monthly target must be positive and finite.')
        return float(amount)
    current=read(asof);prior=rules.month_before(asof);previous=read(prior)
    return {'current_monthly':current,'previous_monthly':previous,
        'current_ads':current/calendar.monthrange(asof.year,asof.month)[1] if current is not None else None,
        'previous_ads':previous/calendar.monthrange(prior.year,prior.month)[1] if previous is not None else None}


def required_ads(asof,monthly_target,mtd_revenue):
    remaining=calendar.monthrange(asof.year,asof.month)[1]-asof.day
    gap=max(0,monthly_target-mtd_revenue) if monthly_target is not None and mtd_revenue is not None else None
    return {'remaining_days':remaining,'remaining_revenue':gap,
        'required_ads':gap/remaining if gap is not None and remaining else None,
        'status':'target_achieved' if gap==0 else 'month_closed' if remaining==0 else 'target_missing' if monthly_target is None else 'data_missing' if mtd_revenue is None else 'open'}


def month_estimate(records,coverage,asof):
    """Month-to-date sales plus a weekday average for every date still to come.

    Each weekday's average is its last four dates up to asof, a day without sales
    counting as zero. Early in a month these reach into the previous month.
    """
    remaining=calendar.monthrange(asof.year,asof.month)[1]-asof.day
    first,recent=asof.replace(day=1),asof-timedelta(days=27)
    if not remaining or not covered(coverage,min(first,recent),asof):return None
    history=select(records,recent,asof)
    averages=[rules.total([r for r in history if r['date'].weekday()==weekday])/4 for weekday in range(7)]
    return rules.total(select(records,first,asof))+sum(
        averages[(asof+timedelta(days=n)).weekday()] for n in range(1,remaining+1))


def build(records,coverage,asof,flags,provenance,*,retail_vow=(), retail_returns=None):
    if not covered(coverage,asof,asof):raise ValueError('Both sources must cover the report date.')
    pa,pb,ca,cb=rules.previous_range(asof)
    full_start=asof.replace(day=1)
    violation_bills = defaultdict(list)
    unit_records = []
    for row in records:
        if row['source'] == 'GoFrugal' and row.get('vow_violation'):
            violation_bills[row['date'], row['bill']].append(row)
        else:
            unit_records.append(row)
    records = unit_records
    violation_vow = [
        {'date': day, 'bill': bill, 'revenue': rules.total(rows)}
        for (day, bill), rows in violation_bills.items()
    ]
    excluded_vow = [*retail_vow, *violation_vow]
    return_rows, unmatched_returns = [], []
    if retail_returns is not None:
        from gofrugal_daily_returns import adjustments

        if any(row['source'] == 'GoFrugal' and not row.get('manual_adjustment')
               and (row['qty'] < 0 or row['revenue'] < 0) for row in records):
            raise ValueError('GoFrugal 3123 contains signed lines. Verify returns before deducting 3126.')
        return_rows, unmatched_returns = adjustments(records, excluded_vow, retail_returns)
        records = records + return_rows
    today=select(records,asof,asof);vb=select(records,asof,asof,'Vetbuddy');gf=select(records,asof,asof,'GoFrugal')
    # Both source loaders have already removed invoices with recognized VOW services.
    unexpected_vow = [row for row in vb if 'vow' in rules.canonical(row['name'])
                      and not rules.is_vow_service(row['name'])]
    current=summary(today)
    mtd=summary(select(records,full_start,asof)) if covered(coverage,full_start,asof) else None
    aligned=covered(coverage,pa,pb) and covered(coverage,ca,cb)
    cur=summary(select(records,ca,cb)) if aligned else None
    prev=summary(select(records,pa,pb)) if aligned else None
    declines=[]
    if aligned:
        current_rows=select(records,ca,cb);previous_rows=select(records,pa,pb)
        keys={(r['source'],r['category']) for r in current_rows+previous_rows}
        for source,category in keys:
            current_value=rules.total([r for r in current_rows if (r['source'],r['category'])==(source,category)])
            previous_value=rules.total([r for r in previous_rows if (r['source'],r['category'])==(source,category)])
            if current_value<previous_value-0.01:
                declines.append({'name':('Hospital' if source=='Vetbuddy' else 'Retail')+' / '+('Grooming' if category=='Saloon' else category.title()),
                    'difference':current_value-previous_value,'percentage':change(current_value,previous_value)})
        declines.sort(key=lambda x:x['difference'])
    categories=[]
    for cat in ['Clinical','Vaccination','Diagnostic','Saloon','Boarding']:
        rev=rules.total([r for r in vb if r['category']==cat])
        pets=rules.visits([r for r in vb if r['walkin_category']==cat])
        categories.append({'name':'Grooming' if cat=='Saloon' else cat,'revenue':rev,'pets':pets,'abv':ratio(rev,pets)})
    other=rules.total([r for r in vb if r['category'] not in {'Clinical','Vaccination','Diagnostic','Saloon','Boarding'}])
    if other:categories.append({'name':'Other hospital','revenue':other,'pets':None,'abv':None})
    clinical_vax=rules.visits([r for r in vb if r['walkin_category'] in ('Clinical','Vaccination')])
    retail=[]
    for cat in sorted({r['category'] for r in gf}):
        retail.append({'name':cat.title(),'revenue':rules.total([r for r in gf if r['category']==cat])})
    retail.sort(key=lambda x:-x['revenue'])
    doctors=[]
    for name in sorted({r['doctor'] for r in vb if r['role']=='Doctor'}):
        rows=[r for r in vb if r['doctor']==name and r['role']=='Doctor'];pets=rules.visits(rows)
        doctors.append({'name':name,'revenue':rules.total(rows),'pets':pets,'abv':ratio(rules.total(rows),pets)})
    doctors.sort(key=lambda x:-x['revenue'])
    non_doctor=rules.total([r for r in vb if r['role']!='Doctor'])
    if non_doctor:doctors.append({'name':'Staff / unassigned','revenue':non_doctor,'pets':None,'abv':None})
    trend=[]
    for offset in range(6,-1,-1):
        day=asof-timedelta(days=offset)
        trend.append(dict(date=str(day),**summary(select(records,day,day))) if covered(coverage,day,day)
                     else {'date':str(day),'revenue':None,'walkins':None})
    weekday=asof-timedelta(days=7)
    previous_weekday=summary(select(records,weekday,weekday)) if covered(coverage,weekday,weekday) else None
    comparison=[]
    for when in [asof,asof-timedelta(days=1),weekday]:
        available=covered(coverage,when,when)
        comparison.append({'date':str(when),'available':available,'metrics':day_score(select(records,when,when)) if available else None})
    daily_vow = select(excluded_vow, asof, asof)
    mtd_vow = select(excluded_vow, full_start, asof)
    issues=[]
    missing_ids=[r for r in vb if r['appointment_eligible'] and (not r.get('patient') or not (r.get('raw_client') or r.get('client')))]
    unmapped_items={r['item'] for r in gf if r['category']=='Unmapped'}
    fallback={r['name'] for r in vb if r['appointment_eligible'] and r['category'].startswith('Other / ')}
    if missing_ids:issues.append(str(len(missing_ids))+' billed lines lack Client ID or pet name; review walk-ins.')
    if unmapped_items:issues.append(str(len(unmapped_items))+' retail item codes need mapping.')
    if fallback:issues.append(str(len(fallback))+' billed services have an unrecognized Plan Category; review mapping.')
    if not aligned:issues.append('Aligned MTD comparison unavailable: both sources must cover '+period(pa,pb)+' and '+period(ca,cb)+'.')
    if not vb or not (daily_vow or any(r.get('bill') and not r.get('manual_adjustment') for r in gf)):
        issues.append('One source has no transaction lines on this date; review before reporting zero.')
    # Reconcile every revenue section; category/doctor pet counts are not additive.
    assert abs(sum(x['revenue'] for x in categories)-current['hospital_revenue'])<0.011
    assert abs(sum(x['revenue'] for x in retail)-current['retail_revenue'])<0.011
    assert abs(sum(x['revenue'] for x in doctors)-current['hospital_revenue'])<0.011
    return {'date':str(asof),'walkins_rule':rules.WALKINS_RULE_VERSION,'daily':current,'mtd':mtd,'month_estimate':month_estimate(records,coverage,asof),'mtd_start':str(full_start),
        'aligned_current':cur,'aligned_previous':prev,'aligned_current_period':period(ca,cb),'aligned_previous_period':period(pa,pb),
        'categories':categories,'clinical_vaccination_union':clinical_vax,'retail':retail,'doctors':doctors,
        'trend':trend,'previous_weekday':previous_weekday,'previous_weekday_date':str(weekday),
        'largest_mtd_decline':declines[0] if declines else None,
        'daily_comparison':comparison,'aligned_days':(cb-ca).days+1,
        'generated_at_IST':datetime.now(ZoneInfo('Asia/Kolkata')).isoformat(),
        'issues':issues,'ready_for_delivery':not issues,'sources':provenance,
        'masters':{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in MASTERS.glob('*.csv')},
        'service_mapping_check':service_self_check.report(records,asof,asof),
        'source_flags':[list(x) for x in flags],
        'gofrugal_returns_verified': retail_returns is not None,
        'gofrugal_returns_deducted': -rules.total(select(return_rows, asof, asof)),
        'gofrugal_unmatched_return_lines_mtd': sum(full_start <= day <= asof for day in unmatched_returns),
        'vetbuddy_vow_vaccine_violations':len({flag[3] for flag in flags
            if flag[1] == rules.VOW_VACCINE_VIOLATION and flag[2] == str(asof)}),
        'vetbuddy_vow_review': {
            'bills':len({row['bill'] for row in unexpected_vow}),
            'services':sorted({row['name'] for row in unexpected_vow}, key=str.casefold),
        },
        'gofrugal_vow_violation_bills':len(select(violation_vow, asof, asof)),
        'gofrugal_vow_excluded': {'daily': {'bills': len(daily_vow), 'revenue': rules.total(daily_vow)},
                                  'mtd': {'bills': len(mtd_vow), 'revenue': rules.total(mtd_vow)} if mtd is not None else None},
        'november_vow_adjustment':any(r.get('manual_adjustment') for r in select(records,full_start,asof))}


def save_workings(records,data,out):
    day=date.fromisoformat(data['date']);target=out/('Visit_Workings_'+str(day)+'.csv')
    fields=['date','patient_id','client','raw_client','patient','bill','name','category','subcategory','pbi_sub','walkin_category','qty','revenue','appointment_eligible','eligibility_reason','doctor','mapping_status','mapping_rule']
    with target.open('w',encoding='utf-8-sig',newline='') as handle:
        writer=csv.DictWriter(handle,fieldnames=fields,extrasaction='ignore');writer.writeheader()
        writer.writerows(select(records,day,day,'Vetbuddy'))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--date',type=date.fromisoformat,required=True)
    parser.add_argument('--vb',type=Path,action='append',required=True)
    parser.add_argument('--gf',type=Path,action='append',required=True)
    parser.add_argument('--gofrugal-returns', type=Path, required=True)
    parser.add_argument('--output',type=Path,default=ROOT/'Output')
    parser.add_argument('--metrics-only',action='store_true')
    parser.add_argument('--monthly-target',type=Decimal,help='Monthly total revenue target before GST; saves for the report month')
    args=parser.parse_args()
    records,coverage,flags,sources,vow=load_sources(args.vb,args.gf)
    from gofrugal_daily_returns import read_range

    first = (args.date.replace(day=1) - timedelta(days=1)).replace(day=1)
    returns = read_range(args.gofrugal_returns, first, args.date, 'Sanchu Madurai')
    data=build(records,coverage,args.date,flags,sources,retail_vow=vow,retail_returns=returns)
    data['targets']=target_data(args.date,args.monthly_target)
    data['targets'].update(required_ads(args.date,data['targets']['current_monthly'],data['mtd']['revenue'] if data['mtd'] else None))
    args.output.mkdir(parents=True,exist_ok=True)
    stem='Daily Sales Madurai '+str(args.date)
    (args.output/(stem+'.json')).write_text(json.dumps(data,indent=2,default=str),encoding='utf-8')
    save_workings(records,data,args.output)
    mapping_check=data['service_mapping_check']
    (args.output/('Service_Mapping_Check_'+str(args.date)+'.json')).write_text(json.dumps(mapping_check,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
    print('SELF CHECK: '+str(mapping_check['automatic_services'])+' service names resolved by agreed rules; '+str(mapping_check['unresolved_qualifying_services'])+' qualifying names still need review.',flush=True)
    if not args.metrics_only:
        from daily_sales_image import render
        render(data,args.output/(stem+'.png'))
        print('SAVED:',args.output/(stem+'.png'))
    print(json.dumps({'daily':data['daily'],'issues':data['issues'],'ready_for_delivery':data['ready_for_delivery']},indent=2))


if __name__=='__main__':main()

