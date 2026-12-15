"""Pydantic request and response models for the Expense Claim Checker API."""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator


class ClaimCheckRequest(BaseModel):
    """Input payload combining claim form metadata and raw bill text."""

    claim_id: str = Field(..., min_length=2, max_length=64, examples=["CLM-API-001"])
    employee_id: str = Field(..., min_length=2, max_length=32, examples=["EMP-501"])
    employee_grade: Literal["L1", "L2", "L3", "L4", "M1", "M2"] | None = Field(
        default=None,
        description="Optional client-supplied hint; overridden by trusted server-side employee directory.",
    )
    trip_purpose: str = Field(..., min_length=2, max_length=500)
    travel_start: date
    travel_end: date
    prior_approval: bool = False
    manager_note: str | None = Field(default=None, max_length=500)
    bill_text: str = Field(..., min_length=1, max_length=20000)

    @field_validator("claim_id", "employee_id", "trip_purpose", "bill_text")
    @classmethod
    def reject_blank_strings(cls, v: str) -> str:
        """Ensure required text fields are not whitespace-only."""
        if not v.strip():
            raise ValueError("Field cannot be blank or whitespace-only")
        return v

    @model_validator(mode="after")
    def validate_dates(self) -> "ClaimCheckRequest":
        """Reject invalid travel date ranges at the API boundary."""
        if self.travel_end < self.travel_start:
            raise ValueError("travel_end must be on or after travel_start")
        return self


class RetrievedRuleItem(BaseModel):
    """Retrieved policy rule summary from the RAG step."""

    rule_number: str
    title: str
    score: float


class ClaimCheckResponse(BaseModel):
    """Decision output citing the exact policy rule, extracted fields, and audit evidence."""

    claim_id: str
    decision: Literal["approve", "reject", "needs_more_info"]
    rule_number: str
    reason: str
    extracted: dict[str, Any]
    retrieved_rules: list[RetrievedRuleItem]
    evidence: dict[str, Any]
    model_version: str


class HealthResponse(BaseModel):
    """Health check response."""

    status: str
    database: str


class VersionResponse(BaseModel):
    """Version check response exposing commit SHA and model version."""

    commit_sha: str
    model_version: str
    app_env: str
