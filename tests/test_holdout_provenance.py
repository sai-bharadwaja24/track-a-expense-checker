"""Tests for external holdout isolation, dirty-tree guard, and provenance manifest."""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

import pytest

from scripts.create_holdout import PROJECT_ROOT, _generator_dirty_files, create_final_holdout


def test_holdout_provenance_manifest_excludes_secrets(tmp_path: Path) -> None:
    """Provenance manifest records fingerprint, generator code SHA, timestamp, and commit SHA."""
    external_labels = tmp_path / "external_labels" / "holdout_labels.jsonl"
    inputs_dir = tmp_path / "holdout_inputs"
    manifest_out = tmp_path / "holdout_provenance.json"
    mini_history = tmp_path / "mini_history.csv"
    mini_history.write_text(
        "employee_id,claim_date,vendor,vendor_norm,bill_number,amount,category\n"
        "EMP-0001,2026-02-10,Spice Garden,spice garden,HIST-100001,420.00,meal\n",
        encoding="utf-8",
    )

    inputs_path, labels_path = create_final_holdout(
        labels_out=external_labels,
        count=10,
        seed=987654321,
        manifest_out=manifest_out,
        inputs_dir=inputs_dir,
        history_csv_path=mini_history,
        allow_dirty=True,
    )

    assert inputs_path.exists()
    assert labels_path.exists()
    assert manifest_out.exists()

    manifest = json.loads(manifest_out.read_text(encoding="utf-8"))
    expected_sha = hashlib.sha256(inputs_path.read_bytes()).hexdigest()

    assert manifest["claim_count"] == 10
    assert manifest["dataset_fingerprint_sha256"] == expected_sha
    assert manifest["labels_fingerprint_sha256"] == hashlib.sha256(labels_path.read_bytes()).hexdigest()
    assert manifest["generator_version"] == "holdout-gen-v1.1"
    assert manifest["labels_storage_policy"] == "external_only_outside_repo"
    assert len(manifest["generator_code_sha256"]) == 64
    assert "generated_at_utc" in manifest
    assert "code_commit_sha" in manifest

    raw_manifest = manifest_out.read_text(encoding="utf-8")
    assert "987654321" not in raw_manifest
    assert "holdout_seed" not in manifest
    assert "labels_path" not in manifest
    assert "expected_decision" not in raw_manifest


def test_create_holdout_refuses_dirty_generator_tree(tmp_path: Path, monkeypatch) -> None:
    """Generator with uncommitted changes must refuse holdout creation unless allow_dirty=True."""
    monkeypatch.setattr("scripts.create_holdout._generator_dirty_files", lambda: ["M scripts/generate_data.py"])
    with pytest.raises(RuntimeError, match="uncommitted changes"):
        create_final_holdout(
            labels_out=tmp_path / "ext" / "labels.jsonl",
            count=5,
            manifest_out=tmp_path / "m.json",
            inputs_dir=tmp_path / "in",
        )


def test_create_holdout_refuses_in_repo_labels(tmp_path: Path) -> None:
    """Creating holdout labels inside PROJECT_ROOT must raise ValueError."""
    in_repo_labels = PROJECT_ROOT / "predictions" / "forbidden_labels.jsonl"
    with pytest.raises(ValueError, match="outside"):
        create_final_holdout(
            labels_out=in_repo_labels,
            count=5,
            manifest_out=tmp_path / "m.json",
            inputs_dir=tmp_path / "in",
            allow_dirty=True,
        )


def test_generator_dirty_files_fails_closed_on_git_error(monkeypatch) -> None:
    """Git status execution failure must raise RuntimeError rather than returning []."""

    def _boom(*_args, **_kwargs):
        raise subprocess.CalledProcessError(128, ["git", "status"], stderr="not a git repository")

    monkeypatch.setattr("scripts.create_holdout.subprocess.run", _boom)
    with pytest.raises(RuntimeError, match="Unable to determine Git working tree status"):
        _generator_dirty_files()


def test_create_holdout_fails_closed_when_git_status_unverified(tmp_path: Path, monkeypatch) -> None:
    """Unverified Git status must block holdout generation unless allow_dirty=True explicitly."""

    def _fail():
        raise RuntimeError("git binary missing")

    monkeypatch.setattr("scripts.create_holdout._generator_dirty_files", _fail)
    with pytest.raises(RuntimeError, match="Git status could not be verified"):
        create_final_holdout(
            labels_out=tmp_path / "ext" / "labels_blocked.jsonl",
            count=4,
            manifest_out=tmp_path / "blocked.json",
            inputs_dir=tmp_path / "in_blocked",
        )

    mini_history = tmp_path / "hist.csv"
    mini_history.write_text(
        "employee_id,claim_date,vendor,vendor_norm,bill_number,amount,category\n"
        "EMP-0001,2026-02-10,Spice Garden,spice garden,HIST-100001,420.00,meal\n",
        encoding="utf-8",
    )
    manifest_path = tmp_path / "unverified_manifest.json"
    create_final_holdout(
        labels_out=tmp_path / "ext" / "labels_allowed.jsonl",
        count=4,
        manifest_out=manifest_path,
        inputs_dir=tmp_path / "in_allowed",
        history_csv_path=mini_history,
        allow_dirty=True,
    )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["generator_git_status_verified"] is False
    assert manifest["generator_git_dirty"] is None
    assert manifest["dirty_paths_count"] is None
    assert "git binary missing" in (manifest["generator_git_status_error"] or "")


def test_create_holdout_records_dirty_status_when_allowed(tmp_path: Path, monkeypatch) -> None:
    """Explicit --allow-dirty must accurately record dirty Git status in the manifest."""
    monkeypatch.setattr(
        "scripts.create_holdout._generator_dirty_files",
        lambda: ["M scripts/generate_data.py"],
    )
    mini_history = tmp_path / "hist.csv"
    mini_history.write_text(
        "employee_id,claim_date,vendor,vendor_norm,bill_number,amount,category\n"
        "EMP-0001,2026-02-10,Spice Garden,spice garden,HIST-100001,420.00,meal\n",
        encoding="utf-8",
    )
    manifest_path = tmp_path / "dirty_manifest.json"
    create_final_holdout(
        labels_out=tmp_path / "ext" / "labels_dirty.jsonl",
        count=4,
        manifest_out=manifest_path,
        inputs_dir=tmp_path / "in_dirty",
        history_csv_path=mini_history,
        allow_dirty=True,
    )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["generator_git_status_verified"] is True
    assert manifest["generator_git_dirty"] is True
    assert manifest["dirty_paths_count"] == 1
    assert manifest["generator_git_status_error"] is None
