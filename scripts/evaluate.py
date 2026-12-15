"""Development-only evaluation script (never accesses or scores final holdout labels)."""

from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from sqlalchemy import text

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.core.baseline import evaluate_baseline
from src.core.config import load_settings
from src.core.db import build_engine
from src.core.decision_engine import evaluate_claim
from src.core.directory import compute_expense_fingerprint
from src.core.policy_rag import PolicyRetriever, load_policy_rules


def reset_eval_tables(engine: Any) -> None:
    """Clear active claim/bill/decision tables between evaluations while preserving 50k history."""
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM audit_log"))
        conn.execute(text("DELETE FROM decisions"))
        conn.execute(text("DELETE FROM bills"))
        conn.execute(text("DELETE FROM claims"))


def resolve_pdf_paths(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Resolve relative pdf_path strings against PROJECT_ROOT."""
    resolved = []
    for rec in records:
        copy = dict(rec)
        if copy.get("pdf_path"):
            p = Path(copy["pdf_path"])
            if not p.is_absolute():
                copy["pdf_path"] = str(PROJECT_ROOT / p)
        resolved.append(copy)
    return resolved


def score_predictions(
    truth: list[dict[str, str]],
    preds: list[dict[str, Any]],
) -> dict[str, Any]:
    """Compute decision accuracy, rule accuracy, confusion matrix, and failure breakdown."""
    total = len(truth)
    dec_correct = 0
    rule_correct = 0
    confusion: dict[str, dict[str, int]] = defaultdict(lambda: Counter())
    errors: list[dict[str, Any]] = []

    for exp, pred in zip(truth, preds):
        e_dec = exp["expected_decision"]
        p_dec = pred["decision"]
        confusion[e_dec][p_dec] += 1
        if e_dec == p_dec:
            dec_correct += 1
        else:
            errors.append(
                {
                    "claim_id": exp["claim_id"],
                    "scenario": exp.get("scenario", "unknown"),
                    "expected": f"{e_dec} ({exp['expected_rule']})",
                    "predicted": f"{p_dec} ({pred['rule_number']})",
                    "reason": pred.get("reason", ""),
                }
            )
        if exp["expected_rule"] == pred["rule_number"]:
            rule_correct += 1

    return {
        "total": total,
        "decision_accuracy": round(dec_correct / total, 4) if total else 0.0,
        "rule_citation_accuracy": round(rule_correct / total, 4) if total else 0.0,
        "confusion": {k: dict(v) for k, v in confusion.items()},
        "errors": errors,
    }


def run_dev_evaluation(database_url: str | None = None) -> dict[str, Any]:
    """Evaluate Baseline and Hybrid Engine strictly on development splits."""
    settings = load_settings(database_url)
    engine = build_engine(settings.database_url)
    rules = load_policy_rules(PROJECT_ROOT / "policy" / "rules.json")
    retriever = PolicyRetriever(rules)

    data_dir = PROJECT_ROOT / "data" / "generated"
    dev_inputs = resolve_pdf_paths(
        [json.loads(l) for l in (data_dir / "dev_claims.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    )
    dev_labels = [
        json.loads(l) for l in (data_dir / "dev_labels.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()
    ]

    reset_eval_tables(engine)
    dev_base_preds = [evaluate_baseline(r) for r in dev_inputs]
    dev_sys_preds = [
        evaluate_claim(r, engine=engine, settings=settings, retriever=retriever, persist=True)
        for r in dev_inputs
    ]
    dev_base_metrics = score_predictions(dev_labels, dev_base_preds)
    dev_sys_metrics = score_predictions(dev_labels, dev_sys_preds)

    hw_path = data_dir / "handwritten_messy.jsonl"
    hw_summary = None
    if hw_path.exists():
        hw_records = resolve_pdf_paths(
            [json.loads(l) for l in hw_path.read_text(encoding="utf-8").splitlines() if l.strip()]
        )
        reset_eval_tables(engine)
        hw_verified = {
            "HW-007": {
                "claim_id": "HW-007",
                "employee_id": "EMP-HW-07",
                "expense_fingerprint": compute_expense_fingerprint(
                    vendor_norm="cafe aroma",
                    bill_number="CA-88",
                    bill_date="2026-04-18",
                    amount=390.00,
                    category="meal",
                ),
                "approval_type": "weekend_manager_approval",
                "approved_by": "ops-lead",
                "approved_at": "2026-04-18T10:00:00+00:00",
            },
        }
        hw_base_preds = [evaluate_baseline(r) for r in hw_records]
        hw_sys_preds = [
            evaluate_claim(
                r,
                engine=engine,
                settings=settings,
                retriever=retriever,
                persist=True,
                verified_approvals=hw_verified,
            )
            for r in hw_records
        ]
        hw_summary = {
            "baseline": score_predictions(hw_records, hw_base_preds),
            "rule_sql_engine": score_predictions(hw_records, hw_sys_preds),
        }

    pred_dir = PROJECT_ROOT / "predictions"
    pred_dir.mkdir(parents=True, exist_ok=True)
    summary = {
        "dev": {"baseline": dev_base_metrics, "hybrid_rag_sql": dev_sys_metrics},
        "handwritten_messy": hw_summary,
    }
    report_path = pred_dir / "dev_eval_summary.json"
    report_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    print("=== Track A Development Evaluation Summary ===")
    print(
        f"Dev Set (n={dev_sys_metrics['total']}): "
        f"Baseline Acc={dev_base_metrics['decision_accuracy']:.2%} | "
        f"Engine Acc={dev_sys_metrics['decision_accuracy']:.2%} | "
        f"Rule Citation Acc={dev_sys_metrics['rule_citation_accuracy']:.2%}"
    )
    if hw_summary:
        hw_eng = hw_summary["rule_sql_engine"]
        hw_base = hw_summary["baseline"]
        print(
            f"Handwritten Messy Slice (n={hw_eng['total']}): "
            f"Baseline Acc={hw_base['decision_accuracy']:.2%} | "
            f"Engine Acc={hw_eng['decision_accuracy']:.2%} | "
            f"Errors={len(hw_eng['errors'])}"
        )
    print(f"Development summary written -> {report_path}")
    return summary


if __name__ == "__main__":
    run_dev_evaluation()
