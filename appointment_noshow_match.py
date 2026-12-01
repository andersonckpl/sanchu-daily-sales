"""Match appointment no-shows against the complete unit call history."""
from collections import Counter, defaultdict
import re


UNITS = ('Madurai', 'Coimbatore')


def phone_number(value):
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    formatted = str(value or '').strip()
    if not re.fullmatch(r'[+0-9()\s.\-]+', formatted):
        return ''
    digits = re.sub(r'\D', '', formatted)
    local = re.fullmatch(r'(?:0091|91|0)?([0-9]{10})', digits)
    return local[1] if local else ''


def summarize(no_shows, day, call_sources):
    data = {'units': {}, 'customers': []}
    for unit in UNITS:
        rows, reported, source_name = call_sources[unit]
        assert len({r[0] for r in rows}) == len(rows) <= reported
        unmatchable = 0
        calls = defaultdict(list)
        for _, name, raw_phone, start, tag, duration in rows:
            assert name in {f'Sanchu {unit}', f'Sanchu {unit} Petstore'} and start.date() == day
            assert tag in {'answered', 'unanswered', 'personal'} and duration >= 0
            number = phone_number(raw_phone)
            if not number:
                unmatchable += 1
                continue
            calls[number].append((start, tag, duration))
        available = len(rows) - unmatchable
        complete = available == reported
        data['units'][unit] = {
            'available': available, 'reported': reported, 'source': source_name,
            'unmatchable': unmatchable,
        }
        groups = defaultdict(list)
        for u, appt, slot, raw_phone, client_id, pet_id in no_shows:
            if u == unit:
                groups[client_id or f'id:{appt}'].append((appt, slot, phone_number(raw_phone), pet_id))
        for client, appointments in groups.items():
            has_client = not client.startswith('id:')
            pet_counts = Counter(pet for _, _, _, pet in appointments if pet)
            numbers = sorted({number for _, _, number, _ in appointments if number})
            flags = []
            if not has_client:
                flags.append('Client ID missing')
            if any(not pet for _, _, _, pet in appointments):
                flags.append('Pet ID missing')
            if any(n > 1 for n in pet_counts.values()):
                flags.append('Repeat pet booking')
            if len(pet_counts) > 1:
                flags.append('Multiple pet IDs')
            outgoing = sorted(call for number in numbers for call in calls[number])
            connected = [start for start, tag, duration in outgoing if tag == 'answered' and duration > 0]
            if not numbers:
                status = 'Phone needs review'
            elif connected:
                status = 'Attempted & connected'
            elif outgoing:
                status = 'Attempted & not connected' if complete else 'Attempted · outcome pending'
            else:
                status = 'Team did not attempt' if complete else 'Pending · incomplete call log'
            data['customers'].append([
                unit, client if has_client else '', len(appointments), ', '.join(sorted(pet_counts)), ', '.join(flags),
                ', '.join(appt for appt, *_ in appointments),
                ' / '.join(dict.fromkeys(slot for _, slot, *_ in appointments)),
                ', '.join(f'•••• {number[-4:]}' for number in numbers),
                status, len(outgoing) if numbers and (complete or outgoing) else None,
                len(connected) if numbers and (complete or connected) else None,
                outgoing[0][0].strftime('%H:%M') if outgoing else '',
                connected[0].strftime('%H:%M') if connected else '',
            ])
    return data
