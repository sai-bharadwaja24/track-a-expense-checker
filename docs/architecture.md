# Architecture

## System Pipeline
Every expense claim passes through explicit, verifiable stages implemented across `src/core/` and `src/api/`:

```
Bill PDF / Text
  -> API Key RBAC + Trusted Employee Directory & Verified Approval Check (src/api/auth.py, src/core/directory.py)
  -> Per-Page Digital / OCR Expense Extraction (src/core/extractor.py)
  -> Policy Retrieval via TF-IDF (src/core/policy_rag.py)
  -> LLM-Assisted Reasoning with Retrieved Policy Evidence + Strict Pydantic Validation (src/core/reasoning.py)
  -> Deterministic SQL & Policy Enforcement Driven by policy/rules.json (src/core/decision_engine.py, src/core/db.py)
  -> Final Decision + Structured Evidence (including trust_checks) + Atomic Audit Log
```

1. **Identity, Directory & Approval Trust (`src/api/auth.py`, `src/core/directory.py`):**
   - `X-API-Key` RBAC enforces constant-time lookup, rejects duplicate/ambiguous keys at startup, and restricts `employee` callers to their own `employee_id`.
   - `employee_grade` is always resolved from the server-side directory (`policy/employee_directory.json`); client-supplied grades are flagged (`grade_spoof_detected`) if mismatched and never trusted.
   - Client-supplied `prior_approval` and `manager_note` are recorded as self-attested only; `R3` and `R9` require server-verified `VerifiedApprovalRecord` entries cryptographically bound to `claim_id`, `employee_id`, SHA-256 `expense_fingerprint` (`vendor_norm|bill_number|bill_date|amount|category`), `approval_type`, `approved_by`, and timezone-aware `approved_at`.
2. **Per-Page Mixed PDF Extraction (`src/core/extractor.py`):** Each PDF page is inspected individually: digital text pages use `page.get_text("text")`, while image-only pages invoke Tesseract OCR (`200 DPI` PNG) and combine in exact page order. Includes mod-36 GSTIN checksum validation and negative/invalid date checks.
3. **Policy Retrieval & LLM Reasoning (`src/core/policy_rag.py`, `src/core/reasoning.py`):**
   - TF-IDF retrieves relevant rules (`R1`–`R10`) with category/field boosting; `build_reasoning_prompt` grounds reasoning in retrieved rules and enforces strict `LLMReasoningOutput` Pydantic validation with safe fallback.
   - **Why TF-IDF Beats Plain Keyword Lookup:** Inverse document frequency (IDF) downweights ubiquitous claim words (`amount`, `employee`, `bill`), cosine similarity ranks multi-term partial overlap continuously instead of failing on exact boolean keyword misses across varied OCR/prose phrasing, and domain signal boosts tie extracted bill metadata directly to policy rules.
4. **Deterministic SQL & Policy Enforcement (`src/core/decision_engine.py`, `src/core/db.py`):**
   - Authoritative rules (`R1`–`R10`) driven by `policy/rules.json`, including extended policy constraints (`R8` travel window alignment, `R9` weekend claim approval) stored alongside `raw_extracted JSONB` (`idx_bills_raw_extracted_gin`) without requiring table rewrites when new bill fields or policy rules are introduced.
   - Partial unique index `uq_bills_duplicate ... WHERE claim_status != 'needs_more_info'` + SQL window aggregation (`SUM(amount) OVER (PARTITION BY employee_id, claim_date)`) over `approve`d meal bills only.
   - Atomic ACID persistence writing `claims`, `bills`, `decisions`, and `audit_log` (including full `evidence`) in one transaction.
