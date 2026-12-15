"""API key authentication and role-based access control (RBAC)."""

from __future__ import annotations

import hmac
import os
from dataclasses import dataclass
from typing import Literal

from fastapi import HTTPException, Security
from fastapi.security import APIKeyHeader

Role = Literal["employee", "reviewer", "admin"]

PLACEHOLDER_VALUES = {
    "replace_with_reviewer_api_key",
    "replace_with_admin_api_key",
    "replace_with_employee_api_key",
}

api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


@dataclass(frozen=True)
class AuthPrincipal:
    """Authenticated caller identity and assigned RBAC role."""

    role: Role
    employee_id: str | None = None


def _register_token(
    tokens: dict[str, AuthPrincipal],
    raw_key: str,
    principal: AuthPrincipal,
) -> None:
    """Register an API key while rejecting duplicate keys across roles or identities."""
    if raw_key in tokens:
        existing = tokens[raw_key]
        raise ValueError(
            "Ambiguous API key configuration: duplicate key assigned to "
            f"{existing} and {principal}."
        )
    tokens[raw_key] = principal


def validate_auth_tokens(tokens: dict[str, AuthPrincipal]) -> dict[str, AuthPrincipal]:
    """Validate token registry for empty keys or duplicate employee assignments."""
    seen_employees: set[str] = set()
    for key, principal in tokens.items():
        if not key or not key.strip():
            raise ValueError("Ambiguous API key configuration: empty API key entry.")
        if principal.role == "employee":
            if not principal.employee_id:
                raise ValueError("Employee principal must specify employee_id.")
            if principal.employee_id in seen_employees:
                raise ValueError(
                    f"Ambiguous API key configuration: multiple keys assigned to employee_id={principal.employee_id}."
                )
            seen_employees.add(principal.employee_id)
    return tokens


def load_auth_tokens_from_env() -> dict[str, AuthPrincipal]:
    """Load API key -> AuthPrincipal mappings from environment variables, rejecting duplicates."""
    tokens: dict[str, AuthPrincipal] = {}

    reviewer_key = (os.getenv("AUTH_REVIEWER_KEY") or "").strip()
    if reviewer_key and reviewer_key not in PLACEHOLDER_VALUES:
        _register_token(tokens, reviewer_key, AuthPrincipal(role="reviewer"))

    admin_key = (os.getenv("AUTH_ADMIN_KEY") or "").strip()
    if admin_key and admin_key not in PLACEHOLDER_VALUES:
        _register_token(tokens, admin_key, AuthPrincipal(role="admin"))

    raw_emp = (os.getenv("AUTH_EMPLOYEE_KEYS") or "").strip()
    seen_emp_ids: set[str] = set()
    for entry in raw_emp.split(","):
        item = entry.strip()
        if not item:
            continue
        if ":" not in item:
            raise ValueError(f"Invalid AUTH_EMPLOYEE_KEYS entry (expected emp_id:key): {item!r}")
        emp_id, emp_key = item.split(":", 1)
        emp_id = emp_id.strip()
        emp_key = emp_key.strip()
        if not emp_id or not emp_key:
            raise ValueError(f"Invalid empty employee_id or key in AUTH_EMPLOYEE_KEYS: {item!r}")
        if emp_key in PLACEHOLDER_VALUES:
            continue
        if emp_id in seen_emp_ids:
            raise ValueError(f"Ambiguous AUTH_EMPLOYEE_KEYS: duplicate employee_id={emp_id}.")
        seen_emp_ids.add(emp_id)
        _register_token(tokens, emp_key, AuthPrincipal(role="employee", employee_id=emp_id))

    return validate_auth_tokens(tokens)


def authenticate_key(
    provided_key: str | None,
    configured_tokens: dict[str, AuthPrincipal],
) -> AuthPrincipal:
    """Validate X-API-Key in constant time across all keys; fail closed when unconfigured."""
    if not provided_key or not configured_tokens:
        raise HTTPException(status_code=401, detail="Missing or invalid API key.")

    matched: AuthPrincipal | None = None
    for valid_key, principal in configured_tokens.items():
        if hmac.compare_digest(provided_key, valid_key):
            matched = principal

    if matched is None:
        raise HTTPException(status_code=401, detail="Missing or invalid API key.")
    return matched


def require_roles(principal: AuthPrincipal, allowed_roles: tuple[Role, ...]) -> None:
    """Ensure authenticated caller holds one of the allowed roles."""
    if principal.role not in allowed_roles:
        raise HTTPException(
            status_code=403,
            detail=f"Role '{principal.role}' is not authorized for this endpoint.",
        )


def require_employee_scope(principal: AuthPrincipal, target_employee_id: str) -> None:
    """Restrict employee callers to their own employee_id; reviewers/admins access all."""
    if principal.role in ("reviewer", "admin"):
        return
    if principal.employee_id != target_employee_id:
        raise HTTPException(
            status_code=403,
            detail="Employees may only access or submit claims for their own employee_id.",
        )
