# Runbook

## 1. Prerequisites
- Python `3.10+`
- Optional: Docker / Docker Compose for PostgreSQL (`pgvector/pgvector:pg16`); falls back cleanly to SQLite when `DATABASE_URL` is unset.

## 2. One-Command Setup & Verification
```powershell
copy .env.example .env
pip install -r requirements.txt
.\run.ps1
```
To run against Dockerized PostgreSQL instead of SQLite:
```powershell
# Ensure DATABASE_URL=postgresql+psycopg://postgres:postgres@localhost:5432/expense_checker in .env
.\run.ps1 -WithDocker
```

## 3. Individual Commands
```powershell
python scripts/generate_data.py
python scripts/split_data.py
python scripts/load_db.py
python scripts/benchmark_queries.py
python scripts/evaluate.py
pytest -v
```

## 4. Start the API Server
```powershell
uvicorn src.api.main:app --host 0.0.0.0 --port 8000
```
Verify `/health` (`200 OK`) and `/docs` (OpenAPI UI).

## 5. Troubleshooting
- **Duplicate `IntegrityError` during manual DB inserts:** Expected when testing duplicate bills; `save_claim_and_decision` handles `uq_bills_duplicate` automatically and logs rule `R7`.
- **PostgreSQL connection refused:** Wait for `pg_isready` healthcheck in `docker compose ps` before running `scripts/load_db.py`.
