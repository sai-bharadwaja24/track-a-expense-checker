"""Hybrid RAG + Deterministic SQL/Policy Decision Engine.

Pipeline:
  Bill PDF/Text
  -> Structured expense extraction
  -> Policy retrieval (TF-IDF over numbered rules)
  -> LLM-assisted reasoning using retrieved policy evidence (strict Pydantic validation)
  -> Deterministic SQL & policy enforcement
  -> Final decision + evidence
  -> Atomic audit log
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Callable

from sqlalchemy.engine import Engine

from src.core.config import Settings
from src.core.db import (
    check_duplicate_bill,
    compute_daily_meal_total,
    normalize_vendor,
    save_claim_and_decision,
)
from src.core.extractor import extract_bill_fields
from src.core.policy_rag import PolicyRetriever
from src.core.reasoning import reason_with_policy_evidence

logger = logging.getLogger(__name__)

DEFAULT_TRAIN_ALLOWANCES: dict[str, list[str]] = {
    "L1": ["SL", "SLEEPER", "3AC", "CC"],
    "L2": ["SL", "SLEEPER", "3AC", "CC"],
    "L3": ["SL", "SLEEPER", "3AC", "CC", "2AC", "EC"],
    "L4": ["SL", "SLEEPER", "3AC", "CC", "2AC", "EC"],
    "M1": ["SL", "SLEEPER", "3AC", "CC", "2AC", "EC", "1AC", "EXECUTIVE"],
    "M2": ["SL", "SLEEPER", "3AC", "CC", "2AC", "EC", "1AC", "EXECUTIVE"],
}


def _is_weekend(date_str: str) -> bool:
    """Return True if an ISO YYYY-MM-DD date falls on Saturday (5) or Sunday (6)."""
    return datetime.strptime(date_str, "%Y-%m-%d").weekday() >= 5


def _rule_index(retriever: PolicyRetriever) -> dict[str, dict[str, Any]]:
    """Index loaded policy rules by rule_number so limits are driven by policy/rules.json."""
    return {r["rule_number"]: r for r in retriever.rules}


def evaluate_claim(
    claim: dict[str, Any],
    engine: Engine,
    settings: Settings,
    retriever: PolicyRetriever | None = None,
    persist: bool = True,
    llm_callable: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    """Run extraction, policy retrieval, LLM reasoning, and deterministic SQL/policy enforcement."""
    rag = retriever or PolicyRetriever()
    rules_by_id = _rule_index(rag)

    meal_cap = float(rules_by_id.get("R1", {}).get("max_amount") or 800.0)
    cab_params = rules_by_id.get("R2", {}).get("params") or {}
    cab_start_hr = int(cab_params.get("late_night_start_hour", 21))
    cab_end_hr = int(cab_params.get("late_night_end_hour", 5))
    hotel_cap = float(rules_by_id.get("R3", {}).get("max_amount") or 4000.0)
    hotel_needs_approval = bool(rules_by_id.get("R3", {}).get("requires_prior_approval", True))
    train_allowances = (
        rules_by_id.get("R4", {}).get("params", {}).get("grade_allowances")
        or DEFAULT_TRAIN_ALLOWANCES
    )
    gst_threshold = float(rules_by_id.get("R6", {}).get("max_amount") or 500.0)

    # 1. Structured expense extraction
    extracted = extract_bill_fields(
        bill_text=claim.get("bill_text"),
        pdf_path=claim.get("pdf_path"),
        gemini_api_key=settings.gemini_api_key,
        gemini_model=settings.gemini_model,
    )

    # 2. Policy retrieval
    retrieved_rules = rag.retrieve_for_claim(claim, extracted, top_k=5)

    # 3. LLM-assisted reasoning grounded in retrieved policy evidence (strict Pydantic validation)
    llm_reasoning = reason_with_policy_evidence(
        claim=claim,
        extracted=extracted,
        retrieved_rules=retrieved_rules,
        gemini_api_key=settings.gemini_api_key,
        gemini_model=settings.gemini_model,
        llm_callable=llm_callable,
    )

    # 4. Deterministic SQL and policy enforcement (authoritative final decision)
    decision = "approve"
    rule_number = "R10"
    reason = "Approved: claim complies with all policy limits, dates, GST, and uniqueness checks."
    sql_checks: dict[str, Any] = {
        "duplicate_checked": False,
        "duplicate_found": False,
        "daily_meal_prior_total": None,
        "meal_cap": meal_cap,
    }

    if (
        extracted["has_unclear_total"]
        or extracted["has_invalid_amount"]
        or extracted["has_invalid_date"]
        or extracted["missing_fields"]
    ):
        problems: list[str] = list(extracted["missing_fields"])
        if extracted["has_unclear_total"] and "amount" not in problems:
            problems.append("unclear total")
        if extracted["has_invalid_amount"]:
            problems.append("negative/invalid amount")
        if extracted["has_invalid_date"]:
            problems.append("invalid bill date")
        decision = "needs_more_info"
        rule_number = "R5"
        reason = f"Needs more info: incomplete or invalid bill fields ({', '.join(problems)})."
    else:
        bill_date = str(extracted["bill_date"])
        amount = float(extracted["amount"])
        category = str(extracted["category"])
        vendor_norm = normalize_vendor(str(extracted["vendor"]))
        bill_number = str(extracted["bill_number"])

        sql_checks["duplicate_checked"] = True
        dup = check_duplicate_bill(
            engine=engine,
            vendor_norm=vendor_norm,
            bill_number=bill_number,
            bill_date=bill_date,
            amount=amount,
            exclude_claim_id=claim["claim_id"],
        )
        if dup is not None:
            sql_checks["duplicate_found"] = True
            sql_checks["duplicate_source"] = dup["source_table"]
            decision = "reject"
            rule_number = "R7"
            reason = (
                f"Rejected: duplicate bill matching {dup['source_table']} record "
                f"({dup['matched_id']}) for vendor '{extracted['vendor']}'."
            )
        elif bill_date < str(claim["travel_start"]) or bill_date > str(claim["travel_end"]):
            decision = "reject"
            rule_number = "R8"
            reason = (
                f"Rejected: bill date {bill_date} is outside approved travel window "
                f"{claim['travel_start']} to {claim['travel_end']}."
            )
        elif _is_weekend(bill_date) and not (claim.get("manager_note") or "").strip():
            decision = "needs_more_info"
            rule_number = "R9"
            reason = f"Needs more info: weekend bill ({bill_date}) requires a manager_note."
        elif category != "train" and extracted.get("gst_error") and (
            amount > gst_threshold or extracted.get("gst_raw") is not None
        ):
            decision = "needs_more_info"
            rule_number = "R6"
            reason = f"Needs more info: {category} bill failed GSTIN check ({extracted['gst_error']})."
        elif category != "train" and amount > gst_threshold and not extracted.get("gst_valid"):
            decision = "needs_more_info"
            rule_number = "R6"
            reason = (
                f"Needs more info: {category} bill of INR {amount:.2f} "
                f"(> {gst_threshold:.0f}) requires a valid 15-character GSTIN."
            )
        elif category == "meal":
            prior_daily = compute_daily_meal_total(
                engine=engine,
                employee_id=claim["employee_id"],
                bill_date=bill_date,
                exclude_claim_id=claim["claim_id"],
            )
            sql_checks["daily_meal_prior_total"] = prior_daily
            new_total = prior_daily + amount
            if new_total > meal_cap:
                decision = "reject"
                rule_number = "R1"
                reason = (
                    f"Rejected: employee daily meal total INR {new_total:.2f} "
                    f"(prior {prior_daily:.2f} + current {amount:.2f}) exceeds INR {meal_cap:.0f}/day cap."
                )
        elif category == "cab":
            hour = extracted.get("cab_hour")
            is_airport = bool(extracted.get("is_airport_trip"))
            if not is_airport:
                if hour is None:
                    decision = "needs_more_info"
                    rule_number = "R2"
                    reason = (
                        f"Needs more info: non-airport cab bill is missing pickup time "
                        f"to verify {cab_start_hr:02d}:00-{cab_end_hr:02d}:00 rule."
                    )
                elif cab_end_hr <= hour < cab_start_hr:
                    decision = "reject"
                    rule_number = "R2"
                    reason = (
                        f"Rejected: cab pickup at {hour:02d}:00 is outside "
                        f"{cab_start_hr:02d}:00-{cab_end_hr:02d}:00 and not an airport trip."
                    )
        elif category == "hotel":
            nights = max(1, int(extracted.get("hotel_nights") or 1))
            nightly_rate = amount / nights
            if nightly_rate > hotel_cap and (not hotel_needs_approval or not bool(claim.get("prior_approval"))):
                decision = "reject"
                rule_number = "R3"
                reason = (
                    f"Rejected: hotel rate INR {nightly_rate:.2f}/night exceeds INR {hotel_cap:.0f} "
                    "without prior approval."
                )
        elif category == "train":
            train_class = extracted.get("train_class")
            grade = str(claim["employee_grade"])
            allowed = {c.upper() for c in train_allowances.get(grade, [])}
            if not train_class:
                decision = "needs_more_info"
                rule_number = "R4"
                reason = f"Needs more info: train ticket is missing travel class to verify grade {grade} entitlement."
            elif train_class not in allowed:
                decision = "reject"
                rule_number = "R4"
                reason = f"Rejected: train class {train_class} is not permitted for grade {grade}."

    deterministic_override = (
        llm_reasoning.preliminary_decision != decision
        or rule_number not in llm_reasoning.cited_rules
    )

    evidence = {
        "extracted_fields": extracted,
        "retrieved_policy_rules": [
            {
                "rule_number": r["rule_number"],
                "title": r["title"],
                "rule_text": r["rule_text"],
                "score": r["score"],
            }
            for r in retrieved_rules
        ],
        "llm_reasoning": llm_reasoning.model_dump(),
        "sql_checks": sql_checks,
        "deterministic_override": deterministic_override,
    }

    if persist:
        persisted = save_claim_and_decision(
            engine=engine,
            claim=claim,
            extracted=extracted,
            decision=decision,
            rule_number=rule_number,
            reason=reason,
            model_version=settings.model_version,
            evidence=evidence,
        )
        decision = persisted["decision"]
        rule_number = persisted["rule_number"]
        reason = persisted["reason"]
        if persisted.get("duplicate_conflict"):
            sql_checks["duplicate_found"] = True
            sql_checks["duplicate_source"] = "db_unique_constraint"

    logger.info("claim_id=%s decision=%s rule=%s", claim["claim_id"], decision, rule_number)
    return {
        "claim_id": claim["claim_id"],
        "decision": decision,
        "rule_number": rule_number,
        "reason": reason,
        "extracted": extracted,
        "retrieved_rules": [
            {"rule_number": r["rule_number"], "title": r["title"], "score": r["score"]}
            for r in retrieved_rules
        ],
        "evidence": evidence,
        "model_version": settings.model_version,
    }
