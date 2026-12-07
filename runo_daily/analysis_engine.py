#!/usr/bin/env python3
"""Madurai-only call analysis from a browser-downloaded Runo workbook."""

import argparse
import base64
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import io
from html.parser import HTMLParser
import os
from pathlib import Path
import re
import sys
from zoneinfo import ZoneInfo
from urllib.parse import unquote, urlsplit

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


IST = ZoneInfo("Asia/Kolkata")
NAMES = (
    "Sanchu Madurai",
    "Sanchu Madurai Petstore",
)
REQUIRED = (
    "Call Id", "Phone", "Call Start Date", "Call Type", "Call Tag",
    "Duration (in Sec)", "Caller ID", "Caller Name", "Caller Phone Number",
)
BUCKETS = ("<2 min", "2–<5 min", "5–<10 min", "10–<15 min", "15+ min")
RUNO_DOWNLOAD_HOST = "runo-call-crm.s3.ap-south-1.amazonaws.com"
RUNO_DOWNLOAD_NAME = "Runo Call CRM Calls and AI Insights Report.xlsx"
MAX_DOWNLOAD_BYTES = 30 * 1024 * 1024


class _ReportLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag.casefold() == "a":
            self.links.extend(value for key, value in attrs if key.casefold() == "href" and value)


def runo_download_links(body):
    parser = _ReportLinks()
    parser.feed(body or "")
    for link in parser.links:
        parsed = urlsplit(link)
        if (parsed.scheme == "https" and parsed.hostname == RUNO_DOWNLOAD_HOST
                and parsed.port in (None, 443) and parsed.username is None
                and parsed.password is None and parsed.path.startswith("/reports/")
                and unquote(parsed.path.rsplit("/", 1)[-1]) == RUNO_DOWNLOAD_NAME):
            yield link


def canonical(value):
    return " ".join(str(value or "").split()).casefold()


NAME_LOOKUP = {canonical(name): name for name in NAMES}


def group(name):
    return "Adyar" if "Adyar" in name else "Madurai"


def phone(value):
    digits = re.sub(r"\D", "", str(value or ""))
    # Indian customer numbers in Runo may contain +91 or the local 10 digits.
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    return digits


def bucket(minutes):
    if minutes < 2:
        return BUCKETS[0]
    if minutes < 5:
        return BUCKETS[1]
    if minutes < 10:
        return BUCKETS[2]
    if minutes < 15:
        return BUCKETS[3]
    return BUCKETS[4]


def parse_report(source):
    wb = load_workbook(source, read_only=True, data_only=True)
    try:
        if "Calls" not in wb:
            raise ValueError("The Runo workbook has no 'Calls' sheet")
        sheet = wb["Calls"]
        items = sheet.iter_rows(values_only=True)
        headings = next(items, ())
        index = {str(v).strip(): i for i, v in enumerate(headings) if v is not None}
        missing = set(REQUIRED) - set(index)
        if missing:
            raise ValueError("Missing Runo columns: " + ", ".join(sorted(missing)))
        calls = []
        dates = Counter()
        ids = set()
        for row_no, row in enumerate(items, 2):
            def cell(key):
                return row[index[key]] if index[key] < len(row) else None

            name = NAME_LOOKUP.get(canonical(cell("Caller Name")))
            if not name:
                continue
            start = cell("Call Start Date")
            if not isinstance(start, datetime):
                raise ValueError(f"Row {row_no}: invalid Call Start Date {start!r}")
            if start.tzinfo:
                start = start.astimezone(IST).replace(tzinfo=None)
            try:
                seconds = int(cell("Duration (in Sec)") or 0)
            except (ValueError, TypeError):
                raise ValueError(f"Row {row_no}: invalid Duration (in Sec)") from None
            if seconds < 0:
                raise ValueError(f"Row {row_no}: negative duration")
            call_id = str(cell("Call Id") or "").strip()
            if not call_id or call_id in ids:
                raise ValueError(f"Row {row_no}: blank or duplicate Call Id")
            ids.add(call_id)
            dates[start.date()] += 1
            calls.append({
                "id": call_id, "row": row_no, "name": name, "group": group(name),
                "caller_id": str(cell("Caller ID") or "").strip(),
                "line_phone": phone(cell("Caller Phone Number")),
                "customer": phone(cell("Phone")), "start": start,
                "end": start + timedelta(seconds=seconds), "seconds": seconds,
                "type": canonical(cell("Call Type")), "tag": canonical(cell("Call Tag")),
            })
        if not calls:
            raise ValueError("No calls for the selected Madurai Caller Names")
        return calls, dates
    finally:
        wb.close()


