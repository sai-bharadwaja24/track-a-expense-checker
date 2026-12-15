"""Trusted server-side employee directory and bound verified approval registry."""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError, field_validator

from src.core.config import PROJECT_ROOT

DEFAULT_DIRECTORY_PATH = PROJECT_ROOT / "policy" / "employee_directory.json"
DEFAULT_APPROVALS_PATH = PROJECT_ROOT / "policy" / "verified_approvals.json"

ApprovalType = Literal["hotel_prior_approval", "weekend_manager_approval"]


class VerifiedApprovalRecord(BaseModel):
    """Strict server-side approval record bound to claim, employee, expense, and approver."""

    claim_id: str = Field(..., min_length=1)
    employee_id: str = Field(..., min_length=1)
    expense_fingerprint: str = Field(..., pattern=r"^[0-9a-f]{64}$")
    approval_type: ApprovalType
    approved_by: str = Field(..., min_length=2)
    approved_at: datetime

    @field_validator("claim_id", "employee_id", "approved_by")
    @classmethod
    def non_blank(cls, val: str) -> str:
        """Ensure identifiers and approver identity are non-blank."""
        stripped = val.strip()
        if not stripped:
            raise ValueError("Field cannot be blank")
        return stripped

    @field_validator("approved_at")
    @classmethod
    def require_timezone(cls, val: datetime) -> datetime:
        """Require timezone-aware ISO-8601 approval timestamps."""
        if val.tzinfo is None or val.utcoffset() is None:
            raise ValueError("approved_at must include timezone information")
        return val


def compute_expense_fingerprint(
    vendor_norm: str,
    bill_number: str,
    bill_date: str,
    amount: float,
    category: str,
) -> str:
    """Compute a deterministic SHA-256 fingerprint binding an approval to one specific bill."""
    canonical = (
        f"{vendor_norm.strip().lower()}|"
        f"{re.sub(r'\\s+', '', bill_number.strip().upper())}|"
        f"{bill_date.strip()}|"
        f"{float(amount):.2f}|"
        f"{category.strip().lower()}"
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def verify_claim_approval(
    raw_record: dict[str, Any] | None,
    claim_id: str,
    employee_id: str,
    expense_fingerprint: str | None,
    required_type: ApprovalType,
) -> tuple[bool, dict[str, Any] | None, str | None]:
    """Validate all approval fields and strict bindings before accepting an approval."""
    if not raw_record:
        return False, None, None

    try:
        record = VerifiedApprovalRecord.model_validate(raw_record)
    except ValidationError as exc:
        return False, None, f"Invalid verified approval record: {exc.errors()[0]['msg']}"

    if record.claim_id != claim_id:
        return False, None, f"Approval claim_id mismatch (expected {claim_id}, got {record.claim_id})."
    if record.employee_id != employee_id:
        return (
            False,
            None,
            f"Approval employee_id mismatch (expected {employee_id}, got {record.employee_id}).",
        )
    if not expense_fingerprint or record.expense_fingerprint != expense_fingerprint:
        return (
            False,
            None,
            "Approval expense_fingerprint mismatch (approval cannot be reused for a different bill).",
        )
    if record.approval_type != required_type:
        return (
            False,
            None,
            f"Approval type '{record.approval_type}' does not satisfy '{required_type}'.",
        )
    return True, record.model_dump(mode="json"), None


def load_employee_directory(path: Path | None = None) -> dict[str, dict[str, Any]]:
    """Load trusted employee_id -> {grade, department, active} mapping."""
    env_path = os.getenv("EMPLOYEE_DIRECTORY_PATH")
    target = path or (Path(env_path) if env_path else DEFAULT_DIRECTORY_PATH)
    if not target.exists():
        return {}
    data = json.loads(target.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def load_verified_approvals(path: Path | None = None) -> dict[str, dict[str, Any]]:
    """Load trusted server-side verified approvals keyed by claim_id."""
    env_path = os.getenv("VERIFIED_APPROVALS_PATH")
    target = path or (Path(env_path) if env_path else DEFAULT_APPROVALS_PATH)
    if not target.exists():
        return {}
    data = json.loads(target.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}
