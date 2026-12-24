"""Download and validate VetBuddy's All Clinics Appointment Status workbook."""

import argparse
from collections import Counter
from datetime import date, datetime, timedelta
import os
from pathlib import Path
import re
import tempfile
import time
from urllib.parse import urljoin, urlsplit
from zoneinfo import ZoneInfo

import vetbuddy_download as vetbuddy

IST = ZoneInfo('Asia/Kolkata')
CLINICS = re.compile(
    r'Sanchu Animal Hospital\s*-\s*(Madurai|Coimbatore)\s*\(Division of CKR Retail Pvt Ltd\)',
    re.IGNORECASE,
)
REQUIRED = {
    'Appointment ID', 'Appointment Time', 'Client', 'Patient', 'Phone',
    'Status', 'Appointment Type', 'Created By', 'Clinic',
}


def validate(path, first, last, *, allow_extra_days=False):
    import xlrd

    book = xlrd.open_workbook(path, on_demand=True)
    try:
        sheet = book.sheet_by_name('Sheet1')
        expected = f'{first:%m/%d/%Y} To {last:%m/%d/%Y} All Clinics'
        if (' '.join(sheet.cell_value(1, 1).split()) != expected
                or any(sheet.cell_value(row, 1).strip() != 'All' for row in (2, 3))):
            raise vetbuddy.StopRun('Export date, clinic, status or type filters differ from the request.')
        columns = {name: i for i, name in enumerate(sheet.row_values(6))}
        if not REQUIRED <= columns.keys():
            raise vetbuddy.StopRun('Appointment Status workbook has missing columns.')
        counts = Counter()
        extra_days = Counter()
        seen = set()
        for row in range(7, sheet.nrows):
            match = CLINICS.fullmatch(sheet.cell_value(row, columns['Clinic']).strip())
            if not match:
                continue
            appt = str(sheet.cell_value(row, columns['Appointment ID'])).strip().removesuffix('.0')
            slot = sheet.cell_value(row, columns['Appointment Time'])
            day = datetime.strptime(slot[:11].strip(), '%b %d %Y').date()
            unit = match[1].title()
            if not first <= day <= last:
                if not allow_extra_days:
                    raise vetbuddy.StopRun('Appointment export contains an appointment outside the requested dates.')
                extra_days[unit] += 1
                continue
            if not appt.isdigit() or appt in seen:
                raise vetbuddy.StopRun('Appointment export contains a duplicate or invalid appointment ID.')
            seen.add(appt)
            counts[unit] += 1
        if extra_days:
            if not {'Madurai', 'Coimbatore'} <= counts.keys():
                raise vetbuddy.StopRun('Single-day export with extra dates lacks in-range appointments for a unit.')
            print(f'Ignored {sum(extra_days.values())} appointment rows outside the selected date.')
        return dict(counts)
    finally:
        book.release_resources()


