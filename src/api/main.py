"""Production FastAPI application for Track A Expense Claim Checker."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from fastapi import Depends, FastAPI, HTTPException, Query, Security
from fastapi.responses import RedirectResponse
from sqlalchemy import text

from src.api.auth import (
    AuthPrincipal,
    api_key_header,
    authenticate_key,
    load_auth_tokens_from_env,
    require_employee_scope,
    require_roles,
    validate_auth_tokens,
)
from src.api.schemas import (
    ClaimCheckRequest,
    ClaimCheckResponse,
    HealthResponse,
    VersionResponse,
)
from src.core.config import load_settings
from src.core.db import build_engine, get_employee_claims, init_schema, upsert_policy_rules
from src.core.decision_engine import evaluate_claim
from src.core.directory import load_employee_directory, load_verified_approvals
from src.core.policy_rag import PolicyRetriever, load_policy_rules

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logger = logging.getLogger(__name__)


def create_app(
    database_url: str | None = None,
    auth_tokens: dict[str, AuthPrincipal] | None = None,
    employee_directory: dict[str, dict[str, Any]] | None = None,
    verified_approvals: dict[str, dict[str, Any]] | None = None,
) -> FastAPI:
    """Create and configure a FastAPI instance wired to PostgreSQL or SQLite."""
    settings = load_settings(database_url)
    rules = load_policy_rules()
    configured_tokens = validate_auth_tokens(
        auth_tokens if auth_tokens is not None else load_auth_tokens_from_env()
    )
    trusted_directory = (
        employee_directory if employee_directory is not None else load_employee_directory()
    )
    trusted_approvals = (
        verified_approvals if verified_approvals is not None else load_verified_approvals()
    )

    @asynccontextmanager
    async def lifespan(fastapi_app: FastAPI) -> AsyncIterator[None]:
        engine = build_engine(settings.database_url)
        init_schema(engine)
        upsert_policy_rules(engine, rules)
        fastapi_app.state.engine = engine
        fastapi_app.state.retriever = PolicyRetriever(rules)
        try:
            yield
        finally:
            engine.dispose()

    app = FastAPI(
        title="Track A — Expense Claim Checker API",
        version=settings.model_version,
        description="Automated expense bill extraction, SQL cross-claim enforcement, and RAG policy checking.",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.engine = None
    app.state.retriever = None
    app.state.auth_tokens = configured_tokens
    app.state.employee_directory = trusted_directory
    app.state.verified_approvals = trusted_approvals

    def get_current_principal(
        api_key: str | None = Security(api_key_header),
    ) -> AuthPrincipal:
        return authenticate_key(api_key, app.state.auth_tokens)

    @app.get("/", include_in_schema=False)
    def root() -> RedirectResponse:
        """Redirect root requests to interactive OpenAPI docs."""
        return RedirectResponse(url="/docs")

    @app.get("/health", response_model=HealthResponse, tags=["ops"])
    def health() -> HealthResponse:
        """Verify service liveness and database connectivity."""
        try:
            with app.state.engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            return HealthResponse(status="ok", database="connected")
        except Exception as exc:
            logger.exception("Health check failed")
            raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc

    @app.get("/version", response_model=VersionResponse, tags=["ops"])
    def version() -> VersionResponse:
        """Return active git commit SHA and model version."""
        return VersionResponse(
            commit_sha=app.state.settings.git_sha,
            model_version=app.state.settings.model_version,
            app_env=app.state.settings.app_env,
        )

    @app.post("/claims/check", response_model=ClaimCheckResponse, tags=["claims"])
    def check_claim(
        payload: ClaimCheckRequest,
        principal: AuthPrincipal = Depends(get_current_principal),
    ) -> ClaimCheckResponse:
        """Extract bill fields, resolve trusted HR grade & approvals, and enforce policy rules."""
        require_roles(principal, ("employee", "reviewer", "admin"))
        require_employee_scope(principal, payload.employee_id)

        dir_record = app.state.employee_directory.get(payload.employee_id)
        if not dir_record or not dir_record.get("active", True):
            raise HTTPException(
                status_code=403,
                detail=f"Employee '{payload.employee_id}' is not active in the trusted employee directory.",
            )

        claim_dict = {
            "claim_id": payload.claim_id,
            "employee_id": payload.employee_id,
            "employee_grade": payload.employee_grade,
            "trip_purpose": payload.trip_purpose,
            "travel_start": payload.travel_start.isoformat(),
            "travel_end": payload.travel_end.isoformat(),
            "prior_approval": payload.prior_approval,
            "manager_note": payload.manager_note,
            "bill_text": payload.bill_text,
            "pdf_path": None,
        }
        result = evaluate_claim(
            claim=claim_dict,
            engine=app.state.engine,
            settings=app.state.settings,
            retriever=app.state.retriever,
            persist=True,
            employee_directory=app.state.employee_directory,
            verified_approvals=app.state.verified_approvals,
            require_trusted_directory=True,
        )
        return ClaimCheckResponse(**result)

    @app.get("/employees/{employee_id}/history", tags=["history"])
    def employee_history(
        employee_id: str,
        start_date: str = Query(..., pattern=r"^\d{4}-\d{2}-\d{2}$"),
        end_date: str = Query(..., pattern=r"^\d{4}-\d{2}-\d{2}$"),
        principal: AuthPrincipal = Depends(get_current_principal),
    ) -> dict[str, Any]:
        """Return submitted and historical claims for an authorized employee or reviewer."""
        require_roles(principal, ("employee", "reviewer", "admin"))
        require_employee_scope(principal, employee_id)
        rows = get_employee_claims(app.state.engine, employee_id, start_date, end_date)
        return {"employee_id": employee_id, "count": len(rows), "records": rows}

    @app.get("/audit/{claim_id}", tags=["audit"])
    def get_claim_audit(
        claim_id: str,
        principal: AuthPrincipal = Depends(get_current_principal),
    ) -> dict[str, Any]:
        """Fetch stored decision and audit log entries (reviewer/admin only)."""
        require_roles(principal, ("reviewer", "admin"))
        with app.state.engine.connect() as conn:
            dec = conn.execute(
                text(
                    "SELECT claim_id, decision, rule_number, reason, model_version, "
                    "CAST(decided_at AS TEXT) AS decided_at "
                    "FROM decisions WHERE claim_id = :claim_id"
                ),
                {"claim_id": claim_id},
            ).mappings().fetchone()
            logs = conn.execute(
                text(
                    "SELECT audit_id, action, rule_number, CAST(details AS TEXT) AS details, "
                    "CAST(created_at AS TEXT) AS created_at "
                    "FROM audit_log WHERE claim_id = :claim_id ORDER BY audit_id ASC"
                ),
                {"claim_id": claim_id},
            ).mappings().all()

        if not dec:
            raise HTTPException(status_code=404, detail=f"No decision found for claim_id={claim_id}")
        return {"decision": dict(dec), "audit_log": [dict(r) for r in logs]}

    return app


app = create_app()
