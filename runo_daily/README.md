# Runo Daily — Madurai and Madurai Petstore

Confirmed scope: **Sanchu Madurai** and **Sanchu Madurai Petstore**. Continue daily;
the Sales WhatsApp automation's 20 November cutoff does not apply to Runo.

Target architecture: fetch yesterday's data and perform analysis in GitHub before
06:00 IST; download the completed files when the Mac logs in. GitHub scheduled
runs are not guaranteed to start at an exact minute. Start preparation before 6 AM
and make the Mac downloader wait for a verified finished artifact.

## Current stage: read-only API access check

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

**Not enabled yet:** daily scheduling, workbook analysis via API and Mac automatic
download. A passing access check proves field/schema/date coverage only. We still
need to compare one day's API results with the usual Calls (All) + AI Insights
Excel export before treating either the counts or the analysis as equivalent.
The call-log API documentation does not establish that AI transcript/insight
fields from that export are available. No substitute data is invented.

The Runo workflow is independent of Sales and has no automatic triggers while
the API and export equivalence remain unverified. It uses the existing private
repository, so the Mac's repository-scoped read token can be reused later without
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
Only after the live output passes should the ongoing 6 AM preparation and local
login downloader be installed. The existing Sales workflow remains unchanged.
