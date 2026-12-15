"""Create a fresh final holdout outside the public repository after generator code is committed."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import secrets
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.generate_data import generate_claims

DEFAULT_EXTERNAL_DIR = PROJECT_ROOT.parent / ".track_a_holdout"
HOLDOUT_INPUT_DIR = PROJECT_ROOT / "data" / "holdout"
DEFAULT_PROVENANCE_PATH = PROJECT_ROOT / "predictions" / "holdout_provenance.json"
GENERATOR_VERSION = "holdout-gen-v1.1"
GENERATOR_WATCH_PATHS = (
    "scripts/generate_data.py",
    "scripts/create_holdout.py",
    "policy/rules.json",
)


def _is_inside_repo(path: Path) -> bool:
    """Return True if path resides inside PROJECT_ROOT."""
    try:
        path.resolve().relative_to(PROJECT_ROOT.resolve())
        return True
    except ValueError:
        return False


def _current_commit_sha() -> str:
    """Return full HEAD commit SHA for provenance metadata."""
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            cwd=PROJECT_ROOT,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        return out.strip() or "unknown"
    except Exception:
        return "unknown"


def _generator_dirty_files() -> list[str]:
    """Return uncommitted modifications to generator/policy files, failing closed on Git errors."""
    try:
        proc = subprocess.run(
            ["git", "status", "--porcelain", "--", *GENERATOR_WATCH_PATHS],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        stderr = exc.stderr.strip() if isinstance(exc, subprocess.CalledProcessError) and exc.stderr else str(exc)
        raise RuntimeError(f"Unable to determine Git working tree status: {stderr}") from exc
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


def _generator_code_sha256() -> str:
    """Compute a combined SHA-256 fingerprint across generator and policy rule sources."""
    h = hashlib.sha256()
    for rel in GENERATOR_WATCH_PATHS:
        target = PROJECT_ROOT / rel
        h.update(rel.encode("utf-8"))
        if target.exists():
            h.update(target.read_bytes())
    return h.hexdigest()


def create_final_holdout(
    labels_out: Path | None = None,
    count: int = 40,
    seed: int | None = None,
    manifest_out: Path | None = None,
    inputs_dir: Path | None = None,
    history_csv_path: Path | None = None,
    allow_dirty: bool = False,
) -> tuple[Path, Path]:
    """Generate unlabelled holdout inputs, external labels, and a non-secret provenance manifest."""
    git_status_verified = True
    git_status_error: str | None = None
    dirty: list[str] = []
    try:
        dirty = _generator_dirty_files()
    except RuntimeError as exc:
        git_status_verified = False
        git_status_error = str(exc)
        if not allow_dirty:
            raise RuntimeError(
                f"Refusing to generate holdout because Git status could not be verified: {exc}. "
                "Commit in a valid Git repository or pass --allow-dirty for unverified development runs."
            ) from exc

    if dirty and not allow_dirty:
        raise RuntimeError(
            "Refusing to generate holdout while generator/policy files have uncommitted changes: "
            f"{dirty}. Commit generator changes first so code_commit_sha accurately reflects the generator."
        )

    external_dir = Path(os.getenv("HOLDOUT_LABELS_DIR") or DEFAULT_EXTERNAL_DIR)
    target_labels = (labels_out or (external_dir / "final_holdout_labels.jsonl")).resolve()
    if _is_inside_repo(target_labels):
        raise ValueError(
            f"Refusing to write holdout labels inside the repository ({target_labels}). "
            "Pass --labels-out pointing outside PROJECT_ROOT."
        )

    holdout_seed = seed if seed is not None else secrets.randbelow(900_000_000) + 100_000_000
    history_csv = history_csv_path or (PROJECT_ROOT / "data" / "generated" / "claims_history_50k.csv")
    if not history_csv.exists():
        raise FileNotFoundError("Run scripts/generate_data.py first so claims_history_50k.csv exists.")

    history_samples: list[dict[str, str]] = []
    with history_csv.open("r", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        for idx, row in enumerate(reader):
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
            if len(history_samples) >= 15 and idx >= 50:
                break

    target_inputs_dir = inputs_dir or HOLDOUT_INPUT_DIR
    claims = generate_claims(
        history_samples=history_samples,
        total_claims=count,
        seed=holdout_seed,
        id_prefix="HOLD",
        pdf_dir=target_inputs_dir / "pdfs",
    )

    target_inputs_dir.mkdir(parents=True, exist_ok=True)
    holdout_inputs_path = target_inputs_dir / "final_holdout_claims.jsonl"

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

    inputs_payload = "\n".join(unlabelled_lines) + "\n"
    with holdout_inputs_path.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(inputs_payload)
    target_labels.parent.mkdir(parents=True, exist_ok=True)
    with target_labels.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(label_lines) + "\n")

    # Private metadata stays strictly outside the repository alongside the external labels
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

    # Non-secret provenance manifest committed/reviewed in repo (never includes seed or labels)
    provenance_path = manifest_out or DEFAULT_PROVENANCE_PATH
    provenance_path.parent.mkdir(parents=True, exist_ok=True)
    provenance_manifest = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "generator_version": GENERATOR_VERSION,
        "generator_code_sha256": _generator_code_sha256(),
        "generator_git_status_verified": git_status_verified,
        "generator_git_dirty": bool(dirty) if git_status_verified else None,
        "generator_git_status_error": git_status_error,
        "dirty_paths_count": len(dirty) if git_status_verified else None,
        "dataset_fingerprint_sha256": hashlib.sha256(holdout_inputs_path.read_bytes()).hexdigest(),
        "labels_fingerprint_sha256": hashlib.sha256(target_labels.read_bytes()).hexdigest(),
        "claim_count": len(claims),
        "code_commit_sha": _current_commit_sha(),
        "labels_storage_policy": "external_only_outside_repo",
    }
    provenance_path.write_text(json.dumps(provenance_manifest, indent=2) + "\n", encoding="utf-8")

    print(f"Final holdout unlabelled inputs ({len(claims)} claims) -> {holdout_inputs_path}")
    print(f"Holdout provenance manifest (non-secret) -> {provenance_path}")
    print(f"Final holdout private labels (OUTSIDE REPO) -> {target_labels}")
    return holdout_inputs_path, target_labels


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Create fresh external final holdout after dev freeze.")
    parser.add_argument("--labels-out", type=Path, default=None)
    parser.add_argument("--count", type=int, default=40)
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--allow-dirty", action="store_true")
    parsed = parser.parse_args()
    create_final_holdout(
        labels_out=parsed.labels_out,
        count=parsed.count,
        seed=parsed.seed,
        allow_dirty=parsed.allow_dirty,
    )
