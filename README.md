# Track A: Expense Claim Checker (LLM / RAG)

ValueHealth AI · AI/ML Intern Hiring Hackathon · Amrita Campus

An automated finance claim reviewer implementing:
`Bill PDF/Text → Structured Extraction (with OCR fallback) → Policy Retrieval → Pydantic-Validated LLM Reasoning → Deterministic SQL & Policy Enforcement → Final Decision & Audit Log`.

## Team Ownership (Commit History)
- **Sai Bharadwaja (`@sai-bharadwaja24`):** PostgreSQL schema & constraints (`db/schema.sql`), justified indexes (`db/indexes.sql`), SQL window-function cross-claim & duplicate queries (`db/queries.sql`), declarative partitioning design (`db/partitioning_design.sql`), `docker-compose.yml`, and core extraction/RAG/reasoning/SQL engine (`src/core/`).
- **Dhruba (`@Dhruba-git`):** 2-page numbered reimbursement policy (`policy/`), synthetic claim/PDF/history generator (`scripts/generate_data.py`), dev split (`scripts/split_data.py`), DB loader (`scripts/load_db.py`), query-plan benchmark (`scripts/benchmark_queries.py`), and evaluation suite (`scripts/evaluate.py`).
- **Abhinav (`@abhinav-juturu`):** Production FastAPI service, API-key RBAC auth & Pydantic validation (`src/api/`), automated unit, concurrency, auth, OCR & API smoke tests (`tests/`), pinned `requirements.txt`, `Dockerfile`, CI workflow (`.github/workflows/ci.yml`), one-command runner (`run.ps1`), and `docs/`.

## Quickstart (One Command)
```powershell
copy .env.example .env
# Set AUTH_REVIEWER_KEY, AUTH_ADMIN_KEY, and AUTH_EMPLOYEE_KEYS in .env before calling protected API routes
pip install -r requirements.txt
.\run.ps1
```
To run the full stack (PostgreSQL + FastAPI API container) with Docker Compose:
```powershell
docker compose up --build -d
```

## Results Summary (Synthetic vs. Messy Prose)
> **Important Generalization Caveat:** The `100.00%` accuracy on `Dev` and `Fresh External Holdout` reflects **controlled synthetic claims generated from the same labeled templates (`scripts/generate_data.py`) that our regex extractor was built around**. It does **not** represent real-world generalization on arbitrary vendor receipts. On the 10-bill handwritten messy prose slice (`handwritten_messy.jsonl`), accuracy drops to **80.00%** without an LLM (`HW-009`, `HW-010`).

| Split | Dataset Type | Baseline Accuracy | Hybrid RAG + SQL Engine | Rule Citation Accuracy |
|---|---|---|---|---|
| Dev (`n=110`) | Synthetic labeled templates | 55.45% | **100.00%** | **100.00%** |
| Handwritten Messy (`n=10`) | Unstructured prose + edge cases | 50.00% | **80.00%** | **80.00%** |
| Fresh External Holdout (`n=40`) | Synthetic labeled templates (post-freeze) | 52.50% | **100.00%** | **100.00%** |

> **Evaluation Integrity Note:** The earlier 35-claim split (seed `20261214`, retired) had its seed and aggregate summary exposed in Git history and CI. Development evaluation (`scripts/evaluate.py`) now runs strictly on `dev_claims.jsonl` + `dev_labels.jsonl`, CI runs mandatory checks with zero holdout access, and the fresh post-freeze holdout (`scripts/create_holdout.py` + `scripts/evaluate_holdout.py`) stores its labels and seed outside the repository while publishing cryptographic SHA-256 hashes of both the inputs (`dataset_fingerprint_sha256`) and frozen labels (`labels_fingerprint_sha256`) in [`predictions/holdout_provenance.json`](predictions/holdout_provenance.json).

## Policy Retrieval & Extension Readiness
- **Why TF-IDF Beats Plain Keyword Lookup:** `src/core/policy_rag.py` uses TF-IDF cosine similarity + category/field boosting so common boilerplate tokens (`claim`, `bill`, `employee`) are downweighted by IDF while multi-term partial matches rank the right rules without brittle exact-phrase matching.
- **Policy & Schema Extension Adaptation:** Extended rules (`R8` travel window check, `R9` weekend approval justification, `R6` GSTIN mod-36 checksum) and trust metadata (`raw_extracted JSONB` indexed via `idx_bills_raw_extracted_gin` + `audit_log`) integrate without rewriting the core relational schema, re-evaluated across Dev (`100%`) and Handwritten Messy (`80%`).

## Schema & Index Rationale (with Query Plans)
- **Why Relational SQL (PostgreSQL / SQLite):** Strict `CHECK` constraints, partial unique index `uq_bills_duplicate (vendor_norm, bill_number, bill_date, amount) WHERE claim_status != 'needs_more_info'` (blocking finalized duplicates while allowing corrections of `needs_more_info` claims), and SQL window aggregation (`SUM(amount) OVER (PARTITION BY employee_id, claim_date)`) over `approve`d meal bills only.
- **Query Plans (`docs/query_plans.txt` on 50,019 rows — currently SQLite `EXPLAIN QUERY PLAN`):** PostgreSQL/Docker is not installed on the local development laptop, so `docs/query_plans.txt` captures SQLite query plans (`idx_history_emp_date`: `6.45 ms` -> `1.16 ms`; `idx_history_dup_lookup`: `6.37 ms` -> `0.41 ms`; `idx_policy_rules_category`: `0.62 ms` -> `0.30 ms`). Run `python scripts/benchmark_queries.py` against the Docker PostgreSQL stack (`docker compose exec api python scripts/benchmark_queries.py`) to record PostgreSQL `EXPLAIN ANALYZE` plans.

## Key Limitations
- **Auth & Approval Workflow Scope:** API endpoints enforce duplicate-free `X-API-Key` RBAC, `employee_grade` comes from `policy/employee_directory.json`, and self-attested `prior_approval` / `manager_note` flags are rejected as proof of approval — however, static API keys are used instead of OIDC/JWT, and an interactive manager approval UI/API to populate `verified_approvals` is not yet built.
- **Real-World Generalization & OCR:** Synthetic template results (`100%`) overstate real-world accuracy; unstructured prose drops to `80%` offline, and scanned/mixed PDFs rely on `tesseract-ocr` (falling back gracefully to `needs_more_info` when absent). See [docs/limitations.md](docs/limitations.md).

## Documentation
- [Architecture](docs/architecture.md)
- [Data Model & Query Plans](docs/data_model.md)
- [API Reference](docs/api.md)
- [Evaluation & Error Analysis](docs/evaluation.md)
- [Runbook](docs/runbook.md)
- [Known Limitations](docs/limitations.md)
- [DATA.md](DATA.md) · [AI_USAGE.md](AI_USAGE.md)
