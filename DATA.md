# Data Documentation

## Source & Generation Method
- Synthetic expense claims and 50,000-row claims history generated via a seeded script (no real people, companies, or bills).

## Size & Fields
- **Claims:** ~100 synthetic claims (bill text/PDFs + claim form: employee, grade, trip purpose, travel dates).
- **Claims History:** ~50,000 rows (employee, date, vendor, bill number, amount, category).
- **Policy:** 2-page numbered reimbursement policy.

## Sealed Test Split
- Seed and split script committed before any modelling or prompt tuning.
- Held-out test set (>= 30 claims) never used during development or tuning.

## Known Gaps & Biases
- *(Document assumptions, synthetic noise distributions, and edge cases here.)*
