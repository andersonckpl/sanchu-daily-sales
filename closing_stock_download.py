"""Fetch the previous month’s GoFrugal exports in GitHub Actions."""
import argparse
from collections import defaultdict
import csv
from datetime import datetime, timedelta
import os
from pathlib import Path, PurePosixPath
import shutil
import zipfile
import re
import sys
from tempfile import TemporaryDirectory
from time import monotonic
from traceback import extract_tb
from urllib.parse import unquote, urlsplit

from closing_stock_schedule import DAYS, IST, active, remaining_seconds
import closing_stock_validation as validate
PORTAL = 'https://sanchuhq.gofrugal.com/RayMedi_HQ/index.do'


def window(now):
    if not active(now):
        raise RuntimeError('Allowed window is 11:00–13:00 IST on the 2nd through the 5th.')
    return previous_month(now)


def previous_month(now):
    end = now.date().replace(day=1) - timedelta(days=1)
    return end.replace(day=1), end


def budget(browser, run_day, *, trial_deadline=None):
    now = datetime.now(IST)
    if now.date() != run_day:
        raise RuntimeError('The original run date has ended.')
    if trial_deadline is None:
        window(now)
        left = remaining_seconds(now)
    else:
        left = trial_deadline - monotonic()
    if left <= 0:
        raise RuntimeError('The download window has ended.')
    return browser.ExportBudget(min(left, 480))


def only(browser, locator, label):
    return browser.one(locator, label)


def open_report(browser, context, tab, report_id):
    tab.goto(PORTAL, wait_until='domcontentloaded', timeout=45000)
    search = tab.get_by_role('navigation').get_by_role('textbox')
    deadline = monotonic() + 90
    while not search.first.is_visible():
        if monotonic() >= deadline:
            raise RuntimeError(f'GoFrugal Home did not load for {report_id}.')
        login = browser.login_frame(context)
        if login and not browser.AUTH_SUBMITTED:
            browser.automatic_login(login)
        tab.wait_for_timeout(250)
    only(browser, search, 'GoFrugal report search').fill(report_id)
    result = tab.get_by_role('listbox').get_by_role('option')
    result.first.wait_for(state='visible', timeout=15000)
    only(browser, result, 'matching report search result').click()
    deadline = monotonic() + 45
    while monotonic() < deadline:
        for frame in tab.frames:
            address = urlsplit(frame.url)
            if (address.scheme == 'https' and address.hostname == browser.HOST
                    and re.search(r'\breportid=' + report_id + r'(?:&|$)', unquote(frame.url), re.I)
                    and (frame.get_by_text('Main Filters', exact=True).first.is_visible()
                         or frame.locator('[title="Export Reports"]').first.is_visible())):
                return frame
        tab.wait_for_timeout(200)
    raise RuntimeError(f'Report {report_id} did not reach its filters or results.')


