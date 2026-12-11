"""Encrypt a closed cloud-only browser profile; never publish plaintext state."""
import base64
from datetime import datetime, timezone
import hashlib
import hmac
import io
import json
from pathlib import Path, PurePosixPath
import stat
from zipfile import ZipFile, ZIP_DEFLATED

from cryptography.fernet import Fernet

MAX_ZIP = 32 * 1024 * 1024
MAX_RAW = 200 * 1024 * 1024
SKIP = {'cache', 'code cache', 'gpucache', 'shadercache', 'grshadercache',
        'dawncache', 'cachestorage', 'crashpad', 'browsermetrics'}


def cipher(master_key):
    raw = base64.urlsafe_b64decode(master_key.strip().encode('ascii'))
    if len(raw) != 32:
        raise ValueError('Invalid cloud encryption key format.')
    derived = hmac.new(raw, b'sanchu-whatsapp-profile-v1', hashlib.sha256).digest()
    return Fernet(base64.urlsafe_b64encode(derived))


def pack(profile, output, key):
    profile = Path(profile)
    buffer = io.BytesIO()
    total = 0
    count = 0
    with ZipFile(buffer, 'w', ZIP_DEFLATED, compresslevel=6) as archive:
        archive.writestr('link-meta.json', json.dumps({
            'purpose': 'sanchu-cloud-whatsapp-profile', 'version': 1,
            'created_at': datetime.now(timezone.utc).isoformat(), 'no_message_sent': True,
        }))
        for path in sorted(profile.rglob('*')):
            relative = path.relative_to(profile)
            if path.is_symlink() or not path.is_file():
                continue
            if any(part.lower() in SKIP for part in relative.parts):
                continue
            if path.name.startswith(('Singleton', 'LOCK', 'lockfile')):
                continue
            total += path.stat().st_size
            count += 1
            if total > MAX_RAW or count > 20000:
                raise ValueError('Cloud WhatsApp profile exceeds its storage allowance.')
            archive.write(path, 'profile/' + relative.as_posix())
    payload = buffer.getvalue()
    if len(payload) > MAX_ZIP:
        raise ValueError('Compressed WhatsApp profile exceeds 32 MB.')
    target = Path(output)
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    target.write_bytes(cipher(key).encrypt(payload))
    target.chmod(0o600)
    return {'encrypted_bytes': target.stat().st_size, 'profile_files': count}


def unpack(source, destination, key):
    token = Path(source).read_bytes()
    if len(token) > 46 * 1024 * 1024:
        raise ValueError('Encrypted browser profile is too large.')
    payload = cipher(key).decrypt(token)
    if len(payload) > MAX_ZIP:
        raise ValueError('Decrypted browser profile is too large.')
    with ZipFile(io.BytesIO(payload)) as archive:
        entries = archive.infolist()
        if len(entries) > 20001 or sum(x.file_size for x in entries) > MAX_RAW:
            raise ValueError('Browser archive exceeds the extraction allowance.')
        if len({x.filename for x in entries}) != len(entries):
            raise ValueError('Duplicate browser archive entry.')
        for entry in entries:
            path = PurePosixPath(entry.filename)
            if (path.is_absolute() or '..' in path.parts or '\\' in entry.filename
                    or stat.S_ISLNK(entry.external_attr >> 16)):
                raise ValueError('Unsafe browser archive entry.')
            if entry.filename != 'link-meta.json' and (not path.parts or path.parts[0] != 'profile'):
                raise ValueError('Unexpected browser archive root.')
        meta = json.loads(archive.read('link-meta.json'))
        if meta.get('purpose') != 'sanchu-cloud-whatsapp-profile' or meta.get('version') != 1:
            raise ValueError('Wrong browser archive purpose.')
        created = datetime.fromisoformat(meta['created_at'])
        age = (datetime.now(timezone.utc) - created).total_seconds()
        if age < -300 or age > 48 * 3600:
            raise ValueError('Browser snapshot is outside its two-day restore window.')
        destination = Path(destination)
        if destination.exists() and any(destination.iterdir()):
            raise ValueError('Restore destination must be empty.')
        for entry in entries:
            if entry.filename == 'link-meta.json' or entry.is_dir():
                continue
            path = destination.joinpath(*PurePosixPath(entry.filename).parts[1:])
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            path.write_bytes(archive.read(entry))
            path.chmod(0o600)
