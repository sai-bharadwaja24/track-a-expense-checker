# Track A: Expense Claim Checker (LLM / RAG)

ValueHealth AI · AI/ML Intern Hiring Hackathon · Amrita Campus

An automated finance claim reviewer that extracts structured fields from messy expense bills (text and PDFs), enforces cross-claim and duplicate-bill constraints in SQL, retrieves numbered reimbursement policy rules via TF-IDF RAG, and serves decisions through a tested FastAPI service.

## Team Ownership (Commit History)
- **Sai Bharadwaja (`@sai-bharadwaja24`) — Chunk 1:** PostgreSQL schema & constraints (`db/schema.sql`), justified indexes (`db/indexes.sql`), SQL window-function cross-claim & duplicate queries (`db/queries.sql`), declarative partitioning design (`db/partitioning_design.sql`), `docker-compose.yml`, and core extraction/RAG/SQL decision engine (`src/core/`).
- **Dhruba (`@Dhruba-git`) — Chunk 2:** 2-page numbered reimbursement policy (`policy/`), seeded synthetic claim + PDF + 50,000-row history generator (`scripts/generate_data.py`), sealed test-split script (`scripts/split_data.py`), DB loader (`scripts/load_db.py`), query-plan benchmark (`scripts/benchmark_queries.py`), and evaluation suite (`scripts/evaluate.py`).
- **Abhinav (`@abhinav-juturu`) — Chunk 3:** Production FastAPI service & Pydantic validation (`src/api/`), automated unit & API smoke tests (`tests/`), pinned `requirements.txt`, `Dockerfile`, CI workflow (`.github/workflows/ci.yml`), one-command runner (`run.ps1`), and `docs/`.

## Quickstart (One Command)
```powershell
copy .env.example .env
pip install -r requirements.txt
.\run.ps1
```
To run with Dockerized PostgreSQL (`pgvector/pgvector:pg16`), set `DATABASE_URL=postgresql+psycopg://postgres:postgres@localhost:5432/expense_checker` in `.env` and run `.\run.ps1 -WithDocker`.

## Results Summary
| Split | Baseline Accuracy | Hybrid SQL + RAG Accuracy | Rule Citation Accuracy |
|---|---|---|---|
| Dev (`n=75`) | 56.00% | **100.00%** | **100.00%** |
| Sealed Test (`n=35`) | 60.00% | **100.00%** | **100.00%** |

## Schema & Index Rationale (with Query Plans)
- **Why Relational SQL (PostgreSQL / SQLite):** Strict `CHECK` constraints, `UNIQUE` composite index `uq_bills_duplicate (vendor_norm, bill_number, bill_date, amount)` to prevent double billing atomically, and SQL window aggregation (`SUM(amount) OVER (PARTITION BY employee_id, claim_date)`) for daily meal caps.
- **Query Plans (`docs/query_plans.txt` on 50,019 rows):**
  - Employee + date range: `SCAN claims_history` (`5.67 ms`) → `SEARCH USING INDEX idx_history_emp_date` (`1.10 ms`).
  - Duplicate check: `SCAN claims_history` (`5.65 ms`) → `SEARCH USING INDEX idx_history_dup_lookup` (`0.39 ms`).
  - Policy lookup: `SCAN policy_rules` (`0.58 ms`) → `SEARCH USING INDEX idx_policy_rules_category` (`0.30 ms`).

## Known Limitations
Digital PDFs and semi-structured receipts are parsed deterministically (plus optional Gemini fallback); scanned image-only PDFs without OCR and foreign-currency receipts are not yet supported. See [docs/limitations.md](docs/limitations.md).

## Documentation
- [Architecture](docs/architecture.md)
- [Data Model & Query Plans](docs/data_model.md)
- [API Reference](docs/api.md)
- [Evaluation & Error Analysis](docs/evaluation.md)
- [Runbook](docs/runbook.md)
- [Known Limitations](docs/limitations.md)
- [DATA.md](DATA.md) · [AI_USAGE.md](AI_USAGE.md)
