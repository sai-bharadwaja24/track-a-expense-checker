"""Simple rule-of-thumb baseline for benchmarking against the full SQL + RAG pipeline."""

from __future__ import annotations

from typing import Any

from src.core.extractor import extract_bill_fields


def evaluate_baseline(claim: dict[str, Any]) -> dict[str, str]:
    """Predict decision using single-bill flat amount thresholds without SQL cross-claim or RAG checks."""
    extracted = extract_bill_fields(
        bill_text=claim.get("bill_text"),
        pdf_path=claim.get("pdf_path"),
    )
    amount = extracted.get("amount")
    category = extracted.get("category", "other")

    if amount is None:
        return {
            "decision": "needs_more_info",
            "rule_number": "R5",
            "reason": "Baseline: bill amount missing or unreadable.",
        }
    if category == "meal" and amount > 800:
        return {
            "decision": "reject",
            "rule_number": "R1",
            "reason": "Baseline: single meal exceeds INR 800.",
        }
    if category == "hotel" and amount > 4000:
        return {
            "decision": "reject",
            "rule_number": "R3",
            "reason": "Baseline: hotel bill exceeds INR 4000.",
        }
    return {
        "decision": "approve",
        "rule_number": "R10",
        "reason": "Baseline: single-bill flat threshold passed.",
    }
