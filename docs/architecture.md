# Architecture

## System Pipeline
Every claim passes through six explicit stages implemented across `src/core/`:

```
Bill PDF / Text
  -> Structured Expense Extraction (src/core/extractor.py)
  -> Policy Retrieval via TF-IDF (src/core/policy_rag.py)
  -> LLM-Assisted Reasoning with Retrieved Policy Evidence + Strict Pydantic Validation (src/core/reasoning.py)
  -> Deterministic SQL & Policy Enforcement Driven by policy/rules.json (src/core/decision_engine.py, src/core/db.py)
  -> Final Decision + Structured Evidence + Atomic Audit Log
```

1. **Structured Extraction (`src/core/extractor.py`):** Extracts `vendor`, `bill_number`, `bill_date`, `amount`, `category`, `gst_number` (with mod-36 GSTIN checksum validation), `cab_hour`, `is_airport_trip`, `hotel_nights`, and `train_class`, while flagging negative amounts, invalid dates, unknown categories, and missing fields.
2. **Policy Retrieval (`src/core/policy_rag.py`):** Indexes numbered rules from `policy/rules.json` using TF-IDF (1–2 n-grams) and surfaces relevant category and general rules via `retrieve_for_claim`.
3. **LLM-Assisted Reasoning (`src/core/reasoning.py`):** `build_reasoning_prompt` embeds the retrieved policy evidence into the reasoning prompt and requires exact rule citations (`R1`–`R10`). Output is strictly validated against `LLMReasoningOutput` (Pydantic v2); invalid or ungrounded outputs trigger a safe grounded fallback.
4. **Deterministic SQL & Policy Enforcement (`src/core/decision_engine.py`, `src/core/db.py`):**
   - Authoritative final checks driven by `policy/rules.json` thresholds (`R1`–`R10`), including missing train class (`R4` → `needs_more_info`), invalid/missing GSTIN (`R6` → `needs_more_info`), and incomplete/invalid fields (`R5` → `needs_more_info`).
   - Duplicate bill detection across finalized active `bills` (`decision != 'needs_more_info'`) and `claims_history`, reinforced by partial unique index `uq_bills_duplicate ... WHERE claim_status != 'needs_more_info'`.
   - Daily meal cap aggregation in SQL via `SUM(amount) OVER (PARTITION BY employee_id, claim_date)` summing only `approve`d active meal bills plus historical meals.
   - Atomic ACID persistence (`save_claim_and_decision`) storing full `evidence` in `audit_log.details`.
5. **Serving API (`src/api/main.py`):** FastAPI service exposing `/health`, `/version`, `/claims/check`, `/employees/{employee_id}/history`, `/audit/{claim_id}`, and OpenAPI docs at `/docs`.
