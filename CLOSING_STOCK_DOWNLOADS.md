# GoFrugal month-end downloads

GitHub schedules exports at 11:00 IST on the 2nd through the 5th, with a
13:00 IST cutoff.
The workflow downloads
the previous full month for all shops, with opening and closing snapshots taken
at the previous and current month-ends. Both 3434 snapshots use the
`Closing Qty is not 0` filter and retain negative quantities. The workflow keeps
native XLS when GoFrugal supplies it and converts a verified CSV to XLS when
GoFrugal returns CSV for the XLS request. The closing CSV and XLS must match.

GoFrugal logins use the existing Actions secrets. The artifact contains the
13 XLS files and the closing 3434 CSV, encrypted with the same recipient
configured for the Madurai workbooks. The key stays on the Mac. The artifact
expires after seven days. GitHub also runs the stock reconciliation on the
same 13 XLS files and produces a separately encrypted Final Comparison workbook.
It compares calculated and GoFrugal closing quantities by outlet and item code.
If comparison generation fails, the validated exports remain available.

Once the existing Sanchu Reports Sync agent has been updated, it syncs each
reporting month once, including on a later day when the Mac comes online and an
eligible artifact is still available. It picks a successful run for the
previous reporting month, prefers one with both artifacts, and records a local
receipt for each month so repeated checks or later GitHub runs cannot trigger
another download. If the raw reports arrive first, it retries only the
comparison from the same run:

- `~/Documents/Automations/Reports/Closing Stock/<run date>/` gets 13 XLS files and `Final_Comparison_YYYY-MM.xlsx`.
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
