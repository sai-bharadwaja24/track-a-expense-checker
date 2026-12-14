# API Reference

OpenAPI interactive docs are served at `/docs` and `/openapi.json`.

## Endpoints

### `GET /health`
Verifies application liveness and database connectivity (`SELECT 1`).
- **200 OK:** `{"status": "ok", "database": "connected"}`
- **503 Service Unavailable:** Database connection failure.

### `GET /version`
Returns active Git commit SHA, `model_version`, and `app_env`.
- **200 OK:** `{"commit_sha": "438ea75", "model_version": "hybrid-rag-sql-v1.0", "app_env": "development"}`

### `POST /claims/check`
Validates claim metadata (`ClaimCheckRequest`), extracts bill fields, executes SQL duplicate & daily meal checks, retrieves relevant policy rules, persists claim/bill/decision/audit in one transaction, and returns `ClaimCheckResponse`.
- **Validation:** Returns `422 Unprocessable Entity` if `travel_end < travel_start`, invalid `employee_grade`, or empty `bill_text`.

### `GET /employees/{employee_id}/history?start_date=YYYY-MM-DD&end_date=YYYY-MM-DD`
Queries `claims_history` using the `(employee_id, claim_date DESC)` composite index.

### `GET /audit/{claim_id}`
Returns the persisted `decisions` row and ordered `audit_log` entries for `claim_id` (`404` if not found).
