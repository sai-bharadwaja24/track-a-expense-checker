"""Create a fresh final holdout outside the public repository after development freezes."""

from __future__ import annotations

import argparse
import csv
import json
import os
import secrets
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.generate_data import WEEKDAYS_2026, generate_claims
from src.core.db import normalize_vendor

DEFAULT_EXTERNAL_DIR = PROJECT_ROOT.parent / ".track_a_holdout"
HOLDOUT_INPUT_DIR = PROJECT_ROOT / "data" / "holdout"


def _is_inside_repo(path: Path) -> bool:
    """Return True if path resides inside PROJECT_ROOT."""
    try:
        path.resolve().relative_to(PROJECT_ROOT.resolve())
        return True
    except ValueError:
        return False


def create_final_holdout(
    labels_out: Path | None = None,
    count: int = 40,
    seed: int | None = None,
) -> tuple[Path, Path]:
    """Generate unlabelled holdout inputs in data/holdout/ and labels outside the repo."""
    external_dir = Path(os.getenv("HOLDOUT_LABELS_DIR") or DEFAULT_EXTERNAL_DIR)
    target_labels = (labels_out or (external_dir / "final_holdout_labels.jsonl")).resolve()
    if _is_inside_repo(target_labels):
        raise ValueError(
            f"Refusing to write holdout labels inside the repository ({target_labels}). "
            "Pass --labels-out pointing outside PROJECT_ROOT."
        )

    holdout_seed = seed if seed is not None else secrets.randbelow(900_000_000) + 100_000_000
    history_csv = PROJECT_ROOT / "data" / "generated" / "claims_history_50k.csv"
    if not history_csv.exists():
        raise FileNotFoundError("Run scripts/generate_data.py first so claims_history_50k.csv exists.")

    history_samples: list[dict[str, str]] = []
    with history_csv.open("r", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        for idx, row in enumerate(reader):
            if 50 <= idx < 65:
                history_samples.append(
                    {
                        "employee_id": row["employee_id"],
                        "claim_date": row["claim_date"],
                        "vendor": row["vendor"],
                        "bill_number": row["bill_number"],
                        "amount": row["amount"],
                        "category": row["category"],
                    }
                )
            elif idx >= 65:
                break

    # Ensure cross-claim baseline meals for EMP-CROSS-01..19 exist in history (already added by generate_data.py)
    claims = generate_claims(
        history_samples=history_samples,
        total_claims=count,
        seed=holdout_seed,
        id_prefix="HOLD",
        pdf_dir=HOLDOUT_INPUT_DIR / "pdfs",
    )

    HOLDOUT_INPUT_DIR.mkdir(parents=True, exist_ok=True)
    holdout_inputs_path = HOLDOUT_INPUT_DIR / "final_holdout_claims.jsonl"

    unlabelled_lines: list[str] = []
    label_lines: list[str] = []
    for rec in claims:
        unlabelled_lines.append(
            json.dumps({k: v for k, v in rec.items() if k not in ("expected_decision", "expected_rule", "scenario")})
        )
        label_lines.append(
            json.dumps(
                {
                    "claim_id": rec["claim_id"],
                    "scenario": rec["scenario"],
                    "expected_decision": rec["expected_decision"],
                    "expected_rule": rec["expected_rule"],
                }
            )
        )

    holdout_inputs_path.write_text("\n".join(unlabelled_lines) + "\n", encoding="utf-8")
    target_labels.parent.mkdir(parents=True, exist_ok=True)
    target_labels.write_text("\n".join(label_lines) + "\n", encoding="utf-8")

    meta_path = target_labels.parent / "final_holdout_meta.json"
    meta_path.write_text(
        json.dumps(
            {
                "count": len(claims),
                "holdout_seed": holdout_seed,
                "inputs_path": str(holdout_inputs_path),
                "labels_path": str(target_labels),
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    print(f"Final holdout unlabelled inputs ({len(claims)} claims) -> {holdout_inputs_path}")
    print(f"Final holdout private labels (OUTSIDE REPO) -> {target_labels}")
    return holdout_inputs_path, target_labels


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Create fresh external final holdout after dev freeze.")
    parser.add_argument("--labels-out", type=Path, default=None)
    parser.add_argument("--count", type=int, default=40)
    parser.add_argument("--seed", type=int, default=None)
    parsed = parser.parse_args()
    create_final_holdout(labels_out=parsed.labels_out, count=parsed.count, seed=parsed.seed)
