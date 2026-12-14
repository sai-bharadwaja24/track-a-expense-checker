# Track A: Expense Claim Checker (LLM / RAG)

ValueHealth AI · AI/ML Intern Hiring Hackathon · Amrita Campus

## Team Members
- **Sai Bharadwaja** (`@sai-bharadwaja24`)
- **Dhruba** (`@Dhruba-git`)
- **Abhinav** (`@abhinav-juturu`)

## Planned Architecture
1. **Data Layer (PostgreSQL):** Normalized `claims`, `bills`, `decisions`, `policy_rules`, and 50,000-row `claims_history` tables with `CHECK` constraints, duplicate-bill unique index, and SQL window/aggregation cross-claim rules.
2. **Extraction & Policy RAG:** Structured field extraction (`vendor`, `date`, `amount`, `category`, `gst_number`) + policy retrieval + SQL rule verification (`approve` / `reject` / `needs_more_info` + cited rule number).
3. **API & Evaluation:** FastAPI service (`/health`, `/version`, `/claims/check`), `pytest` suite, sealed test-set evaluation vs. baseline, and `EXPLAIN ANALYZE` query-plan evidence.

## Documentation
- [DATA.md](DATA.md) — Data generation, fields, known gaps, and sealed test split
- [AI_USAGE.md](AI_USAGE.md) — AI tools used and 3 caught agent mistakes
- `docs/` — Architecture, data model, API reference, evaluation, runbook, and limitations (to be populated)
