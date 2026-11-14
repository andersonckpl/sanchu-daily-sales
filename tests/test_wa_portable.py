import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timedelta, timezone
import json
import zlib

from cryptography.fernet import Fernet, InvalidToken
from cloud_wa_portable import ORIGIN, PURPOSE, cipher, load, save, whatsapp_only


class PortableStateTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / 'session.fernet'
        self.key = Fernet.generate_key().decode()
        self.state = {'cookies': [{'domain': '.whatsapp.com', 'name': 'test', 'value': 'private-value'}],
                      'origins': [{'origin': ORIGIN, 'localStorage': [], 'indexedDB': [{'name': 'test', 'stores': []}]}]}

    def test_encrypted_roundtrip_and_no_replacement(self):
        save(self.path, self.state, {'sample': 'secret'}, self.key)
        self.assertNotIn(b'private-value', self.path.read_bytes())
        self.assertEqual(load(self.path, self.key), (self.state, {'sample': 'secret'}))
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        with self.assertRaises(FileExistsError):
            save(self.path, self.state, {}, self.key)

    def test_wrong_key_and_tamper_rejected(self):
        save(self.path, self.state, {}, self.key)
        with self.assertRaises(InvalidToken):
            load(self.path, Fernet.generate_key().decode())
        token = bytearray(self.path.read_bytes())
        token[45] = 65 if token[45] != 65 else 66
        self.path.write_bytes(token)
        with self.assertRaises(InvalidToken):
            load(self.path, self.key)

    def test_other_origin_and_cookie_rejected(self):
        self.state['origins'][0]['origin'] = 'https://example.com'
        with self.assertRaises(ValueError):
            save(self.path, self.state, {}, self.key)
        self.state['origins'][0]['origin'] = ORIGIN
        self.state['cookies'][0]['domain'] = 'whatsapp.com.example.com'
        with self.assertRaises(ValueError):
            save(self.path, self.state, {}, self.key)
        self.assertFalse(self.path.exists())

    def test_expired_snapshot_rejected(self):
        data = {'purpose': PURPOSE, 'created_at': (datetime.now(timezone.utc) - timedelta(days=3)).isoformat(),
                'state': self.state, 'session': {}}
        self.path.write_bytes(cipher(self.key).encrypt(zlib.compress(json.dumps(data).encode())))
        with self.assertRaises(ValueError):
            load(self.path, self.key)

    def test_export_selects_exact_app_origin_and_cookies(self):
        self.state['origins'].append({'origin': 'https://other.example', 'localStorage': [{'name': 'other', 'value': 'do-not-export'}]})
        self.state['cookies'].append({'domain': 'whatsapp.com.example.com', 'name': 'other', 'value': 'do-not-export'})
        scoped = whatsapp_only(self.state)
        self.assertEqual(len(self.state['origins']), 2)
        self.assertEqual(len(scoped['origins']), 1)
        self.assertEqual(len(scoped['cookies']), 1)
        save(self.path, scoped, {}, self.key)
        restored, _ = load(self.path, self.key)
        self.assertNotIn('do-not-export', json.dumps(restored))

    def test_missing_duplicate_or_empty_indexeddb_still_rejected(self):
        for origins in ([], self.state['origins'] * 2,
                        [{'origin': ORIGIN, 'localStorage': []}]):
            with self.subTest(origins=origins):
                with self.assertRaises(ValueError):
                    whatsapp_only({'cookies': [], 'origins': origins})


if __name__ == '__main__':
    unittest.main()
