"""Parameterized database layer for PostgreSQL and SQLite."""

from __future__ import annotations

import json
import re
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Any, Iterator

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

from src.core.config import PROJECT_ROOT

CORP_SUFFIXES = {"pvt", "private", "ltd", "limited", "llp", "inc", "corp", "llc", "co"}

SQLITE_SCHEMA_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS policy_rules (
        rule_number TEXT PRIMARY KEY,
        title TEXT NOT NULL,
        category TEXT NOT NULL CHECK (category IN ('meal', 'cab', 'hotel', 'train', 'general', 'duplicate')),
        rule_text TEXT NOT NULL,
        max_amount REAL CHECK (max_amount IS NULL OR max_amount >= 0),
        requires_prior_approval INTEGER NOT NULL DEFAULT 0,
        effective_from TEXT NOT NULL DEFAULT CURRENT_DATE
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS claims (
        claim_id TEXT PRIMARY KEY,
        employee_id TEXT NOT NULL,
        employee_grade TEXT NOT NULL CHECK (employee_grade IN ('L1', 'L2', 'L3', 'L4', 'M1', 'M2')),
        trip_purpose TEXT NOT NULL,
        travel_start TEXT NOT NULL,
        travel_end TEXT NOT NULL CHECK (travel_end >= travel_start),
        prior_approval INTEGER NOT NULL DEFAULT 0,
        manager_note TEXT,
        submitted_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS bills (
        bill_id TEXT PRIMARY KEY,
        claim_id TEXT NOT NULL REFERENCES claims(claim_id) ON DELETE CASCADE,
        vendor TEXT NOT NULL,
        vendor_norm TEXT NOT NULL,
        bill_number TEXT NOT NULL,
        bill_date TEXT NOT NULL,
        amount REAL NOT NULL CHECK (amount >= 0),
        category TEXT NOT NULL CHECK (category IN ('meal', 'cab', 'hotel', 'train', 'other')),
        gst_number TEXT,
        claim_status TEXT NOT NULL DEFAULT 'approve' CHECK (claim_status IN ('approve', 'reject', 'needs_more_info')),
        raw_extracted TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    );
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS uq_bills_duplicate
        ON bills (vendor_norm, bill_number, bill_date, amount)
        WHERE claim_status != 'needs_more_info';
    """,
    """
    CREATE TABLE IF NOT EXISTS decisions (
        decision_id INTEGER PRIMARY KEY AUTOINCREMENT,
        claim_id TEXT NOT NULL UNIQUE REFERENCES claims(claim_id) ON DELETE CASCADE,
        decision TEXT NOT NULL CHECK (decision IN ('approve', 'reject', 'needs_more_info')),
        rule_number TEXT NOT NULL,
        reason TEXT NOT NULL CHECK (length(trim(reason)) > 0),
        model_version TEXT NOT NULL,
        decided_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS audit_log (
        audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
        claim_id TEXT NOT NULL,
        action TEXT NOT NULL,
        rule_number TEXT,
        details TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS claims_history (
        history_id INTEGER PRIMARY KEY AUTOINCREMENT,
        employee_id TEXT NOT NULL,
        claim_date TEXT NOT NULL,
        vendor TEXT NOT NULL,
        vendor_norm TEXT NOT NULL,
        bill_number TEXT NOT NULL,
        amount REAL NOT NULL CHECK (amount >= 0),
        category TEXT NOT NULL CHECK (category IN ('meal', 'cab', 'hotel', 'train', 'other'))
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_history_emp_date ON claims_history (employee_id, claim_date DESC);",
    "CREATE INDEX IF NOT EXISTS idx_history_dup_lookup ON claims_history (vendor_norm, bill_number, claim_date, amount);",
    "CREATE INDEX IF NOT EXISTS idx_bills_claim_cat_date ON bills (claim_id, category, bill_date);",
    "CREATE INDEX IF NOT EXISTS idx_policy_rules_category ON policy_rules (category);",
]


def normalize_vendor(vendor: str) -> str:
    """Normalize vendor names and strip trailing corporate entity suffixes."""
    cleaned = re.sub(r"[^a-z0-9\s]", " ", (vendor or "").lower())
    tokens = cleaned.split()
    while len(tokens) > 1 and tokens[-1] in CORP_SUFFIXES:
        tokens.pop()
    return " ".join(tokens).strip()


def build_engine(database_url: str) -> Engine:
    """Create a SQLAlchemy engine with FK enforcement and concurrency timeouts."""
    connect_args: dict[str, Any] = {}
    if database_url.startswith("sqlite:///"):
        db_path = Path(database_url.replace("sqlite:///", "", 1))
        db_path.parent.mkdir(parents=True, exist_ok=True)
        connect_args["timeout"] = 30
        connect_args["check_same_thread"] = False
    engine = create_engine(database_url, connect_args=connect_args, future=True)
    if database_url.startswith("sqlite"):
        @event.listens_for(engine, "connect")
        def _set_sqlite_pragma(dbapi_conn: Any, _record: Any) -> None:
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA busy_timeout=30000")
            if ":memory:" not in database_url:
                cursor.execute("PRAGMA journal_mode=WAL")
            cursor.close()
    return engine


def init_schema(engine: Engine) -> None:
    """Initialize schema and indexes for either PostgreSQL or SQLite."""
    dialect = engine.dialect.name
    if dialect == "sqlite":
        with engine.begin() as conn:
            for stmt in SQLITE_SCHEMA_STATEMENTS:
                conn.execute(text(stmt))
        return

    schema_sql = (PROJECT_ROOT / "db" / "schema.sql").read_text(encoding="utf-8")
    indexes_sql = (PROJECT_ROOT / "db" / "indexes.sql").read_text(encoding="utf-8")
    with engine.begin() as conn:
        for block in (schema_sql, indexes_sql):
            for stmt in [s.strip() for s in block.split(";") if s.strip()]:
                conn.execute(text(stmt))


@contextmanager
def db_transaction(engine: Engine) -> Iterator[Any]:
    """Yield an ACID database connection inside an explicit transaction."""
    with engine.begin() as conn:
        yield conn


def upsert_policy_rules(engine: Engine, rules: list[dict[str, Any]]) -> None:
    """Insert or update numbered policy rules in policy_rules."""
    sql = text(
        """
        INSERT INTO policy_rules (rule_number, title, category, rule_text, max_amount, requires_prior_approval)
        VALUES (:rule_number, :title, :category, :rule_text, :max_amount, :requires_prior_approval)
        ON CONFLICT (rule_number) DO UPDATE SET
            title = EXCLUDED.title,
            category = EXCLUDED.category,
            rule_text = EXCLUDED.rule_text,
            max_amount = EXCLUDED.max_amount,
            requires_prior_approval = EXCLUDED.requires_prior_approval
        """
    )
    is_sqlite = engine.dialect.name == "sqlite"
    with engine.begin() as conn:
        for rule in rules:
            params = {
                "rule_number": rule["rule_number"],
                "title": rule["title"],
                "category": rule["category"],
                "rule_text": rule["rule_text"],
                "max_amount": rule.get("max_amount"),
                "requires_prior_approval": int(bool(rule.get("requires_prior_approval", False)))
                if is_sqlite
                else bool(rule.get("requires_prior_approval", False)),
            }
            conn.execute(sql, params)


def compute_daily_meal_total(
    engine: Engine,
    employee_id: str,
    bill_date: str,
    exclude_claim_id: str | None = None,
) -> float:
    """Compute approved daily meal total for an employee/date via SQL window function."""
    sql = text(
        """
        WITH all_meals AS (
            SELECT c.employee_id AS employee_id, CAST(b.bill_date AS TEXT) AS claim_date, b.amount AS amount
            FROM bills b
            JOIN claims c ON c.claim_id = b.claim_id
            JOIN decisions d ON d.claim_id = b.claim_id
            WHERE b.category = 'meal'
              AND d.decision = 'approve'
              AND c.employee_id = :employee_id
              AND CAST(b.bill_date AS TEXT) = :bill_date
              AND (CAST(:exclude_claim_id AS TEXT) IS NULL OR c.claim_id != :exclude_claim_id)
            UNION ALL
            SELECT h.employee_id AS employee_id, CAST(h.claim_date AS TEXT) AS claim_date, h.amount AS amount
            FROM claims_history h
            WHERE h.category = 'meal'
              AND h.employee_id = :employee_id
              AND CAST(h.claim_date AS TEXT) = :bill_date
        ),
        windowed AS (
            SELECT
                employee_id,
                claim_date,
                SUM(amount) OVER (PARTITION BY employee_id, claim_date) AS daily_total
            FROM all_meals
        )
        SELECT daily_total FROM windowed LIMIT 1
        """
    )
    with engine.connect() as conn:
        row = conn.execute(
            sql,
            {
                "employee_id": employee_id,
                "bill_date": bill_date,
                "exclude_claim_id": exclude_claim_id,
            },
        ).fetchone()
    return float(row[0]) if row and row[0] is not None else 0.0


def check_duplicate_bill(
    engine: Engine,
    vendor_norm: str,
    bill_number: str,
    bill_date: str,
    amount: float,
    exclude_claim_id: str | None = None,
) -> dict[str, Any] | None:
    """Check finalized active bills and 50k claims_history for duplicate submissions.

    Claims currently marked needs_more_info are excluded so users can resubmit corrected bills.
    """
    if not vendor_norm or not bill_number or not bill_date:
        return None
    sql = text(
        """
        SELECT 'bills' AS source_table, b.claim_id AS matched_id, c.employee_id AS employee_id
        FROM bills b
        JOIN claims c ON c.claim_id = b.claim_id
        JOIN decisions d ON d.claim_id = b.claim_id
        WHERE b.vendor_norm = :vendor_norm
          AND b.bill_number = :bill_number
          AND CAST(b.bill_date AS TEXT) = :bill_date
          AND ABS(b.amount - :amount) < 0.01
          AND d.decision != 'needs_more_info'
          AND (CAST(:exclude_claim_id AS TEXT) IS NULL OR b.claim_id != :exclude_claim_id)
        UNION ALL
        SELECT 'claims_history' AS source_table, CAST(h.history_id AS TEXT) AS matched_id, h.employee_id AS employee_id
        FROM claims_history h
        WHERE h.vendor_norm = :vendor_norm
          AND h.bill_number = :bill_number
          AND CAST(h.claim_date AS TEXT) = :bill_date
          AND ABS(h.amount - :amount) < 0.01
        LIMIT 1
        """
    )
    with engine.connect() as conn:
        row = conn.execute(
            sql,
            {
                "vendor_norm": vendor_norm,
                "bill_number": bill_number,
                "bill_date": bill_date,
                "amount": float(amount),
                "exclude_claim_id": exclude_claim_id,
            },
        ).fetchone()
    if not row:
        return None
    return {"source_table": row[0], "matched_id": row[1], "employee_id": row[2]}


def get_employee_claims(
    engine: Engine,
    employee_id: str,
    start_date: str,
    end_date: str,
) -> list[dict[str, Any]]:
    """Fetch both newly submitted claims and seeded historical records for an employee."""
    is_sqlite = engine.dialect.name == "sqlite"
    start_param: Any = start_date if is_sqlite else date.fromisoformat(start_date)
    end_param: Any = end_date if is_sqlite else date.fromisoformat(end_date)
    sql = text(
        """
        SELECT 'submitted' AS source, c.claim_id AS record_id, c.employee_id,
               CAST(b.bill_date AS TEXT) AS claim_date, b.vendor, b.bill_number,
               b.amount, b.category, d.decision, d.rule_number
        FROM claims c
        JOIN bills b ON b.claim_id = c.claim_id
        JOIN decisions d ON d.claim_id = c.claim_id
        WHERE c.employee_id = :employee_id
          AND b.bill_date BETWEEN :start_date AND :end_date
        UNION ALL
        SELECT 'claims_history' AS source, CAST(h.history_id AS TEXT) AS record_id, h.employee_id,
               CAST(h.claim_date AS TEXT) AS claim_date, h.vendor, h.bill_number,
               h.amount, h.category, 'approve' AS decision, 'R10' AS rule_number
        FROM claims_history h
        WHERE h.employee_id = :employee_id
          AND h.claim_date BETWEEN :start_date AND :end_date
        ORDER BY claim_date DESC
        LIMIT 100
        """
    )
    with engine.connect() as conn:
        rows = conn.execute(
            sql,
            {"employee_id": employee_id, "start_date": start_param, "end_date": end_param},
        ).mappings()
        return [dict(r) for r in rows]


def save_claim_and_decision(
    engine: Engine,
    claim: dict[str, Any],
    extracted: dict[str, Any],
    decision: str,
    rule_number: str,
    reason: str,
    model_version: str,
    evidence: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Persist claim, bill, decision, and audit log atomically in one transaction.

    Updates existing bill rows on claim_id resubmission so claim/bill/decision stay
    consistent, and handles duplicate-bill unique index violations explicitly.
    """
    is_sqlite = engine.dialect.name == "sqlite"
    claim_id = claim["claim_id"]
    bill_id = f"BILL-{claim_id}"
    vendor = extracted.get("vendor") or "UNKNOWN_VENDOR"
    vendor_norm = normalize_vendor(vendor) or "unknown_vendor"
    bill_number = extracted.get("bill_number") or f"MISSING-{claim_id}"
    bill_date = extracted.get("bill_date") or claim["travel_start"]
    amount = max(0.0, float(extracted.get("amount") or 0.0))
    category = extracted.get("category") or "other"
    if category not in ("meal", "cab", "hotel", "train", "other"):
        category = "other"

    def _insert_claim_stmt(conn: Any) -> None:
        conn.execute(
            text(
                """
                INSERT INTO claims (
                    claim_id, employee_id, employee_grade, trip_purpose,
                    travel_start, travel_end, prior_approval, manager_note
                )
                VALUES (
                    :claim_id, :employee_id, :employee_grade, :trip_purpose,
                    :travel_start, :travel_end, :prior_approval, :manager_note
                )
                ON CONFLICT (claim_id) DO UPDATE SET
                    employee_id = EXCLUDED.employee_id,
                    employee_grade = EXCLUDED.employee_grade,
                    trip_purpose = EXCLUDED.trip_purpose,
                    travel_start = EXCLUDED.travel_start,
                    travel_end = EXCLUDED.travel_end,
                    prior_approval = EXCLUDED.prior_approval,
                    manager_note = EXCLUDED.manager_note
                """
            ),
            {
                "claim_id": claim_id,
                "employee_id": claim["employee_id"],
                "employee_grade": claim["employee_grade"],
                "trip_purpose": claim["trip_purpose"],
                "travel_start": str(claim["travel_start"]),
                "travel_end": str(claim["travel_end"]),
                "prior_approval": int(bool(claim.get("prior_approval", False)))
                if is_sqlite
                else bool(claim.get("prior_approval", False)),
                "manager_note": claim.get("manager_note"),
            },
        )

    def _insert_decision_and_audit(conn: Any, final_dec: str, final_rule: str, final_reason: str, action: str) -> None:
        conn.execute(
            text(
                """
                INSERT INTO decisions (claim_id, decision, rule_number, reason, model_version)
                VALUES (:claim_id, :decision, :rule_number, :reason, :model_version)
                ON CONFLICT (claim_id) DO UPDATE SET
                    decision = EXCLUDED.decision,
                    rule_number = EXCLUDED.rule_number,
                    reason = EXCLUDED.reason,
                    model_version = EXCLUDED.model_version
                """
            ),
            {
                "claim_id": claim_id,
                "decision": final_dec,
                "rule_number": final_rule,
                "reason": final_reason,
                "model_version": model_version,
            },
        )
        conn.execute(
            text(
                """
                INSERT INTO audit_log (claim_id, action, rule_number, details)
                VALUES (:claim_id, :action, :rule_number, :details)
                """
            ),
            {
                "claim_id": claim_id,
                "action": action,
                "rule_number": final_rule,
                "details": json.dumps(
                    {
                        "decision": final_dec,
                        "vendor": vendor,
                        "bill_number": bill_number,
                        "bill_date": str(bill_date),
                        "amount": amount,
                        "category": category,
                        "evidence": evidence or {},
                    }
                ),
            },
        )

    try:
        with engine.begin() as conn:
            _insert_claim_stmt(conn)
            conn.execute(
                text(
                    """
                    INSERT INTO bills (
                        bill_id, claim_id, vendor, vendor_norm, bill_number,
                        bill_date, amount, category, gst_number, claim_status, raw_extracted
                    )
                    VALUES (
                        :bill_id, :claim_id, :vendor, :vendor_norm, :bill_number,
                        :bill_date, :amount, :category, :gst_number, :claim_status, :raw_extracted
                    )
                    ON CONFLICT (bill_id) DO UPDATE SET
                        vendor = EXCLUDED.vendor,
                        vendor_norm = EXCLUDED.vendor_norm,
                        bill_number = EXCLUDED.bill_number,
                        bill_date = EXCLUDED.bill_date,
                        amount = EXCLUDED.amount,
                        category = EXCLUDED.category,
                        gst_number = EXCLUDED.gst_number,
                        claim_status = EXCLUDED.claim_status,
                        raw_extracted = EXCLUDED.raw_extracted
                    """
                ),
                {
                    "bill_id": bill_id,
                    "claim_id": claim_id,
                    "vendor": vendor,
                    "vendor_norm": vendor_norm,
                    "bill_number": bill_number,
                    "bill_date": str(bill_date),
                    "amount": amount,
                    "category": category,
                    "gst_number": extracted.get("gst_number"),
                    "claim_status": decision,
                    "raw_extracted": json.dumps(extracted),
                },
            )
            _insert_decision_and_audit(conn, decision, rule_number, reason, "DECISION_RECORDED")
        return {"decision": decision, "rule_number": rule_number, "reason": reason, "duplicate_conflict": False}
    except IntegrityError as exc:
        err_msg = str(exc).lower()
        if "uq_bills_duplicate" in err_msg or "unique constraint" in err_msg:
            dup_reason = (
                f"Rejected: duplicate bill detected by DB unique index for vendor '{vendor}', "
                f"bill '{bill_number}' on {bill_date} (INR {amount:.2f})."
            )
            with engine.begin() as conn:
                _insert_claim_stmt(conn)
                _insert_decision_and_audit(conn, "reject", "R7", dup_reason, "DUPLICATE_BLOCKED")
            return {"decision": "reject", "rule_number": "R7", "reason": dup_reason, "duplicate_conflict": True}
        raise