def analyze(calls, report_date, *, include_customer_returns=True):
    day_calls = sorted((c for c in calls if c["start"].date() == report_date), key=lambda c: (c["start"], c["id"]))
    if not day_calls:
        raise ValueError(f"No selected calls on {report_date}; available dates: " + ", ".join(sorted({str(c['start'].date()) for c in calls})))
    connected_by_line = defaultdict(list)
    responses_by_customer = defaultdict(list)
    for call in calls:
        if call["type"] in ("incoming", "outgoing") and call["seconds"] > 0 and call["caller_id"]:
            connected_by_line[call["caller_id"]].append(call)
        answered_return = (include_customer_returns and call["type"] == "incoming"
                           and call["tag"] == "answered" and call["seconds"] > 0
                           and call["start"].date() == report_date)
        if call["customer"] and (call["type"] == "outgoing" or answered_return):
            responses_by_customer[(call["group"], call["customer"])].append(call)
    for seq in responses_by_customer.values():
        seq.sort(key=lambda c: (c["start"], c["id"]))

    details = []
    for missed in (c for c in day_calls if c["type"] == "missed"):
        overlap = next((c for c in connected_by_line[missed["caller_id"]]
                        if c["id"] != missed["id"] and c["start"] <= missed["start"] < c["end"]), None)
        cutoff = missed["start"] + timedelta(minutes=15)
        responses = [c for c in responses_by_customer[(missed["group"], missed["customer"])]
                     if c["start"] > missed["start"]
                     and (c["type"] == "outgoing" or c["start"] <= cutoff)]
        first = next(iter(responses), None)
        connected = next((c for c in responses if c["seconds"] > 0 and c["tag"] == "answered"), None)
        customer_return = next((c for c in responses if c["type"] == "incoming"), None)
        outbound_attempt = next((c for c in responses if c["type"] == "outgoing"), None)
        minutes = (first["start"] - missed["start"]).total_seconds() / 60 if first else None
        details.append({"missed": missed, "overlap": overlap, "first": first,
                        "connected": connected, "minutes": minutes,
                        "customer_return": customer_return, "outbound_attempt": outbound_attempt,
                        "bucket": bucket(minutes) if minutes is not None else None})
    return day_calls, details


DAILY_TABS = ['Summary', 'Phone lines', 'Missed by Hour', 'Missed call detail', 'Inbound and callbacks']
MTD_TAB = 'MTD Call Details'


def write_mtd_sheet(wb, day, site_name, mtd):
    rows, missing = mtd
    ws = wb.create_sheet(MTD_TAB)
    ws.append([f'{site_name} | Incoming and missed | {day:%b %Y} through {day:%d %b} (IST)'])
    ws.append(['Unavailable source dates: ' + ', '.join(day.isoformat() for day in missing)
               if missing else 'Source dates verified for the full period.'])
    ws.append(['Call ID', 'Call start (IST)', 'Call type', 'Call tag', 'Duration (sec)',
               'Caller ID', 'Caller name', 'Line phone', 'Customer phone'])
    ws['A1'].font = Font(name='Aptos', size=14, bold=True, color='17365D')
    for cell, width in zip(ws[3], (38, 25, 16, 16, 17, 26, 32, 20, 20)):
        cell.font = Font(name='Aptos', size=10, bold=True, color='FFFFFF')
        cell.fill = PatternFill('solid', fgColor='17365D')
        ws.column_dimensions[cell.column_letter].width = width
    for row in rows:
        ws.append(row)
        for cell in ws[ws.max_row]:
            if cell.data_type == 'f':
                cell.data_type = 's'
        ws.cell(ws.max_row, 2).number_format = 'dd mmm yyyy hh:mm:ss'
    ws.freeze_panes = 'A4'
    ws.auto_filter.ref = f'A3:I{ws.max_row}'
    ws.sheet_view.showGridLines = False


