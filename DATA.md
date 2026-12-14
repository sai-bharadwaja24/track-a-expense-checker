# Data Documentation

## Source & Generation Method
- **100% Synthetic Data:** Generated deterministically by `scripts/generate_data.py` (fixed seed `42`) using Python + `reportlab` for PDF receipts. No real people, companies, GSTINs, or bills are used.

## Size & Fields
- **Structured Claims (`all_claims.jsonl`):** 110 synthetic expense claims (~80% messy text bills, ~20% rendered PDF bills) containing `claim_id`, `employee_id`, `employee_grade`, `trip_purpose`, `travel_start`, `travel_end`, `prior_approval`, `manager_note`, `bill_text`/`pdf_path`, and expected `(decision, rule)`.
- **Handwritten Messy Slice (`handwritten_messy.jsonl`):** 10 hand-crafted realistic bills including subtotals above totals, short bill numbers, word-boundary edge cases, and unstructured prose receipts to measure parser gaps honestly.
- **Claims History (`claims_history_50k.csv`):** 50,019 historical records (`employee_id`, `claim_date`, `vendor`, `vendor_norm`, `bill_number`, `amount`, `category`) used for cross-claim daily meal totals, duplicate detection, and index query-plan benchmarks.
- **Policy (`policy/reimbursement_policy.md`, `policy/rules.json`):** 10 numbered corporate reimbursement rules (`R1`–`R10`) with runtime limits and grade allowances.

## Sealed Test Split
- Created by `scripts/split_data.py` with fixed seed `20261214` before any tuning:
  - `data/generated/dev_claims.jsonl`: **75** labelled development claims.
  - `data/generated/test_claims_sealed.jsonl`: **35** unlabelled test inputs.
  - `data/generated/test_labels_sealed.jsonl`: **35** held-out ground-truth labels (never used during tuning).

## Known Gaps & Assumptions
- Structured synthetic claims (`all_claims.jsonl`) use consistent field labels matching the regex parser, whereas `handwritten_messy.jsonl` exposes prose failures when `GEMINI_API_KEY` is unset.
- Assumes INR currency and digital PDF text layers (scanned image receipts require OCR).
