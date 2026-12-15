# Runbook

## 1. Prerequisites
- Python `3.10+`
- Optional: Docker / Docker Compose for PostgreSQL (`pgvector/pgvector:pg16`); falls back cleanly to SQLite when `DATABASE_URL` is unset.

## 2. One-Command Development Setup & Verification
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

## 3. Development Commands (No Holdout Access)
```powershell
python scripts/generate_data.py
python scripts/split_data.py
python scripts/load_db.py
python scripts/benchmark_queries.py
python scripts/evaluate.py
pytest -v
```

## 4. Final Holdout Creation & Scoring (Run Manually After Dev Freeze)
```powershell
python scripts/create_holdout.py --count 40
python scripts/evaluate_holdout.py
```
`create_holdout.py` refuses to write labels inside the repository (`../.track_a_holdout/final_holdout_labels.jsonl` by default, or configure `HOLDOUT_LABELS_DIR`).

## 5. Start the API Server
```powershell
uvicorn src.api.main:app --host 0.0.0.0 --port 8000
```
Verify `/health` (`200 OK`) and `/docs` (OpenAPI UI).
