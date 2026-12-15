# AI Usage Log

## Tools & Agents Used
- **Antigravity (Gemini):** Used for architecture breakdown, SQL schema/index drafting, synthetic generator scaffolding, FastAPI endpoint boilerplate, and test generation.
- **Core Libraries:** FastAPI, SQLAlchemy, PyMuPDF (`pymupdf`), ReportLab, scikit-learn (TF-IDF Policy RAG), pytest.

## 3 Places Where the AI Agent Was Wrong (and How We Caught It)
1. **Deprecated PyMuPDF import (`import fitz`)**
   - *What the agent produced:* Initial extractor used `import fitz`, which triggered a `FutureWarning` in PyMuPDF 2.2 during `pytest` execution.
   - *How we caught and fixed it:* Observed the warning in the `pytest` output and migrated `src/core/extractor.py` to `import pymupdf` / `pymupdf.open()`.
2. **Re-evaluation idempotency bug in SQL cross-claim meal cap**
   - *What the agent produced:* Initial `compute_daily_meal_total` summed all active `bills` for `(employee_id, bill_date)` without excluding the current `claim_id`, which would double-count an already-persisted claim if `/claims/check` was retried.
   - *How we caught and fixed it:* Caught during SQL review and added `AND (:exclude_claim_id IS NULL OR c.claim_id != :exclude_claim_id)` to both `compute_daily_meal_total` and `check_duplicate_bill`.
3. **Multi-night hotel rate vs. total bill confusion in baseline & subtotal regex trap**
   - *What the agent produced:* Flat threshold checks flagged any hotel bill `> 4000` regardless of `hotel_nights` (causing false rejections on valid 2-night stays in `src/core/baseline.py`), and early extraction matched `"Subtotal: 700"` before `"Total Amount: 945"`.
   - *How we caught and fixed it:* Caught in `scripts/evaluate.py` baseline/messy-slice error analysis (`predictions/dev_eval_summary.json` and `HW-004`); updated `src/core/decision_engine.py` to evaluate `amount / nights > 4000.0` and hardened `src/core/extractor.py` with word-bounded final-total matching (`test_subtotal_not_confused_with_total_amount`).
