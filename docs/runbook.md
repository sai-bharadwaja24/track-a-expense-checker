# Runbook

## 1. Prerequisites
- Python `3.10+`
- Optional: Docker / Docker Compose for PostgreSQL + containerized API (`tesseract-ocr` included); falls back to SQLite when `DATABASE_URL` points to SQLite.

## 2. Required Environment Variables (`.env`)
Copy `.env.example` to `.env` and set non-placeholder secrets before starting Docker Compose or the API:
- `POSTGRES_DB` (e.g., `expense_checker`)
- `POSTGRES_USER` (e.g., `expense_app`)
- `POSTGRES_PASSWORD` *(required — no insecure default in `docker-compose.yml`; built via `sqlalchemy.engine.URL.create` so URL-reserved characters are encoded safely)*
- `AUTH_REVIEWER_KEY` *(required — API key for `reviewer` role)*
- `AUTH_ADMIN_KEY` *(required — API key for `admin` role)*
- `AUTH_EMPLOYEE_KEYS` *(comma-separated `employee_id:api_key` pairs, e.g., `EMP-501:secret1,EMP-999:secret2`)*
- `GEMINI_API_KEY` *(optional — enables live Gemini extraction & reasoning)*

## 3. One-Command Development Setup & Verification
```powershell
copy .env.example .env
pip install -r requirements.txt
.\run.ps1
```

## 4. Full Docker Compose Stack (PostgreSQL + FastAPI API)
```powershell
# Ensure strong POSTGRES_PASSWORD, AUTH_REVIEWER_KEY, and AUTH_ADMIN_KEY are set in .env
$env:GIT_SHA = (git rev-parse --short HEAD)
docker compose config
docker compose up --build -d
docker compose ps
# Optional: capture live PostgreSQL EXPLAIN ANALYZE plans against Compose DB
docker compose exec api python scripts/benchmark_queries.py
```
Verify `http://localhost:8000/health`, `http://localhost:8000/version` (returns injected `commit_sha`), and `http://localhost:8000/docs`.

## 5. Final Holdout Creation & Scoring (Only After Committing Generator Changes)
```powershell
python scripts/create_holdout.py --count 40
python scripts/evaluate_holdout.py
```
`create_holdout.py` fails closed if Git status cannot be verified or if `scripts/generate_data.py`, `scripts/create_holdout.py`, or `policy/rules.json` have uncommitted changes (unless `--allow-dirty` is explicitly passed, which is recorded in the manifest), stores labels externally (`../.track_a_holdout/final_holdout_labels.jsonl`), and records a non-secret manifest (`predictions/holdout_provenance.json`).