def export(context, first, last, destination, *, allow_extra_days=False):
    tab = context.new_page()
    tab.goto(vetbuddy.HOME_URL, wait_until='domcontentloaded', timeout=90000)
    vetbuddy.recover_login(context, tab)
    if not vetbuddy.click_menu_text(context, 'Business Intelligence', seconds=2):
        if not vetbuddy.click_menu_text(context, 'Settings') or not vetbuddy.click_menu_text(context, 'Business Intelligence'):
            raise vetbuddy.StopRun('Could not open Business Intelligence.')
    if not vetbuddy.click_menu_text(context, 'Appointment Status'):
        raise vetbuddy.StopRun('Could not open Appointment Status.')

    report = tab.frame_locator('#vbddonmod')
    create = report.get_by_role('button', name='Create XLS', exact=True)
    create.wait_for()
    if urlsplit(tab.url).hostname != vetbuddy.HOST:
        raise vetbuddy.StopRun('Unexpected VetBuddy report origin.')
    vetbuddy.set_text(report, 'input[name=from]', f'{first:%m/%d/%Y}', 'setting appointment start date')
    vetbuddy.set_text(report, 'input[name=tod]', f'{last:%m/%d/%Y}', 'setting appointment end date')
    vetbuddy.set_select(report, 'select[name=selclinic]', 'selecting all clinics', 'Search All Clinic')
    vetbuddy.set_select(report, 'select[name=lstapptype]', 'selecting all appointment statuses', 'All')
    vetbuddy.set_select(report, 'select[name=apptypeother]', 'selecting all appointment types', 'All')
    form = report.locator('form:has(input[name=from]):has(button[name=cmdxls])')
    # Keep the normal form submission in the report frame. Headless Chrome
    # then has one stable page to observe even when a new window would be lost.
    prepared = form.evaluate("""(form, host) => {
        const action = new URL(form.action);
        const button = form.querySelector('button[name=cmdxls]');
        if (action.protocol !== 'https:' || action.hostname !== host ||
            action.port || !action.pathname.endsWith('/appointment_status_report.php') ||
            form.method.toLowerCase() !== 'post' || button.hasAttribute('formaction')) return false;
        form.target = '_self';
        if (button.hasAttribute('formtarget')) button.formTarget = '_self';
        return true;
    }""", vetbuddy.HOST)
    if not prepared:
        raise vetbuddy.StopRun('Unexpected Appointment Status submission form.')
    vetbuddy.progress('generating Appointment Status XLS')
    create.click()
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        vetbuddy.pump(context)
        frames = [frame for frame in vetbuddy.trusted_frames(context)
                  if frame.get_by_text('XLS file created', exact=True).is_visible()]
        if len(frames) == 1:
            result = frames[0]
            break
        if len(frames) > 1:
            raise vetbuddy.StopRun('Multiple generated appointment exports appeared.')
    else:
        raise vetbuddy.StopRun('VetBuddy did not show an Appointment Status download link.')
    link = result.get_by_role('link', name='Click Here', exact=True)
    href = link.get_attribute('href')
    url = urlsplit(urljoin(result.url, href or ''))
    if not href or url.scheme != 'https' or url.hostname != vetbuddy.HOST or url.port not in (None, 443):
        raise vetbuddy.StopRun('Unexpected Appointment Status download origin.')
    vetbuddy.progress('downloading Appointment Status XLS')
    with result.page.expect_download(timeout=90000) as pending:
        link.click()
    with tempfile.TemporaryDirectory(dir=destination.parent) as folder:
        path = Path(folder) / 'appointment-status.xls'
        pending.value.save_as(path)
        counts = validate(path, first, last, allow_extra_days=allow_extra_days)
        os.replace(path, destination)
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination', type=Path)
    parser.add_argument('--date', type=date.fromisoformat)
    parser.add_argument('--daily-only', action='store_true', help='Export only the report day')
    parser.add_argument('--through', type=date.fromisoformat, help='Include bookings through this date')
    args = parser.parse_args()
    day = args.date or datetime.now(IST).date() - timedelta(days=1)
    if args.through and args.through < day:
        parser.error('--through must be on or after the report day')
    args.destination.parent.mkdir(parents=True, exist_ok=True)
    os.umask(0o077)
    for key in ('DEBUG', 'PWDEBUG'):
        os.environ.pop(key, None)
    from playwright.sync_api import sync_playwright

    try:
        with vetbuddy.cloud_screen(), sync_playwright() as playwright:
            cloud = os.environ.get('SANCHU_CLOUD_DOWNLOAD_TEST') == '1'
            browser = playwright.chromium.launch(channel='chrome', headless=not cloud)
            try:
                context = browser.new_context(accept_downloads=True, viewport={'width': 1600, 'height': 1000})
                first = day if args.daily_only or args.through else day.replace(day=1)
                last = args.through or day
                counts = export(context, first, last, args.destination,
                                allow_extra_days=args.daily_only and not args.through)
            finally:
                browser.close()
        print(f'Appointment Status verified through {last} ({counts}).')
    except Exception as exc:
        # Playwright exceptions can contain page URLs or request data.
        if isinstance(exc, vetbuddy.StopRun) and str(exc) in {
            'Export date, clinic, status or type filters differ from the request.',
            'Appointment Status workbook has missing columns.',
            'Appointment export contains a duplicate or invalid appointment ID.',
            'Appointment export contains an appointment outside the requested dates.',
            'Single-day export with extra dates lacks in-range appointments for a unit.',
        }:
            print(str(exc))
        print(f'Appointment export failed ({type(exc).__name__}) at stage: {vetbuddy.CURRENT_STEP}.')
        raise SystemExit(1) from None


if __name__ == '__main__':
    main()