def select_all_shops(browser, frame, report_id):
    if report_id in ('30000004', '30000005', '40000256'):
        return

    def confirmed():
        chip = frame.get_by_role('listitem', name='All Shop Name', exact=True)
        return ['All Shop Name'] in browser.shop_snapshot(frame) or chip.count() == 1

    standard = frame.get_by_role('heading', name=re.compile(r'^Standard\b'))
    standard.wait_for(timeout=20000)
    placeholder = frame.locator('input[placeholder="Select Shop Name"]:visible')
    if report_id == '3130':
        print('Opening Purchase Return Standard filters after date selection.', flush=True)
        toggle = standard.locator('a')
        panel_heading = standard.locator('xpath=..')
        for control in (toggle, panel_heading, standard):
            if confirmed() or placeholder.is_visible():
                break
            if panel_heading.evaluate("el => el.classList.contains('collapsed')"):
                control.click()
            try:
                placeholder.wait_for(timeout=3000)
            except Exception:
                if not panel_heading.evaluate("el => el.classList.contains('collapsed')"):
                    break
        if not confirmed() and not placeholder.is_visible():
            try:
                placeholder.wait_for(timeout=4000)
            except Exception:
                details = frame.evaluate(r'''() => {
                    const heading = [...document.querySelectorAll('h4')].find(
                        el => /^Standard/.test(el.innerText.trim()));
                    const input = [...document.querySelectorAll('input[placeholder]')].find(
                        el => /shop/i.test(el.placeholder));
                    const compact = el => !el ? null : ({
                        tag: el.tagName, cls: String(el.className).slice(0, 90),
                        visible: Boolean(el.getClientRects().length),
                        expanded: el.getAttribute('aria-expanded')
                    });
                    return {heading: compact(heading), parent: compact(heading?.parentElement),
                        standardLink: compact(heading?.querySelector('a')),
                        standardParentLink: compact(heading?.parentElement?.querySelector('a')),
                        input: compact(input), placeholder: input?.placeholder,
                        inputParent: compact(input?.parentElement),
                        inputGrandparent: compact(input?.parentElement?.parentElement),
                        panel: compact(input?.closest('.panel-collapse'))};
                }''')
                print(f'Purchase Return accordion state: {details}', flush=True)
                raise
    elif not confirmed() and standard.evaluate("el => el.parentElement.classList.contains('collapsed')"):
        standard.click()
    deadline = monotonic() + 5
    while not confirmed() and monotonic() < deadline:
        if placeholder.is_visible():
            placeholder.click()
            menu = frame.get_by_text('All Shop Name', exact=True)
            menu.first.wait_for(timeout=10000)
            only(browser, menu, 'All Shop Name option').click()
            break
        frame.page.wait_for_timeout(200)
    if report_id == '3130' and not confirmed():
        details = frame.evaluate("""() => ({
            shopInputs: [...document.querySelectorAll('input[placeholder]')]
                .filter(el => /shop/i.test(el.placeholder))
                .map(el => ({visible: Boolean(el.getClientRects().length)})),
            shopWidgets: [...document.querySelectorAll('.select2-selection--multiple')]
                .filter(el => el.getClientRects().length)
                .map(el => ({allShops: /All Shop Name/.test(el.textContent),
                             choices: el.querySelectorAll('.select2-selection__choice').length})),
            standard: [...document.querySelectorAll('h4')]
                .find(el => /^Standard/.test(el.innerText.trim()))?.parentElement?.className || ''
        })""")
        print(f'Purchase Return shop controls: {details}', flush=True)
        raise RuntimeError('Purchase Return needs an explicit All Shop Name selection.')
    print('Checking All Shop Name again in the downloaded report header.', flush=True)


def date_field(frame):
    field = frame.locator('.sr-dateFilterName input[readonly]:visible')
    if field.is_visible():
        return field
    heading = frame.get_by_role('heading', name=re.compile(r'^Date\b'))
    try:
        field.or_(heading).first.wait_for(timeout=25000)
        if not field.is_visible():
            heading.click()
            field.wait_for(timeout=5000)
    except Exception:
        state = frame.evaluate("""() => [...document.querySelectorAll('.panel-heading')]
            .map(el => ({label: el.querySelector('h4')?.textContent.trim().slice(0, 50),
                         collapsed: el.classList.contains('collapsed'),
                         visible: Boolean(el.getClientRects().length)}))""")
        print(f'Date control accordion state: {state}', flush=True)
        raise
    return field


def calendar_apply(frame):
    return frame.locator('button.btn-sm:visible').filter(has_text=re.compile(r'^\s*Apply\s*$'))


def date_values(frame):
    return frame.locator('.sr-dateFilterName input[readonly]').evaluate_all(
        r"els => els.map(el => el.value.match(/\d{2}-\d{2}-\d{4}/g) || [])")


def confirm_dates(frame, *days):
    field = frame.locator('.sr-dateFilterName input[readonly]')
    expected = [day.strftime('%d-%m-%Y') for day in days]
    accepted = [expected, expected * 2] if len(days) == 1 else [expected]
    try:
        frame.wait_for_function(
            r"""accepted => [...document.querySelectorAll('.sr-dateFilterName input[readonly]')]
                .some(el => accepted.some(dates =>
                    JSON.stringify(el.value.match(/\d{2}-\d{2}-\d{4}/g)) === JSON.stringify(dates)))""",
            arg=accepted, timeout=7000)
    except Exception:
        print(f'GoFrugal date field expected {expected}; found {date_values(frame)}.', flush=True)
        raise
    if field.count() != 1:
        raise RuntimeError('The report date field is ambiguous.')


