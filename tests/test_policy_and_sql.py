"""Tests for policy rules, SQL cross-claim aggregation, duplicate constraints, and RAG."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import text

from src.core.config import load_settings
from src.core.db import build_engine, init_schema, upsert_policy_rules
from src.core.decision_engine import evaluate_claim
from src.core.policy_rag import PolicyRetriever, load_policy_rules


def _setup_db(tmp_path: Path):
    """Create an isolated SQLite DB initialized with schema and policy rules."""
    db_url = f"sqlite:///{(tmp_path / 'test.db').as_posix()}"
    settings = load_settings(database_url_override=db_url)
    engine = build_engine(settings.database_url)
    init_schema(engine)
    rules = load_policy_rules()
    upsert_policy_rules(engine, rules)
    return engine, settings, PolicyRetriever(rules)


def test_cross_claim_daily_meal_cap_sql(tmp_path: Path) -> None:
    """Two compliant meal claims on the same day exceeding INR 800 total must trigger R1."""
    engine, settings, rag = _setup_db(tmp_path)

    claim1 = {
        "claim_id": "CLM-M1",
        "employee_id": "EMP-77",
        "employee_grade": "L2",
        "trip_purpose": "Client visit",
        "travel_start": "2026-04-15",
        "travel_end": "2026-04-16",
        "prior_approval": False,
        "manager_note": None,
        "bill_text": (
            "Vendor: Spice Garden\nBill No: M-101\nDate: 2026-04-15\n"
            "Category: meal\nGSTIN: 29ABCDE1234F1Z5\nTotal Amount: INR 450.00"
        ),
    }
    claim2 = {
        "claim_id": "CLM-M2",
        "employee_id": "EMP-77",
        "employee_grade": "L2",
        "trip_purpose": "Client visit",
        "travel_start": "2026-04-15",
        "travel_end": "2026-04-16",
        "prior_approval": False,
        "manager_note": None,
        "bill_text": (
            "Vendor: Dakshin Bistro\nBill No: M-102\nDate: 2026-04-15\n"
            "Category: meal\nGSTIN: 29ABCDE1234F1Z5\nTotal Amount: INR 420.00"
        ),
    }

    res1 = evaluate_claim(claim1, engine, settings, rag)
    res2 = evaluate_claim(claim2, engine, settings, rag)

    assert res1["decision"] == "approve"
    assert res1["rule_number"] == "R10"
    assert res2["decision"] == "reject"
    assert res2["rule_number"] == "R1"


def test_duplicate_bill_blocked_and_audited(tmp_path: Path) -> None:
    """Submitting the exact same bill twice is rejected with R7 and recorded in audit_log."""
    engine, settings, rag = _setup_db(tmp_path)

    bill = (
        "Vendor: QuickRide Cabs\nBill No: CAB-55\nDate: 2026-04-15\n"
        "Category: cab\nPickup Time: 22:15\nTotal Amount: INR 380.00"
    )
    c1 = {
        "claim_id": "CLM-D1",
        "employee_id": "EMP-88",
        "employee_grade": "L3",
        "trip_purpose": "Late return",
        "travel_start": "2026-04-15",
        "travel_end": "2026-04-15",
        "prior_approval": False,
        "manager_note": None,
        "bill_text": bill,
    }
    c2 = dict(c1, claim_id="CLM-D2", employee_id="EMP-89")

    assert evaluate_claim(c1, engine, settings, rag)["decision"] == "approve"
    res2 = evaluate_claim(c2, engine, settings, rag)
    assert res2["decision"] == "reject"
    assert res2["rule_number"] == "R7"

    with engine.connect() as conn:
        audit_count = conn.execute(
            text("SELECT COUNT(*) FROM audit_log WHERE claim_id = 'CLM-D2' AND rule_number = 'R7'")
        ).scalar_one()
    assert audit_count == 1


def test_hotel_cab_train_and_weekend_rules(tmp_path: Path) -> None:
    """Verify R2 (daytime cab), R3 (hotel cap), R4 (train grade), and R9 (weekend note)."""
    engine, settings, rag = _setup_db(tmp_path)

    day_cab = {
        "claim_id": "CLM-C1",
        "employee_id": "EMP-10",
        "employee_grade": "L2",
        "trip_purpose": "Meeting",
        "travel_start": "2026-04-15",
        "travel_end": "2026-04-15",
        "prior_approval": False,
        "manager_note": None,
        "bill_text": (
            "Vendor: CityLink Taxi\nBill No: C-11\nDate: 2026-04-15\n"
            "Category: cab\nPickup Time: 14:00\nTotal Amount: INR 310.00"
        ),
    }
    assert evaluate_claim(day_cab, engine, settings, rag)["rule_number"] == "R2"

    expensive_hotel = {
        "claim_id": "CLM-H1",
        "employee_id": "EMP-10",
        "employee_grade": "L2",
        "trip_purpose": "Conference",
        "travel_start": "2026-04-15",
        "travel_end": "2026-04-16",
        "prior_approval": False,
        "manager_note": None,
        "bill_text": (
            "Vendor: Grand Residency\nBill No: H-99\nDate: 2026-04-15\n"
            "Category: hotel\nStay: 1 night\nGSTIN: 29ABCDE1234F1Z5\nTotal Amount: INR 5200.00"
        ),
    }
    assert evaluate_claim(expensive_hotel, engine, settings, rag)["rule_number"] == "R3"

    first_ac_l1 = {
        "claim_id": "CLM-T1",
        "employee_id": "EMP-10",
        "employee_grade": "L1",
        "trip_purpose": "Site visit",
        "travel_start": "2026-04-15",
        "travel_end": "2026-04-16",
        "prior_approval": False,
        "manager_note": None,
        "bill_text": (
            "Vendor: IRCTC\nBill No: PNR-8812\nDate: 2026-04-15\n"
            "Category: train\nClass: 1AC\nTotal Amount: INR 2800.00"
        ),
    }
    assert evaluate_claim(first_ac_l1, engine, settings, rag)["rule_number"] == "R4"

    # 2026-04-18 is a Saturday
    weekend_claim = {
        "claim_id": "CLM-W1",
        "employee_id": "EMP-10",
        "employee_grade": "L2",
        "trip_purpose": "Weekend rollout",
        "travel_start": "2026-04-18",
        "travel_end": "2026-04-19",
        "prior_approval": False,
        "manager_note": None,
        "bill_text": (
            "Vendor: Urban Thali\nBill No: W-20\nDate: 2026-04-18\n"
            "Category: meal\nTotal Amount: INR 340.00"
        ),
    }
    res_wk = evaluate_claim(weekend_claim, engine, settings, rag)
    assert res_wk["decision"] == "needs_more_info"
    assert res_wk["rule_number"] == "R9"
