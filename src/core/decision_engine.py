"""Rule-driven decision engine with SQL enforcement and TF-IDF policy retrieval."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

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
    """Index loaded policy rules by rule_number so thresholds come from policy/rules.json."""
    return {r["rule_number"]: r for r in retriever.rules}


def evaluate_claim(
    claim: dict[str, Any],
    engine: Engine,
    settings: Settings,
    retriever: PolicyRetriever | None = None,
    persist: bool = True,
) -> dict[str, Any]:
    """Extract bill fields, evaluate rules driven by rules.json + SQL, and retrieve matching policy text."""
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

    extracted = extract_bill_fields(
        bill_text=claim.get("bill_text"),
        pdf_path=claim.get("pdf_path"),
        gemini_api_key=settings.gemini_api_key,
        gemini_model=settings.gemini_model,
    )

    query = (
        f"{extracted.get('category', 'other')} expense claim amount {extracted.get('amount')} "
        f"grade {claim.get('employee_grade')} purpose {claim.get('trip_purpose', '')}"
    )
    retrieved_rules = rag.retrieve(query, top_k=3)

    decision = "approve"
    rule_number = "R10"
    reason = "Approved: claim complies with all policy limits, dates, GST, and uniqueness checks."

    # 1. Completeness & clarity (R5)
    if extracted["has_unclear_total"] or extracted["missing_fields"]:
        missing_str = ", ".join(extracted["missing_fields"]) or "unclear total"
        decision = "needs_more_info"
        rule_number = "R5"
        reason = f"Needs more info: incomplete or unclear bill fields ({missing_str})."
    else:
        bill_date = str(extracted["bill_date"])
        amount = float(extracted["amount"])
        category = str(extracted["category"])
        vendor_norm = normalize_vendor(str(extracted["vendor"]))
        bill_number = str(extracted["bill_number"])

        # 2. Duplicate bill check across finalized active bills & 50k history (R7)
        dup = check_duplicate_bill(
            engine=engine,
            vendor_norm=vendor_norm,
            bill_number=bill_number,
            bill_date=bill_date,
            amount=amount,
            exclude_claim_id=claim["claim_id"],
        )
        if dup is not None:
            decision = "reject"
            rule_number = "R7"
            reason = (
                f"Rejected: duplicate bill matching {dup['source_table']} record "
                f"({dup['matched_id']}) for vendor '{extracted['vendor']}'."
            )
        # 3. Travel date window check (R8)
        elif bill_date < str(claim["travel_start"]) or bill_date > str(claim["travel_end"]):
            decision = "reject"
            rule_number = "R8"
            reason = (
                f"Rejected: bill date {bill_date} is outside approved travel window "
                f"{claim['travel_start']} to {claim['travel_end']}."
            )
        # 4. Weekend claim manager note check (R9)
        elif _is_weekend(bill_date) and not (claim.get("manager_note") or "").strip():
            decision = "needs_more_info"
            rule_number = "R9"
            reason = f"Needs more info: weekend bill ({bill_date}) requires a manager_note."
        # 5. GST check above threshold for non-train bills (R6)
        elif category != "train" and amount > gst_threshold and not extracted.get("gst_number"):
            decision = "needs_more_info"
            rule_number = "R6"
            reason = (
                f"Needs more info: {category} bill of INR {amount:.2f} "
                f"(> {gst_threshold:.0f}) is missing a valid GSTIN."
            )
        # 6. Category-specific rules (R1-R4) driven by loaded policy rules
        elif category == "meal":
            prior_daily = compute_daily_meal_total(
                engine=engine,
                employee_id=claim["employee_id"],
                bill_date=bill_date,
                exclude_claim_id=claim["claim_id"],
            )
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
            if train_class and train_class not in allowed:
                decision = "reject"
                rule_number = "R4"
                reason = f"Rejected: train class {train_class} is not permitted for grade {grade}."

    if persist:
        persisted = save_claim_and_decision(
            engine=engine,
            claim=claim,
            extracted=extracted,
            decision=decision,
            rule_number=rule_number,
            reason=reason,
            model_version=settings.model_version,
        )
        decision = persisted["decision"]
        rule_number = persisted["rule_number"]
        reason = persisted["reason"]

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
        "model_version": settings.model_version,
    }