def last_month(frame, first, end):
    field = date_field(frame)
    print('Date field visible.', flush=True)
    field.click()
    selects = frame.locator('select.dropDown:visible')
    selects.nth(1).wait_for(timeout=10000)
    enable = frame.get_by_text('Enable From Date', exact=True)
    if selects.count() == 2 and enable.is_visible():
        enable.click(timeout=7000)
    preset = frame.get_by_role('button', name='Last Month', exact=True)
    preset.wait_for(timeout=10000)
    preset.click(timeout=7000)
    apply = calendar_apply(frame)
    if apply.is_visible():
        apply.click(timeout=7000)
    confirm_dates(frame, first, end)
    print('Previous-month date range confirmed.', flush=True)


def advanced_column(frame, name):
    frame.get_by_text('Select column', exact=True).filter(visible=True).click()
    item = frame.locator(f'li[data-value="{name}"]:visible')
    item.wait_for(timeout=7000)
    link = item.locator('a:visible, button:visible, [role="option"]:visible')
    (link if link.count() == 1 else item).click()


def advanced_condition(frame, wanted):
    label = frame.get_by_text('Select condition', exact=True).filter(visible=True)
    label.wait_for(timeout=7000)
    selection = label.locator(
        'xpath=ancestor::span[contains(concat(" ", normalize-space(@class), " "),'
        ' " select2-selection--single ")][1]')
    container = selection.locator(
        'xpath=ancestor::span[contains(concat(" ", normalize-space(@class), " "),'
        ' " select2-container ")][1]')
    native = container.locator('xpath=preceding-sibling::select[1]')
    wording = (r'^\s*is\s+not(?:\s+equal(?:\s+to)?)?\s*$' if wanted == 'is not'
               else r'^\s*last\s+month\s*$')
    pattern = re.compile(wording, re.I)
    if native.count() == 1 and native.is_enabled():
        match = native.locator('option').filter(has_text=pattern)
        if match.count() == 1:
            native.select_option(label=match.text_content().strip(), timeout=5000)
            return

    open_menu = frame.locator('.select2-container--open .select2-results:visible')
    selection.click()
    options = open_menu.get_by_text(pattern).filter(visible=True)
    try:
        try:
            open_menu.wait_for(timeout=2500)
        except Exception:
            expanded = container.evaluate("el => el.classList.contains('select2-container--open')")
            if not expanded:
                selection.press('Space')
        options.click(timeout=7000)
    except Exception:
        state = selection.evaluate(r"""el => {
            const container = el.closest('.select2-container');
            const original = container?.previousElementSibling;
            const safe = /^(?:(?:is|not|equal|equals|to|than|less|greater|between|like|start|end|with|contains|does|empty|blank|select|condition|last|this|next|month|week|year|day|today|yesterday|tomorrow|or|and)\s*)+$/i;
            const labels = nodes => [...nodes].map(node => node.textContent.trim())
                .filter(label => label.length < 45 && safe.test(label)).slice(0, 25);
            return {classes: container?.className, original: original?.tagName,
                    disabled: original?.disabled, optionCount: original?.options?.length,
                    labels: labels(original?.options || []),
                    menu: labels(document.querySelectorAll('.select2-results__option'))};
        }""")
        print(f'Advanced condition for {wanted}: {state}', flush=True)
        raise


def stock_calendar_state(frame):
    return frame.evaluate(r"""() => {
        const visible = el => Boolean(el.getClientRects().length);
        const date = text => text.trim().match(/\d{2}-\d{2}-\d{4}/g) || [];
        return {
            dropdowns: [...document.querySelectorAll('select.dropDown')].filter(visible).length,
            selectedDates: [...document.querySelectorAll('.sr-12date')]
                .filter(visible).flatMap(el => date(el.textContent)),
            activeDays: [...document.querySelectorAll('td.clickable.active, td.clickable.selected')]
                .filter(visible).map(el => el.textContent.trim())
                .filter(text => /^\d{1,2}$/.test(text)),
            applyButtons: [...document.querySelectorAll('button')]
                .filter(el => visible(el) && /^\s*Apply\s*$/.test(el.textContent))
                .map(el => String(el.className).slice(0, 80)),
        };
    }""")


