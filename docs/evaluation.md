# Evaluation & Error Analysis

## Methodology
1. `scripts/generate_data.py` generates 110 synthetic messy claims (text + 20% rendered PDFs) and 50,019 historical rows using fixed seed `42`.
2. `scripts/split_data.py` seals 35 held-out test claims (`test_claims_sealed.jsonl` / `test_labels_sealed.jsonl`) using seed `20261214` before tuning.
3. `scripts/evaluate.py` runs both the simple flat-threshold baseline (`src/core/baseline.py`) and our Hybrid SQL+RAG engine (`src/core/decision_engine.py`) on clean DB states for `dev` and `sealed_test`.

## Results (`predictions/eval_summary.json`)

| Split | Model | Decision Accuracy | Rule Citation Accuracy |
|---|---|---|---|
| Dev (`n=75`) | Baseline (`evaluate_baseline`) | **56.00%** | 56.00% |
| Dev (`n=75`) | Hybrid SQL + Policy RAG | **100.00%** | **100.00%** |
| Sealed Test (`n=35`) | Baseline (`evaluate_baseline`) | **60.00%** | 60.00% |
| Sealed Test (`n=35`) | Hybrid SQL + Policy RAG | **100.00%** | **100.00%** |

## Why the Baseline Fails (Observed Error Breakdown on Sealed Test)
Out of 35 sealed test claims, the baseline misclassified **14 claims** (`40.00%` error rate):
- **Daytime cab rides (`5` errors, Rule `R2`):** Baseline approves all cabs regardless of pickup time or airport route.
- **Cross-claim daily meal cap (`3` errors, Rule `R1`):** Baseline checks only the single bill (`<= 800`), missing prior meals on the same date (`450 + 460 = 910 > 800`).
- **Multi-night hotel false rejections (`2` errors, Rule `R3`):** Baseline flags total bill `> 4000` even when `amount / nights <= 4000` (e.g., 2 nights at ~INR 3,000/night).
- **Missing GSTIN (`1` error, Rule `R6`), missing bill fields (`1` error, Rule `R5`), out-of-window date (`1` error, Rule `R8`), weekend missing manager note (`1` error, Rule `R9`):** Baseline ignores GST, dates, and non-amount fields.

## Predictions Artifact
Committed sealed test predictions are written to `predictions/test_predictions.csv` (`claim_id,decision,rule_number,reason`).
