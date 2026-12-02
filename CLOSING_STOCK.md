# Monthly closing stock validation

The workflow compares the month’s raw GoFrugal movements against the two stock snapshots by outlet and item code. **Difference = expected closing quantity − GoFrugal closing quantity**. The workbook retains every nonzero difference and lists those rows on the Differences tab.

## Supply the monthly exports

Export the following 13 XLS files from GoFrugal, retaining the report-number prefixes on the filenames. Use all shops and the entire month for movement reports. Use the previous month-end and the current month-end for the two 3434 snapshots.

| Reports | Inputs |
| --- | --- |
| 3434 × 2 | Opening and closing snapshots, using Closing Qty and Stock Value Without Tax |
| 13033 | Item Master |
| 3138, 3130 | Purchase and Purchase Return |
| 3123, 3126 | Sales and Sales Return |
| 3218, 3230, 3332 | Wastage, Stock Adjustment and OS Entry |
| 30000004, 30000005, 40000256 | Transfer In, Transfer Out and Stock In Transit |

Put the files in a ZIP named `closing-stock-inputs.zip`. In the private repository, attach the ZIP to a release tagged `closing-stock-input-YYYY-MM`. The release and job artifacts are accessible to users who can read the repository. Keep the inputs out of Git history. Use the private repo’s authorized access and remove the input release asset when no longer needed.

Open **Actions → Monthly closing stock validation → Run workflow**, then enter the same month. The run produces an Excel workbook and a CSV of differences in its Actions artifact. Results are available for seven days. This is an on-demand workflow. The 13 exports are supplied separately.

## Quantity and value rules

- Purchases use Qty (Tablets) + Free Qty (Tablets). Both fields are cross-checked against (Qty + Free Qty) × Item Master I/U.
- Purchase Return uses (Quantity + Free Qty) × I/U. Transfer In uses TI Qty (Unit) × I/U. Transfer Out uses TO Qty (Unit) as reported.
- OS Entry is filtered by Trans Date, mapped uniquely by item name, and divided by the verified I/U. Sales, Sales Return and Wastage use their reported quantities. Stock Adjustment uses its signed quantity.
- Snapshots ignore zero-quantity lines and retain negative lines. The Stock In Transit report is a reference, with totals by status. The stock roll-forward already includes Transfer In and Transfer Out.
- There are no overrides for zero-quantity sales or negative stock. Sales Return values use Return Value (WOT). OS Entry values show the export’s Opening Value WOT, and the headline closing value comes directly from the closing snapshot.

For a local run with Python 3.11 and the repository's workbook dependencies:

```bash
python closing_stock_validation.py --month 2026-11 --input /path/to/exports --output closing-stock-output
```
