# Evaluation & Error Analysis

## Evaluation Separation & Integrity
1. **Development Evaluation (`scripts/evaluate.py`):** Runs strictly on `dev_claims.jsonl` + `dev_labels.jsonl` (`n=110`) and `handwritten_messy.jsonl` (`n=10`), writing `predictions/dev_eval_summary.json`. Executed in CI on every push with zero access to holdout labels.
2. **Prior Split Disclosure:** The earlier 35-claim split (seed `20261214`, summarized in commits `3ae3bf7` / `9ce8004`) had its seed/generator committed and summary exposed in Git history; it is retired and not claimed as sealed.
3. **Fresh Final Holdout & Provenance (`scripts/create_holdout.py` & `scripts/evaluate_holdout.py`):** Generated post-freeze (`n=40`) after committing generator/policy changes, with a private runtime seed stored **outside the repository** (`../.track_a_holdout/`). Non-secret provenance metadata (`generated_at_utc`, `generator_version`, `generator_code_sha256`, `generator_git_dirty`, `dataset_fingerprint_sha256`, `labels_fingerprint_sha256`, `claim_count`, `code_commit_sha`) is written to `predictions/holdout_provenance.json` without exposing labels or seed.

## Observed Results

| Split | Dataset Type | Model | Decision Accuracy | Rule Citation Accuracy |
|---|---|---|---|---|
| Development (`n=110`) | Synthetic labeled templates | Baseline (`evaluate_baseline`) | 55.45% | 55.45% |
| Development (`n=110`) | Synthetic labeled templates | Hybrid RAG + SQL Engine | **100.00%** | **100.00%** |
| Handwritten Messy (`n=10`) | Unstructured prose + edge cases | Baseline (`evaluate_baseline`) | 50.00% | 50.00% |
| Handwritten Messy (`n=10`) | Unstructured prose + edge cases | Hybrid RAG + SQL Engine | **80.00%** | **80.00%** |
| Fresh External Holdout (`n=40`) | Synthetic labeled templates (post-freeze) | Baseline (`evaluate_baseline`) | 52.50% | 52.50% |
| Fresh External Holdout (`n=40`) | Synthetic labeled templates (post-freeze) | Hybrid RAG + SQL Engine | **100.00%** | **100.00%** |

## Why 100% Synthetic Accuracy Does Not Imply Real-World Generalization
- **Template Coupling:** Both `dev` and `final_holdout` claims are synthesized from labeled templates (`Vendor:`, `Bill No:`, `Date:`, `Total Amount:`) that match our regex extractor by construction. That verifies rule logic, SQL constraints, and GSTIN checksum handling — **not** open-world receipt parsing.
- **Real Failures on Unstructured Prose (`handwritten_messy.jsonl`, 2/10 errors):**
  - `HW-009` (`"Paid Rs 410 in cash to Sharma Dhaba on 2026-04-15 for lunch with client, receipt slip 18A enclosed."`): Regex missed `bill_number` (`receipt slip 18A`), safely routing to `needs_more_info (R5)` instead of guessing.
  - `HW-010` (`"Booked QuickRide cab at 10:15 PM on 2026-04-15 from office to home, driver charged 340 rupees on trip 902."`): Without `GEMINI_API_KEY`, regex missed `bill_number` (`trip 902`) and trailing currency (`340 rupees`), routing to `needs_more_info (R5)`.
- **Scanned PDFs:** Real-world photo/scan PDFs depend on `tesseract-ocr` quality (skew, lighting, stamp noise), which is unavailable unless Tesseract is installed on the runtime host (included in `Dockerfile`).

## Predictions Artifact
Unlabelled final holdout predictions are written to `predictions/test_predictions.csv` (`claim_id,decision,rule_number,reason`).
