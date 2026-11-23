# Madurai sales workbooks

GitHub Actions starts daily at 8:32 AM IST and uses fresh Vetbuddy and GoFrugal exports. The Mac fetches that day's finished files after login and retries every five minutes while it is on. The destination is `~/Documents/Automations/Sales/Output/`.

| Workbook | Period |
| --- | --- |
| `MTD Analysis.xlsx` | The first day of the current month through yesterday, with the corresponding dates from the previous month. On the first, the workbook shows that the new month has no completed days. |
| `Last Month Analysis.xlsx` | The complete previous calendar month against the complete month before it. Each month's ADS divides by its own calendar days. |

Source date controls and category revenue reconciliations run before publication. The cloud job uses the existing encrypted masters and website secrets. Temporary source exports stay on the runner. GitHub retains one encrypted delivery per successful run for three days. The Mac generates its own decryption key, stores it locally and registers only its public recipient with GitHub. The download agent verifies both workbooks before replacing either output.

## One-time Mac setup

Use the Mac that has the Sales Output folder. GitHub CLI must be signed in to an account that can set Actions variables and secrets for this private repository.

```bash
brew install gh age
gh auth login --hostname github.com
gh api 'repos/andersonckpl/sanchu-daily-sales/contents/madurai_reports/mac_sync.py?ref=main' \
  -H 'Accept: application/vnd.github.raw+json' > ~/Downloads/sanchu_madurai_mac_sync.py
python3 ~/Downloads/sanchu_madurai_mac_sync.py --install
```

If `Sales/Masters/pbi_reference.csv` exists, the installer adds it as an Actions secret so the workbook can show comparisons for matching Power BI reference periods. The reference is historical and optional.

The installer registers a login agent and enables cloud publishing by setting `MADURAI_REPORTS_AGE_RECIPIENT`. Keep `~/Library/Application Support/SanchuMaduraiWorkbooks/recipient.txt` on this Mac. If the key is lost, run the installer again after removing the old local configuration so future deliveries use a new key.

Start the first report build from [Madurai sales workbooks](https://github.com/andersonckpl/sanchu-daily-sales/actions/workflows/madurai-sales-workbooks.yml) by selecting **Run workflow** on `main`. Leave **validation only** unchecked for a delivery. The Mac picks it up once the run succeeds. The Mac log is `~/Library/Logs/SanchuMaduraiWorkbooks.log`.

For a cloud-only check without a delivery, select **validation only**. That run fetches live sources and validates temporary workbooks without uploading an artifact.
