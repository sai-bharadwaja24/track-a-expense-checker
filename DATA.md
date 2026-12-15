# Data Documentation

## Source & Generation Method
- **100% Synthetic Data:** Generated deterministically for development by `scripts/generate_data.py` (default dev seed `42`) using Python + `reportlab` for PDF receipts and mod-36 checksum-valid synthetic GSTINs (`compute_gstin_check_digit`). No real people, companies, GSTINs, or bills are used.

## Development & Stress-Test Datasets
- **Development Claims (`dev_claims.jsonl` + `dev_labels.jsonl`, `n=110`):** Created by `scripts/split_data.py` (dev seed `20261214`). Contains unlabelled claim inputs separated from development labels across Rules `R1`–`R10` (including missing train classes and invalid-checksum GSTINs).
- **Handwritten Messy Slice (`handwritten_messy.jsonl`, `n=10`):** Hand-crafted prose and edge-case receipts (subtotals above totals, short bill numbers, word-boundary edge cases, and unstructured prose).
- **Claims History (`claims_history_50k.csv`, `n=50,019`):** Historical records (`employee_id`, `claim_date`, `vendor`, `vendor_norm`, `bill_number`, `amount`, `category`) used for cross-claim daily meal totals, duplicate detection, and index query-plan benchmarks.
- **Policy (`policy/reimbursement_policy.md`, `policy/rules.json`):** 10 numbered corporate reimbursement rules (`R1`–`R10`).

## Evaluation Integrity & Historical Disclosure
- **Prior Split Disclosure:** An earlier 35-claim test split generated with `SPLIT_SEED = 20261214` (and summarized in earlier commits `3ae3bf7` and `9ce8004` via `predictions/eval_summary.json`) is **no longer treated as a sealed test set**, because its generating seed/script were committed in Git and its aggregate summary was exposed in the repository and CI runs.
- **Current Separation:**
  - `scripts/split_data.py` and `scripts/evaluate.py` operate **exclusively** on development splits (`dev_claims.jsonl`, `dev_labels.jsonl`, `handwritten_messy.jsonl`) and write `predictions/dev_eval_summary.json`.
  - GitHub Actions (`.github/workflows/ci.yml`) runs only development evaluation and `pytest`, and never generates or accesses holdout labels.
  - **Fresh Final Holdout (`scripts/create_holdout.py` & `scripts/evaluate_holdout.py`):** Created only after development and tuning were frozen (`n=40`, `HOLD-0001`..`HOLD-0040`), using a runtime cryptographic seed (`secrets.randbelow`). Holdout ground-truth labels and metadata are stored **strictly outside the public repository** (`../.track_a_holdout/final_holdout_labels.jsonl`), while only unlabelled predictions (`predictions/test_predictions.csv`) are produced inside `predictions/`.
