# Evaluation & Error Analysis

## Methodology
1. `scripts/generate_data.py` generates 110 synthetic structured claims (text + 20% rendered PDFs), 10 hand-written messy prose claims (`handwritten_messy.jsonl`), and 50,019 historical rows using fixed seed `42`.
2. `scripts/split_data.py` seals 35 held-out test claims (`test_claims_sealed.jsonl` / `test_labels_sealed.jsonl`) using seed `20261214` before tuning.
3. `scripts/evaluate.py` runs both the simple flat-threshold baseline (`src/core/baseline.py`) and our Rule+SQL Engine (`src/core/decision_engine.py`) across `dev`, `sealed_test`, and `handwritten_messy`.

## Results (`predictions/eval_summary.json`)

| Split | Model | Decision Accuracy | Rule Citation Accuracy |
|---|---|---|---|
| Dev (`n=75`) | Baseline (`evaluate_baseline`) | 56.00% | 56.00% |
| Dev (`n=75`) | Rule + SQL Engine | **100.00%** | **100.00%** |
| Sealed Test (`n=35`) | Baseline (`evaluate_baseline`) | 60.00% | 60.00% |
| Sealed Test (`n=35`) | Rule + SQL Engine | **100.00%** | **100.00%** |
| Handwritten Messy (`n=10`) | Baseline (`evaluate_baseline`) | 50.00% | 50.00% |
| Handwritten Messy (`n=10`) | Rule + SQL Engine | **80.00%** | **80.00%** |

## Honest Caveat & Error Analysis
- **Why Dev & Sealed Test reach 100.00%:** Those 110 claims come from synthetic templates matching the regex extractor's labeled formats (`Vendor:`, `Bill No:`, `Date:`, `Total Amount:`).
- **Where the system fails (`handwritten_messy.jsonl`, 2/10 errors):**
  - `HW-009` (`"Paid Rs 410 in cash to Sharma Dhaba on 2026-04-15 for lunch with client, receipt slip 18A enclosed."`): Regex missed `bill_number` because `"slip"` separates `"receipt"` and `"18A"`, safely routing to `needs_more_info (R5)` instead of wrongly approving.
  - `HW-010` (`"Booked QuickRide cab at 10:15 PM on 2026-04-15 from office to home, driver charged 340 rupees on trip 902."`): Without `GEMINI_API_KEY`, regex missed `bill_number` (`trip 902`) and trailing currency (`340 rupees`), routing to `needs_more_info (R5)`.
- **Why Baseline fails on Sealed Test (`14/35` errors):** Ignores cab time/airport rules (`5` errors), cross-claim daily meal totals (`3` errors), multi-night hotel division (`2` errors), GSTIN (`1`), missing bill fields (`1`), date window (`1`), and weekend notes (`1`).

## Predictions Artifact
Committed sealed test predictions are written to `predictions/test_predictions.csv` (`claim_id,decision,rule_number,reason`).
