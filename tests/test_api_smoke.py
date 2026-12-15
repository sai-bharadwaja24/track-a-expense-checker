"""API smoke, authentication, duplicate-key rejection, RBAC, and trust-boundary tests."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from src.api.auth import AuthPrincipal, load_auth_tokens_from_env
from src.api.main import create_app
from src.core.directory import compute_expense_fingerprint


def test_duplicate_api_keys_rejected_at_startup(monkeypatch) -> None:
    """Ambiguous or duplicate API keys across roles or employees must fail at startup."""
    monkeypatch.setenv("AUTH_REVIEWER_KEY", "shared-secret")
    monkeypatch.setenv("AUTH_ADMIN_KEY", "shared-secret")
    monkeypatch.delenv("AUTH_EMPLOYEE_KEYS", raising=False)
    with pytest.raises(ValueError, match="duplicate key"):
        load_auth_tokens_from_env()

    monkeypatch.setenv("AUTH_REVIEWER_KEY", "rev-only")
    monkeypatch.setenv("AUTH_ADMIN_KEY", "admin-only")
    monkeypatch.setenv("AUTH_EMPLOYEE_KEYS", "EMP-1:dup-emp,EMP-2:dup-emp")
    with pytest.raises(ValueError, match="duplicate key"):
        load_auth_tokens_from_env()

    monkeypatch.setenv("AUTH_EMPLOYEE_KEYS", "EMP-1:key-a,EMP-1:key-b")
    with pytest.raises(ValueError, match="duplicate employee_id"):
        load_auth_tokens_from_env()


def test_empty_auth_config_fails_closed(tmp_path: Path) -> None:
    """Protected endpoints must return 401 when no valid keys are configured."""
    db_url = f"sqlite:///{(tmp_path / 'fail_closed.db').as_posix()}"
    with TestClient(create_app(database_url=db_url, auth_tokens={})) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/audit/CLM-1", headers={"X-API-Key": "anything"}).status_code == 401


def test_api_smoke_rbac_and_trust_boundaries(tmp_path: Path) -> None:
    """Verify RBAC, employee grade anti-spoofing, and forged approval rejection."""
    db_url = f"sqlite:///{(tmp_path / 'api_smoke.db').as_posix()}"
    tokens = {
        "emp-501-token": AuthPrincipal(role="employee", employee_id="EMP-501"),
        "emp-999-token": AuthPrincipal(role="employee", employee_id="EMP-999"),
        "emp-ghost-token": AuthPrincipal(role="employee", employee_id="EMP-GHOST"),
        "rev-token": AuthPrincipal(role="reviewer"),
        "admin-token": AuthPrincipal(role="admin"),
    }
    directory = {
        "EMP-501": {"grade": "L1", "department": "Engineering", "active": True},
        "EMP-999": {"grade": "M1", "department": "Finance", "active": True},
    }
    verified_hotel_fp = compute_expense_fingerprint(
        "grand residency", "GH-701", "2026-04-15", 5200.0, "hotel"
    )
    mismatch_hotel_fp = compute_expense_fingerprint(
        "grand residency", "GH-703", "2026-04-15", 5300.0, "hotel"
    )
    verified_approvals = {
        "CLM-VERIFIED-HOTEL": {
            "claim_id": "CLM-VERIFIED-HOTEL",
            "employee_id": "EMP-501",
            "expense_fingerprint": verified_hotel_fp,
            "approval_type": "hotel_prior_approval",
            "approved_by": "vp-eng",
            "approved_at": "2026-04-15T09:30:00+00:00",
        },
        "CLM-BOUND-REUSE": {
            "claim_id": "CLM-BOUND-REUSE",
            "employee_id": "EMP-501",
            "expense_fingerprint": verified_hotel_fp,
            "approval_type": "hotel_prior_approval",
            "approved_by": "vp-eng",
            "approved_at": "2026-04-15T09:30:00+00:00",
        },
        "CLM-BOUND-EMP-MISMATCH": {
            "claim_id": "CLM-BOUND-EMP-MISMATCH",
            "employee_id": "EMP-501",
            "expense_fingerprint": mismatch_hotel_fp,
            "approval_type": "hotel_prior_approval",
            "approved_by": "vp-eng",
            "approved_at": "2026-04-15T09:30:00+00:00",
        },
    }

    with TestClient(
        create_app(
            database_url=db_url,
            auth_tokens=tokens,
            employee_directory=directory,
            verified_approvals=verified_approvals,
        )
    ) as client:
        # Public operational routes
        root = client.get("/", follow_redirects=False)
        assert root.status_code in (302, 307)
        assert root.headers["location"] == "/docs"
        assert client.get("/health").status_code == 200
        assert "commit_sha" in client.get("/version").json()

        valid_payload = {
            "claim_id": "CLM-API-100",
            "employee_id": "EMP-501",
            "employee_grade": "L1",
            "trip_purpose": "Customer onboarding",
            "travel_start": "2026-04-15",
            "travel_end": "2026-04-16",
            "prior_approval": False,
            "bill_text": (
                "Vendor: Dakshin Bistro\nBill No: DB-401\nDate: 2026-04-15\n"
                "Category: meal\nGSTIN: 29ABCDE1234F1ZW\nTotal Amount: INR 480.00"
            ),
        }

        # Missing or invalid API key -> 401
        assert client.post("/claims/check", json=valid_payload).status_code == 401
        assert client.post(
            "/claims/check", json=valid_payload, headers={"X-API-Key": "wrong-key"}
        ).status_code == 401

        # Unknown directory employee -> 403
        ghost_payload = dict(valid_payload, claim_id="CLM-GHOST", employee_id="EMP-GHOST")
        assert client.post(
            "/claims/check", json=ghost_payload, headers={"X-API-Key": "emp-ghost-token"}
        ).status_code == 403

        # Employee submits own claim -> 200
        resp = client.post(
            "/claims/check", json=valid_payload, headers={"X-API-Key": "emp-501-token"}
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["decision"] == "approve"
        assert body["rule_number"] == "R10"
        assert body["evidence"]["trust_checks"]["grade_source"] == "trusted_directory"

        # Grade spoofing: L1 EMP-501 submits 1AC train claiming employee_grade="M2" -> rejected by R4
        spoof_train = {
            "claim_id": "CLM-SPOOF-GRADE",
            "employee_id": "EMP-501",
            "employee_grade": "M2",
            "trip_purpose": "Site visit",
            "travel_start": "2026-04-15",
            "travel_end": "2026-04-16",
            "prior_approval": False,
            "bill_text": (
                "Vendor: IRCTC\nBill No: PNR-9901\nDate: 2026-04-15\n"
                "Category: train\nClass: 1AC\nTotal Amount: INR 2400.00"
            ),
        }
        spoof_resp = client.post(
            "/claims/check", json=spoof_train, headers={"X-API-Key": "emp-501-token"}
        )
        assert spoof_resp.status_code == 200
        spoof_body = spoof_resp.json()
        assert spoof_body["decision"] == "reject"
        assert spoof_body["rule_number"] == "R4"
        assert spoof_body["evidence"]["trust_checks"]["grade_spoof_detected"] is True
        assert spoof_body["evidence"]["trust_checks"]["effective_grade"] == "L1"

        # Forged prior_approval=True without server-verified record -> rejected by R3
        forged_hotel = {
            "claim_id": "CLM-FORGED-HOTEL",
            "employee_id": "EMP-501",
            "trip_purpose": "Conference",
            "travel_start": "2026-04-15",
            "travel_end": "2026-04-16",
            "prior_approval": True,
            "bill_text": (
                "Vendor: Grand Residency\nBill No: GH-700\nDate: 2026-04-15\n"
                "Category: hotel\nStay: 1 night\nGSTIN: 29ABCDE1234F1ZW\nTotal Amount: INR 5200.00"
            ),
        }
        forged_resp = client.post(
            "/claims/check", json=forged_hotel, headers={"X-API-Key": "emp-501-token"}
        )
        assert forged_resp.status_code == 200
        forged_body = forged_resp.json()
        assert forged_body["decision"] == "reject"
        assert forged_body["rule_number"] == "R3"
        assert forged_body["evidence"]["trust_checks"]["unverified_prior_approval_claim"] is True
        assert forged_body["evidence"]["trust_checks"]["verified_prior_approval"] is False

        # Server-verified hotel approval succeeds -> approve (R10)
        verified_hotel = dict(
            forged_hotel,
            claim_id="CLM-VERIFIED-HOTEL",
            bill_text=forged_hotel["bill_text"].replace("GH-700", "GH-701"),
        )
        ver_resp = client.post(
            "/claims/check", json=verified_hotel, headers={"X-API-Key": "emp-501-token"}
        )
        assert ver_resp.status_code == 200
        assert ver_resp.json()["decision"] == "approve"
        assert ver_resp.json()["evidence"]["trust_checks"]["verified_prior_approval"] is True

        # Reusing bound hotel approval on a different bill/expense -> rejected under R3
        reuse_hotel = dict(
            forged_hotel,
            claim_id="CLM-BOUND-REUSE",
            bill_text=(
                "Vendor: Grand Residency\nBill No: GH-702\nDate: 2026-04-15\n"
                "Category: hotel\nStay: 1 night\nGSTIN: 29ABCDE1234F1ZW\nTotal Amount: INR 5400.00"
            ),
        )
        reuse_resp = client.post(
            "/claims/check", json=reuse_hotel, headers={"X-API-Key": "emp-501-token"}
        )
        assert reuse_resp.status_code == 200
        reuse_body = reuse_resp.json()
        assert reuse_body["decision"] == "reject"
        assert reuse_body["rule_number"] == "R3"
        assert reuse_body["evidence"]["trust_checks"]["verified_prior_approval"] is False
        assert "expense_fingerprint" in reuse_body["evidence"]["trust_checks"]["hotel_approval_binding_error"]

        # Using another employee's bound approval -> rejected under R3
        emp_mismatch_hotel = dict(
            forged_hotel,
            claim_id="CLM-BOUND-EMP-MISMATCH",
            employee_id="EMP-999",
            bill_text=(
                "Vendor: Grand Residency\nBill No: GH-703\nDate: 2026-04-15\n"
                "Category: hotel\nStay: 1 night\nGSTIN: 29ABCDE1234F1ZW\nTotal Amount: INR 5300.00"
            ),
        )
        mismatch_resp = client.post(
            "/claims/check", json=emp_mismatch_hotel, headers={"X-API-Key": "emp-999-token"}
        )
        assert mismatch_resp.status_code == 200
        mismatch_body = mismatch_resp.json()
        assert mismatch_body["decision"] == "reject"
        assert mismatch_body["rule_number"] == "R3"
        assert mismatch_body["evidence"]["trust_checks"]["verified_prior_approval"] is False
        assert "employee_id" in mismatch_body["evidence"]["trust_checks"]["hotel_approval_binding_error"]

        # Forged self-attested manager_note on weekend bill -> needs_more_info (R9)
        forged_weekend = {
            "claim_id": "CLM-FORGED-WK",
            "employee_id": "EMP-501",
            "trip_purpose": "Weekend support",
            "travel_start": "2026-04-18",
            "travel_end": "2026-04-19",
            "manager_note": "Approved verbally by manager",
            "bill_text": (
                "Vendor: Cafe Aroma\nBill No: WK-90\nDate: 2026-04-18\n"
                "Category: meal\nTotal Amount: INR 340.00"
            ),
        }
        wk_resp = client.post(
            "/claims/check", json=forged_weekend, headers={"X-API-Key": "emp-501-token"}
        )
        assert wk_resp.status_code == 200
        wk_body = wk_resp.json()
        assert wk_body["decision"] == "needs_more_info"
        assert wk_body["rule_number"] == "R9"
        assert wk_body["evidence"]["trust_checks"]["unverified_manager_note_claim"] is True

        # RBAC on history and audit
        assert client.get("/audit/CLM-API-100", headers={"X-API-Key": "emp-501-token"}).status_code == 403
        assert client.get(
            "/employees/EMP-501/history",
            params={"start_date": "2026-04-01", "end_date": "2026-04-30"},
            headers={"X-API-Key": "emp-999-token"},
        ).status_code == 403
        history_self = client.get(
            "/employees/EMP-501/history",
            params={"start_date": "2026-04-01", "end_date": "2026-04-30"},
            headers={"X-API-Key": "emp-501-token"},
        )
        assert history_self.status_code == 200
        assert history_self.json()["count"] >= 1

        audit = client.get("/audit/CLM-API-100", headers={"X-API-Key": "rev-token"})
        assert audit.status_code == 200
        assert len(audit.json()["audit_log"]) == 1
        assert client.get("/audit/UNKNOWN-CLAIM", headers={"X-API-Key": "admin-token"}).status_code == 404

        # 422 validation checks
        bad_dates = dict(valid_payload, claim_id="CLM-API-BAD", travel_end="2026-04-10")
        assert client.post(
            "/claims/check", json=bad_dates, headers={"X-API-Key": "emp-501-token"}
        ).status_code == 422
