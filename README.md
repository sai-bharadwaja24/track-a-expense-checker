# Track A: Expense Claim Checker (LLM / RAG)

ValueHealth AI · AI/ML Intern Hiring Hackathon · Amrita Campus

An automated finance claim reviewer implementing:
`Bill PDF/Text → Structured Extraction → Policy Retrieval → Pydantic-Validated LLM Reasoning → Deterministic SQL & Policy Enforcement → Final Decision & Audit Log`.

## Team Ownership (Commit History)
- **Sai Bharadwaja (`@sai-bharadwaja24`):** PostgreSQL schema & constraints (`db/schema.sql`), justified indexes (`db/indexes.sql`), SQL window-function cross-claim & duplicate queries (`db/queries.sql`), declarative partitioning design (`db/partitioning_design.sql`), `docker-compose.yml`, and core extraction/RAG/reasoning/SQL engine (`src/core/`).
- **Dhruba (`@Dhruba-git`):** 2-page numbered reimbursement policy (`policy/`), synthetic claim/PDF/history generator (`scripts/generate_data.py`), dev split (`scripts/split_data.py`), DB loader (`scripts/load_db.py`), query-plan benchmark (`scripts/benchmark_queries.py`), and evaluation suite (`scripts/evaluate.py`).
- **Abhinav (`@abhinav-juturu`):** Production FastAPI service & Pydantic validation (`src/api/`), automated unit, concurrency, & API smoke tests (`tests/`), pinned `requirements.txt`, `Dockerfile`, CI workflow (`.github/workflows/ci.yml`), one-command runner (`run.ps1`), and `docs/`.

## Quickstart (One Command)
```powershell
copy .env.example .env
pip install -r requirements.txt
.\run.ps1
```
To run with Dockerized PostgreSQL, set `DATABASE_URL=postgresql+psycopg://postgres:postgres@localhost:5432/expense_checker` in `.env` and run `.\run.ps1 -WithDocker`.

## Results Summary
| Split | Baseline Accuracy | Hybrid RAG + SQL Engine | Rule Citation Accuracy |
|---|---|---|---|
| Dev (`n=110`, synthetic templates) | 55.45% | **100.00%** | **100.00%** |
| Handwritten Messy (`n=10`, prose + edge cases) | 50.00% | **80.00%** | **80.00%** |
| Fresh External Holdout (`n=40`, post-freeze) | 60.00% | **100.00%** | **100.00%** |

> **Evaluation Integrity Note:** The earlier 35-claim split (seed `20261214`, retired) had its seed and aggregate summary exposed in Git history and CI. Development evaluation (`scripts/evaluate.py`) now runs strictly on `dev_claims.jsonl` + `dev_labels.jsonl`, CI never accesses holdout labels, and a fresh post-freeze holdout (`scripts/create_holdout.py` + `scripts/evaluate_holdout.py`) stores its labels and seed strictly outside the repository.

## Schema & Index Rationale (with Query Plans)
- **Why Relational SQL (PostgreSQL / SQLite):** Strict `CHECK` constraints, partial unique index `uq_bills_duplicate (vendor_norm, bill_number, bill_date, amount) WHERE claim_status != 'needs_more_info'` (blocking finalized duplicates while allowing corrections of `needs_more_info` claims), and SQL window aggregation (`SUM(amount) OVER (PARTITION BY employee_id, claim_date)`) over `approve`d meal bills only.
- **Query Plans (`docs/query_plans.txt` on 50,019 rows, SQLite):**
  - Employee + date range: `SCAN claims_history` (`6.45 ms`) → `SEARCH USING INDEX idx_history_emp_date` (`1.16 ms`).
  - Duplicate check: `SCAN claims_history` (`6.37 ms`) → `SEARCH USING INDEX idx_history_dup_lookup` (`0.41 ms`).
  - Policy lookup: `SCAN policy_rules` (`0.62 ms`) → `SEARCH USING INDEX idx_policy_rules_category` (`0.30 ms`).

## Key Limitations
- **Security & Trust Boundary:** No API authentication/authorization is enforced, and `prior_approval` / `manager_note` are trusted from the request payload without external HR verification.
- **Benchmark Caveat:** 100% dev/holdout accuracy reflects synthetic templates matching the regex extractor; unstructured prose bills drop to 80% without an LLM (`HW-009`, `HW-010`), and scanned image PDFs require OCR. See [docs/limitations.md](docs/limitations.md).

## Documentation
- [Architecture](docs/architecture.md)
- [Data Model & Query Plans](docs/data_model.md)
- [API Reference](docs/api.md)
- [Evaluation & Error Analysis](docs/evaluation.md)
- [Runbook](docs/runbook.md)
- [Known Limitations](docs/limitations.md)
- [DATA.md](DATA.md) · [AI_USAGE.md](AI_USAGE.md)
