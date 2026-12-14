"""One-command idempotent loader for schema, policy rules, and 50,000 history rows."""

from __future__ import annotations

import csv
import sys
from pathlib import Path

from sqlalchemy import text

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.core.config import load_settings
from src.core.db import build_engine, init_schema, upsert_policy_rules
from src.core.policy_rag import load_policy_rules


def load_history_csv(database_url: str | None = None, csv_path: Path | None = None) -> int:
    """Initialize schema/indexes, load policy rules, and bulk-insert 50k history rows."""
    settings = load_settings(database_url)
    engine = build_engine(settings.database_url)
    init_schema(engine)

    rules = load_policy_rules(PROJECT_ROOT / "policy" / "rules.json")
    upsert_policy_rules(engine, rules)

    target_csv = csv_path or (PROJECT_ROOT / "data" / "generated" / "claims_history_50k.csv")
    if not target_csv.exists():
        raise FileNotFoundError(
            f"History CSV not found at {target_csv}. Run scripts/generate_data.py first."
        )

    with engine.connect() as conn:
        existing = conn.execute(text("SELECT COUNT(*) FROM claims_history")).scalar_one()
    if existing and int(existing) >= 50000:
        print(f"claims_history already populated with {existing} rows; skipping reload.")
        return int(existing)

    rows: list[dict] = []
    with target_csv.open("r", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            rows.append(
                {
                    "employee_id": row["employee_id"],
                    "claim_date": row["claim_date"],
                    "vendor": row["vendor"],
                    "vendor_norm": row["vendor_norm"],
                    "bill_number": row["bill_number"],
                    "amount": float(row["amount"]),
                    "category": row["category"],
                }
            )

    insert_sql = text(
        """
        INSERT INTO claims_history (employee_id, claim_date, vendor, vendor_norm, bill_number, amount, category)
        VALUES (:employee_id, :claim_date, :vendor, :vendor_norm, :bill_number, :amount, :category)
        """
    )
    batch_size = 5000
    with engine.begin() as conn:
        for idx in range(0, len(rows), batch_size):
            conn.execute(insert_sql, rows[idx : idx + batch_size])

    print(f"Loaded {len(rows)} rows into claims_history and {len(rules)} policy rules.")
    return len(rows)


if __name__ == "__main__":
    load_history_csv()
