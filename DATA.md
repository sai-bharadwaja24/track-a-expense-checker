# Data Documentation

## Source & Generation Method
- **100% Synthetic Data:** Generated deterministically by `scripts/generate_data.py` (fixed seed `42`) using Python + `reportlab` for PDF receipts. No real people, companies, GSTINs, or bills are used.

## Size & Fields
- **Claims (`all_claims.jsonl`):** 110 synthetic expense claims (~80% messy text bills, ~20% rendered PDF bills) containing `claim_id`, `employee_id`, `employee_grade`, `trip_purpose`, `travel_start`, `travel_end`, `prior_approval`, `manager_note`, `bill_text`/`pdf_path`, and expected `(decision, rule)`.
- **Claims History (`claims_history_50k.csv`):** 50,019 historical records (`employee_id`, `claim_date`, `vendor`, `vendor_norm`, `bill_number`, `amount`, `category`) used for cross-claim daily meal totals, duplicate detection, and index query-plan benchmarks.
- **Policy (`policy/reimbursement_policy.md`, `policy/rules.json`):** 10 numbered corporate reimbursement rules (`R1`–`R10`).

## Sealed Test Split
- Created by `scripts/split_data.py` with fixed seed `20261214` before any tuning:
  - `data/generated/dev_claims.jsonl`: **75** labelled development claims.
  - `data/generated/test_claims_sealed.jsonl`: **35** unlabelled test inputs.
  - `data/generated/test_labels_sealed.jsonl`: **35** held-out ground-truth labels (never used during tuning).

## Known Gaps & Assumptions
- Assumes INR currency and single-currency receipts.
- Assumes digital PDF text layers (scanned image receipts would require OCR).
- Synthetic vendor typos are normalized via lowercase alphanumeric normalization (`normalize_vendor`).
