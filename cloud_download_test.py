"""Fresh, one-day cloud export test. No dashboard, messaging or session upload."""
import argparse
from contextlib import redirect_stdout
from datetime import datetime, timedelta
import importlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from automation_policy import START, END
from cloud_credentials import credentials


class ProgressLog(io.TextIOBase):
    """Print known step lines only; keep exported business values out of logs."""
    def __init__(self, output):
        self.output = output
        self.pending = ''

    def write(self, value):
        self.pending += value
        while '\n' in self.pending:
            line, self.pending = self.pending.split('\n', 1)
            if line.startswith(('STEP: ', 'Downloading:')):
                self.output.write(line.replace('Mac Keychain', 'GitHub Actions secrets') + '\n')
                self.output.flush()
        return len(value)


def run(service):
    os.umask(0o077)
    for key in ('DEBUG', 'PWDEBUG'):
        os.environ.pop(key, None)
    today = datetime.now(ZoneInfo('Asia/Kolkata')).date()
    day = today - timedelta(days=1)
    result = {'service': service, 'report_date': str(day),
              'mode': 'fresh_cloud_download_test', 'whatsapp_opened': False,
              'raw_reports_uploaded': False, 'status': 'not_started'}
    module = None
    code = 1
    try:
        # TEST BRANCH ONLY: owner approved one no-send GoFrugal test on the night of 24 Dec 2026.
        if str(today) not in ('2026-12-24', '2026-12-25') or service != 'gofrugal':
            raise RuntimeError('Outside authorized window.')
        # Check availability before opening a browser. Never print secret values.
        secret = credentials(service.upper())
        secret.clear()
        module = importlib.import_module(service + '_download')
        with tempfile.TemporaryDirectory(prefix='sanchu-cloud-test-') as temporary:
            root = Path(temporary)
            module.ROOT = root
            module.PRIVATE = root / 'private'
            module.OUT = root / 'downloads'
            # A deliberately empty profile proves a fresh login with Actions secrets.
            (module.PRIVATE / 'chrome-profile').mkdir(parents=True, mode=0o700)
            args = SimpleNamespace(headless=os.environ.get('TEST_WINDOW') != 'normal', login=False, refresh=True,
                                   test_relogin=False, diagnose=False)
            result['window'] = os.environ.get('TEST_WINDOW', 'hidden')
            try:
                with redirect_stdout(ProgressLog(sys.stdout)):
                    if service == 'vetbuddy':
                        module.run(args, [(day, day)])
                        path = module.OUT / ('Vetbuddy_Madurai_' + str(day) + '_to_' + str(day) + '.xls')
                        details = module.validate_xls(path, day, day)
                        result['transaction_lines'] = details['transaction_lines']
                    else:
                        # TEST BRANCH ONLY: treat every sold item as new, so 13033 is always opened.
                        args.include_returns = True
                        args.known_items = set()
                        # TEST BRANCH ONLY: fixed keywords and counts, never page text or figures.
                        def diagnose(context):
                            pages = []
                            for tab in context.pages:
                                for frame in tab.frames:
                                    try:
                                        state = frame.evaluate('''() => {
                                            const text = document.body ? document.body.innerText : '';
                                            const words = ['maintenance', 'session', 'expired', 'already logged', 'licence',
                                                'license', 'error', 'loading', 'unauthori', 'password', 'browser',
                                                'not supported', 'unavailable', 'captcha', 'blocked', 'upgrade', 'otp'];
                                            const shown = q => [...document.querySelectorAll(q)].filter(e => e.getClientRects().length).length;
                                            return {ready: document.readyState, chars: text.length,
                                                keywords: words.filter(w => text.toLowerCase().includes(w)),
                                                inputs: shown('input'), nav: shown('nav,[role=navigation]'),
                                                dialogs: shown('[role=dialog],.modal')};
                                        }''')
                                    except Exception as error:
                                        state = {'unreadable': type(error).__name__}
                                    from urllib.parse import urlsplit
                                    pages.append(dict(state, host=urlsplit(frame.url).hostname, path=urlsplit(frame.url).path))
                            result['page_state'] = pages
                        module.diagnostic = diagnose
                        module.run(args, day, day)
                        import gofrugal_item_master as items
                        saved = json.loads((module.OUT / items.FILE_NAME).read_text())
                        result['items_with_kom'] = len(saved['items'])
                        result['items_without_kom'] = len(saved['missing'])
                        result['kom_values'] = sorted({i['kom'] for i in saved['items'].values()})
                        result['item_7469_kom'] = saved['items'].get('7469', {}).get('kom')
                        master = root / 'item_master.csv'
                        master.write_text('Item Code,Item Name,Generic,KOM,Generic Category\n1,Old,,Medicine,\n')
                        items.adopt(module.OUT, master)
                        from daily_sales_rules import read_master
                        result['items_adopted'] = len(read_master(master)) - 1
                        if not saved['items']:
                            raise RuntimeError('No item was read from 13033.')
                        manifest = module.OUT / ('GoFrugal_3123_' + str(day) + '_to_' + str(day) + '.json')
                        details = json.loads(manifest.read_text())
                        result['all_units_transaction_lines'] = details['all_units_transaction_lines']
                        result['madurai_transaction_lines'] = details['madurai_transaction_lines']
            finally:
                # Keep only the fixed menu labels from the existing diagnostic.
                diagnostic = root / 'Vetbuddy_Menu_Check.json'
                if diagnostic.exists():
                    state = json.loads(diagnostic.read_text())
                    allowed = {'Settings', 'Business Intelligence',
                               'Detailed Goods & Services usage by Patients'}
                    result['visible_known_menu_labels'] = sorted({
                        item['label'] for frame in state.get('frames', [])
                        for item in frame.get('known_menu_controls', [])
                        if item.get('label') in allowed})
                export_controls = root / 'Cloud_Export_Controls.json'
                if export_controls.exists():
                    result['export_control_metadata'] = json.loads(export_controls.read_text())
            if not module.AUTH_SUBMITTED:
                raise RuntimeError('Fresh credential login was not observed.')
            result.update(status='passed', fresh_login_verified=True, export_validated=True)
            code = 0
    except Exception as exc:
        # No raw exceptions, HTML, signed URLs or browser traces in shared logs.
        result.update(status='failed', error_type=type(exc).__name__)
        if str(exc) == 'Export sidebar control needs one-time mapping. Retry with --login and follow the Export-panel prompt.':
            result['reason'] = 'Normal export panel control needs mapping on the fresh cloud profile.'
        if module:
            result['stage'] = getattr(module, 'CURRENT_STEP', getattr(module, 'STEP', 'starting'))
            result['login_submitted'] = module.AUTH_SUBMITTED
        else:
            result['stage'] = 'checking_required_secrets_and_authorized_window'
    finally:
        folder = Path('cloud-check')
        folder.mkdir(exist_ok=True)
        (folder / (service + os.environ.get('TEST_WINDOW', 'hidden') + '-download.json')).write_text(json.dumps(result, indent=2) + '\n')
        print(json.dumps(result, indent=2))
    return code


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('service', choices=['vetbuddy', 'gofrugal'])
    sys.exit(run(parser.parse_args().service))
