# GitHub cloud trial

## Image-build test

The current masters and targets were validated, encrypted and approved for
upload to this private repository as `encrypted/cloud-masters.fernet`.
Add the separately supplied
44-character key as repository secret **SANCHU_CLOUD_MASTER_KEY**. Never commit
the plaintext key or ZIP. The bundle hash pins the exact approved upload.

The **Cloud scorecard image test (no send)** uses that key, fresh website
logins and full previous-month/current-month exports. Vetbuddy exports are
split into at most 30 days. It calls the existing scorecard calculations and
mapping checks, then renders a PNG only after business validation passes.
It enforces the 20 November inclusive India-time cutoff, including a check
after browser waits. An India-date rollover holds the output.

Only the validated PNG and small status summary are retained for one day.
Plain masters, raw exports, workings and browser profiles are temporary and
are not uploaded as artifacts. There is no WhatsApp import, send, recipient
configuration, send-ledger change, or recurring cloud schedule in this test.

Live downloads already passed separately on 14 November: Vetbuddy XLS for
13 November (131 lines), and GoFrugal CSV (208 all-unit / 19 Madurai lines).
The full-range image build passed on 14 November in Actions run 43583319919.
Fresh exports covered 1 October through 13 November; the 13 November image
validated with sales 35,000.52 and 25 walk-ins, zero review issues. The image
and summary artifact used 264,445 bytes with one-day retention. All 21 code
checks passed. The Mac schedule remains active; cloud WhatsApp and recurring
delivery are still pending.

The first cloud check uses a standard Linux GitHub-hosted runner. It installs
the pinned project dependencies, runs the existing regression checks, starts
headless Google Chrome and opens the unauthenticated Vetbuddy and GoFrugal
entry pages. It never imports the downloaders or WhatsApp sender, supplies
credentials, submits a form, requests a report or changes the Mac schedule.

The check starts on this pull request. After merge it can also be started from
Actions > Cloud compatibility check (no send) > Run workflow. It has a
10-minute timeout and saves only a tiny result JSON for one day. It does not
save browser profiles, screenshots, business reports or dependency caches.

A green check establishes browser startup and unauthenticated connectivity
only. It does not establish working logins, report exports or WhatsApp delivery.
An HTTP 200 can also contain a challenge page: authenticated tests must follow.

## Remaining setup

The separate **Cloud login and download test (no send)** workflow now reads
the four repository secrets `VETBUDDY_USERNAME`, `VETBUDDY_PASSWORD`,
`GOFRUGAL_USERNAME` and `GOFRUGAL_PASSWORD`. Each downloader receives only its
own pair. It uses a fresh Linux profile to download and validate yesterday's
one-day export, with no login retry loop. Raw reports and profiles are removed
when the test ends. Only small status/count summaries are retained for one
day. This is not a full-range image build or a delivery test.

The cloud flag is explicit and also requires GitHub Actions on Linux. Without
that flag the existing Mac credential modules continue to use Keychain.
The Mac update/deployment command is not invoked by either workflow.

1. Supply Vetbuddy and GoFrugal credentials through GitHub Actions secrets.
   Their values are never read back by the connector or committed to Git.
2. Securely provide the existing service/item/doctor masters and targets.
   They are excluded from source control and absent from GitHub.
3. Adapt credential loading and run a fresh cloud report/image test with no
   messaging. Preserve the established business rules and validate totals.
4. Link a separate cloud WhatsApp browser and test restoring its encrypted
   session between fresh runners. GitHub artifacts are not a secret store:
   browser session material must be encrypted before upload, with the key
   held separately in Actions secrets. Never use cache for the send ledger.
5. Test one explicitly authorized delivery, then disable Mac delivery before
   enabling the cloud schedule. Use one durable attempt record and block
   retries after an uncertain send. Do not enable parallel Mac/cloud sends.

No recurring cloud schedule or WhatsApp delivery is installed by this change.
The existing 20 November 2026 inclusive cutoff remains. All future cloud
entry points must enforce the cutoff in India time as well.

## Free allowance

The account screenshot on 14 November shows $12 included Actions compute and
0.5 GB (500 MB) Actions storage. These are separate allowances, not a 50 GB
always-on server. Runtime must be measured after the first job. Keep paid
overage disabled in account billing; workflow timeouts alone cannot cap total
account spending. One-day artifact retention limits stored output but does
not make repeated runs free.

The code repository remains private. No Supabase or Google Drive resources
are changed by this initial GitHub-only check.
