# GitHub image preparation, Mac WhatsApp delivery

GitHub prepares yesterday's scorecard at approximately 09:40 IST on 15–20 November
2026. GitHub schedules may be delayed. The validated PNG and its checksum are kept
in the private Actions artifact for one day. No cloud WhatsApp login is used.

On the existing Mac, the hybrid installer replaces the **same** normal LaunchAgent
`com.sanchu.dailysales.run`. It checks at login, at 10:10 and every five minutes
while awake. Before 10:10 it does nothing. If the image is not ready it waits for
the next check. It sends only yesterday's report for the current delivery day,
never a backlog. Closing the lid, shutting down or logging out prevents sending.
After 20 November it disables the hybrid LaunchAgent on its next invocation.

The existing recipient configuration, recipient pin, WhatsApp Chrome profile and
normal delivery ledger stay in place. An existing attempt, including an uncertain
attempt, blocks all further normal sends for that day. The send routine is the
existing locally tested routine; it still stops if WhatsApp requires relinking.
No duplicate key reset or extra test-send allowance is introduced.

## One-time token setup

1. On GitHub open **Settings > Developer settings > Personal access tokens >
   Fine-grained tokens > Generate new token**:
   https://github.com/settings/personal-access-tokens/new
2. Name: `Sanchu Mac image download`. Resource owner: `andersonckpl`.
3. Choose **Only select repositories**, then **sanchu-daily-sales**.
4. Under repository permissions set **Actions: Read-only**. Metadata read access
   is automatically included. No write permissions are needed.
5. Set expiry after 20 November 2026 (for example 21 November), then generate and
   copy the token. Paste it only into the helper's hidden Terminal prompt, not into
   chat or a repository file. The helper stores it in its own Mac Keychain item;
   it is never passed in shell arguments.

## Install and enable on the existing Mac

Download the current private repository ZIP, unzip it, type `bash ` in Terminal,
drag **enable_hybrid.sh** from that new folder into Terminal, and press Return.
Use the Mac with the already working Daily Sales WhatsApp runtime. No dependency
installation or new WhatsApp linking is required. Approve login Keychain access
if macOS asks. The helper verifies Actions access and the existing recipient,
backs up helper files and the old LaunchAgent, then enables the replacement job.
It may send today's image if after 10:10 and no normal attempt exists today.
**Success must say `HYBRID ENABLED`.** Until that appears, don't assume local
catch-up delivery has been installed.

To validate without replacing the schedule, run the same helper with
`--check-only`. This installs only bridge code/token and reads the cloud image;
it does not upload, send or change the ledger/schedule.

## Check today without sending

GitHub's scheduled preparation starts on 15 November. For a 14 November read-only
bridge check, manually run **Actions > Daily cloud scorecard (no WhatsApp) >
Run workflow > main** once and wait for it to finish. Then use:

```bash
cd "$HOME/Library/Application Support/SanchuDailySalesWhatsApp"
.venv-vetbuddy/bin/python hybrid_delivery.py --check-only
```

Expected: `HYBRID CHECK PASSED`. A `WAITING` message means today's successful
image artifact is not ready; it is not proof of end-to-end delivery.

Logs remain `~/Library/Logs/DailySalesWhatsApp.run.log` and
`~/Library/Logs/DailySalesWhatsApp.run.error.log`. Existing attempts today are
retained, so enabling the bridge does not resend a previously attempted report.

This setup has unit-tested bridge safeguards and a previously verified cloud
image builder / local sender. A live hybrid end-to-end delivery still requires
the Mac installation, a ready artifact, and a report date with no existing attempt.