def set_stock_date(browser, frame, day, *, immediate_apply):
    field = date_field(frame)
    field.click()
    end_date = frame.get_by_text('End Date', exact=True).filter(visible=True)
    end_date.wait_for(timeout=10000)
    calendar = end_date.locator(
        'xpath=ancestor::*[.//select and .//button[normalize-space(.)="Cancel"]'
        ' and .//button[normalize-space(.)="Apply"]][1]')
    selects = calendar.locator('select.dropDown:visible')
    selects.nth(1).wait_for(timeout=10000)
    if selects.count() != 2:
        raise RuntimeError('3434 requires a single End Date calendar.')
    labels = (day.strftime('%b'), str(day.year))
    date_label = calendar.locator('.sr-12date:visible')
    for index in (1, 0):
        control = selects.nth(index)
        if control.evaluate('el => el.selectedOptions[0]?.textContent.trim()') != labels[index]:
            control.select_option(label=labels[index])
    try:
        # Changing the dropdown updates End Date before the day grid can be used.
        month_year = day.strftime('%m-%Y')
        date_label.filter(has_text=re.compile(r'\b\d{2}-' + month_year + r'\b')).wait_for(timeout=5000)
        pick = calendar.locator('td.clickable:not(.off):visible').filter(
            has_text=re.compile(r'^\s*' + str(day.day) + r'\s*$'))
        cell = only(browser, pick, '3434 calendar day')
        wanted = day.strftime('%d-%m-%Y')
        if immediate_apply:
            cell.evaluate(r"""(el, wanted) => {
                const visible = node => Boolean(node.getClientRects().length);
                function applySelectedDate() {
                    const dates = [...document.querySelectorAll('.sr-12date')].filter(visible);
                    const buttons = [...document.querySelectorAll('button.btn-sm')].filter(button =>
                        visible(button) && button.textContent.trim() === 'Apply');
                    if (dates.length === 1 && dates[0].textContent.trim().includes(wanted)
                            && buttons.length === 1) {
                        buttons[0].click();
                    }
                }
                el.addEventListener('mousedown', event => event.preventDefault(), {once: true});
                document.addEventListener('click', event => {
                    if (!el.contains(event.target)) return;
                    applySelectedDate();
                    queueMicrotask(applySelectedDate);
                }, {once: true});
            }""", wanted)
            cell.click(timeout=6000)
            # Some GoFrugal redraws update the label only after the day click returns.
            # Apply in the same browser evaluation that verifies the date in the popup.
            applied = frame.evaluate(r"""wanted => {
                const visible = el => Boolean(el.getClientRects().length);
                const dates = [...document.querySelectorAll('.sr-12date')].filter(visible);
                const buttons = [...document.querySelectorAll('button.btn-sm')].filter(button =>
                    visible(button) && button.textContent.trim() === 'Apply');
                if (dates.length !== 1 || !dates[0].textContent.trim().includes(wanted)
                        || buttons.length !== 1) return false;
                buttons[0].click();
                return true;
            }""", wanted)
            if applied:
                print(f'Applied the selected 3434 calendar date: {day}.', flush=True)
        else:
            cell.evaluate("""el => el.addEventListener('mousedown',
                event => event.preventDefault(), {once: true})""")
            cell.click(timeout=6000)
            date_label.filter(has_text=re.compile(r'\b' + wanted + r'\b')).wait_for(timeout=5000)
            apply = calendar.get_by_role('button', name='Apply', exact=True)
            only(browser, apply, '3434 calendar Apply').dispatch_event('click', timeout=2500)
        confirm_dates(frame, day)
    except Exception:
        print(f'Stock calendar for {day}: {stock_calendar_state(frame)}', flush=True)
        raise
    print(f'Stock snapshot date confirmed: {day}.', flush=True)


