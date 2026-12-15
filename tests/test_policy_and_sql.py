"""Tests for policy rules, SQL aggregation, concurrency, GSTIN/train/missingness, and LLM/RAG."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url

from src.core.config import build_postgres_url, load_settings, validate_database_url
from src.core.db import build_engine, init_schema, upsert_policy_rules
from src.core.decision_engine import evaluate_claim
from src.core.directory import compute_expense_fingerprint, verify_claim_approval
from src.core.policy_rag import PolicyRetriever, load_policy_rules

VALID_GST = "29ABCDE1234F1ZW"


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
            f"Vendor: Spice Garden\nBill No: M-101\nDate: 2026-04-15\n"
            f"Category: meal\nGSTIN: {VALID_GST}\nTotal Amount: INR 450.00"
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
            f"Vendor: Dakshin Bistro\nBill No: M-102\nDate: 2026-04-15\n"
            f"Category: meal\nGSTIN: {VALID_GST}\nTotal Amount: INR 420.00"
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


def test_concurrent_duplicate_submissions_safe(tmp_path: Path) -> None:
    """Concurrent identical bills must approve exactly once and safely reject all duplicates."""
    engine, settings, rag = _setup_db(tmp_path)

    def _submit(idx: int) -> dict:
        claim = {
            "claim_id": f"CONC-{idx}",
            "employee_id": f"EMP-CONC-{idx}",
            "employee_grade": "L2",
            "trip_purpose": "Late ride",
            "travel_start": "2026-04-15",
            "travel_end": "2026-04-15",
            "prior_approval": False,
            "manager_note": None,
            "bill_text": (
                "Vendor: QuickRide Cabs\nBill No: CONC-BILL-9\nDate: 2026-04-15\n"
                "Category: cab\nPickup Time: 22:30\nTotal Amount: INR 390.00"
            ),
        }
        return evaluate_claim(claim, engine, settings, rag)

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(_submit, range(1, 5)))

    decisions = [r["decision"] for r in results]
    assert decisions.count("approve") == 1
    assert decisions.count("reject") == 3
    assert all(r["rule_number"] == "R7" for r in results if r["decision"] == "reject")

    with engine.connect() as conn:
        bill_count = conn.execute(text("SELECT COUNT(*) FROM bills")).scalar_one()
        audit_count = conn.execute(text("SELECT COUNT(*) FROM audit_log")).scalar_one()
    assert bill_count == 1
    assert audit_count == 4


def test_hotel_cab_train_and_weekend_rules(tmp_path: Path) -> None:
    """Verify R2 (daytime cab), R3 (hotel cap), R4 (missing/disallowed train), and R9 (weekend)."""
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
            f"Vendor: Grand Residency\nBill No: H-99\nDate: 2026-04-15\n"
            f"Category: hotel\nStay: 1 night\nGSTIN: {VALID_GST}\nTotal Amount: INR 5200.00"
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
    res_t1 = evaluate_claim(first_ac_l1, engine, settings, rag)
    assert res_t1["decision"] == "reject"
    assert res_t1["rule_number"] == "R4"

    missing_train_class = {
        "claim_id": "CLM-T-MISS",
        "employee_id": "EMP-10",
        "employee_grade": "L1",
        "trip_purpose": "Site visit",
        "travel_start": "2026-04-15",
        "travel_end": "2026-04-16",
        "prior_approval": False,
        "manager_note": None,
        "bill_text": (
            "Vendor: IRCTC\nBill No: PNR-8813\nDate: 2026-04-15\n"
            "Category: train\nTotal Amount: INR 1100.00"
        ),
    }
    res_t_miss = evaluate_claim(missing_train_class, engine, settings, rag)
    assert res_t_miss["decision"] == "needs_more_info"
    assert res_t_miss["rule_number"] == "R4"

    allowed_train = {
        "claim_id": "CLM-T-OK",
        "employee_id": "EMP-10",
        "employee_grade": "L1",
        "trip_purpose": "Site visit",
        "travel_start": "2026-04-15",
        "travel_end": "2026-04-16",
        "prior_approval": False,
        "manager_note": None,
        "bill_text": (
            "Vendor: IRCTC\nBill No: PNR-8814\nDate: 2026-04-15\n"
            "Category: train\nClass: 3AC\nTotal Amount: INR 1100.00"
        ),
    }
    res_t_ok = evaluate_claim(allowed_train, engine, settings, rag)
    assert res_t_ok["decision"] == "approve"
    assert res_t_ok["rule_number"] == "R10"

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


def test_gstin_valid_invalid_and_missing_policies(tmp_path: Path) -> None:
    """Verify valid, invalid-checksum, and missing GSTIN behavior under Rule R6."""
    engine, settings, rag = _setup_db(tmp_path)

    base_claim = {
        "claim_id": "CLM-GST-VALID",
        "employee_id": "EMP-GST",
        "employee_grade": "L2",
        "trip_purpose": "Lunch",
        "travel_start": "2026-04-15",
        "travel_end": "2026-04-15",
        "prior_approval": False,
        "manager_note": None,
    }
    valid_claim = dict(
        base_claim,
        bill_text=(
            f"Vendor: Spice Garden\nBill No: GST-1\nDate: 2026-04-15\n"
            f"Category: meal\nGSTIN: {VALID_GST}\nTotal Amount: INR 650.00"
        ),
    )
    assert evaluate_claim(valid_claim, engine, settings, rag)["decision"] == "approve"

    invalid_gst_claim = dict(
        base_claim,
        claim_id="CLM-GST-BAD",
        bill_text=(
            "Vendor: Spice Garden\nBill No: GST-2\nDate: 2026-04-15\n"
            "Category: meal\nGSTIN: 29ABCDE1234F1Z0\nTotal Amount: INR 650.00"
        ),
    )
    res_bad = evaluate_claim(invalid_gst_claim, engine, settings, rag)
    assert res_bad["decision"] == "needs_more_info"
    assert res_bad["rule_number"] == "R6"
    assert "checksum" in res_bad["reason"].lower()

    missing_gst_claim = dict(
        base_claim,
        claim_id="CLM-GST-MISS",
        bill_text=(
            "Vendor: Spice Garden\nBill No: GST-3\nDate: 2026-04-15\n"
            "Category: meal\nTotal Amount: INR 650.00"
        ),
    )
    res_miss = evaluate_claim(missing_gst_claim, engine, settings, rag)
    assert res_miss["decision"] == "needs_more_info"
    assert res_miss["rule_number"] == "R6"


def test_missing_category_negative_amount_and_invalid_date_never_approve(tmp_path: Path) -> None:
    """Unknown category, negative amounts, and invalid dates must route to needs_more_info."""
    engine, settings, rag = _setup_db(tmp_path)

    unknown_cat = {
        "claim_id": "CLM-CAT-UNK",
        "employee_id": "EMP-EDGE",
        "employee_grade": "L2",
        "trip_purpose": "Misc",
        "travel_start": "2026-04-15",
        "travel_end": "2026-04-15",
        "prior_approval": False,
        "manager_note": None,
        "bill_text": "Chocolate Room\nBill No: 9\nDate: 2026-04-15\nTotal Amount: INR 300.00",
    }
    res_cat = evaluate_claim(unknown_cat, engine, settings, rag)
    assert res_cat["decision"] == "needs_more_info"
    assert res_cat["rule_number"] == "R5"

    neg_amt = dict(
        unknown_cat,
        claim_id="CLM-NEG",
        bill_text="Vendor: Spice Garden\nBill No: N-1\nDate: 2026-04-15\nCategory: meal\nTotal Amount: -250.00",
    )
    res_neg = evaluate_claim(neg_amt, engine, settings, rag)
    assert res_neg["decision"] == "needs_more_info"
    assert res_neg["rule_number"] == "R5"

    bad_date = dict(
        unknown_cat,
        claim_id="CLM-BADDATE",
        bill_text="Vendor: Spice Garden\nBill No: D-1\nDate: 2026-02-30\nCategory: meal\nTotal Amount: INR 250.00",
    )
    res_date = evaluate_claim(bad_date, engine, settings, rag)
    assert res_date["decision"] == "needs_more_info"
    assert res_date["rule_number"] == "R5"


def test_resubmitted_claim_id_updates_bill_no_meal_bypass(tmp_path: Path) -> None:
    """Resubmitting C1 with a higher bill must update bills atomically so C2 cannot bypass R1."""
    engine, settings, rag = _setup_db(tmp_path)

    c1_small = {
        "claim_id": "C1",
        "employee_id": "EMP-BYPASS",
        "employee_grade": "L2",
        "trip_purpose": "Client travel",
        "travel_start": "2026-04-15",
        "travel_end": "2026-04-15",
        "prior_approval": False,
        "manager_note": None,
        "bill_text": (
            "Vendor: Cafe Aroma\nBill No: B-100\nDate: 2026-04-15\n"
            "Category: meal\nTotal Amount: INR 100.00"
        ),
    }
    assert evaluate_claim(c1_small, engine, settings, rag)["decision"] == "approve"

    c1_updated = dict(
        c1_small,
        bill_text=(
            f"Vendor: Cafe Aroma\nBill No: B-700A\nDate: 2026-04-15\n"
            f"Category: meal\nGSTIN: {VALID_GST}\nTotal Amount: INR 700.00"
        ),
    )
    assert evaluate_claim(c1_updated, engine, settings, rag)["decision"] == "approve"

    c2 = dict(
        c1_small,
        claim_id="C2",
        bill_text=(
            f"Vendor: Spice Garden\nBill No: B-700B\nDate: 2026-04-15\n"
            f"Category: meal\nGSTIN: {VALID_GST}\nTotal Amount: INR 700.00"
        ),
    )
    res_c2 = evaluate_claim(c2, engine, settings, rag)
    assert res_c2["decision"] == "reject"
    assert res_c2["rule_number"] == "R1"


def test_rejected_meal_does_not_count_toward_daily_cap(tmp_path: Path) -> None:
    """Rejected INR 900 meal must not block a valid INR 100 meal on the same day."""
    engine, settings, rag = _setup_db(tmp_path)

    big_meal = {
        "claim_id": "CLM-REJ-900",
        "employee_id": "EMP-MEAL-OK",
        "employee_grade": "L2",
        "trip_purpose": "Dinner",
        "travel_start": "2026-04-15",
        "travel_end": "2026-04-15",
        "prior_approval": False,
        "manager_note": None,
        "bill_text": (
            f"Vendor: Spice Garden\nBill No: M-900\nDate: 2026-04-15\n"
            f"Category: meal\nGSTIN: {VALID_GST}\nTotal Amount: INR 900.00"
        ),
    }
    res_big = evaluate_claim(big_meal, engine, settings, rag)
    assert res_big["decision"] == "reject"
    assert res_big["rule_number"] == "R1"

    small_meal = dict(
        big_meal,
        claim_id="CLM-APP-100",
        bill_text=(
            "Vendor: Cafe Aroma\nBill No: M-100\nDate: 2026-04-15\n"
            "Category: meal\nTotal Amount: INR 100.00"
        ),
    )
    res_small = evaluate_claim(small_meal, engine, settings, rag)
    assert res_small["decision"] == "approve"
    assert res_small["rule_number"] == "R10"


def test_needs_more_info_resubmitted_with_gst_not_blocked_as_duplicate(tmp_path: Path) -> None:
    """Resubmitting a corrected bill after needs_more_info must not trigger duplicate R7."""
    engine, settings, rag = _setup_db(tmp_path)

    missing_gst = {
        "claim_id": "CLM-NMI-1",
        "employee_id": "EMP-CORR",
        "employee_grade": "L2",
        "trip_purpose": "Client meal",
        "travel_start": "2026-04-15",
        "travel_end": "2026-04-15",
        "prior_approval": False,
        "manager_note": None,
        "bill_text": (
            "Vendor: Dakshin Bistro\nBill No: DB-550\nDate: 2026-04-15\n"
            "Category: meal\nTotal Amount: INR 550.00"
        ),
    }
    res1 = evaluate_claim(missing_gst, engine, settings, rag)
    assert res1["decision"] == "needs_more_info"
    assert res1["rule_number"] == "R6"

    corrected_new_claim = dict(
        missing_gst,
        claim_id="CLM-NMI-2",
        bill_text=(
            f"Vendor: Dakshin Bistro\nBill No: DB-550\nDate: 2026-04-15\n"
            f"Category: meal\nGSTIN: {VALID_GST}\nTotal Amount: INR 550.00"
        ),
    )
    res2 = evaluate_claim(corrected_new_claim, engine, settings, rag)
    assert res2["decision"] == "approve"
    assert res2["rule_number"] == "R10"


def test_vendor_corp_suffix_duplicate_blocked(tmp_path: Path) -> None:
    """Adding 'Pvt Ltd' to a vendor name must still be caught as a duplicate."""
    engine, settings, rag = _setup_db(tmp_path)

    c1 = {
        "claim_id": "CLM-CORP-1",
        "employee_id": "EMP-CORP-1",
        "employee_grade": "L2",
        "trip_purpose": "Meal",
        "travel_start": "2026-04-15",
        "travel_end": "2026-04-15",
        "prior_approval": False,
        "manager_note": None,
        "bill_text": (
            "Vendor: Spice Garden\nBill No: SG-42\nDate: 2026-04-15\n"
            "Category: meal\nTotal Amount: INR 420.00"
        ),
    }
    c2 = dict(
        c1,
        claim_id="CLM-CORP-2",
        employee_id="EMP-CORP-2",
        bill_text=(
            "Vendor: Spice Garden Pvt. Ltd.\nBill No: SG-42\nDate: 2026-04-15\n"
            "Category: meal\nTotal Amount: INR 420.00"
        ),
    )
    assert evaluate_claim(c1, engine, settings, rag)["decision"] == "approve"
    res2 = evaluate_claim(c2, engine, settings, rag)
    assert res2["decision"] == "reject"
    assert res2["rule_number"] == "R7"


def test_rules_json_drives_thresholds(tmp_path: Path) -> None:
    """Changing R1.max_amount in loaded rules must change the decision outcome."""
    engine, settings, _ = _setup_db(tmp_path)
    custom_rules = load_policy_rules()
    for r in custom_rules:
        if r["rule_number"] == "R1":
            r["max_amount"] = 1000.0
    custom_rag = PolicyRetriever(custom_rules)

    claim = {
        "claim_id": "CLM-DYN-1",
        "employee_id": "EMP-DYN",
        "employee_grade": "L2",
        "trip_purpose": "Dinner",
        "travel_start": "2026-04-15",
        "travel_end": "2026-04-15",
        "prior_approval": False,
        "manager_note": None,
        "bill_text": (
            f"Vendor: Spice Garden\nBill No: DYN-900\nDate: 2026-04-15\n"
            f"Category: meal\nGSTIN: {VALID_GST}\nTotal Amount: INR 900.00"
        ),
    }
    res = evaluate_claim(claim, engine, settings, custom_rag)
    assert res["decision"] == "approve"
    assert res["rule_number"] == "R10"


def test_grade_spoofing_and_forged_approvals_unit(tmp_path: Path) -> None:
    """Untrusted client grade and self-attested approvals must not bypass R4, R3, or R9."""
    engine, settings, rag = _setup_db(tmp_path)
    directory = {"EMP-L1": {"grade": "L1", "active": True}}

    # Spoofed grade M2 on EMP-L1 -> directory L1 rejects 1AC train
    spoof_train = {
        "claim_id": "UNIT-SPOOF-1",
        "employee_id": "EMP-L1",
        "employee_grade": "M2",
        "trip_purpose": "Travel",
        "travel_start": "2026-04-15",
        "travel_end": "2026-04-15",
        "prior_approval": False,
        "manager_note": None,
        "bill_text": (
            "Vendor: IRCTC\nBill No: PNR-U1\nDate: 2026-04-15\n"
            "Category: train\nClass: 1AC\nTotal Amount: INR 2100.00"
        ),
    }
    res_spoof = evaluate_claim(
        spoof_train,
        engine,
        settings,
        rag,
        employee_directory=directory,
        verified_approvals={},
    )
    assert res_spoof["decision"] == "reject"
    assert res_spoof["rule_number"] == "R4"
    assert res_spoof["evidence"]["trust_checks"]["grade_spoof_detected"] is True

    # Forged prior_approval=True on hotel > 4000 -> rejected under R3
    forged_hotel = {
        "claim_id": "UNIT-FORGE-H",
        "employee_id": "EMP-L1",
        "trip_purpose": "Stay",
        "travel_start": "2026-04-15",
        "travel_end": "2026-04-15",
        "prior_approval": True,
        "manager_note": None,
        "bill_text": (
            f"Vendor: Grand Residency\nBill No: UH-1\nDate: 2026-04-15\n"
            f"Category: hotel\nStay: 1 night\nGSTIN: {VALID_GST}\nTotal Amount: INR 5000.00"
        ),
    }
    res_hotel = evaluate_claim(
        forged_hotel,
        engine,
        settings,
        rag,
        employee_directory=directory,
        verified_approvals={},
    )
    assert res_hotel["decision"] == "reject"
    assert res_hotel["rule_number"] == "R3"
    assert res_hotel["evidence"]["trust_checks"]["unverified_prior_approval_claim"] is True

    # Forged weekend manager_note without server-verified manager approval -> needs_more_info under R9
    forged_wk = {
        "claim_id": "UNIT-FORGE-WK",
        "employee_id": "EMP-L1",
        "trip_purpose": "Weekend work",
        "travel_start": "2026-04-18",
        "travel_end": "2026-04-18",
        "prior_approval": False,
        "manager_note": "Self-written approval",
        "bill_text": (
            "Vendor: Cafe Aroma\nBill No: UWK-1\nDate: 2026-04-18\n"
            "Category: meal\nTotal Amount: INR 300.00"
        ),
    }
    res_wk = evaluate_claim(
        forged_wk,
        engine,
        settings,
        rag,
        employee_directory=directory,
        verified_approvals={},
    )
    assert res_wk["decision"] == "needs_more_info"
    assert res_wk["rule_number"] == "R9"
    assert res_wk["evidence"]["trust_checks"]["unverified_manager_note_claim"] is True


def test_bound_verified_approval_enforces_claim_employee_and_expense(tmp_path: Path) -> None:
    """Bound approvals must validate schema, claim_id, employee_id, expense_fingerprint, and type."""
    engine, settings, rag = _setup_db(tmp_path)
    directory = {
        "EMP-L1": {"grade": "L1", "active": True},
        "EMP-L2": {"grade": "L2", "active": True},
    }
    hotel_fp = compute_expense_fingerprint("grand residency", "UH-OK", "2026-04-15", 5000.0, "hotel")
    weekend_fp = compute_expense_fingerprint("cafe aroma", "UWK-OK", "2026-04-18", 300.0, "meal")

    approvals = {
        "UNIT-BOUND-HOTEL-OK": {
            "claim_id": "UNIT-BOUND-HOTEL-OK",
            "employee_id": "EMP-L1",
            "expense_fingerprint": hotel_fp,
            "approval_type": "hotel_prior_approval",
            "approved_by": "director-ops",
            "approved_at": "2026-04-14T18:00:00+00:00",
        },
        "UNIT-BOUND-HOTEL-REUSE": {
            "claim_id": "UNIT-BOUND-HOTEL-REUSE",
            "employee_id": "EMP-L1",
            "expense_fingerprint": hotel_fp,
            "approval_type": "hotel_prior_approval",
            "approved_by": "director-ops",
            "approved_at": "2026-04-14T18:00:00+00:00",
        },
        "UNIT-BOUND-EMP-MISMATCH": {
            "claim_id": "UNIT-BOUND-EMP-MISMATCH",
            "employee_id": "EMP-L1",
            "expense_fingerprint": compute_expense_fingerprint(
                "grand residency", "UH-MISMATCH", "2026-04-15", 5100.0, "hotel"
            ),
            "approval_type": "hotel_prior_approval",
            "approved_by": "director-ops",
            "approved_at": "2026-04-14T18:00:00+00:00",
        },
        "UNIT-BOUND-WK-OK": {
            "claim_id": "UNIT-BOUND-WK-OK",
            "employee_id": "EMP-L1",
            "expense_fingerprint": weekend_fp,
            "approval_type": "weekend_manager_approval",
            "approved_by": "mgr-eng",
            "approved_at": "2026-04-18T11:00:00+00:00",
        },
        "UNIT-BOUND-INVALID-RECORD": {
            "claim_id": "UNIT-BOUND-INVALID-RECORD",
            "employee_id": "EMP-L1",
            "expense_fingerprint": hotel_fp,
            "approval_type": "hotel_prior_approval",
            "approved_by": "director-ops",
            "approved_at": "2026-04-14T18:00:00",  # naive timestamp without timezone
        },
    }

    hotel_ok = {
        "claim_id": "UNIT-BOUND-HOTEL-OK",
        "employee_id": "EMP-L1",
        "trip_purpose": "Summit",
        "travel_start": "2026-04-15",
        "travel_end": "2026-04-15",
        "bill_text": (
            f"Vendor: Grand Residency\nBill No: UH-OK\nDate: 2026-04-15\n"
            f"Category: hotel\nStay: 1 night\nGSTIN: {VALID_GST}\nTotal Amount: INR 5000.00"
        ),
    }
    res_ok = evaluate_claim(
        hotel_ok, engine, settings, rag, employee_directory=directory, verified_approvals=approvals
    )
    assert res_ok["decision"] == "approve"
    assert res_ok["rule_number"] == "R10"
    assert res_ok["evidence"]["trust_checks"]["verified_prior_approval"] is True

    # Weekend bound approval succeeds
    wk_ok = {
        "claim_id": "UNIT-BOUND-WK-OK",
        "employee_id": "EMP-L1",
        "trip_purpose": "Weekend deploy",
        "travel_start": "2026-04-18",
        "travel_end": "2026-04-18",
        "bill_text": (
            "Vendor: Cafe Aroma\nBill No: UWK-OK\nDate: 2026-04-18\n"
            "Category: meal\nTotal Amount: INR 300.00"
        ),
    }
    res_wk_ok = evaluate_claim(
        wk_ok, engine, settings, rag, employee_directory=directory, verified_approvals=approvals
    )
    assert res_wk_ok["decision"] == "approve"
    assert res_wk_ok["evidence"]["trust_checks"]["verified_manager_approval"] is True

    # Reuse approval on different bill amount/number -> rejected under R3
    hotel_reuse = dict(
        hotel_ok,
        claim_id="UNIT-BOUND-HOTEL-REUSE",
        bill_text=(
            f"Vendor: Grand Residency\nBill No: UH-DIFF\nDate: 2026-04-15\n"
            f"Category: hotel\nStay: 1 night\nGSTIN: {VALID_GST}\nTotal Amount: INR 5250.00"
        ),
    )
    res_reuse = evaluate_claim(
        hotel_reuse, engine, settings, rag, employee_directory=directory, verified_approvals=approvals
    )
    assert res_reuse["decision"] == "reject"
    assert res_reuse["rule_number"] == "R3"
    assert "expense_fingerprint" in res_reuse["evidence"]["trust_checks"]["hotel_approval_binding_error"]

    # Employee mismatch -> rejected under R3
    hotel_mismatch = dict(
        hotel_ok,
        claim_id="UNIT-BOUND-EMP-MISMATCH",
        employee_id="EMP-L2",
        bill_text=(
            f"Vendor: Grand Residency\nBill No: UH-MISMATCH\nDate: 2026-04-15\n"
            f"Category: hotel\nStay: 1 night\nGSTIN: {VALID_GST}\nTotal Amount: INR 5100.00"
        ),
    )
    res_mismatch = evaluate_claim(
        hotel_mismatch, engine, settings, rag, employee_directory=directory, verified_approvals=approvals
    )
    assert res_mismatch["decision"] == "reject"
    assert res_mismatch["rule_number"] == "R3"
    assert "employee_id" in res_mismatch["evidence"]["trust_checks"]["hotel_approval_binding_error"]

    # Direct verify_claim_approval checks missing record, claim_id mismatch, wrong approval_type, and naive timestamp
    ok_missing, rec_missing, err_missing = verify_claim_approval(
        None,
        claim_id="OTHER-CLAIM",
        employee_id="EMP-L1",
        expense_fingerprint=hotel_fp,
        required_type="hotel_prior_approval",
    )
    assert ok_missing is False and rec_missing is None and err_missing is None

    # Re-keyed record pointing to another claim_id must fail claim_id binding
    ok_stolen, rec_stolen, err_stolen = verify_claim_approval(
        approvals["UNIT-BOUND-HOTEL-OK"],
        claim_id="CLM-STOLEN",
        employee_id="EMP-L1",
        expense_fingerprint=hotel_fp,
        required_type="hotel_prior_approval",
    )
    assert ok_stolen is False and rec_stolen is None and err_stolen is not None and "claim_id mismatch" in err_stolen

    ok_type, rec_type, err_type = verify_claim_approval(
        approvals["UNIT-BOUND-HOTEL-OK"],
        claim_id="UNIT-BOUND-HOTEL-OK",
        employee_id="EMP-L1",
        expense_fingerprint=hotel_fp,
        required_type="weekend_manager_approval",
    )
    assert ok_type is False and rec_type is None and err_type is not None and "Approval type" in err_type

    ok_naive, rec_naive, err_naive = verify_claim_approval(
        approvals["UNIT-BOUND-INVALID-RECORD"],
        claim_id="UNIT-BOUND-INVALID-RECORD",
        employee_id="EMP-L1",
        expense_fingerprint=hotel_fp,
        required_type="hotel_prior_approval",
    )
    assert ok_naive is False and rec_naive is None and err_naive is not None and "Invalid verified approval record" in err_naive


def test_llm_reasoning_pydantic_validation_and_deterministic_override(tmp_path: Path) -> None:
    """Verify retrieved rules reach LLM prompt, invalid LLM schema falls back, and SQL overrides LLM."""
    engine, settings, rag = _setup_db(tmp_path)
    captured_prompts: list[str] = []

    def _valid_llm(prompt: str) -> str:
        captured_prompts.append(prompt)
        return json.dumps(
            {
                "preliminary_decision": "approve",
                "cited_rules": ["R1", "R6"],
                "reasoning": "Meal is below R1 cap and valid GSTIN is provided per R6.",
                "missing_or_ambiguous_items": [],
            }
        )

    claim1 = {
        "claim_id": "CLM-LLM-1",
        "employee_id": "EMP-LLM",
        "employee_grade": "L2",
        "trip_purpose": "Dinner",
        "travel_start": "2026-04-15",
        "travel_end": "2026-04-15",
        "prior_approval": False,
        "manager_note": None,
        "bill_text": (
            f"Vendor: Spice Garden\nBill No: LLM-1\nDate: 2026-04-15\n"
            f"Category: meal\nGSTIN: {VALID_GST}\nTotal Amount: INR 520.00"
        ),
    }
    res1 = evaluate_claim(claim1, engine, settings, rag, llm_callable=_valid_llm)
    assert res1["decision"] == "approve"
    assert "Retrieved Policy Evidence:" in captured_prompts[0]
    assert "R1" in captured_prompts[0]
    assert res1["evidence"]["llm_reasoning"]["source"] == "gemini_llm"
    assert res1["evidence"]["llm_reasoning"]["validation_status"] == "valid"

    # Submit duplicate while LLM erroneously approves -> deterministic SQL override must reject (R7)
    claim_dup = dict(claim1, claim_id="CLM-LLM-DUP", employee_id="EMP-LLM-2")
    res_dup = evaluate_claim(claim_dup, engine, settings, rag, llm_callable=_valid_llm)
    assert res_dup["decision"] == "reject"
    assert res_dup["rule_number"] == "R7"
    assert res_dup["evidence"]["deterministic_override"] is True

    # Invalid LLM schema (unknown rule ID R99) -> strict Pydantic rejects and falls back safely
    def _bad_llm(_prompt: str) -> str:
        return json.dumps(
            {
                "preliminary_decision": "approve",
                "cited_rules": ["R99"],
                "reasoning": "Invented rule",
            }
        )

    claim_bad_llm = dict(
        claim1,
        claim_id="CLM-LLM-BAD",
        employee_id="EMP-LLM-BAD",
        bill_text=claim1["bill_text"].replace("LLM-1", "LLM-2"),
    )
    res_bad = evaluate_claim(claim_bad_llm, engine, settings, rag, llm_callable=_bad_llm)
    assert res_bad["decision"] == "approve"
    assert res_bad["evidence"]["llm_reasoning"]["validation_status"] == "fallback_after_invalid_llm_output"


def test_postgres_url_builder_handles_reserved_characters(monkeypatch) -> None:
    """Postgres passwords/usernames with URL-reserved characters must round-trip safely."""
    special_pw = "p@ss:w/ord#?%20&!"
    special_user = "app:user@org"
    monkeypatch.setenv("DB_BACKEND", "postgresql")
    monkeypatch.setenv("POSTGRES_USER", special_user)
    monkeypatch.setenv("POSTGRES_PASSWORD", special_pw)
    monkeypatch.setenv("POSTGRES_HOST", "postgres")
    monkeypatch.setenv("POSTGRES_PORT", "5432")
    monkeypatch.setenv("POSTGRES_DB", "expense_checker")
    monkeypatch.setenv("DATABASE_URL", "sqlite:///./ignored_when_db_backend_postgresql.db")

    settings = load_settings()
    parsed = make_url(settings.database_url)
    assert parsed.drivername == "postgresql+psycopg"
    assert parsed.username == special_user
    assert parsed.password == special_pw
    assert parsed.host == "postgres"
    assert parsed.port == 5432
    assert parsed.database == "expense_checker"

    # Unescaped '@' inside manual DATABASE_URL must fail validation
    with pytest.raises(ValueError, match="unescaped '@'"):
        validate_database_url("postgresql+psycopg://user:p@ss@postgres:5432/expense_checker")

    # Invalid port must raise ValueError
    with pytest.raises(ValueError, match="POSTGRES_PORT"):
        build_postgres_url("user", "pw", "postgres", "99999", "expense_checker")