def make_workbook(day_calls, details, report_date, target, *, site_name="Madurai", line_names=NAMES, mtd=None):
    coimbatore = site_name == "Coimbatore"
    wb = Workbook()
    summary = wb.active
    summary.title = "Summary"
    phone_lines = wb.create_sheet("Phone lines")
    hourly = wb.create_sheet("Missed by Hour")
    detail = wb.create_sheet("Missed call detail")
    evidence = wb.create_sheet("Inbound and callbacks")

    def inbound(calls):
        return sum(c["type"] == "incoming" and c["tag"] == "answered" for c in calls)

    def overlap(events):
        return sum(d["overlap"] is not None for d in events)

    def callback_measures(events):
        return [len(events), sum(d["first"] is not None for d in events),
                sum(d["connected"] is not None for d in events),
                *(sum(d["bucket"] == b for d in events) for b in BUCKETS),
                sum(d["first"] is None for d in events),
                sum(d["customer_return"] is not None and d["outbound_attempt"] is None for d in events)]

    def call_volume_row(label, calls, events):
        inbound_total, outbound_total = call_totals(calls)
        if coimbatore:
            return [label, len(calls), outbound_total, inbound_total, inbound(calls), len(events), overlap(events)]
        return [label, inbound(calls), len(events), inbound_total, overlap(events), outbound_total, len(calls)]

    def call_totals(calls):
        return sum(c["type"] in ("incoming", "missed") for c in calls), sum(c["type"] == "outgoing" for c in calls)

    summary.append([f"{site_name} Daily Runo Analysis" if coimbatore else "Daily Runo Analysis",
                    report_date.strftime("%d %b %Y")])
    summary.append([])
    summary.append(["Call volumes"])
    summary.append(
        ["Line", "Total Calls (Inbound + Outbound)", "Total Outbound Calls", "Total Inbound Calls",
         "Inbound answered", "Missed", "Possible busy overlap"] if coimbatore else
        ["Site", "Inbound answered", "Missed", "Total Inbound Calls", "Possible busy overlap",
         "Total Outbound Calls", "Total Calls (Inbound + Outbound)"]
    )
    labels = dict(zip(line_names, ("Hospital", "Petstore"))) if coimbatore else {site_name: site_name}
    field = "name" if coimbatore else "group"
    calls_by_line = {line: [c for c in day_calls if c[field] == line] for line in labels}
    misses_by_line = {line: [d for d in details if d["missed"][field] == line] for line in labels}
    for line, label in labels.items():
        summary.append(call_volume_row(label, calls_by_line[line], misses_by_line[line]))
    summary.append(call_volume_row("Total", day_calls, details))
    summary.append([])
    summary.append(["Callbacks to missed calls"])
    summary.append(["Site", "Missed", "Attempted", "Connected", *BUCKETS, "No callback found", "Customer return only"])
    for line, label in labels.items():
        summary.append([label, *callback_measures(misses_by_line[line])])
    summary.append(["Total", *callback_measures(details)])
    summary.append([])
    summary.append(["Busy overlap", "Answered call on the same Caller ID spans the miss; the cause remains unconfirmed."])
    summary.append(["Callback timing", "Matching uses the same customer number and the selected site. Customer returns must be answered within 15 minutes. Outbound attempts use the existing window."])
    summary.append(["Customer return only", "Missed calls covered by an answered inbound return with no outbound attempt found. Included in Attempted and Connected."])
    summary.append(["Day boundary", "Customer returns are checked within the reported IST day. Returns after midnight may be missing."])

    phone_lines.append(["Site", "Caller Name", "Line phone", "Inbound answered", "Missed",
                        "Inbound attempts", "Possible busy overlap", "Callback attempted", "Connected callback"])
    line_keys = []
    for name in line_names:
        numbers = sorted({c["line_phone"] for c in day_calls if c["name"] == name}) or [""]
        for line_number in numbers:
            line_keys.append((name, line_number))
            calls = [c for c in day_calls if (c["name"], c["line_phone"]) == (name, line_number)]
            events = [d for d in details if (d["missed"]["name"], d["missed"]["line_phone"]) == (name, line_number)]
            phone_lines.append([site_name, name, line_number or None, inbound(calls), len(events),
                                inbound(calls) + len(events), overlap(events),
                                sum(d["first"] is not None for d in events),
                                sum(d["connected"] is not None for d in events)])

    hourly.append(["Hour (IST)", "Hospital", "Petstore", "Coimbatore total"] if coimbatore else ["Hour (IST)", site_name])
    for hr in range(24):
        row = [f"{hr:02d}:00–{hr:02d}:59"]
        for site in (site_name,):
            events = [d for d in details if d["missed"]["group"] == site and d["missed"]["start"].hour == hr]
            if coimbatore:
                row.extend(sum(d["missed"]["name"] == name for d in events) for name in line_names)
            row.append(len(events))
        hourly.append(row)
    hourly.append([])
    hourly.append(["Cell color", "Blue: hospital", "Green: Petstore"])
    hourly.append(["Grey: both lines missed in that hour"])
    for hr in range(24):
        for site_idx, site in enumerate((site_name,), start=2):
            names = {d["missed"]["name"] for d in details
                     if d["missed"]["group"] == site and d["missed"]["start"].hour == hr}
            if names:
                color = "E7E9ED" if len(names) > 1 else "DCEBFA" if f"Sanchu {site}" in names else "E0F1DF"
                hourly.cell(hr + 2, site_idx).fill = PatternFill("solid", fgColor=color)

    detail.append(["Missed Call Id", "Site", "Caller Name", "Line phone", "Customer Phone", "Missed start (IST)",
                   "Busy overlap?", "Overlapping Call Id", "Overlapping start", "Overlapping end",
                   "First callback start", "First callback gap (min)", "Gap band", "First callback status",
                   "First callback Caller Name", "First callback line phone", "First callback Call Id", "Connected callback start",
                   "Connected callback gap (min)", "Connected callback Call Id", "First callback direction",
                   "Answered customer return (IST)", "Customer return Call Id", "Follow-up status"])
    for d in details:
        m, o, f, c = (d[k] for k in ("missed", "overlap", "first", "connected"))
        detail.append([m["id"], m["group"], m["name"], m["line_phone"], m["customer"], m["start"], "Yes" if o else "No",
                       o["id"] if o else None, o["start"] if o else None, o["end"] if o else None,
                       f["start"] if f else None, round(d["minutes"], 2) if f else None,
                       d["bucket"], f["tag"] if f else None, f["name"] if f else None,
                       f["line_phone"] if f else None, f["id"] if f else None, c["start"] if c else None,
                       round((c["start"] - m["start"]).total_seconds() / 60, 2) if c else None,
                       c["id"] if c else None, f["type"] if f else None,
                       d["customer_return"]["start"] if d["customer_return"] else None,
                       d["customer_return"]["id"] if d["customer_return"] else None,
                       "Connected" if c else "Attempted, no connection" if f else "No callback found"])

    if coimbatore:
        for row in detail.iter_rows():
            values = [cell.value for cell in row]
            values.insert(6, values.pop())
            for cell, value in zip(row, values):
                cell.value = value
    else:
        detail.delete_cols(24)

    evidence.append(["Call Id", "Site", "Caller Name", "Line phone", "Customer Phone", "Call start (IST)",
                     "Call Type", "Call Tag", "Duration (sec)", "Role", "Source row"])
    callback_calls = {c["id"]: c for d in details for c in (d["first"], d["connected"]) if c}
    customer_returns = {d["customer_return"]["id"] for d in details if d["customer_return"]}
    evidence_calls = sorted({c["id"]: c for c in day_calls if c["type"] in ("incoming", "missed")}.values(),
                            key=lambda c: (c["start"], c["id"]))
    evidence_calls = sorted({c["id"]: c for c in [*evidence_calls, *callback_calls.values()]}.values(),
                            key=lambda c: (c["start"], c["id"]))
    for c in evidence_calls:
        if c["id"] in customer_returns:
            role = "Answered customer return"
        elif c["type"] == "incoming" and c["tag"] == "answered":
            role = "Inbound answered"
        elif c["type"] == "missed":
            role = "Missed inbound"
        elif c["id"] in callback_calls:
            role = "Related outbound callback"
        else:
            continue
        evidence.append([c["id"], c["group"], c["name"], c["line_phone"], c["customer"], c["start"],
                         c["type"], c["tag"], c["seconds"], role, c["row"]])
    second_summary_header = 10 if coimbatore else 9
    for ws in wb:
        ws.sheet_view.showGridLines = False
        ws.freeze_panes = "A2" if ws != summary else None
        for header_row in ((4, second_summary_header) if ws == summary else (1,)):
            for cell in ws[header_row]:
                if ws == summary and cell.column > (7 if header_row == 4 else 11):
                    continue
                cell.fill = PatternFill("solid", fgColor="17365D")
                cell.font = Font(name="Aptos", size=10, bold=True, color="FFFFFF")
                cell.alignment = Alignment(vertical="center", wrap_text=True)
            ws.row_dimensions[header_row].height = 28
        for col in ws.columns:
            letter = get_column_letter(col[0].column)
            maxlen = max(len(str(c.value or "")) for c in col[: min(len(col), 30)])
            ws.column_dimensions[letter].width = min(max(15, maxlen + 2), 46)
        if ws == summary:
            ws.auto_filter.ref = None
        elif ws == hourly:
            ws.auto_filter.ref = "A1:D25" if coimbatore else "A1:B25"
        else:
            ws.auto_filter.ref = f"A1:{get_column_letter(ws.max_column)}{ws.max_row}"
        for row in ws.iter_rows(min_row=2):
            for cell in row:
                if not cell.font.bold:
                    cell.font = Font(name="Aptos", size=10, color="1F2937")
                if isinstance(cell.value, datetime):
                    cell.number_format = "dd mmm yyyy hh:mm:ss"
    summary["A1"].font = Font(name="Aptos Display", size=15, bold=True, color="17365D")
    for row_no in (3, second_summary_header - 1):
        summary.cell(row_no, 1).font = Font(name="Aptos", size=11, bold=True, color="17365D")
    for row_no in ((7, 13) if coimbatore else (6, 11)):
        for cell in summary[row_no][:7 if row_no == (7 if coimbatore else 6) else 11]:
            cell.font = Font(name="Aptos", size=10, bold=True, color="17365D")
    summary.column_dimensions["A"].width = 23
    summary.column_dimensions["B"].width = 20
    summary.column_dimensions["C"].width = 18
    summary.column_dimensions["D"].width = 20
    summary.column_dimensions["E"].width = 25
    for col in range(6, 12):
        summary.column_dimensions[get_column_letter(col)].width = 18
    hourly.column_dimensions["A"].width = 25
    hourly.column_dimensions["B"].width = 20
    hourly.column_dimensions["C"].width = 20
    detail.column_dimensions["E"].width = 20
    for col in (("F", "G", "J", "K", "L", "S", "W") if coimbatore else ("F", "I", "J", "K", "R", "V")):
        detail.column_dimensions[col].width = 24
    if coimbatore:
        detail.column_dimensions["G"].width = 29
    evidence.column_dimensions["E"].width = 20
    evidence.column_dimensions["F"].width = 24
    if mtd is not None:
        write_mtd_sheet(wb, report_date, site_name, mtd)
    target.parent.mkdir(parents=True, exist_ok=True)
    wb.save(target)


