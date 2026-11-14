# Sanchu Daily Sales

Private source code for the working Madurai daily sales WhatsApp automation.

The Mac starts at **10:10 AM IST**, downloads fresh Vetbuddy and GoFrugal
reports, validates the sources, runs the service self-check, builds yesterday's
scorecard and sends once to the existing verified recipient.

**Authorized run window ends on 20 November 2026, inclusive. There is no
preparation or send from 21 November IST.** The final scheduled run on the
20th prepares the 19 November sales report. It does not include a run on the
21st for 20 November sales.

## What GitHub does

This repository stores code, documentation and change history. GitHub Actions
now has verified cloud compatibility, fresh login/download and image-build
tests. On 14 November the cloud built the 13 November scorecard from fresh
full-range exports: sales 35,000.52, 25 pet walk-ins and zero review issues.
See [cloud setup](CLOUD_SETUP.md) for the test workflows and remaining steps.

Automatic WhatsApp delivery still runs on the existing Mac. Cloud WhatsApp
linking/session restoration and the cloud daily schedule are not yet installed.
The cloud image test prepares output only; it does not send a message.

The working Mac keeps its Keychain, linked browser sessions, recipient details,
masters, targets, reports and send history. Cloud website credentials are
separate GitHub Actions secrets. With explicit user approval, current masters
and targets are stored as authenticated ciphertext in this private repository;
the decryption key is a separate repository secret. Plaintext business files,
passwords, browser profiles and send history remain excluded from source control.

## Apply the reviewed update on the Mac

Download or clone this project into a separate folder, such as:
`~/Documents/Automations/sanchu-daily-sales`.

From that project folder, run:

```bash
bash apply_update.sh
```

The updater checks the installed code against the reviewed versions, backs up
changes, transfers the existing recipient pin into a local ignored file and
updates the scheduled runtime. It does not copy or reset state, install a new
Python environment, request new login credentials, run a report or send.

Expected final line includes `ACTIVE THROUGH: 20 November 2026 inclusive`.
Until that command succeeds on the Mac, the old 18 November cutoff remains.

The execution folder remains:
`~/Library/Application Support/SanchuDailySalesWhatsApp`.
Keep the working local `Masters`, `scorecard_targets.json`, profiles and send
records there. This project alone cannot initialize a new Mac: those local
assets and verified logins are deliberately absent.

## Normal operation

Keep the Mac awake, logged in and online at 10:10 AM. A calendar trigger missed
during sleep can run on wake. A trigger missed while shut down is not
automatically replayed on startup. There is no historical daily backfill.

To start the normal job manually within the authorized dates:

```bash
launchctl kickstart "gui/$(id -u)/com.sanchu.dailysales.run"
```

This uses the existing normal date/recipient duplicate guard. Do not clear send
history after an uncertain outcome. Inspect the recipient phone first.

Logs:

```bash
tail -n 50 "$HOME/Library/Logs/DailySalesWhatsApp.run.log"
tail -n 20 "$HOME/Library/Logs/DailySalesWhatsApp.run.error.log"
```

## Updating code later

Review a code change in GitHub, update your local checkout, then explicitly run
`bash apply_update.sh`. Downloading or pushing code alone does not deploy it.
The scheduled pipeline never pulls unreviewed code automatically.

Read [the beginner guide](GITHUB_BEGINNER_GUIDE.md) for the first GitHub upload.

## Checks and known limits

The consolidated project includes Vetbuddy v8, GoFrugal v6, the automatic
service mapping checks and the grouped-image WhatsApp confirmation fix tested
on 14 November. Source categories must match approved rules to resolve a new
service. Unclear classifications remain a review hold. Receipt-free incoming
images are not treated as outgoing. An observed outgoing image is distinct
from an explicit Delivered/Read receipt.

Run local tests with Python 3.9 or later:

```bash
python3 -m unittest discover -s tests -v
```

The tests do not log in, download business data or send messages. Website
changes and network/session failures can still require attention.
