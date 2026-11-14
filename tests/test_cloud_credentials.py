import io
import os
import unittest
from unittest.mock import patch

import cloud_credentials
from cloud_download_test import ProgressLog


class CloudCredentialTests(unittest.TestCase):
    def test_cloud_has_desktop_viewport_and_mac_keeps_native_window(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(cloud_credentials.browser_options(), {'no_viewport': True})
        with patch.dict(os.environ, {'SANCHU_CLOUD_DOWNLOAD_TEST': '1'}, clear=True):
            self.assertEqual(cloud_credentials.browser_options()['viewport'], {'width': 1600, 'height': 1000})

    def test_cloud_secrets_require_explicit_github_linux_test(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(RuntimeError):
                cloud_credentials.credentials('VETBUDDY')

    def test_missing_secret_does_not_return_partial_login(self):
        env = {'GITHUB_ACTIONS': 'true', 'SANCHU_CLOUD_DOWNLOAD_TEST': '1',
               'VETBUDDY_USERNAME': 'example'}
        with patch.dict(os.environ, env, clear=True), patch.object(cloud_credentials.sys, 'platform', 'linux'):
            with self.assertRaises(RuntimeError):
                cloud_credentials.credentials('VETBUDDY')

    def test_returned_copy_can_be_cleared_without_losing_next_login(self):
        env = {'GITHUB_ACTIONS': 'true', 'SANCHU_CLOUD_DOWNLOAD_TEST': '1',
               'VETBUDDY_USERNAME': 'example', 'VETBUDDY_PASSWORD': ' example password '}
        with patch.dict(os.environ, env, clear=True), patch.object(cloud_credentials.sys, 'platform', 'linux'):
            first = cloud_credentials.credentials('VETBUDDY')
            first.clear()
            self.assertEqual(cloud_credentials.credentials('VETBUDDY')['password'], ' example password ')

    def test_business_details_are_not_printed_by_progress_stream(self):
        output = io.StringIO()
        stream = ProgressLog(output)
        stream.write('STEP: restoring login from Mac Keychain\n')
        stream.write('{"revenue":123}\nSAVED: report.csv\n')
        self.assertEqual(output.getvalue(), 'STEP: restoring login from GitHub Actions secrets\n')
