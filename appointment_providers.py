"""Sort appointments as clinical or grooming by the staff member they were booked with.

Only counts leave this module. The staff field itself is never returned or printed.
"""
from collections import Counter, defaultdict
import re

CLINICAL, GROOMING, UNCLEAR = 'Clinical', 'Grooming', 'Unclear'
STAFF_CODE = re.compile(r'\b[ap]\d{3,}\b')
JOB_WORDS = re.compile(r'\b(?:va|bather|hair ?stylist|haircut|bath|customer obsession)\b')
DOCTOR = re.compile(r'\b(?:dr|doctor|vet|veterinar\w*)\b')
GROOMER = re.compile(r'\b(?:groom\w*|bather|hair ?stylist|haircut|bath|sal?oon)\b')


def plain(value):
    return ' '.join(re.sub(r'[^a-z0-9]+', ' ', str(value).casefold()).split())


def staff_key(name):
    return ' '.join(JOB_WORDS.sub(' ', STAFF_CODE.sub(' ', plain(name))).split())


def groomer_names(finance):
    """Groomers in the verified finance feed. Doctors who helped with a bath are left out."""
    names = {staff_key(row[0]) for _, _, rows in (finance or {}).get('grooming', []) for row in rows
             if not DOCTOR.search(plain(row[0]))}
    return {name for name in names if len(name) >= 5}


def provider_kind(resource, groomers):
    text = plain(resource)
    doctor = bool(DOCTOR.search(text))
    groomer = bool(GROOMER.search(text)) or any(re.search(rf'\b{re.escape(name)}\b', text) for name in groomers)
    if doctor == groomer:
        return UNCLEAR
    return CLINICAL if doctor else GROOMING


def provider_lines(stamp, unit, rows, groomers):
    """Rows of day, unit, type, provider kind, booked, completed, no-show, cancelled, other."""
    counts = defaultdict(Counter)
    for row, columns in rows:
        kind = row[columns['Appointment Type']].strip() or 'Unspecified'
        resource = row[columns['Resource Details']] if 'Resource Details' in columns else ''
        counts[kind, provider_kind(resource, groomers)][row[columns['Status']].strip().casefold()] += 1
    result = []
    for (kind, provider), statuses in sorted(counts.items()):
        booked = sum(statuses.values())
        done, absent, cancel = (statuses[k] for k in ('check out / completed', 'no show', 'cancel'))
        result.append([stamp, unit, kind, provider, booked, done, absent, cancel, booked-done-absent-cancel])
    return result


def shape(resource):
    """The layout of an unclear staff field with every letter and digit hidden."""
    return re.sub(r'[^\W\d_]', 'x', re.sub(r'\d', '9', str(resource)))[:60]
