# Runo Daily — Madurai and Madurai Petstore

Confirmed scope: **Sanchu Madurai** and **Sanchu Madurai Petstore**. Continue daily;
the Sales WhatsApp automation's 20 November cutoff does not apply to Runo.

Target architecture: fetch yesterday's data and perform analysis in GitHub before
06:00 IST; download the completed files when the Mac logs in. GitHub scheduled
runs are not guaranteed to start at an exact minute. Start preparation before 6 AM
and make the Mac downloader wait for a verified finished artifact.

## Current status

The live API comparison and workbook build passed for 13 November. Daily cloud
processing is scheduled for 05:30 IST. Install the Mac downloader using the
instructions below to enable automatic local downloads after 06:00.

## Initial read-only API access check

Runo's official documentation exposes `GET /v1/user` and `GET /v1/call/logs`, using
an `Auth-Key` header. The call-log endpoint accepts past dates and pages of at most
100 records. This avoids relying on the Mac-only Swift OCR / Flutter form script.

Official sources:
- https://docs.runo.in/
- https://docs.runo.in/openapi.yaml

The check reads company users and all pages for yesterday. It requires the two
selected users, phone mappings, unique call IDs, timestamps within the requested
India day and consistent page totals. It publishes **only safe counts/status**;
customer records, phone numbers, API keys and raw API responses are not artifacts.
It does not create report requests, send messages or change any Runo/Mac schedule.

## One-time setup

1. In the Runo **Admin Web Application**, generate or locate the API key. Menu
   availability depends on the account; if it is absent, ask your Runo admin or
   support whether API access is enabled on the existing plan. Do not purchase an
   upgrade as part of this check, and do not paste the key into chat.
2. In the private `andersonckpl/sanchu-daily-sales` repository, open **Settings >
   Secrets and variables > Actions > New repository secret**. Name:
   `RUNO_API_KEY`. Value: the Runo key, not the GitHub download token.
3. Open **Actions > Runo API access check (read only) > Run workflow > main** once.
4. After completion, inspect its `runo-api-access-result` artifact containing
   `Runo_API_Check.json`. Raw calls are retained in process memory only.

A passing access check proves field/schema/date coverage only. The separate
comparison below checks one day's API results against the usual Calls (All) + AI
Insights Excel export before using the API for analysis.
The call-log API documentation does not establish that AI transcript/insight
fields from that export are available. No substitute data is invented.

The access-check workflow is independent of Sales and remains manual-only.
It uses the existing private repository, so the Mac's repository-scoped read token can be reused without
changing the Sales sender or its schedule.

## Supplied 13 November export comparison

The user's reference export contains 929 calls, including 75 Madurai calls and
no Petstore call rows. All 374 unanswered calls across the export have numeric
zero durations. This alone does not establish which API calls have null durations.

`reference_2026-11-13.json` contains only aggregate SHA-256 fingerprints and counts,
not call IDs, user IDs, customer names, phone numbers or individual call records.
The original workbook is not uploaded into GitHub. Fingerprints cover exact call
sets, zero-duration IDs, positive durations, caller mappings, times, types and tags,
both for all calls and for the selected units.

Run **Actions > Runo compare API with supplied export > Run workflow > main**.
It queries **13 November explicitly**, even if the current India date has changed.
It compares direct API fields and a separate hypothesis: null durations represent
zero talk time, and null tags can be inferred from call type and talk time. Only
equality of every fingerprint supports that hypothesis for this supplied day.
A missing duration on a positive-duration source call cannot pass this comparison.
Production preflight still rejects missing durations; this test changes no daily
normalization, report request or schedule. Its artifact contains only comparison
booleans, counts and missing-duration categories.

## Reference outcome and workbook build

The live comparison found 944 API entries, of which 15 had no call type and no
duration. The remaining 929 phone calls matched the supplied export's IDs,
timestamps, caller IDs, durations and normalized tags, including the 75 selected
Madurai calls. Production now excludes **only** entries with both missing type
and missing duration. An unknown nonempty type, a real phone call with missing
duration, or an ambiguous zero-duration outgoing tag still causes a hold.