def exclude_zero_stock(frame):
    frame.get_by_role('listitem', name='Filters', exact=True).click()
    frame.get_by_role('heading', name=re.compile(r'^Advanced\b')).click()
    frame.get_by_text('Select column', exact=True).filter(visible=True).click()
    column = frame.locator('li[data-value="Closing Qty"]:visible')
    search = frame.locator('.select2-search__field:visible')
    if search.count() == 1:
        search.fill('Closing Qty')
    column.click(timeout=7000)
    advanced_condition(frame, 'is not')
    value = frame.get_by_role('textbox', name='Enter Value', exact=True)
    value.fill('0')
    value.press('Tab')
    if value.input_value() != '0':
        raise RuntimeError('GoFrugal did not retain the Closing Qty exclusion.')
    print('Closing Qty is not 0 set in Advanced Filters.', flush=True)


def os_entry(browser, frame, export_budget):
    browser.apply_and_wait(frame, export_budget())
    frame.get_by_role('listitem', name='Filters', exact=True).click()
    frame.get_by_role('heading', name=re.compile(r'^Advanced\b')).click()
    advanced_column(frame, 'Trans Date')
    advanced_condition(frame, 'Last Month')


def export(browser, frame, target, remaining, *, fallback_csv=None):
    panel = frame.locator('.sr-exportDiv').filter(has_text=re.compile(
        r'\bExport as ' + target.suffix[1:] + r'(?!\w)', re.I))
    control = panel.get_by_role('button', name='Export', exact=True)
    if not control.is_visible():
        frame.locator('[title="Export Reports"]').click(timeout=remaining.milliseconds())
        control.wait_for(state='visible', timeout=min(15000, remaining.milliseconds()))
    received = []
    ctx = frame.page.context
    attached = []

    def listener(item):
        received.append(item)

    def attach_page(page):
        page.on('download', listener)
        attached.append(page)

    for p in ctx.pages:
        attach_page(p)
    ctx.on('page', attach_page)
    try:
        control.click(timeout=remaining.milliseconds())
        while not received:
            remaining.remaining()
            browser.pump(ctx)
        item = received[0]
        suffix = Path(item.suggested_filename).suffix.lower()
        if suffix == target.suffix:
            with browser.limited_save(remaining.remaining()):
                item.save_as(str(target))
        elif suffix == '.csv' and fallback_csv is not None:
            with browser.limited_save(remaining.remaining()):
                item.save_as(str(fallback_csv))
            print('GoFrugal returned CSV for the 3434 XLS export.', flush=True)
            return False
        elif suffix == '.zip':
            archive = target.with_suffix('.go-frugal-export.zip')
            try:
                with browser.limited_save(remaining.remaining()):
                    item.save_as(str(archive))
                with zipfile.ZipFile(archive) as package:
                    matches = [entry for entry in package.infolist()
                               if not entry.is_dir() and PurePosixPath(entry.filename).suffix.lower() == target.suffix]
                    if len(matches) != 1 or matches[0].file_size > 160 * 1024 * 1024:
                        raise RuntimeError('GoFrugal ZIP does not contain one usable stock export.')
                    with package.open(matches[0]) as source, target.open('wb') as output:
                        shutil.copyfileobj(source, output)
            finally:
                archive.unlink(missing_ok=True)
        else:
            safe_suffix = suffix if re.fullmatch(r'\.[a-z0-9]{1,8}', suffix) else 'unknown'
            print(f'Requested {target.suffix}; GoFrugal suggested {safe_suffix}.', flush=True)
            raise RuntimeError('GoFrugal suggested an unexpected download format.')
    finally:
        ctx.remove_listener('page', attach_page)
        for p in attached:
            p.remove_listener('download', listener)
    return True


