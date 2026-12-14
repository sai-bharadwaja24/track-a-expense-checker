# Data Model & Query-Plan Rationale

## Storage Choice
We use **PostgreSQL** (`pgvector/pgvector:pg16` via `docker-compose.yml`) as the primary store, with compatible SQLite DDL in `src/core/db.py` for offline test execution. Relational storage fits the workload because:
- Claims, bills, decisions, and audit records have strict foreign keys and `CHECK` constraints (`amount >= 0`, valid `employee_grade`, valid `decision`).
- Cross-claim rules (daily meal cap per employee/day) require exact SQL window aggregation (`SUM() OVER (PARTITION BY employee_id, claim_date)`).
- Duplicate bill prevention is enforced atomically at the database layer via `UNIQUE INDEX uq_bills_duplicate ON bills (vendor_norm, bill_number, bill_date, amount)`.

## Core Tables (`db/schema.sql`)
- `policy_rules`: Numbered rules (`R1`–`R10`), category, optional `max_amount`, `requires_prior_approval`.
- `claims`: Claim header (`claim_id`, `employee_id`, `employee_grade`, `trip_purpose`, `travel_start`, `travel_end`, `prior_approval`, `manager_note`).
- `bills`: Extracted bill attributes, `raw_extracted JSONB`, and `uq_bills_duplicate`.
- `decisions`: One decision (`approve`, `reject`, `needs_more_info`) per claim with `rule_number` and `model_version`.
- `audit_log`: Immutable event trail recorded in the same transaction as `decisions`.
- `claims_history`: 50,000+ historical records for indexing, cross-claim totals, and duplicate checks.

## Index Rationale & Query-Plan Evidence (`db/indexes.sql`)
Every index maps to an active query run by the system:
1. `idx_history_emp_date (employee_id, claim_date DESC)` — speeds up employee date-range audits and daily meal lookups.
2. `idx_history_dup_lookup (vendor_norm, bill_number, claim_date, amount)` — speeds up historical duplicate checks.
3. `idx_bills_claim_cat_date (claim_id, category, bill_date)` — speeds up cross-claim meal joins.
4. `idx_policy_rules_category (category)` — speeds up category rule lookups.
5. `idx_bills_raw_extracted_gin` (PostgreSQL `GIN`) — enables ad-hoc queries on new extracted fields inside `raw_extracted JSONB` without rewriting the schema.

### Measured Before/After Plans (`scripts/benchmark_queries.py` on 50,019 rows)
- **Employee + date range:** `SCAN claims_history` + `USE TEMP B-TREE FOR ORDER BY` (`5.67 ms`) → `SEARCH claims_history USING INDEX idx_history_emp_date` (`1.10 ms`).
- **Duplicate bill lookup:** `SCAN claims_history` (`5.65 ms`) → `SEARCH claims_history USING INDEX idx_history_dup_lookup` (`0.39 ms`).
- **Policy rule lookup:** `SCAN policy_rules` (`0.58 ms`) → `SEARCH policy_rules USING INDEX idx_policy_rules_category` (`0.30 ms`).

See [query_plans.txt](query_plans.txt) for raw plan output.

## Partitioning Design at 50M Rows (`db/partitioning_design.sql`)
At 50M rows, `claims_history_partitioned` uses declarative **monthly `RANGE (claim_date)` partitioning**:
- **Speeds up:** Date-bounded employee history audits, monthly finance reconciliation, and retention archival (`DROP TABLE` on expired months).
- **Slows down:** Duplicate bill lookups that omit `bill_date` (forces scanning every monthly partition).