`analysis_engine.py` is an unchanged copy of the previously supplied Madurai
analysis engine. `cloud_build.py` converts verified API calls into that engine's
inputs. The raw API response stays in memory; outputs are the five-sheet analysis
workbook, a selected-unit call-data CSV and a checksum/result manifest. The CSV
contains call records and is retained privately with the workbook for two days.
It is explicitly API-derived, with no claim of containing the Excel export's AI
transcripts or other AI-only columns.

Run **Actions > Runo cloud workbook build (no send) > Run workflow > main** with
date **2026-11-13** for the first build. That build also checks customer/line-phone
fingerprints and the original engine's summary measures against the uploaded
export. No daily schedule or Mac downloader is enabled by this manual build.
The live workbook build passed for 13 November, including the additional phone
fingerprints and original analysis measures. The output artifact's saved hashes
and workbook totals were independently checked after download.

## Daily cloud processing and Mac installation

The cloud workflow is scheduled at **05:30 IST daily**, aiming for completion by
06:00. It uses yesterday in India time, has no November cutoff and keeps only the
approved private workbook, selected-unit CSV and manifest for two days. GitHub
scheduled starts can be delayed; the Mac waits for completion instead of taking
an older file. For manual builds, leave the date blank for yesterday.

Download the current repository ZIP, unzip, then run **setup_runo_cloud.sh** on
the Mac using the existing Sales Python environment. No package install, Runo
browser login or local analysis is needed. It reuses the repository read-only
GitHub token in Mac Keychain. For the initial verified artifact, append:

```text
--verify-date 2026-11-13
```

The installer checks workflow/Keychain access, downloads and validates that
report, then installs the independent `com.sanchu.runocloud.download` LaunchAgent:
login, 06:00 and every five minutes while logged in/awake. Normal daily downloads
start at 06:00 IST and select yesterday only. Successful downloads are recorded
by date and checksum, so the next checks do not repeat network requests.

Real files live under:
`~/Library/Application Support/SanchuRunoCloud/Output/`.
The installer creates a shortcut at:
`~/Documents/Automations/Runo Analysis/Cloud/`.
Existing files that differ are preserved in the runtime's `previous-files/`
before replacement. Existing Runo profiles, older schedules, WhatsApp send
history and the Sales LaunchAgent are unchanged.

Success must say **RUNO DOWNLOADED** (or ALREADY DOWNLOADED for a verified existing
file), then **RUNO CLOUD DOWNLOAD ENABLED**. WAITING means the requested date's
artifact is not ready, not proof of file delivery. The installer still enables
future checks after a WAITING result.

Logs: `~/Library/Logs/RunoCloud.download.log` and
`~/Library/Logs/RunoCloud.download.error.log`.

### Token expiry

The ongoing Runo job outlives the Sales trial. If the shared GitHub token expires
on 21 November, renew it before then with a longer expiry and the same single
repository **Actions: Read-only** permission. Run `setup_runo_cloud.sh
--renew-token` and paste the replacement only in the hidden Terminal prompt.
This replaces the shared download token without changing Sales scheduling.
API responses report token expiry in Terminal when GitHub supplies that header.

## Optional local WhatsApp workbook delivery

Run `setup_runo_whatsapp.sh --phone +<country-code-and-number> --name "<exact chat name>"`
from the downloaded repository on the existing Mac. Recipient details stay in the
local Runo runtime, not in GitHub. Setup opens that explicit phone's chat using
the existing Sales WhatsApp profile. Verify the contact number, review the exact
workbook preview, type SEND for one live test and RECEIVED after the recipient
confirms receipt. Only then is automatic Runo document delivery enabled.

The existing Runo login/five-minute downloader sends only yesterday's validated
`Daily Runo Analysis YYYY-MM-DD.xlsx`, including when it was already downloaded.
It never sends the CSV, an older report or an unverified edited workbook. Manual
`--date` and `--download-only` downloader checks never send. Runo has no November
cutoff. Its separate `.whatsapp-runo/delivery-ledger.json` records each report
date/recipient before clicking Send once. Pending/failed messages are not success;
Chrome waits up to three minutes for sent/delivered/read. An uncertain attempt is
retained and blocks automatic resend. Sent is distinct from recipient delivery.

The browser lock is shared with Sales to avoid concurrent profile use. A busy
profile defers before any attempt. Existing Sales recipients, history and
schedules are unchanged. This document flow needs its initial on-Mac live test;
unit tests do not establish the current WhatsApp UI's behavior.
