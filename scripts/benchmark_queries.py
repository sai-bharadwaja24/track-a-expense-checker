"""Run before/after index query plans on the 50,000-row claims_history table."""

from __future__ import annotations

import sys
import time
from pathlib import Path

from sqlalchemy import text

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.core.config import load_settings
from src.core.db import build_engine

BENCHMARK_QUERIES = {
    "1_employee_date_range": (
        "SELECT history_id, employee_id, claim_date, vendor, amount, category "
        "FROM claims_history "
        "WHERE employee_id = 'EMP-0042' AND claim_date BETWEEN '2026-01-01' AND '2026-06-30' "
        "ORDER BY claim_date DESC"
    ),
    "2_duplicate_bill_lookup": (
        "SELECT history_id, employee_id FROM claims_history "
        "WHERE vendor_norm = 'spice garden' AND bill_number = 'HIST-100042' "
        "AND claim_date = '2026-02-15' AND amount = 450.00"
    ),
    "3_policy_rule_lookup": (
        "SELECT rule_number, title, max_amount FROM policy_rules WHERE category = 'meal'"
    ),
}

INDEX_NAMES = [
    ("idx_history_emp_date", "CREATE INDEX idx_history_emp_date ON claims_history (employee_id, claim_date DESC)"),
    ("idx_history_dup_lookup", "CREATE INDEX idx_history_dup_lookup ON claims_history (vendor_norm, bill_number, claim_date, amount)"),
    ("idx_policy_rules_category", "CREATE INDEX idx_policy_rules_category ON policy_rules (category)"),
]


def run_benchmark(database_url: str | None = None) -> Path:
    """Measure query plans and execution latency before and after creating indexes."""
    settings = load_settings(database_url)
    engine = build_engine(settings.database_url)
    explain_prefix = "EXPLAIN QUERY PLAN " if engine.dialect.name == "sqlite" else "EXPLAIN ANALYZE "

    lines: list[str] = [f"Database Dialect: {engine.dialect.name}", "=" * 72]

    with engine.begin() as conn:
        for idx_name, _ in INDEX_NAMES:
            conn.execute(text(f"DROP INDEX IF EXISTS {idx_name}"))

    lines.append("\n--- BEFORE INDEXES ---")
    with engine.connect() as conn:
        for name, sql in BENCHMARK_QUERIES.items():
            t0 = time.perf_counter()
            plan_rows = conn.execute(text(explain_prefix + sql)).fetchall()
            conn.execute(text(sql)).fetchall()
            elapsed_ms = (time.perf_counter() - t0) * 1000
            lines.append(f"\nQuery {name} ({elapsed_ms:.2f} ms):")
            for r in plan_rows:
                lines.append("  " + " | ".join(str(x) for x in r))

    with engine.begin() as conn:
        for _, ddl in INDEX_NAMES:
            conn.execute(text(ddl))
        if engine.dialect.name == "postgresql":
            conn.execute(text("ANALYZE claims_history"))
            conn.execute(text("ANALYZE policy_rules"))

    lines.append("\n--- AFTER INDEXES ---")
    with engine.connect() as conn:
        for name, sql in BENCHMARK_QUERIES.items():
            t0 = time.perf_counter()
            plan_rows = conn.execute(text(explain_prefix + sql)).fetchall()
            conn.execute(text(sql)).fetchall()
            elapsed_ms = (time.perf_counter() - t0) * 1000
            lines.append(f"\nQuery {name} ({elapsed_ms:.2f} ms):")
            for r in plan_rows:
                lines.append("  " + " | ".join(str(x) for x in r))

    out_path = PROJECT_ROOT / "docs" / "query_plans.txt"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Query plan benchmark saved -> {out_path}")
    return out_path


if __name__ == "__main__":
    run_benchmark()