def stock_csv_to_xls(csv_path, target, day):
    import xlwt

    with csv_path.open(encoding='utf-8-sig', newline='') as source:
        rows = csv.reader(source)
        company, report, address, header = (next(rows) for _ in range(4))
        title = ' '.join(report)
        if ('All Shop Name' not in title
                or not re.search(r'\bAs\s+On\s+' + day.strftime('%d-%m-%Y') + r'\b', title, re.I)):
            raise RuntimeError('The GoFrugal CSV fallback has the wrong date or shop scope.')
        fields = ('OUTLET NAME', 'Itemcode', 'Closing Qty', 'Stk Val WithoutTax')
        if not set(fields) <= set(header) or len(header) != len(set(header)):
            raise RuntimeError('The GoFrugal CSV fallback has unexpected report headers.')
        book = xlwt.Workbook(encoding='utf-8')
        sheet = book.add_sheet('Current Stock')
        numeric_columns = set(range(header.index('Opening Qty'),
                                    header.index('Stk Val WithoutTax') + 1))
        for row_index, row in enumerate((company, address, report, header)):
            for col_index, value in enumerate(row):
                sheet.write(row_index, col_index, value)
        outlet, item, qty = (header.index(name) for name in fields[:3])
        row_index = 4
        removed = 0
        for source_row, row in enumerate(rows, start=5):
            if not any(value.strip() for value in row):
                continue
            if len(row) != len(header):
                raise RuntimeError(f'Stock CSV row {source_row} has {len(row)} columns; expected {len(header)}.')
            if validate.label(row[outlet]) and validate.label(row[item]):
                if not validate.number(row[qty], 'Closing Qty'):
                    removed += 1
                    continue
            if row_index >= 65536:
                raise RuntimeError('More than 65,532 nonempty, nonzero rows remain for the XLS layout.')
            for col_index, value in enumerate(row):
                if value and col_index in numeric_columns:
                    value = float(validate.number(value, header[col_index]))
                sheet.write(row_index, col_index, value)
            row_index += 1
    print(f'Excluded {removed} zero-quantity detail rows from the XLS fallback.', flush=True)
    book.save(str(target))
    print(f'Converted the verified {day} stock CSV to XLS for the month-end package.', flush=True)


def csv_snapshot(path, end):
    filtered = path.with_suffix('.filtered')
    with path.open(encoding='utf-8-sig', newline='') as source, \
            filtered.open('w', encoding='utf-8-sig', newline='') as target:
        rows = csv.reader(source)
        writer = csv.writer(target)
        titles = []
        for row in rows:
            writer.writerow(row)
            if {'OUTLET NAME', 'Itemcode', 'Closing Qty', 'Stk Val WithoutTax'} <= set(row):
                cols = {v: i for i, v in enumerate(row)}
                break
            titles.extend(row)
        else:
            raise RuntimeError('Closing 3434 CSV headers are absent.')
        title = ' '.join(titles)
        if (not re.search(r'As\s+On\s+' + end.strftime('%d-%m-%Y'), title, re.I)
                or 'All Shop Name' not in title):
            raise RuntimeError('Closing 3434 CSV does not verify month-end and all shops.')
        data = defaultdict(lambda: [validate.ZERO, validate.ZERO])
        for row in rows:
            if len(row) <= max(cols[k] for k in ('OUTLET NAME', 'Itemcode', 'Closing Qty', 'Stk Val WithoutTax')):
                writer.writerow(row)
                continue
            outlet, item = (validate.label(row[cols[k]]) for k in ('OUTLET NAME', 'Itemcode'))
            if not outlet or not item:
                writer.writerow(row)
                continue
            qty = validate.number(row[cols['Closing Qty']], 'Closing Qty')
            if not qty:
                continue
            writer.writerow(row)
            entry = data[outlet, item]
            entry[0] += qty
            entry[1] += validate.number(row[cols['Stk Val WithoutTax']], 'Stk Val WithoutTax')
    return data, filtered


