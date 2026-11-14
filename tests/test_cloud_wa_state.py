import io
import json
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

try:
    from cryptography.fernet import Fernet, InvalidToken
    from cloud_wa_state import cipher, pack, unpack
except ImportError:
    cipher = None


@unittest.skipIf(cipher is None, 'Cloud encryption dependency is optional on Mac')
class BrowserStateTests(unittest.TestCase):
    def test_closed_profile_roundtrip_omits_cache(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            profile = root / 'profile'
            (profile / 'Default/IndexedDB').mkdir(parents=True)
            (profile / 'Default/IndexedDB/state').write_bytes(b'example session')
            (profile / 'Default/Cache').mkdir()
            (profile / 'Default/Cache/unused').write_bytes(b'cache')
            key = Fernet.generate_key().decode()
            pack(profile, root / 'state.fernet', key)
            unpack(root / 'state.fernet', root / 'restored', key)
            self.assertEqual((root / 'restored/Default/IndexedDB/state').read_bytes(), b'example session')
            self.assertFalse((root / 'restored/Default/Cache').exists())

    def test_state_key_is_separate_from_master_cipher(self):
        key = Fernet.generate_key()
        token = cipher(key.decode()).encrypt(b'profile')
        with self.assertRaises(InvalidToken):
            Fernet(key).decrypt(token)

    def test_unsafe_authenticated_zip_is_still_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            buffer = io.BytesIO()
            with ZipFile(buffer, 'w') as archive:
                archive.writestr('../escape', 'bad')
                archive.writestr('link-meta.json', json.dumps({'purpose': 'sanchu-cloud-whatsapp-profile',
                    'version': 1, 'created_at': datetime.now(timezone.utc).isoformat()}))
            key = Fernet.generate_key().decode()
            (root / 'state').write_bytes(cipher(key).encrypt(buffer.getvalue()))
            with self.assertRaises(ValueError):
                unpack(root / 'state', root / 'restored', key)
            self.assertFalse((root / 'restored').exists())
