# GoFrugal month-end downloads

GitHub requests a runner at 06:57 IST on the 2nd through the 5th. Exports
begin at 08:00 IST or when the runner becomes available, with a 10:00 IST cutoff.
The workflow downloads
the previous full month for all shops, with opening and closing snapshots taken
at the previous and current month-ends. GoFrugal exports both stock snapshots
as raw XLS files. The workflow excludes zero quantities when comparing the
closing XLS and CSV, and removes zero-quantity rows from the CSV before
publication. Negative quantities are kept.

GoFrugal logins use the existing Actions secrets. The artifact contains the
13 XLS files and the closing 3434 CSV, encrypted with the same recipient
configured for the Madurai workbooks. The key stays on the Mac. The artifact
expires after seven days.

Once the existing Sanchu Reports Sync agent has been updated, it installs each
scheduled bundle during the 08:00–10:00 IST window:

- `~/Documents/Automations/Reports/Closing Stock/<run date>/` gets 13 XLS files.
- `~/Documents/Automations/Closing Stock/Input/` gets the closing 3434 CSV.
  Earlier 3434 CSVs move to `Closing Stock/Archive/GoFrugal 3434/`. Other input
  files remain in place.

To update the existing Mac sync agent, use the same authenticated GitHub CLI
and installation command as before:

```bash
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
installer="$(mktemp -t sanchu-reports)"
gh api repos/andersonckpl/sanchu-daily-sales/contents/reports_mac_sync.py \
  -H 'Accept: application/vnd.github.raw+json' > "$installer" &&
  python3 "$installer" --install
rm -f "$installer"
```

A manual workflow dispatch on the 2nd–5th tests live GoFrugal downloads and
publishes a separate encrypted trial artifact for inspection. The scheduled
Mac sync consumes only the scheduled artifact. Select the stock-only input to
test the two 3434 snapshots and closing CSV without publishing an artifact.