def verify_snapshots(opening, closing, csv_file, end):
    for report in (opening, closing):
        cols = validate.columns(report, ('Outlet Name', 'Itemcode', 'Closing Qty'))
        if any(validate.label(row[cols['Outlet Name']])
               and validate.label(row[cols['Itemcode']])
               and not validate.number(row[cols['Closing Qty']], 'Closing Qty')
               for row in report[3]):
            raise RuntimeError('A 3434 XLS still contains zero-quantity stock.')
    opening_stock, _ = validate.aggregate_snapshot(opening)
    closing_stock, _ = validate.aggregate_snapshot(closing)
    if not opening_stock or not closing_stock:
        raise RuntimeError('A 3434 XLS has no nonzero stock.')
    csv_stock, filtered = csv_snapshot(csv_file, end)
    if csv_stock != closing_stock:
        raise RuntimeError('The closing CSV differs from the closing XLS after ignoring zero quantities.')
    filtered.replace(csv_file)


def verify_batch(folder, csv_file, first, end):
    reports = validate.read_inputs(folder)
    opening, closing = validate.validate_dates(reports, first, end)
    for rid, sources in reports.items():
        if rid not in ('13033', '30000004', '30000005', '40000256'):
            if any('All Shop Name' not in report[1] for report in sources):
                raise RuntimeError(f'Report {rid} does not verify All Shop Name.')
    os_report = reports['3332'][0]
    columns = validate.columns(os_report, ('Outlet Name', 'Trans Date'))
    for row in os_report[3]:
        if validate.label(row[columns['Outlet Name']]):
            day = validate.field_date(row[columns['Trans Date']], os_report[4])
            if not first <= day <= end:
                raise RuntimeError('OS Entry export includes a transaction outside the previous month.')
    master, by_name = validate.load_master(reports['13033'][0])
    for definition in validate.MOVEMENTS:
        report = reports[definition[0]][0]
        validate.movement_totals(report, definition, master, by_name, first, end)
    validate.transit_statuses(reports['40000256'][0])
    verify_snapshots(opening, closing, csv_file, end)


def configure_report(browser, frame, rid, kind, first, end, opening_day, export_budget, attempt):
    if rid == '3434':
        opening = kind == 'Opening'
        set_stock_date(browser, frame, opening_day if opening else end,
                       immediate_apply=opening if attempt < 3 else not opening)
    elif rid not in ('3138', '3332'):
        last_month(frame, first, end)
    select_all_shops(browser, frame, rid)
    if rid == '3138':
        last_month(frame, first, end)
    elif rid == '3332':
        os_entry(browser, frame, export_budget)


def download_report(browser, context, tab, rid, kind, first, end, opening_day,
                    stage, stock_csv, export_budget):
    attempts = 5 if rid == '3434' else 2
    for attempt in range(attempts):
        try:
            frame = open_report(browser, context, tab, rid)
            print('Report page opened.', flush=True)
            if rid != '13033':
                configure_report(browser, frame, rid, kind, first, end, opening_day,
                                 export_budget, attempt)
            break
        except Exception:
            if attempt == attempts - 1:
                raise
            export_budget()
            print(f'Reopening {rid} {kind} to retry its filters.'.replace('  ', ' '), flush=True)
    if rid != '13033':
        browser.apply_and_wait(frame, export_budget())
    if rid == '3434':
        exclude_zero_stock(frame)
        browser.apply_and_wait(frame, export_budget())
    target = stage / f'{rid}_{kind + "_" if kind else ""}{first:%Y-%m}.xls'
    fallback = None
    if rid == '3434':
        fallback = stock_csv if kind == 'Closing' else stage.parent / '3434_opening_fallback.csv'
    print('Requesting XLS.', flush=True)
    native_xls = export(browser, frame, target, export_budget(), fallback_csv=fallback)
    if not native_xls:
        stock_csv_to_xls(fallback, target, opening_day if kind == 'Opening' else end)
        if kind == 'Opening':
            fallback.unlink()
    elif kind == 'Closing':
        print('Requesting closing 3434 CSV.', flush=True)
        export(browser, frame, stock_csv, export_budget())
    if kind == 'Closing':
        print('Closing 3434 CSV captured.', flush=True)
    if rid not in ('13033', '30000004', '30000005', '40000256'):
        report = validate.read_report(target.name, target.read_bytes())
        if 'All Shop Name' not in report[1]:
            raise RuntimeError(f'{rid} XLS does not verify All Shop Name.')
    print(f'{rid} XLS captured.', flush=True)


