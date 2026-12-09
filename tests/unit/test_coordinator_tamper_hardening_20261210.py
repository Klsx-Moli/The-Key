"""Adversarial regression tests for RunCoordinator fail-closed tamper detection,
atomic diff persistence, plan rehydration integrity, and context-manager cleanup."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from thekey.errors import TheKeyError
from thekey.main import RunCoordinator


def _prepare_executed_run(tmp_path: Path) -> RunCoordinator:
    coord = RunCoordinator(
        runs_dir=tmp_path / "runs",
        workspaces_dir=tmp_path / "workspaces",
    )
    coord.create("tamper-regression", "fail-closed tamper checks")
    coord.baseline()
    coord.plan()
    coord.approve_plan()
    coord.execute()
    return coord


def test_corrupted_evidence_json_blocks_decision(tmp_path: Path) -> None:
    coord = _prepare_executed_run(tmp_path)
    try:
        ev_exec = coord.run.evidence_dir / "EVID-EXEC.json"
        assert ev_exec.is_file()
        ev_exec.write_text("{not valid json", encoding="utf-8")
        decision = coord.decide()
        assert decision.decision == "BLOCKED"
        assert "EVID-EXEC.json" in decision.reason
    finally:
        coord.close()


def test_deleted_evidence_record_blocks_decision(tmp_path: Path) -> None:
    coord = _prepare_executed_run(tmp_path)
    try:
        (coord.run.evidence_dir / "EVID-EXEC.json").unlink()
        (coord.run.dir / "changes.diff").write_text("UNTRACKED_TAMPER", encoding="utf-8")
        decision = coord.decide()
        assert decision.decision == "BLOCKED"
        assert "EVID-EXEC" in decision.reason
    finally:
        coord.close()


def test_deleted_sealed_artifact_blocks_decision(tmp_path: Path) -> None:
    coord = _prepare_executed_run(tmp_path)
    try:
        (coord.run.dir / "approvals.json").unlink()
        decision = coord.decide()
        assert decision.decision == "BLOCKED"
        assert "approvals.json" in decision.reason
    finally:
        coord.close()


def test_stripped_artifact_hash_in_evidence_blocks_decision(tmp_path: Path) -> None:
    coord = _prepare_executed_run(tmp_path)
    try:
        ev_exec = coord.run.evidence_dir / "EVID-EXEC.json"
        payload = json.loads(ev_exec.read_text(encoding="utf-8"))
        payload["artifact_hash"] = ""
        ev_exec.write_text(json.dumps(payload), encoding="utf-8")
        (coord.run.dir / "changes.diff").write_text("UNTRACKED_TAMPER", encoding="utf-8")
        decision = coord.decide()
        assert decision.decision == "BLOCKED"
    finally:
        coord.close()


def test_corrupted_plan_rehydration_raises_deterministic_thekey_error(
    tmp_path: Path,
) -> None:
    first = _prepare_executed_run(tmp_path)
    run_obj = first.run
    first.close()
    (run_obj.dir / "plan.json").write_text("{corrupt_plan", encoding="utf-8")
    with pytest.raises(TheKeyError) as exc_info:
        RunCoordinator(
            run=run_obj,
            runs_dir=tmp_path / "runs",
            workspaces_dir=tmp_path / "workspaces",
        )
    assert exc_info.value.code == "CORRUPT_PLAN_ARTIFACT"


def test_context_manager_clean_demo_reaches_release_eligible(tmp_path: Path) -> None:
    with _prepare_executed_run(tmp_path) as coord:
        coord.verify()
        decision = coord.decide()
        assert decision.decision == "RELEASE_ELIGIBLE"
