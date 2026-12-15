# API Reference

OpenAPI interactive docs are served at `/docs` and `/openapi.json` (`/` redirects to `/docs`).

## Authentication, Startup Key Validation & RBAC (`X-API-Key`)
Protected endpoints require an `X-API-Key` header configured via environment variables (`AUTH_REVIEWER_KEY`, `AUTH_ADMIN_KEY`, `AUTH_EMPLOYEE_KEYS`).
- Application startup fails immediately (`ValueError`) if duplicate API keys are assigned across roles/employees or if an `employee_id` appears multiple times in `AUTH_EMPLOYEE_KEYS`.
- Missing keys, unknown keys, or an empty key registry fail closed (`401 Unauthorized`).

| Role | `POST /claims/check` | `GET /employees/{id}/history` | `GET /audit/{claim_id}` |
|---|---|---|---|
| `employee` (scoped to `employee_id`) | Own `employee_id` only (`403` otherwise) | Own `employee_id` only (`403` otherwise) | Forbidden (`403`) |
| `reviewer` | Allowed | Any employee (`200`) | Allowed (`200`) |
| `admin` | Allowed | Any employee (`200`) | Allowed (`200`) |

## Trust Enforcement on `POST /claims/check`
- **Trusted Grade:** `employee_grade` in the request body is optional and never trusted; the API resolves `employee_grade` from `policy/employee_directory.json` (returning `403` if the employee is missing or inactive) and records `grade_spoof_detected` in `evidence.trust_checks`.
- **Verified Approvals:** Request `prior_approval` and `manager_note` are treated strictly as self-attested hints. Hotel prior approval (`R3`) and weekend manager approval (`R9`) require server-verified records.

## Endpoints
- `GET /health` *(Public)* — DB liveness (`SELECT 1`).
- `GET /version` *(Public)* — Git commit SHA, `model_version`, `app_env`.
- `POST /claims/check` *(Auth: `employee` own scope, `reviewer`, `admin`)* — Extracts bill fields, enforces RBAC & trust checks, evaluates rules/SQL, persists audit log.
- `GET /employees/{employee_id}/history?start_date=YYYY-MM-DD&end_date=YYYY-MM-DD` *(Auth: `employee` own scope, `reviewer`, `admin`)* — Returns submitted + seeded historical claims.
- `GET /audit/{claim_id}` *(Auth: `reviewer`, `admin`)* — Returns stored decision and ordered `audit_log` entries (`404` if missing).
