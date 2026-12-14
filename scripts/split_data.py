"""Deterministic seeded split creating dev set and sealed held-out test set (>=30 claims)."""

from __future__ import annotations

import json
import random
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = PROJECT_ROOT / "data" / "generated"
SPLIT_SEED = 20261214


def split_dataset(
    input_jsonl: Path | None = None,
    test_size: int = 35,
    seed: int = SPLIT_SEED,
) -> tuple[Path, Path, Path]:
    """Split generated claims into dev and sealed test files without label leakage."""
    src_path = input_jsonl or (DATA_DIR / "all_claims.jsonl")
    records = [json.loads(line) for line in src_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    rng = random.Random(seed)
    rng.shuffle(records)

    test_records = records[:test_size]
    dev_records = records[test_size:]

    dev_path = DATA_DIR / "dev_claims.jsonl"
    test_unlabelled_path = DATA_DIR / "test_claims_sealed.jsonl"
    test_labels_path = DATA_DIR / "test_labels_sealed.jsonl"

    dev_path.write_text("\n".join(json.dumps(r) for r in dev_records) + "\n", encoding="utf-8")

    # Strip expected labels from the sealed test input file
    unlabelled_rows = []
    label_rows = []
    for r in test_records:
        unlabelled = {k: v for k, v in r.items() if k not in ("expected_decision", "expected_rule", "scenario")}
        unlabelled_rows.append(json.dumps(unlabelled))
        label_rows.append(
            json.dumps(
                {
                    "claim_id": r["claim_id"],
                    "scenario": r["scenario"],
                    "expected_decision": r["expected_decision"],
                    "expected_rule": r["expected_rule"],
                }
            )
        )

    test_unlabelled_path.write_text("\n".join(unlabelled_rows) + "\n", encoding="utf-8")
    test_labels_path.write_text("\n".join(label_rows) + "\n", encoding="utf-8")

    print(f"Dev split: {len(dev_records)} claims -> {dev_path}")
    print(f"Sealed test inputs: {len(test_records)} claims -> {test_unlabelled_path}")
    print(f"Sealed test labels: {len(label_rows)} rows -> {test_labels_path}")
    return dev_path, test_unlabelled_path, test_labels_path


if __name__ == "__main__":
    split_dataset()
