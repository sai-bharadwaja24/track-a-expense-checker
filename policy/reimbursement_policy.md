# Corporate Travel & Expense Reimbursement Policy (v1.0)

## 1. Purpose & Scope
This policy governs expense reimbursements submitted by employees across grades `L1`, `L2`, `L3`, `L4`, `M1`, and `M2` for meals, local cabs, hotel stays, and intercity train travel during authorized business trips.

## 2. Numbered Reimbursement Rules

- **Rule R1 — Daily Meal Cap:** Meal expenses are reimbursed up to **INR 800 per employee per calendar day**, aggregated across all meal bills submitted for that employee on that date. Any meal bill causing the cumulative daily total to exceed INR 800 is rejected.
- **Rule R2 — Cab Travel Eligibility:** Local cab fares are reimbursed **only** when pickup occurs between **21:00 and 05:00** (late-night travel) **or** when the ride is an **airport trip**. Non-airport daytime rides are rejected; non-airport cab bills missing a pickup time require additional information (`needs_more_info`).
- **Rule R3 — Hotel Nightly Cap & Prior Approval:** Hotel accommodation is reimbursed up to **INR 4,000 per night** by default. Stays exceeding INR 4,000 per night require **server-verified prior approval** (self-attested `prior_approval` flags from the submitter are not accepted); otherwise, the claim is rejected.
- **Rule R4 — Train Class Entitlement by Grade:** Employee grade is resolved from the **trusted HR employee directory** (client-supplied grades are ignored).
  - Grades `L1`, `L2`: Sleeper (`SL`), AC 3 Tier (`3AC`), Chair Car (`CC`).
  - Grades `L3`, `L4`: Up to AC 2 Tier (`2AC`), Executive Chair (`EC`).
  - Grades `M1`, `M2`: Up to AC 1 Tier (`1AC`), Executive (`EXECUTIVE`).
  Claims for a higher train class than the employee's grade entitlement are rejected; train tickets missing the travel class are routed to `needs_more_info`.
- **Rule R5 — Bill Completeness & Legibility:** Every claim must include a readable vendor name, bill/invoice number, bill date, category, and unambiguous non-negative total amount. Bills with missing mandatory fields, unknown category, invalid dates/amounts, or smudged/unclear totals are routed to `needs_more_info`.
- **Rule R6 — Mandatory Valid GSTIN Above INR 500:** Non-train bills exceeding **INR 500** must display a valid 15-character GSTIN (passing structural state-code and mod-36 checksum validation). Missing or invalid GSTIN routes the claim to `needs_more_info`.
- **Rule R7 — Duplicate Bill Prohibition:** Each vendor bill `(vendor, bill_number, bill_date, amount)` may be reimbursed only once. Re-submissions matching active bills or historical claims are rejected immediately.
- **Rule R8 — Travel Window Alignment:** The bill date must fall within the approved `[travel_start, travel_end]` dates on the claim form. Out-of-window bills are rejected.
- **Rule R9 — Weekend Claim Justification:** Expense bills dated on Saturday or Sunday require **server-verified manager approval** justifying weekend business travel (self-attested `manager_note` text alone is insufficient and routes to `needs_more_info`).
- **Rule R10 — Standard Approval:** Claims passing Rules R1–R9 are approved and recorded with an audit trail.
