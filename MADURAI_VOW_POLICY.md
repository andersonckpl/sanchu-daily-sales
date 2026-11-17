# Madurai hospital report scope

Effective billing date: 17 November 2026 inclusive.

Exclude the complete Vetbuddy invoice-day if any line contains Home visit charges - I, II, III, IV; Home Visiting Charge; or Consultation VOW. Names match after case, whitespace and punctuation normalization. Trigger presence is sufficient even with zero/negative quantity.

All other services, medicines and pets on that invoice are removed before enrichment, revenue, walk-ins, doctor/category measures, MTD and ABV. Other invoices for the same pet remain eligible. Prior billing dates and GoFrugal retail are unchanged. Source reports are retained intact.

One INFO source flag per excluded invoice records the date, invoice, trigger names, line count, source rows and excluded net pre-GST revenue. Daily scorecard JSON retains these source_flags. The matching local Regular Sales update includes the same audit in validation output and retains the earlier GoFrugal date parser.

Existing revised pet-day walk-ins, delivery recipient, send history, schedules and November 20 cutoff remain in effect. This change does not regenerate or resend a previously delivered image.