def main():
    from cloud_credentials import browser_options, credentials
    import gofrugal_download as browser
    from playwright.sync_api import sync_playwright

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--trial', action='store_true')
    parser.add_argument('--stock-only', action='store_true')
    args = parser.parse_args()
    if args.stock_only and not args.trial:
        parser.error('--stock-only requires --trial')
    os.umask(0o077)
    now = datetime.now(IST)
    if now.day not in DAYS:
        raise RuntimeError('The GoFrugal month-end workflow runs on the 2nd through the 5th IST.')
    first, end = previous_month(now) if args.trial else window(now)
    opening_day = first - timedelta(days=1)
    run_day = now.date()
    credentials('GOFRUGAL').clear()
    args.output.mkdir(parents=True, exist_ok=False)
    stage = args.output / 'xls'
    stage.mkdir()
    stock_csv = args.output / f'3434_Stock_{end}.csv'
    trial_deadline = monotonic() + 6600 if args.trial else None

    def export_budget():
        return budget(browser, run_day, trial_deadline=trial_deadline)

    movements = [('3130', '')] + [(code, '') for code in validate.EXPECTED
                                   if code not in ('3130', '3434')]
    snapshots = [('3434', 'Opening'), ('3434', 'Closing')]
    batches = [(f'3434 {kind}', [('3434', kind)]) for _, kind in snapshots]
    if not args.stock_only:
        batches.append(('remaining reports', movements))

    with sync_playwright() as p:
        for label, reports in batches:
            print(f'Opening a fresh GoFrugal session for {label}.', flush=True)
            with TemporaryDirectory(prefix='gofrugal-month-end-') as tmp:
                browser.ROOT = browser.PRIVATE = Path(tmp)
                browser.AUTH_SUBMITTED = False
                context = p.chromium.launch_persistent_context(
                    tmp, channel='chrome', headless=os.environ.get('GOFRUGAL_STOCK_HEADFUL') != '1',
                    accept_downloads=True, **browser_options())
                try:
                    context.set_default_timeout(15000)
                    tab = context.pages[0] if context.pages else context.new_page()
                    failures = []
                    for rid, kind in reports:
                        export_budget()
                        print(f'Downloading {rid} {kind}'.strip(), flush=True)
                        try:
                            download_report(browser, context, tab, rid, kind, first, end,
                                            opening_day, stage, stock_csv, export_budget)
                        except Exception as exc:
                            if isinstance(exc, RuntimeError) and 'stock_csv_to_xls' in {
                                    step.name for step in extract_tb(exc.__traceback__)}:
                                print(str(exc), flush=True)
                            location = ' → '.join(f'{step.name}:{step.lineno}' for step in
                                                  extract_tb(exc.__traceback__)
                                                  if step.filename == __file__)
                            print(f'{rid} {kind} failed ({type(exc).__name__}) at {location}.',
                                  flush=True)
                            failures.append(f'{rid} {kind}'.strip())
                            if args.stock_only and kind == 'Opening':
                                break
                    if failures:
                        print('Unverified GoFrugal exports: ' + ', '.join(failures), flush=True)
                        raise RuntimeError('One or more GoFrugal exports failed.')
                finally:
                    context.close()

    if args.stock_only:
        found = [validate.read_report(path.name, path.read_bytes())
                 for path in sorted(stage.glob('3434_*.xls'))]
        opening, closing = validate.validate_dates({'3434': found}, first, end)
        verify_snapshots(opening, closing, stock_csv, end)
    else:
        verify_batch(stage, stock_csv, first, end)
    export_budget()
    count = 2 if args.stock_only else 13
    print(f'Validated {count} XLS files and 1 closing 3434 CSV for {first:%Y-%m}.', flush=True)


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        frames = [f'{entry.name}:{entry.lineno}' for entry in extract_tb(error.__traceback__)
                  if Path(entry.filename).name == Path(__file__).name]
        print('Downloader stage: ' + ' → '.join(frames), file=sys.stderr)
        print(str(error) if isinstance(error, (RuntimeError, ValueError)) else
              f'Month-end download stopped ({type(error).__name__}).', file=sys.stderr)
        sys.exit(1)
