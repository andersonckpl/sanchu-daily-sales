"""Check a fresh cloud browser without credentials, reports or messaging."""
import json
import platform
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from automation_policy import END, START


def main():
    from playwright.sync_api import sync_playwright

    result = {
        'checked_at_IST': datetime.now(ZoneInfo('Asia/Kolkata')).isoformat(),
        'platform': platform.system(),
        'python': platform.python_version(),
        'mode': 'unauthenticated_preflight',
        'report_requested': False,
        'whatsapp_opened': False,
        'sites': {},
    }
    output = Path('cloud-check/preflight.json')
    output.parent.mkdir(exist_ok=True)
    failed = False
    try:
        today = datetime.now(ZoneInfo('Asia/Kolkata')).date()
        if not START <= today <= END:
            result['status'] = 'outside_authorized_window'
            return 1
        with sync_playwright() as p:
            with p.chromium.launch(channel='chrome', headless=True) as browser:
                result['chrome_started'] = True
                for name, url in {
                    'vetbuddy': 'https://sanchu.thevetbuddy.com/vet_index.html',
                    'gofrugal': 'https://sanchuhq.gofrugal.com/RayMedi_HQ/index.do',
                }.items():
                    # A new context has no saved logins, cookies or business data.
                    with browser.new_context() as context:
                        context.route('**/*', lambda route: route.continue_()
                                      if route.request.method in ('GET', 'HEAD') else route.abort())
                        page = context.new_page()
                        try:
                            response = page.goto(url, wait_until='domcontentloaded', timeout=60000)
                            status = response.status if response else None
                            origin = urlsplit(page.url)
                            ok = (status is not None and status < 400 and
                                  origin.scheme == 'https' and
                                  origin.hostname == urlsplit(url).hostname)
                            result['sites'][name] = {'reachable': ok, 'http_status': status}
                            failed = failed or not ok
                        except Exception as exc:
                            # Never log page URLs, response bodies or browser traces.
                            result['sites'][name] = {'reachable': False, 'error_type': type(exc).__name__}
                            failed = True
        result['status'] = 'passed' if not failed else 'site_check_failed'
        return int(failed)
    except Exception as exc:
        result.update(status='environment_check_failed', error_type=type(exc).__name__)
        return 1
    finally:
        output.write_text(json.dumps(result, indent=2) + '\n')
        print(json.dumps(result, indent=2))


if __name__ == '__main__':
    sys.exit(main())
