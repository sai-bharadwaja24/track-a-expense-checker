# Architecture

## System Overview
The Expense Claim Checker processes incoming expense claims (form metadata + raw bill text or PDF) through four sequential layers:

1. **Extraction (`src/core/extractor.py`):** Parses `vendor`, `bill_number`, `bill_date`, `amount`, `category`, `gst_number`, `cab_hour`, `is_airport_trip`, `hotel_nights`, and `train_class` using PyMuPDF + deterministic regex normalization, with optional Gemini JSON enrichment when `GEMINI_API_KEY` is configured. Missing fields or ambiguous totals are explicitly flagged (`missing_fields`, `has_unclear_total`).
2. **Policy RAG (`src/core/policy_rag.py`):** Indexes numbered rules from `policy/rules.json` using TF-IDF (1–2 n-grams) and retrieves the top-k rules via cosine similarity, outperforming plain keyword overlap on multi-word policy concepts.
3. **Database & Cross-Claim Verification (`src/core/db.py`):**
   - Duplicate bill detection across active `bills` and the 50,000-row `claims_history` table (`check_duplicate_bill`) plus DB-level `UNIQUE` index `uq_bills_duplicate`.
   - Daily meal cap aggregation in SQL via `SUM(amount) OVER (PARTITION BY employee_id, claim_date)` (`compute_daily_meal_total`) across both active bills and history.
   - Atomic ACID persistence (`save_claim_and_decision`) writing `claims`, `bills`, `decisions`, and `audit_log` in one transaction.
4. **Serving API (`src/api/main.py`):** FastAPI service exposing `/health`, `/version`, `/claims/check`, `/employees/{employee_id}/history`, `/audit/{claim_id}`, and OpenAPI docs at `/docs`.
