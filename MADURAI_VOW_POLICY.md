# Madurai hospital report scope

Effective billing date: 17 November 2026 inclusive.

Exclude the complete Vetbuddy invoice-day if any line contains Home visit charges - I, II, III, IV; Home Visiting Charge; or Consultation VOW. Names match after case, whitespace and punctuation normalization. Trigger presence is sufficient even with zero/negative quantity.

All other services, medicines and pets on that invoice are removed before enrichment, revenue, walk-ins, doctor/category measures, MTD and ABV. Other invoices for the same pet remain eligible. The separately approved 2 November trial invoices are also excluded. Source reports are retained intact.

One INFO source flag per excluded invoice records the date, invoice, trigger names, line count, source rows and excluded net pre-GST revenue. Daily scorecard JSON retains these source_flags. The matching local Regular Sales update includes the same audit in validation output and retains the earlier GoFrugal date parser.

## GoFrugal 3123

For the Sanchu Madurai outlet, any `PO No` containing `VOW` (case-insensitive) classifies the entire bill on that billing date as Vet on Wheels. Its pre-GST sales, quantities, customer-days and bills are excluded from Unit reporting. The Daily Sales image shows Unit sales, its validation JSON records the excluded GoFrugal sales and bill counts, and the Sales workbooks list tagged bills on the `GoFrugal VOW` tab.

The approved 2 November 2026 GoFrugal adjustment was ₹3,160 without bill IDs. Net tagged sales on that date are credited towards that amount up to ₹3,160. Any remaining amount is deducted once as a revenue-only adjustment and shown in `Checks and definitions`.
