from datetime import date
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile, ZIP_DEFLATED

try:
    from cryptography.fernet import Fernet, InvalidToken
    import cloud_master_config as config
    from cloud_prepare import allowed_day, ranges
except ImportError:
    config = None


@unittest.skipIf(config is None, 'Cloud encryption dependency is installed only by requirements-cloud.txt')
class CloudMasterTests(unittest.TestCase):
    def bundle(self, extra=None):
        buffer = io.BytesIO()
        with ZipFile(buffer, 'w', ZIP_DEFLATED) as archive:
            for name, headings in config.FILES.items():
                content = ','.join(headings) + '\n' if headings else json.dumps({'monthly_revenue_targets': {}})
                archive.writestr(name, content)
            if extra:
                archive.writestr(extra, 'unexpected')
        return buffer.getvalue()

    def test_approved_files_restore_to_exact_paths(self):
        payload = self.bundle()
        with tempfile.TemporaryDirectory() as folder:
            hashes = config.restore(payload, folder, hashlib.sha256(payload).hexdigest())
            self.assertEqual(set(hashes), set(config.FILES))
            self.assertTrue(all((Path(folder) / name).is_file() for name in hashes))

    def test_unapproved_hash_writes_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ValueError):
                config.restore(self.bundle(), folder)
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_extra_zip_path_is_rejected_before_writing(self):
        payload = self.bundle('../outside.csv')
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ValueError):
                config.restore(payload, folder, hashlib.sha256(payload).hexdigest())
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_wrong_key_releases_no_plaintext(self):
        with tempfile.TemporaryDirectory() as folder:
            token = Path(folder) / 'bundle.fernet'
            token.write_bytes(Fernet(Fernet.generate_key()).encrypt(self.bundle()))
            destination = Path(folder) / 'restored'
            with self.assertRaises(InvalidToken):
                config.decrypt_bundle(token, Fernet.generate_key().decode(), destination)
            self.assertFalse(destination.exists())

    def test_cutoff_inclusive_and_no_preparation_after_twentieth(self):
        self.assertEqual(allowed_day(date(2026, 11, 20)), date(2026, 11, 19))
        with self.assertRaises(RuntimeError):
            allowed_day(date(2026, 11, 21))

    def test_full_coverage_is_split_at_thirty_days(self):
        self.assertEqual(list(ranges(date(2026, 10, 1), date(2026, 11, 13))), [
            (date(2026, 10, 1), date(2026, 10, 30)),
            (date(2026, 10, 31), date(2026, 11, 13)),
        ])
