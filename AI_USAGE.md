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
3. **Multi-night hotel rate vs. total bill confusion in baseline**
   - *What the agent produced:* Flat threshold checks flagged any hotel bill `> 4000` regardless of number of nights, causing false rejections on valid 2-night stays (`CLM-0057`, `CLM-0043`).
   - *How we caught and fixed it:* Caught in `eval_summary.json` error analysis on the baseline; ensured `decision_engine.py` parses `hotel_nights` and evaluates `amount / nights > 4000.0`.
