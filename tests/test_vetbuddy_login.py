"""VetBuddy sign-in flow against a mocked site. No real network, login or message."""
import os
import time
import unittest
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import patch
from urllib.parse import urlsplit

import vetbuddy_download as vb

LOGIN = '''<form action="/login.php" method="post"><input name="userid">
<input name="passwd" type="password"><button name="login" type="submit">Sign in</button></form>'''
LABEL = 'Detailed Goods &amp; Services usage by Patients'


class MockSite:
    """slow: the report session needs a second step that finishes after sign-in.
    reject: sign-in never creates a report session, but the home shell opens."""

    def __init__(self, slow=False, reject=False, blank=False):
        self.slow, self.reject, self.blank = slow, reject, blank
        self.home = self.reports = self.menu = False
        self.submissions = 0

    def handle(self, route):
        path = urlsplit(route.request.url).path
        if path == '/login.php':
            self.submissions += 1
            self.home = True
            if not self.slow:
                self.reports = not self.reject
            step = '<script>setTimeout(()=>location="/session.php",1200)</script>' if self.slow else ''
            body = '<p>Welcome</p>' + step
        elif path == '/session.php':
            self.reports = not self.reject
            body = '<p>Ready</p>'
        elif path == '/home_dashboard.html':
            body = '<a href="/business_menu.phtml">Business Intelligence</a>' if self.home else LOGIN
        elif path == '/business_menu.phtml':
            self.menu = True
            body = f'<a href="/report.php">{LABEL}</a>' if self.reports else ''
            if self.blank:
                body = '<script>missing();</script>'
        elif path == '/sales_by_planitem.phtml':
            body = '<iframe src="/sanchu/sales_by_planitem.php"></iframe>'
        elif path == '/sanchu/sales_by_planitem.php' and not (self.reports and self.menu):
            body = '' if self.reports and self.menu else LOGIN
        elif path in ('/report.php', '/sanchu/sales_by_planitem.php'):
            # The clinic list is filled a moment after the form appears.
            body = (f'<input id="from"><button name="cmdxls">Go</button><select name="selclinic"></select>'
                    f'<script>setTimeout(()=>document.querySelector("select").add(new Option("{vb.CLINIC}")),700)</script>')
        elif path.endswith('/datewise_invoice_outstanding.php'):
            body = '<input name="datefrom">' if self.reports else LOGIN
        else:
            return route.abort()
        route.fulfill(status=200, content_type='text/html', body='<!doctype html><body>' + body)


class VetBuddyLoginTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from playwright.sync_api import sync_playwright
            cls.pw = sync_playwright().start()
        except ImportError:
            raise unittest.SkipTest('Playwright is not installed.')
        path = os.environ.get('TEST_CHROME')
        try:
            cls.browser = cls.pw.chromium.launch(headless=True, args=['--no-proxy-server', '--host-resolver-rules=MAP * ~NOTFOUND'], **({'executable_path': path} if path else {'channel': 'chrome'}))
        except Exception:
            cls.pw.stop()
            raise unittest.SkipTest('Chrome is not installed.')

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()

    def open(self, site):
        context = self.browser.new_context()
        self.addCleanup(context.close)
        context.route('**/*', site.handle)
        log = StringIO()
        with patch.object(vb, 'AUTH_SUBMITTED', False), patch.object(vb, 'menu_diagnostic'), \
             patch('vetbuddy_keychain.credentials', side_effect=lambda: {'username': 'u', 'password': 'p'}), \
             redirect_stdout(log):
            try:
                return vb.open_report(context, context.new_page()), log
            except vb.StopRun as exc:
                return exc, log

    def test_blank_menu_falls_back_to_the_report_page(self):
        result, _ = self.open(MockSite(blank=True))
        self.assertNotIsInstance(result, Exception)
        self.assertEqual(urlsplit(result.url).path, '/sanchu/sales_by_planitem.php')
        self.assertEqual(result.locator('select[name=selclinic] option').count(), 1)

    def test_waits_for_a_delayed_report_session(self):
        site = MockSite(slow=True)
        result, _ = self.open(site)
        self.assertNotIsInstance(result, Exception)
        self.assertEqual(site.submissions, 1)

    def test_working_menu_is_used_first(self):
        result, _ = self.open(MockSite())
        self.assertEqual(urlsplit(result.url).path, '/report.php')

    def test_refused_report_session_is_named_and_password_sent_once(self):
        site = MockSite(reject=True)
        result, log = self.open(site)
        self.assertIsInstance(result, vb.StopRun)
        self.assertIn('still ask for sign-in', str(result))
        self.assertIn('report pages signed out: yes', log.getvalue())
        self.assertEqual(site.submissions, 1)


if __name__ == '__main__':
    unittest.main()
