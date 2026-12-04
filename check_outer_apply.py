"""Check whether GoFrugal's main Filters Apply commits a pending 3434 date."""
from datetime import datetime, timedelta
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from playwright.sync_api import sync_playwright

from cloud_credentials import browser_options
import closing_stock_download as stock
import gofrugal_download as browser


def main():
    first, _ = stock.previous_month(datetime.now(stock.IST))
    day = first - timedelta(days=1)
    wanted = day.strftime('%d-%m-%Y')
    with TemporaryDirectory(prefix='gofrugal-main-apply-') as tmp, sync_playwright() as p:
        browser.ROOT = browser.PRIVATE = Path(tmp)
        context = p.chromium.launch_persistent_context(
            tmp, channel='chrome', headless=False, accept_downloads=True, **browser_options())
        try:
            context.set_default_timeout(15000)
            tab = context.pages[0] if context.pages else context.new_page()
            for _ in range(3):
                frame = stock.open_report(browser, context, tab, '3434')
                stock.date_field(frame).click()
                heading = frame.get_by_text('End Date', exact=True).filter(visible=True)
                heading.wait_for(timeout=10000)
                popup = heading.locator(
                    'xpath=ancestor::*[.//select and .//button[normalize-space(.)="Cancel"]'
                    ' and .//button[normalize-space(.)="Apply"]][1]')
                selects = popup.locator('select.dropDown:visible')
                selects.nth(1).wait_for(timeout=10000)
                labels = (day.strftime('%b'), str(day.year))
                for index in (1, 0):
                    control = selects.nth(index)
                    if control.evaluate('el => el.selectedOptions[0]?.textContent.trim()') != labels[index]:
                        control.select_option(label=labels[index])
                cell = stock.only(browser, popup.locator('td.clickable:not(.off):visible').filter(
                    has_text=re.compile(r'^\s*' + str(day.day) + r'\s*$')), '3434 calendar day')
                cell.evaluate("""el => el.addEventListener('mousedown',
                    event => event.preventDefault(), {once: true})""")
                cell.click(timeout=6000)
                state = stock.stock_calendar_state(frame)
                print(f'Day click for {day}: popup dates {state["selectedDates"]}; '
                      f'report date field {stock.date_values(frame)}.', flush=True)
                # This probe intentionally omits the popup's Apply.
                outer = frame.locator('button.btn-primary:not(.btn-sm):visible').filter(
                    has_text=re.compile(r'^\s*Apply\s*$'))
                stock.only(browser, outer, '3434 report-level Apply').click(timeout=10000)
                saved = stock.date_values(frame)
                print(f'Report date field immediately after main Apply: {saved}.', flush=True)
                frame.get_by_text(re.compile(r'Total:\s*[\d,]+\s*Record\(s\)', re.I)
                                  ).first.wait_for(timeout=180000)
                saved = stock.date_values(frame)
                print(f'Report date field after results loaded: {saved}.', flush=True)
                if wanted in state['selectedDates'] or saved in ([[wanted]], [[wanted, wanted]]):
                    file = Path(tmp) / 'report.csv'
                    stock.export(browser, frame, file, browser.ExportBudget(360))
                    try:
                        stock.csv_snapshot(file, day)
                    except (ValueError, RuntimeError):
                        print('Main Apply alone did not produce a CSV for the requested snapshot.', flush=True)
                    else:
                        print(f'Main Apply alone produced and verified the {day} snapshot.', flush=True)
                    return
            print('Main Apply alone never saved the requested date after the popup closed.', flush=True)
        finally:
            context.close()


if __name__ == '__main__':
    main()
