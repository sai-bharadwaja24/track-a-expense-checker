"""Level 2 Policy RAG: TF-IDF cosine retrieval over numbered policy rules."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from src.core.config import PROJECT_ROOT

DEFAULT_RULES: list[dict[str, Any]] = [
    {
        "rule_number": "R1",
        "title": "Daily Meal Reimbursement Cap",
        "category": "meal",
        "rule_text": "Employee meals are capped at INR 800 per calendar day across all meal bills submitted for that employee and date.",
        "max_amount": 800.0,
        "requires_prior_approval": False,
    },
    {
        "rule_number": "R2",
        "title": "Cab Late-Night and Airport Eligibility",
        "category": "cab",
        "rule_text": "Cab rides are reimbursed only for pickups between 21:00 and 05:00 or for airport trips.",
        "max_amount": None,
        "requires_prior_approval": False,
    },
    {
        "rule_number": "R3",
        "title": "Hotel Nightly Cap and Prior Approval",
        "category": "hotel",
        "rule_text": "Hotel stays costing more than INR 4000 per night require documented prior approval; otherwise the claim is rejected.",
        "max_amount": 4000.0,
        "requires_prior_approval": True,
    },
    {
        "rule_number": "R4",
        "title": "Train Travel Class by Employee Grade",
        "category": "train",
        "rule_text": "L1-L2 grades are eligible for SL, 3AC, or CC; L3-L4 up to 2AC or EC; M1-M2 up to 1AC.",
        "max_amount": None,
        "requires_prior_approval": False,
    },
    {
        "rule_number": "R5",
        "title": "Complete and Legible Bill Fields",
        "category": "general",
        "rule_text": "Bills missing vendor, bill number, date, or having unclear totals must be routed to needs_more_info.",
        "max_amount": None,
        "requires_prior_approval": False,
    },
    {
        "rule_number": "R6",
        "title": "Mandatory GSTIN Above INR 500",
        "category": "general",
        "rule_text": "Non-train bills exceeding INR 500 must display a valid 15-character GSTIN; missing GSTIN routes to needs_more_info.",
        "max_amount": 500.0,
        "requires_prior_approval": False,
    },
    {
        "rule_number": "R7",
        "title": "Duplicate Bill Prohibition",
        "category": "duplicate",
        "rule_text": "Duplicate bills matching vendor, bill number, bill date, and amount in active or historical claims are rejected.",
        "max_amount": None,
        "requires_prior_approval": False,
    },
    {
        "rule_number": "R8",
        "title": "Trip Travel Date Alignment",
        "category": "general",
        "rule_text": "Bill date must fall within the approved travel_start to travel_end window on the claim form.",
        "max_amount": None,
        "requires_prior_approval": False,
    },
    {
        "rule_number": "R9",
        "title": "Weekend Claim Manager Note",
        "category": "general",
        "rule_text": "Expense bills dated on Saturday or Sunday require a manager_note justifying weekend business travel; otherwise needs_more_info.",
        "max_amount": None,
        "requires_prior_approval": False,
    },
    {
        "rule_number": "R10",
        "title": "Compliant Claim Approval",
        "category": "general",
        "rule_text": "Claims that satisfy all completeness, category, cross-claim, duplicate, and date rules are approved.",
        "max_amount": None,
        "requires_prior_approval": False,
    },
]


def load_policy_rules(rules_path: Path | None = None) -> list[dict[str, Any]]:
    """Load numbered policy rules from JSON file, falling back to DEFAULT_RULES."""
    target = rules_path or (PROJECT_ROOT / "policy" / "rules.json")
    if target.exists():
        data = json.loads(target.read_text(encoding="utf-8"))
        if isinstance(data, list) and data:
            return data
    return DEFAULT_RULES


class PolicyRetriever:
    """Retrieves top-k relevant policy rules using TF-IDF cosine similarity."""

    def __init__(self, rules: list[dict[str, Any]] | None = None) -> None:
        self.rules = rules or load_policy_rules()
        corpus = [
            f"{r['rule_number']} {r['title']} {r['category']} {r['rule_text']}"
            for r in self.rules
        ]
        self.vectorizer = TfidfVectorizer(ngram_range=(1, 2), stop_words="english")
        self.matrix = self.vectorizer.fit_transform(corpus)

    def retrieve(self, query: str, top_k: int = 3) -> list[dict[str, Any]]:
        """Return top-k policy rules ranked by TF-IDF cosine similarity."""
        q_vec = self.vectorizer.transform([query])
        scores = cosine_similarity(q_vec, self.matrix).ravel()
        top_idx = scores.argsort()[::-1][:top_k]
        results = []
        for idx in top_idx:
            rule = dict(self.rules[int(idx)])
            rule["score"] = round(float(scores[int(idx)]), 4)
            results.append(rule)
        return results

    def retrieve_for_claim(
        self,
        claim: dict[str, Any],
        extracted: dict[str, Any],
        top_k: int = 5,
    ) -> list[dict[str, Any]]:
        """Retrieve relevant policy evidence combining TF-IDF ranking with category/general rules."""
        category = str(extracted.get("category") or "general")
        query = (
            f"{category} expense claim amount {extracted.get('amount')} "
            f"gst {extracted.get('gst_raw') or 'missing'} train {extracted.get('train_class') or ''} "
            f"grade {claim.get('employee_grade')} purpose {claim.get('trip_purpose', '')}"
        )
        ranked = self.retrieve(query, top_k=len(self.rules))
        selected: list[dict[str, Any]] = []
        seen: set[str] = set()

        # Ensure matching category rule and core completeness/GST/duplicate rules are surfaced
        for rule in ranked:
            if rule["category"] == category or rule["rule_number"] in ("R5", "R6", "R7"):
                selected.append(rule)
                seen.add(rule["rule_number"])
        for rule in ranked:
            if rule["rule_number"] not in seen and len(selected) < top_k:
                selected.append(rule)
                seen.add(rule["rule_number"])
        return selected[: max(top_k, len(selected))] if len(selected) <= top_k else selected[:top_k]

    def keyword_lookup(self, query: str, top_k: int = 3) -> list[dict[str, Any]]:
        """Plain keyword-overlap baseline used to benchmark against TF-IDF RAG."""
        tokens = set(re.findall(r"[a-z0-9]+", query.lower()))
        scored: list[tuple[int, dict[str, Any]]] = []
        for r in self.rules:
            doc_tokens = set(re.findall(r"[a-z0-9]+", f"{r['title']} {r['rule_text']}".lower()))
            scored.append((len(tokens & doc_tokens), r))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [dict(item[1], score=float(item[0])) for item in scored[:top_k]]
