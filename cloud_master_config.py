"""Decrypt only the four approved cloud master/config files."""
import csv
import hashlib
import io
import json
from pathlib import Path
from zipfile import ZipFile

from cryptography.fernet import Fernet

CONFIG_SHA256 = 'fb94de9293bbb4df45281a23126163146e20dc532ff1e8d4b81c16371ac8f1bf'
FILES = {
    'Masters/service_master.csv': ['Service name', 'PowerBI plan', 'PowerBI subcategory', 'Count as service walk-in'],
    'Masters/item_master.csv': ['Item Code', 'Item Name', 'Generic', 'KOM', 'Generic Category'],
    'Masters/doctor_master.csv': ['Source name', 'Display name', 'Role'],
    'scorecard_targets.json': None,
}


def restore(payload, destination, expected_sha=CONFIG_SHA256):
    if len(payload) > 2_000_000 or hashlib.sha256(payload).hexdigest() != expected_sha:
        raise ValueError('Cloud master bundle does not match the approved upload.')
    with ZipFile(io.BytesIO(payload)) as archive:
        entries = archive.infolist()
        if len(entries) != len(FILES) or {entry.filename for entry in entries} != set(FILES):
            raise ValueError('Cloud bundle must contain exactly the four approved files.')
        if any(entry.file_size > 2_000_000 or entry.is_dir() for entry in entries):
            raise ValueError('Unexpected cloud master file size or directory.')
        contents = {name: archive.read(name) for name in FILES}
    for name, headers in FILES.items():
        if headers:
            reader = csv.reader(io.StringIO(contents[name].decode('utf-8-sig')))
            if next(reader, None) != headers:
                raise ValueError('Cloud master headings differ from the approved format.')
        elif not isinstance(json.loads(contents[name]).get('monthly_revenue_targets'), dict):
            raise ValueError('Monthly revenue target configuration is missing.')
    # Write only fixed filenames; never extract arbitrary ZIP paths or links.
    for name, content in contents.items():
        path = Path(destination) / name
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.write_bytes(content)
        path.chmod(0o600)
    return {name: hashlib.sha256(content).hexdigest() for name, content in contents.items()}


def decrypt_bundle(path, key, destination):
    token = Path(path).read_bytes().strip()
    if len(token) > 3_000_000:
        raise ValueError('Encrypted cloud bundle exceeds the expected size.')
    return restore(Fernet(key.strip().encode('ascii')).decrypt(token), destination)
