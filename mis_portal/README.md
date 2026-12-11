# Private Sales MIS Q&A

In GitHub Actions, run **Build private Sales MIS Q&A portal** on `main`. The default export shows the current month through the previous completed IST day. Use `start` and `end` for a different archive range.

Enable `include_finance` to verify GoFrugal product sales, returns, and COGS for that same range. Finance runs accept up to 28 completed days and query the source systems. VetBuddy-only exports read the existing encrypted index.

Download the **Sales-MIS-Portal** artifact from the completed run, unzip it and open **Sales-MIS-Portal.html**. The portal runs offline and uses the snapshot taken by that run. Run the workflow again to refresh the content.

## Metric definitions

- **Doctor ABV** uses the archived doctor revenue before GST divided by eligible pet-days. Each comparison can use its own unit, doctor and period.
- **Top services** ranks named VetBuddy services by net revenue before GST.
- **Category revenue** uses the archived VetBuddy categories. Revenue is sales less returns. The VetBuddy views exclude Vet on Wheels.
- **GoFrugal finance** shows report 3123 sales and product cost, report 3126 returns, and report 3218 wastage allocated using the report 13033 Item Master. Each finance snapshot applies to its exact verified range.

## Data handling

The HTML includes only daily VetBuddy aggregates and, if requested, one range of GoFrugal aggregates. Raw exports, contact details, invoice IDs and patient identifiers are excluded from the HTML. Treat the artifact and downloaded HTML as internal financial data. GitHub Actions keeps the artifact for seven days in the private repository. No public hosting is configured.
