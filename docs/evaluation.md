# Evaluation & Error Analysis

## Evaluation Separation & Integrity
1. **Development Evaluation (`scripts/evaluate.py`):** Runs strictly on `dev_claims.jsonl` + `dev_labels.jsonl` (`n=110`) and `handwritten_messy.jsonl` (`n=10`), writing `predictions/dev_eval_summary.json`. Executed in CI on every push.
2. **Prior Split Disclosure:** The earlier 35-claim split (seed `20261214`, summarized in commits `3ae3bf7` / `9ce8004`) had its seed/generator committed and summary exposed in Git history; it is retired and not claimed as sealed.
3. **Fresh Final Holdout (`scripts/create_holdout.py` & `scripts/evaluate_holdout.py`):** Generated once after code and tuning were frozen (`n=40`) with a private runtime seed stored **outside the repository** (`../.track_a_holdout/`). Never run in CI and never exposed during development.

## Observed Results

| Split | Model | Decision Accuracy | Rule Citation Accuracy |
|---|---|---|---|
| Development (`n=110`, synthetic templates) | Baseline (`evaluate_baseline`) | 55.45% | 55.45% |
| Development (`n=110`, synthetic templates) | Hybrid RAG + SQL Engine | **100.00%** | **100.00%** |
| Handwritten Messy (`n=10`, prose + edge cases) | Baseline (`evaluate_baseline`) | 50.00% | 50.00% |
| Handwritten Messy (`n=10`, prose + edge cases) | Hybrid RAG + SQL Engine | **80.00%** | **80.00%** |
| Fresh External Holdout (`n=40`, post-freeze) | Baseline (`evaluate_baseline`) | 60.00% | 60.00% |
| Fresh External Holdout (`n=40`, post-freeze) | Hybrid RAG + SQL Engine | **100.00%** | **100.00%** |

## Honest Caveat & Error Analysis
- **Template-Matched Synthetic Benchmark:** `dev` and `final_holdout` achieve 100.00% because synthetic claims follow labeled receipt templates matching the deterministic extractor (`Vendor:`, `Bill No:`, `Date:`, `Total Amount:`).
- **Real Failures on Unstructured Prose (`handwritten_messy.jsonl`, 2/10 errors):**
  - `HW-009` (`"Paid Rs 410 in cash to Sharma Dhaba on 2026-04-15 for lunch with client, receipt slip 18A enclosed."`): Regex missed `bill_number` (`receipt slip 18A`), safely routing to `needs_more_info (R5)`.
  - `HW-010` (`"Booked QuickRide cab at 10:15 PM on 2026-04-15 from office to home, driver charged 340 rupees on trip 902."`): Without `GEMINI_API_KEY`, regex missed `bill_number` (`trip 902`) and trailing currency (`340 rupees`), safely routing to `needs_more_info (R5)`.

## Predictions Artifact
Unlabelled final holdout predictions are written to `predictions/test_predictions.csv` (`claim_id,decision,rule_number,reason`).
