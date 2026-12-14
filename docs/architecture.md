# Architecture

## System Overview
The Expense Claim Checker is a **rule-driven decision engine with SQL enforcement and TF-IDF policy retrieval** (plus optional Gemini LLM extraction fallback). Incoming claims flow through four layers:

1. **Extraction (`src/core/extractor.py`):** Parses `vendor`, `bill_number`, `bill_date`, `amount`, `category`, `gst_number`, `cab_hour`, `is_airport_trip`, `hotel_nights`, and `train_class` using PyMuPDF + word-boundary regexes (avoiding subtotal-as-total and substring false positives), with optional Gemini JSON enrichment when `GEMINI_API_KEY` is configured.
2. **Policy Rule Configuration & Retrieval (`policy/rules.json`, `src/core/policy_rag.py`):**
   - `policy/rules.json` stores numbered rules, numeric caps (`R1` meal cap, `R3` hotel cap, `R6` GST threshold), cab hour windows (`R2`), and train grade allowances (`R4`) that **directly drive** runtime decisions.
   - `PolicyRetriever` indexes rules with TF-IDF (1–2 n-grams) and retrieves the top-k rules via cosine similarity for explanation/citation alongside each decision.
3. **Database & Cross-Claim Verification (`src/core/db.py`):**
   - Duplicate bill detection across finalized active `bills` (`decision != 'needs_more_info'`) and the 50,000-row `claims_history` table, reinforced by partial `UNIQUE` index `uq_bills_duplicate ... WHERE claim_status != 'needs_more_info'`.
   - Daily meal cap aggregation in SQL via `SUM(amount) OVER (PARTITION BY employee_id, claim_date)` summing only `approve`d active meal bills plus historical meals.
   - Atomic ACID persistence (`save_claim_and_decision`) updating/inserting `claims`, `bills`, `decisions`, and `audit_log` in one transaction.
4. **Serving API (`src/api/main.py`):** FastAPI service exposing `/health`, `/version`, `/claims/check`, `/employees/{employee_id}/history`, `/audit/{claim_id}`, and OpenAPI docs at `/docs`.
