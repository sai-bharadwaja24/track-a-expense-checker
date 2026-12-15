"""API smoke tests covering health, version, claim checking, audit, and validation."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from src.api.main import create_app


def test_api_smoke_flow(tmp_path: Path) -> None:
    """Verify /health, /version, /claims/check, /audit, and 422 date validation."""
    db_url = f"sqlite:///{(tmp_path / 'api_smoke.db').as_posix()}"
    with TestClient(create_app(database_url=db_url)) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"

        version = client.get("/version")
        assert version.status_code == 200
        assert "commit_sha" in version.json()
        assert "model_version" in version.json()

        valid_payload = {
            "claim_id": "CLM-API-100",
            "employee_id": "EMP-501",
            "employee_grade": "L3",
            "trip_purpose": "Customer onboarding",
            "travel_start": "2026-04-15",
            "travel_end": "2026-04-16",
            "prior_approval": False,
            "bill_text": (
                "Vendor: Dakshin Bistro\nBill No: DB-401\nDate: 2026-04-15\n"
                "Category: meal\nGSTIN: 29ABCDE1234F1ZW\nTotal Amount: INR 480.00"
            ),
        }
        resp = client.post("/claims/check", json=valid_payload)
        assert resp.status_code == 200
        body = resp.json()
        assert body["decision"] == "approve"
        assert body["rule_number"] == "R10"
        assert "evidence" in body
        assert "llm_reasoning" in body["evidence"]
        assert len(body["evidence"]["retrieved_policy_rules"]) >= 1

        audit = client.get("/audit/CLM-API-100")
        assert audit.status_code == 200
        assert audit.json()["decision"]["rule_number"] == "R10"
        assert len(audit.json()["audit_log"]) == 1

        history = client.get(
            "/employees/EMP-501/history",
            params={"start_date": "2026-04-01", "end_date": "2026-04-30"},
        )
        assert history.status_code == 200
        hist_body = history.json()
        assert hist_body["count"] == 1
        assert hist_body["records"][0]["record_id"] == "CLM-API-100"
        assert hist_body["records"][0]["source"] == "submitted"
        assert hist_body["records"][0]["decision"] == "approve"

        # Invalid travel dates (with valid trip_purpose) must return 422 from date validator
        bad_payload = dict(valid_payload, claim_id="CLM-API-BAD", travel_end="2026-04-10")
        bad_resp = client.post("/claims/check", json=bad_payload)
        assert bad_resp.status_code == 422
        assert "travel_end" in bad_resp.text

        blank_bill = dict(valid_payload, claim_id="CLM-API-BLANK", bill_text="   \n  ")
        blank_resp = client.post("/claims/check", json=blank_bill)
        assert blank_resp.status_code == 422
