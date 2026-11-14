"""Purpose-bound encrypted WhatsApp storage state, with no plaintext auth files."""
import base64
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import zlib

from cryptography.fernet import Fernet

ORIGIN = 'https://web.whatsapp.com'
PURPOSE = 'sanchu-whatsapp-portable-v1'
MAX_TOKEN = 20 * 1024 * 1024
MAX_RAW = 64 * 1024 * 1024


def cipher(key):
    raw = base64.b64decode(key.strip().encode('ascii'), altchars=b'-_', validate=True)
    if len(raw) != 32:
        raise ValueError('Invalid cloud encryption key.')
    derived = hmac.new(raw, PURPOSE.encode('ascii'), hashlib.sha256).digest()
    return Fernet(base64.urlsafe_b64encode(derived))


def whatsapp_only(state):
    """Select the exact app origin from a browser snapshot before strict validation."""
    if not isinstance(state, dict) or not isinstance(state.get('origins'), list) or not isinstance(state.get('cookies'), list):
        raise ValueError('Unexpected browser snapshot structure.')
    origins = [item for item in state['origins'] if isinstance(item, dict) and item.get('origin') == ORIGIN]
    if len(origins) != 1:
        raise ValueError('WhatsApp Web storage is missing or duplicated in the snapshot (matching origins: %d). Nothing exported.' % len(origins))
    cookies = [item for item in state['cookies'] if isinstance(item, dict)
               and isinstance(item.get('domain'), str)
               and item['domain'].lstrip('.') in ('whatsapp.com', 'web.whatsapp.com')]
    result = {'cookies': cookies, 'origins': origins}
    validate(result, {})
    return result


def validate(state, session):
    if not isinstance(state, dict) or set(state) != {'cookies', 'origins'}:
        raise ValueError('Unexpected browser state structure.')
    if not isinstance(state['cookies'], list) or not isinstance(state['origins'], list):
        raise ValueError('Invalid browser state lists.')
    for cookie in state['cookies']:
        if not isinstance(cookie, dict) or cookie.get('domain', '').lstrip('.') not in ('whatsapp.com', 'web.whatsapp.com'):
            raise ValueError('Unexpected cookie domain; export stopped.')
    if len(state['origins']) != 1 or state['origins'][0].get('origin') != ORIGIN:
        raise ValueError('Expected only the WhatsApp Web origin.')
    if not state['origins'][0].get('indexedDB'):
        raise ValueError('WhatsApp IndexedDB state is absent; export stopped.')
    if not isinstance(session, dict) or any(not isinstance(k, str) or not isinstance(v, str) for k, v in session.items()):
        raise ValueError('Unexpected session storage.')


def save(path, state, session, key):
    validate(state, session)
    payload = {'purpose': PURPOSE, 'created_at': datetime.now(timezone.utc).isoformat(),
               'state': state, 'session': session}
    raw = json.dumps(payload, separators=(',', ':'), allow_nan=False).encode()
    if len(raw) > MAX_RAW:
        raise ValueError('Browser state exceeds the export size limit.')
    token = cipher(key).encrypt(zlib.compress(raw, 6))
    if len(token) > MAX_TOKEN:
        raise ValueError('Encrypted export exceeds 20 MB.')
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    # Refuse replacement/symlinks; only encrypted bytes reach disk.
    descriptor = os.open(str(target), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, 'wb') as stream:
        stream.write(token)
    return len(token)


def load(path, key):
    source = Path(path)
    if source.stat().st_size > MAX_TOKEN:
        raise ValueError('Encrypted export exceeds 20 MB.')
    compressed = cipher(key).decrypt(source.read_bytes())
    decoder = zlib.decompressobj()
    raw = decoder.decompress(compressed, MAX_RAW + 1)
    if len(raw) > MAX_RAW or not decoder.eof or decoder.unused_data:
        raise ValueError('Invalid or oversized compressed state.')
    data = json.loads(raw)
    if data.get('purpose') != PURPOSE:
        raise ValueError('Unexpected export purpose.')
    created = datetime.fromisoformat(data['created_at'])
    age = datetime.now(timezone.utc) - created
    if age < timedelta(minutes=-5) or age > timedelta(hours=48):
        raise ValueError('Export is outside its 48-hour restoration window.')
    validate(data['state'], data['session'])
    return data['state'], data['session']
