"""Resolve new service names only through the agreed source-category rules."""
from collections import defaultdict
import daily_sales_rules as rules

RULE_VERSION = '2'
MISSING = '(Not in reference master)'

# Keys are exact normalized source category/subcategory pairs, never keywords
# guessed from the new service name. These are existing appointment rules.
APPROVED = {
    ('Clinical', 'consultation'): ('Services', 'Consultation'),
    ('Clinical', 'night consultation'): ('Services', 'Night Consultation'),
    ('Clinical', 'review'): ('Services', 'Review'),
    ('Vaccination', 'vaccination'): ('Services', 'Vaccination'),
    ('Saloon', 'bathing'): ('Spa and Saloon', 'Bathing'),
    ('Saloon', 'haircut'): ('Spa and Saloon', 'Haircut'),
    ('Saloon', 'free bathing'): ('Spa and Saloon', 'Free Bathing'),
    ('Saloon', 'free haircut'): ('Spa and Saloon', 'Free Haircut'),
    ('Boarding', 'holiday boarding'): ('Boarding', 'Holiday Boarding'),
    ('Boarding', 'ip boarding'): ('Boarding', 'IP Boarding'),
    ('Boarding', 'day care - grooming'): ('Boarding', 'Day care - grooming'),
}


def resolve(records, flags):
    groups = defaultdict(list)
    for row in records:
        row['mapping_status'] = 'reference_master' if row.get('pbi_plan') != MISSING else 'unresolved'
        row['mapping_rule'] = ''
        if row['source'] != 'Vetbuddy':
            row['mapping_status'] = 'retail_master'
        elif row.get('pbi_plan') == MISSING:
            groups[rules.canonical(row['name'])].append(row)

    resolved_names = set()
    for name, rows in groups.items():
        signatures = set()
        valid_source = True
        for row in rows:
            raw = row.get('raw_category', '')
            category = rules.service_group(raw, row['subcategory'])
            if not raw or category != row['category']:
                valid_source = False
            signatures.add((category, rules.canonical(row['subcategory'])))
        mapping = APPROVED.get(next(iter(signatures))) if len(signatures) == 1 else None
        # Name-specific service mapping overrides remain unchanged; they do not gate pet-day counts.
        if not name or name in ('combo', 'grooming pre health checkup', 'consultation pre grooming'):
            mapping = None
        if not valid_source or mapping is None:
            reason = ('Conflicting or missing source categories' if not valid_source or len(signatures) != 1
                      else 'No approved automatic rule for this source category/subcategory')
            for row in rows:
                row['mapping_rule'] = reason
            continue
        plan, subcategory = mapping
        for row in rows:
            row['pbi_plan'] = plan
            row['pbi_sub'] = subcategory
            row['mapping_status'] = 'automatic_rule'
            row['mapping_rule'] = 'Exact source category/subcategory; agreed appointment rule v' + RULE_VERSION
            row['count_rule'] = row['mapping_rule']
            row['service_walkins'] = max(0, row['qty'])
            row['extra_anchor'] = row['service_walkins']
            row['clinical_anchor'] = row['service_walkins'] if row['category'] in ('Clinical', 'Vaccination') else 0.0
            row['appointment_eligible'], row['eligibility_reason'], row['walkin_category'] = rules.appointment_rule(row)
        resolved_names.add(name)
    # Keep the absent-master fact, but distinguish a logged automatic decision
    # from a service that still needs review.
    for index, flag in enumerate(flags):
        if len(flag) >= 3 and flag[1] == 'Service absent from PowerBI master' and rules.canonical(flag[2]) in resolved_names:
            flags[index] = ('INFO', 'Service resolved by agreed source rule', flag[2],
                            'Master unchanged; decision and rule version recorded in the daily mapping check.')


def report(records, start, end):
    groups = {}
    for row in records:
        if row['source'] != 'Vetbuddy' or not start <= row['date'] <= end:
            continue
        if row.get('mapping_status') not in ('automatic_rule', 'unresolved'):
            continue
        key = (row['name'], row['category'], row['subcategory'], row['mapping_status'], row['mapping_rule'])
        item = groups.setdefault(key, {
            'service': row['name'], 'category': row['category'], 'source_subcategory': row['subcategory'],
            'status': row['mapping_status'], 'rule': row['mapping_rule'],
            'source_lines': 0, 'qualifying_lines': 0, 'walkin_category_review_lines': 0,
        })
        item['source_lines'] += 1
        item['qualifying_lines'] += int(row['appointment_eligible'])
        item['walkin_category_review_lines'] += int(row['appointment_eligible'] and row['category'].startswith('Other / '))
    services = sorted(groups.values(), key=lambda item: (item['service'], item['category'], item['source_subcategory']))
    return {'rule_version': RULE_VERSION, 'from': str(start), 'to': str(end),
            'automatic_services': len({item['service'] for item in services if item['status'] == 'automatic_rule'}),
            'unresolved_qualifying_services': len({item['service'] for item in services if item['status'] == 'unresolved' and item['walkin_category_review_lines']}),
            'services': services}

