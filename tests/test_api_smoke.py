"""API smoke tests covering health, version, claim checking, audit, and validation."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from src.api.main import create_app


def test_api_smoke_flow(tmp_path: Path) -> None:
    """Verify /health, /version, /claims/check, /audit, and 422 date validation."""
    db_url = f"sqlite:///{(tmp_path / 'api_smoke.db').as_posix()}"
    client = TestClient(create_app(database_url=db_url))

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
            "Category: meal\nGSTIN: 29ABCDE1234F1Z5\nTotal Amount: INR 480.00"
        ),
    }
    resp = client.post("/claims/check", json=valid_payload)
    assert resp.status_code == 200
    body = resp.json()
    assert body["decision"] == "approve"
    assert body["rule_number"] == "R10"

    audit = client.get("/audit/CLM-API-100")
    assert audit.status_code == 200
    assert audit.json()["decision"]["rule_number"] == "R10"
    assert len(audit.json()["audit_log"]) == 1

    # Invalid travel dates must return 422 validation error, never 500
    bad_payload = dict(valid_payload, claim_id="CLM-API-BAD", travel_end="2026-04-10")
    bad_resp = client.post("/claims/check", json=bad_payload)
    assert bad_resp.status_code == 422
