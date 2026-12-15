"""Separate final holdout evaluation script (run manually after dev freeze; never in CI)."""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.evaluate import reset_eval_tables, resolve_pdf_paths, score_predictions
from src.core.baseline import evaluate_baseline
from src.core.config import load_settings
from src.core.db import build_engine
from src.core.decision_engine import evaluate_claim
from src.core.policy_rag import PolicyRetriever, load_policy_rules


def _is_inside_repo(path: Path) -> bool:
    """Return True if path resides inside PROJECT_ROOT."""
    try:
        path.resolve().relative_to(PROJECT_ROOT.resolve())
        return True
    except ValueError:
        return False


def run_holdout_evaluation(
    claims_file: Path,
    labels_file: Path,
    database_url: str | None = None,
    allow_repo_labels: bool = False,
) -> dict[str, Any]:
    """Run final holdout predictions and score against external holdout labels."""
    if not allow_repo_labels and _is_inside_repo(labels_file):
        raise ValueError(
            f"Holdout labels file ({labels_file}) must live outside the repository to prevent leakage."
        )
    if not claims_file.exists():
        raise FileNotFoundError(f"Holdout claims file not found: {claims_file}")
    if not labels_file.exists():
        raise FileNotFoundError(f"Holdout labels file not found: {labels_file}")

    settings = load_settings(database_url)
    engine = build_engine(settings.database_url)
    rules = load_policy_rules(PROJECT_ROOT / "policy" / "rules.json")
    retriever = PolicyRetriever(rules)

    holdout_inputs = resolve_pdf_paths(
        [json.loads(l) for l in claims_file.read_text(encoding="utf-8").splitlines() if l.strip()]
    )
    holdout_labels = [
        json.loads(l) for l in labels_file.read_text(encoding="utf-8").splitlines() if l.strip()
    ]

    reset_eval_tables(engine)
    base_preds = [evaluate_baseline(r) for r in holdout_inputs]
    sys_preds = [
        evaluate_claim(r, engine=engine, settings=settings, retriever=retriever, persist=True)
        for r in holdout_inputs
    ]

    base_metrics = score_predictions(holdout_labels, base_preds)
    sys_metrics = score_predictions(holdout_labels, sys_preds)

    pred_dir = PROJECT_ROOT / "predictions"
    pred_dir.mkdir(parents=True, exist_ok=True)
    pred_csv = pred_dir / "test_predictions.csv"
    with pred_csv.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["claim_id", "decision", "rule_number", "reason"])
        for p in sys_preds:
            writer.writerow([p["claim_id"], p["decision"], p["rule_number"], p["reason"]])

    summary = {
        "holdout": {"baseline": base_metrics, "hybrid_rag_sql": sys_metrics},
        "predictions_file": str(pred_csv),
    }

    # Store scored holdout report outside the repository alongside the external labels
    external_report = labels_file.parent / "final_holdout_eval_summary.json"
    external_report.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    print("=== Final Holdout Evaluation Summary ===")
    print(
        f"Holdout Set (n={sys_metrics['total']}): "
        f"Baseline Acc={base_metrics['decision_accuracy']:.2%} | "
        f"Engine Acc={sys_metrics['decision_accuracy']:.2%} | "
        f"Rule Citation Acc={sys_metrics['rule_citation_accuracy']:.2%}"
    )
    print(f"Predictions (unlabelled output) written -> {pred_csv}")
    print(f"Scored holdout report (OUTSIDE REPO) -> {external_report}")
    return summary


if __name__ == "__main__":
    default_claims = PROJECT_ROOT / "data" / "holdout" / "final_holdout_claims.jsonl"
    default_labels = Path(os.getenv("HOLDOUT_LABELS_DIR") or (PROJECT_ROOT.parent / ".track_a_holdout")) / "final_holdout_labels.jsonl"

    parser = argparse.ArgumentParser(description="Score frozen model on external final holdout.")
    parser.add_argument("--claims-file", type=Path, default=default_claims)
    parser.add_argument("--labels-file", type=Path, default=default_labels)
    parsed = parser.parse_args()
    run_holdout_evaluation(claims_file=parsed.claims_file, labels_file=parsed.labels_file)