def main():
    parser = argparse.ArgumentParser(description="Madurai Runo analysis from a downloaded workbook")
    parser.add_argument('--input', required=True, type=Path)
    parser.add_argument('--output-dir', required=True, type=Path)
    parser.add_argument('--date', required=True)
    args = parser.parse_args()
    day = datetime.strptime(args.date, '%Y-%m-%d').date()
    calls, dates = parse_report(args.input)
    if set(dates) != {day}:
        raise ValueError('Selected Madurai calls do not cover solely the requested date.')
    day_calls, details = analyze(calls, day)
    output = args.output_dir / ('Daily Runo Analysis ' + str(day) + '.xlsx')
    if output.exists():
        output = args.output_dir / ('Daily Runo Analysis ' + str(day) + ' - test ' + datetime.now().strftime('%Y%m%d-%H%M%S-%f') + '.xlsx')
    make_workbook(day_calls, details, day, output)
    print('CREATED:', output, flush=True)
    print('MADURAI:', len(day_calls), 'calls;', sum(c['type']=='incoming' and c['tag']=='answered' for c in day_calls),
          'answered inbound;', len(details), 'missed;', sum(d['overlap'] is not None for d in details), 'possible busy overlaps', flush=True)

if __name__ == '__main__':
    try: main()
    except Exception as exc:
        print('ANALYSIS HELD: ' + str(exc), file=sys.stderr)
        sys.exit(1)
