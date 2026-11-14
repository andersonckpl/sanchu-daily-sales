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
