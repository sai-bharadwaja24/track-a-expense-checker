"""Phase 3: LLM-assisted policy reasoning with strict Pydantic schema validation."""

from __future__ import annotations

import json
import logging
from typing import Any, Callable, Literal

import requests
from pydantic import BaseModel, Field, ValidationError, model_validator

logger = logging.getLogger(__name__)

RuleId = Literal["R1", "R2", "R3", "R4", "R5", "R6", "R7", "R8", "R9", "R10"]


class PolicyEvidenceItem(BaseModel):
    """Retrieved numbered policy rule passed as evidence to reasoning and responses."""

    rule_number: RuleId
    title: str
    rule_text: str
    score: float


class LLMReasoningOutput(BaseModel):
    """Strict Pydantic schema enforced on LLM reasoning output."""

    preliminary_decision: Literal["approve", "reject", "needs_more_info"]
    cited_rules: list[RuleId] = Field(..., min_length=1)
    reasoning: str = Field(..., min_length=5, max_length=1000)
    missing_or_ambiguous_items: list[str] = Field(default_factory=list)
    source: Literal["gemini_llm", "deterministic_policy_reasoner"] = "deterministic_policy_reasoner"
    validation_status: Literal["valid", "fallback_after_invalid_llm_output"] = "valid"

    @model_validator(mode="after")
    def deduplicate_cited_rules(self) -> "LLMReasoningOutput":
        """Preserve order while removing duplicate rule citations."""
        seen: set[str] = set()
        unique: list[RuleId] = []
        for r in self.cited_rules:
            if r not in seen:
                seen.add(r)
                unique.append(r)
        self.cited_rules = unique
        return self


def build_reasoning_prompt(
    claim: dict[str, Any],
    extracted: dict[str, Any],
    retrieved_rules: list[dict[str, Any]],
) -> str:
    """Build a structured reasoning prompt grounded in retrieved policy rules."""
    evidence_lines = []
    for r in retrieved_rules:
        evidence_lines.append(
            f"- {r['rule_number']} ({r['title']}): {r['rule_text']} "
            f"[max_amount={r.get('max_amount')}, requires_prior_approval={r.get('requires_prior_approval')}]"
        )
    evidence_block = "\n".join(evidence_lines)

    return (
        "You are an automated corporate expense auditor. Reason ONLY from the retrieved policy rules below "
        "and the extracted bill/claim fields. You MUST cite exact rule identifiers (e.g. R1, R4, R6, R10) "
        "from the retrieved policy evidence.\n\n"
        f"Retrieved Policy Evidence:\n{evidence_block}\n\n"
        f"Claim Form:\n{json.dumps({k: claim.get(k) for k in ('claim_id', 'employee_id', 'employee_grade', 'trip_purpose', 'travel_start', 'travel_end', 'prior_approval', 'manager_note')})}\n\n"
        f"Extracted Bill Fields:\n{json.dumps(extracted)}\n\n"
        "Return ONLY valid JSON with keys: preliminary_decision ('approve'|'reject'|'needs_more_info'), "
        "cited_rules (non-empty list of rule IDs from retrieved evidence), reasoning (string), "
        "missing_or_ambiguous_items (list of strings)."
    )


def _call_gemini_reasoning(prompt: str, api_key: str, model: str) -> str:
    """Invoke Gemini generateContent API returning raw JSON text."""
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    resp = requests.post(
        url,
        params={"key": api_key},
        json={
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json", "temperature": 0.0},
        },
        timeout=15,
    )
    resp.raise_for_status()
    return resp.json()["candidates"][0]["content"]["parts"][0]["text"]


def _synthesize_grounded_reasoning(
    extracted: dict[str, Any],
    retrieved_rules: list[dict[str, Any]],
    fallback_after_error: bool = False,
) -> LLMReasoningOutput:
    """Synthesize schema-valid grounded reasoning directly from retrieved policy evidence."""
    retrieved_ids: list[RuleId] = [r["rule_number"] for r in retrieved_rules]  # type: ignore[misc]
    missing = list(extracted.get("missing_fields") or [])
    if extracted.get("has_unclear_total") or extracted.get("has_invalid_amount") or extracted.get("has_invalid_date"):
        decision: Literal["approve", "reject", "needs_more_info"] = "needs_more_info"
        cited: list[RuleId] = ["R5"] if "R5" in retrieved_ids else retrieved_ids[:1]
        text = "Extracted bill has missing, unclear, or malformed required fields requiring clarification."
    elif missing:
        decision = "needs_more_info"
        cited = ["R5"] if "R5" in retrieved_ids else retrieved_ids[:1]
        text = f"Missing required bill fields: {', '.join(missing)}."
    elif extracted.get("gst_error"):
        decision = "needs_more_info"
        cited = ["R6"] if "R6" in retrieved_ids else retrieved_ids[:1]
        text = f"GSTIN validation issue detected: {extracted['gst_error']}."
    else:
        decision = "approve"
        cited = [r for r in retrieved_ids[:2]] or ["R10"]
        text = (
            f"Evaluated {extracted.get('category', 'expense')} claim against retrieved policy rules "
            f"({', '.join(cited)}); forwarding to deterministic SQL and policy enforcement."
        )

    return LLMReasoningOutput(
        preliminary_decision=decision,
        cited_rules=cited,
        reasoning=text,
        missing_or_ambiguous_items=missing,
        source="deterministic_policy_reasoner",
        validation_status="fallback_after_invalid_llm_output" if fallback_after_error else "valid",
    )


def reason_with_policy_evidence(
    claim: dict[str, Any],
    extracted: dict[str, Any],
    retrieved_rules: list[dict[str, Any]],
    gemini_api_key: str = "",
    gemini_model: str = "gemini-2.5-flash",
    llm_callable: Callable[[str], str] | None = None,
) -> LLMReasoningOutput:
    """Run LLM reasoning over retrieved policy evidence with strict Pydantic validation."""
    prompt = build_reasoning_prompt(claim, extracted, retrieved_rules)
    retrieved_rule_ids = {r["rule_number"] for r in retrieved_rules}

    raw_response: str | None = None
    if llm_callable is not None:
        raw_response = llm_callable(prompt)
    elif gemini_api_key and gemini_api_key != "your_gemini_api_key_here":
        try:
            raw_response = _call_gemini_reasoning(prompt, gemini_api_key, gemini_model)
        except Exception as exc:
            logger.warning("Gemini reasoning call failed (%s); using grounded fallback.", exc)
            return _synthesize_grounded_reasoning(extracted, retrieved_rules, fallback_after_error=True)

    if raw_response is None:
        return _synthesize_grounded_reasoning(extracted, retrieved_rules, fallback_after_error=False)

    try:
        parsed_dict = json.loads(raw_response)
        if not isinstance(parsed_dict, dict):
            raise ValueError("LLM output must be a JSON object")
        parsed_dict["source"] = "gemini_llm"
        parsed_dict["validation_status"] = "valid"
        validated = LLMReasoningOutput.model_validate(parsed_dict)
        if not any(rule_id in retrieved_rule_ids for rule_id in validated.cited_rules):
            raise ValueError(
                f"LLM cited rules {validated.cited_rules} outside retrieved policy evidence {sorted(retrieved_rule_ids)}"
            )
        return validated
    except (json.JSONDecodeError, ValidationError, ValueError) as exc:
        logger.warning("LLM output failed strict Pydantic/evidence validation (%s); using fallback.", exc)
        return _synthesize_grounded_reasoning(extracted, retrieved_rules, fallback_after_error=True)
