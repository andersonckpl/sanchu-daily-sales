"""VetBuddy sign-in and clinic choice against a mocked site. No real network, login or message."""
import os
import shutil
import unittest
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import patch
from urllib.parse import urlsplit

import vetbuddy_download as vb

LOGIN = '''<form action="/login.php" method="post"><input name="userid">
<input name="passwd" type="password"><button name="login" type="submit">Sign in</button></form>'''
LABEL = 'Detailed Goods &amp; Services usage by Patients'
CITIES = {'Adyar': 'Chennai', 'Anna Nagar': 'Chennai', 'Coimbatore': 'Coimbatore',
          'Madurai': 'Madurai', 'Neelangarai': 'Chennai'}
GO = "location='/choose.php?c={0}'"


def clinic_name(clinic):
    # The live page prints Coimbatore without a space before the bracket.
    return f'Sanchu Animal Hospital - {clinic}{"" if clinic == "Coimbatore" else " "}(Division of CKR Retail Pvt Ltd)'


class MockSite:
    """clickable: 'card' or 'arrow'. picker False: sign-in goes straight home.
    menu_delay: milliseconds before Business Intelligence lists its reports."""

    def __init__(self, clickable='card', picker=True, clinics=tuple(CITIES), menu_delay=0, signed_in=False):
        self.clickable, self.picker, self.clinics, self.menu_delay = clickable, picker, clinics, menu_delay
        self.home, self.clinic = signed_in, None if picker else 'Madurai'
        self.submissions = 0

    def cards(self):
        for clinic in self.clinics:
            go = GO.format(clinic.replace(' ', '%20'))
            card, arrow = (f' onclick="{go}"', '') if self.clickable == 'card' else ('', f' onclick="{go}"')
            yield (f'<div class="card"{card}><h3>{clinic_name(clinic)}</h3><p>{CITIES[clinic]}</p>'
                   f'<button{arrow}>&rarr;</button></div>')

    def handle(self, route):
        url = urlsplit(route.request.url)
        path = url.path
        if path == '/login.php':
            self.submissions += 1
            self.home = True
            target = vb.CLINIC_PAGE + '?staffid=1' if self.picker else '/home_dashboard.html'
            body = f'<script>setTimeout(()=>location="{target}",1200)</script>'
        elif path == vb.CLINIC_PAGE:
            body = '<h1>Select your current Clinic</h1><input placeholder="Search clinic or city">' + ''.join(self.cards())
        elif path == '/choose.php':
            self.clinic = url.query[2:].replace('%20', ' ')
            body = '<script>location="/home_dashboard.html"</script>'
        elif path == '/home_dashboard.html':
            if self.home and not self.clinic and self.submissions == 0:
                body = f'<script>location="{vb.CLINIC_PAGE}?staffid=1"</script>'
            else:  # Without a clinic the dashboard still opens, as seen live.
                body = '<a href="/business_menu.phtml">Business Intelligence</a>' if self.home else LOGIN
        elif path == '/business_menu.phtml':
            body = (f'<script>setTimeout(()=>document.body.innerHTML=\'<a href="/report.php">{LABEL}</a>\','
                    f'{self.menu_delay})</script>') if self.clinic else ''
        elif path == '/report.php':
            body = '<input id="from"><button name="cmdxls">Go</button>'
        else:
            return route.abort()
        route.fulfill(status=200, content_type='text/html', body='<!doctype html><body>' + body)


class VetBuddyLoginTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            raise unittest.SkipTest('Playwright is not installed.')
        cls.pw = sync_playwright().start()
        path = os.environ.get('TEST_CHROME')
        try:
            cls.browser = cls.pw.chromium.launch(
                headless=True, args=['--no-proxy-server', '--host-resolver-rules=MAP * ~NOTFOUND'],
                **({'executable_path': path} if path else {'channel': 'chrome'}))
        except Exception:
            cls.pw.stop()
            raise unittest.SkipTest('Chrome is not installed.')

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()

    def open(self, site, menu_wait=20):
        context = self.browser.new_context()
        self.addCleanup(context.close)
        context.route('**/*', site.handle)
        with patch.object(vb, 'AUTH_SUBMITTED', False), patch.object(vb, 'menu_diagnostic'), \
             patch.object(vb, 'MENU_WAIT', menu_wait), \
             patch('vetbuddy_keychain.credentials', side_effect=lambda: {'username': 'u', 'password': 'p'}), \
             redirect_stdout(StringIO()):
            try:
                return vb.open_report(context, context.new_page())
            except vb.StopRun as exc:
                return exc

    def assert_report(self, result):
        self.assertNotIsInstance(result, Exception, result)
        self.assertEqual(urlsplit(result.url).path, '/report.php')

    def test_chooses_madurai_when_the_whole_card_is_clickable(self):
        site = MockSite()
        self.assert_report(self.open(site))
        self.assertEqual((site.clinic, site.submissions), ('Madurai', 1))

    def test_chooses_madurai_when_only_the_arrow_is_clickable(self):
        site = MockSite(clickable='arrow')
        self.assert_report(self.open(site))
        self.assertEqual((site.clinic, site.submissions), ('Madurai', 1))

    def test_saved_login_that_stops_at_the_clinic_page(self):
        site = MockSite(signed_in=True)
        self.assert_report(self.open(site))
        self.assertEqual((site.clinic, site.submissions), ('Madurai', 0))

    def test_sign_in_without_a_clinic_page_still_works(self):
        self.assert_report(self.open(MockSite(picker=False)))

    def test_waits_for_a_slow_business_intelligence_page(self):
        self.assert_report(self.open(MockSite(menu_delay=16500), menu_wait=vb.MENU_WAIT))

    def test_stops_when_madurai_is_not_offered(self):
        site = MockSite(clinics=('Adyar', 'Coimbatore'))
        result = self.open(site)
        self.assertIsInstance(result, vb.StopRun)
        self.assertIn('found 0', str(result))
        self.assertIsNone(site.clinic)


@unittest.skipUnless(shutil.which('Xvfb'), 'Xvfb is not installed.')
class CloudScreenTests(unittest.TestCase):
    def test_starts_a_screen_in_the_cloud_and_removes_it(self):
        with patch.dict(os.environ, {'SANCHU_CLOUD_DOWNLOAD_TEST': '1'}):
            os.environ.pop('DISPLAY', None)
            with vb.cloud_screen():
                self.assertRegex(os.environ['DISPLAY'], r'^:\d+$')
            self.assertNotIn('DISPLAY', os.environ)

    def test_keeps_an_existing_screen(self):
        with patch.dict(os.environ, {'SANCHU_CLOUD_DOWNLOAD_TEST': '1', 'DISPLAY': ':77'}), \
             patch.object(vb.subprocess, 'Popen') as start:
            with vb.cloud_screen():
                self.assertEqual(os.environ['DISPLAY'], ':77')
            self.assertEqual(os.environ['DISPLAY'], ':77')
            start.assert_not_called()


if __name__ == '__main__':
    unittest.main()
