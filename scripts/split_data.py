"""Separate development inputs and development labels cleanly (never touches holdout)."""

from __future__ import annotations

import json
import random
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = PROJECT_ROOT / "data" / "generated"
DEV_SPLIT_SEED = 20261214


def split_dev_dataset(
    input_jsonl: Path | None = None,
    seed: int = DEV_SPLIT_SEED,
) -> tuple[Path, Path]:
    """Shuffle development claims and separate unlabelled inputs from development labels."""
    src_path = input_jsonl or (DATA_DIR / "all_claims.jsonl")
    records = [json.loads(line) for line in src_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    rng = random.Random(seed)
    rng.shuffle(records)

    dev_inputs_path = DATA_DIR / "dev_claims.jsonl"
    dev_labels_path = DATA_DIR / "dev_labels.jsonl"

    input_rows: list[str] = []
    label_rows: list[str] = []
    for r in records:
        input_rows.append(
            json.dumps({k: v for k, v in r.items() if k not in ("expected_decision", "expected_rule", "scenario")})
        )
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

    dev_inputs_path.write_text("\n".join(input_rows) + "\n", encoding="utf-8")
    dev_labels_path.write_text("\n".join(label_rows) + "\n", encoding="utf-8")

    print(f"Development inputs: {len(input_rows)} claims -> {dev_inputs_path}")
    print(f"Development labels: {len(label_rows)} rows -> {dev_labels_path}")
    return dev_inputs_path, dev_labels_path


if __name__ == "__main__":
    split_dev_dataset()
