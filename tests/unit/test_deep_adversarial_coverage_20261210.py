"""Deep adversarial security, contract-hardening, and branch-coverage suite (2026-12-10).

Covers receipt forgery, role escalation, zero-token/exhausted budget enforcement,
CLI exit-code & tampered-evidence gates, state-machine corruption & field-update
bypasses, NPSC malformed artifacts, MiMo launcher guards, action handlers,
append-only SQLite event-chain verification, recovery reconciliation, and
complex multi-ecosystem project profiling.
"""

from __future__ import annotations

import json
import runpy
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import jsonschema
import pytest
from pydantic import ValidationError

from thekey import actions, budgets, cli, decisions, history
from thekey.adapters import npsc_adapter as npsc
from thekey.command_registry import all_action_ids, assert_role_allowed, get_spec
from thekey.config import DEMO_APP_SOURCE, REAL_ROOT
from thekey.context_builder import ContextBuilder
from thekey.errors import (
    BaselineRegressionError,
    IncompatibleRunStateError,
    InvalidArgumentsError,
    InvalidModelOutputError,
    InvalidPolicyError,
    InvalidTransitionError,
    OutputTruncatedError,
    RecoveryBlockedError,
    StaleModelOutputError,
    TheKeyError,
    UnauthorizedActionError,
    UnauthorizedPathError,
    UnsupportedProjectProfileError,
)
from thekey.event_store import EventStore
from thekey.gates import GateResult, GateRunner, _active_gates
from thekey.launchers import mimo_launcher as ml
from thekey.main import RunCoordinator
from thekey.models import (
    ActionContext,
    ActionReviewVerdict,
    CheckmateReviewReceipt,
    Role,
    SovereignAuthorizationReceipt,
)
from thekey.output_validator import OutputValidator, parse_operator_turn
from thekey.policies import Policy, PolicyEngine
from thekey.production_backend import ProductionAuthorizationBackend, canonical_hash
from thekey.project_profiler import profile_project
from thekey.rbac_guard import (
    AuthorizationDeniedError,
    DenyAllAuthorizationBackend,
    _install_production_backend_once,
    enforce_action_context,
)
from thekey.recovery import RecoveryController
from thekey.roles.approver import Approver, validate_demo_subject
from thekey.roles.executor import Executor
from thekey.roles.planner import build_demo_plan, detect_demo_defect
from thekey.roles.verifier import Verifier
from thekey.state_machine import LEGAL_TRANSITIONS, STATES, StateMachine


def _fast_gates_stub(monkeypatch: pytest.MonkeyPatch, *, pass_all: bool = True) -> None:
    """Stub heavy subprocess gates in Coordinator/CLI lifecycle tests for sub-second determinism."""

    def _fake_run(self, run_id: str, ctx: dict | None = None) -> list[GateResult]:
        return [
            GateResult(
                gate=g,
                passed=pass_all,
                status="PASSED" if pass_all else "FAILED",
                detail="deterministic stub",
            )
            for g in _active_gates(self.policy)
        ]

    monkeypatch.setattr(GateRunner, "run", _fake_run)


# ===========================================================================
# 1. BUDGETS & CONTEXT BUILDER ADVERSARIAL / REGRESSION SUITE
# ===========================================================================
def test_budget_zero_limit_section_flags_over_budget_regression() -> None:
    """Regression: CONTROL_PROFILE has project_data_max_tokens=0; non-zero project tokens
    must be flagged rather than bypassed by falsy `if limit:`."""
    assert budgets.CONTROL_PROFILE.project_data_max_tokens == 0
    assert budgets.CONTROL_PROFILE.over_budget_sections({"project": 0}) == []
    assert "project" in budgets.CONTROL_PROFILE.over_budget_sections({"project": 1})
    assert budgets.CONTROL_PROFILE.fits(1200) is True
    assert budgets.CONTROL_PROFILE.fits(1201) is False
    assert budgets.estimate_tokens("") == 0
    assert budgets.estimate_tokens("ab") == 1


def test_context_builder_control_profile_strips_project_data_without_negative_slice(
    tmp_path: Path,
) -> None:
    """Regression: CONTROL profile (project_data_max_tokens=0) previously computed
    half = -20 and nearly doubled untrusted project_data via Python negative slices."""
    sm = StateMachine(state_file=tmp_path / "state.json")
    sm.reset_to_submitted("TK-20261210-000001-AAAAAA")
    cb = ContextBuilder(sm)
    payload = "UNTRUSTED_MARKER_" * 400
    ctx = cb.build(
        phase_contract={"output_schema": "schemas/operator-turn-v1.yaml"},
        phase_type="CONTROL",
        project_data=payload,
        evidence_index=["EVID-1", "EVID-2"],
        include_cycle_protocol=True,
    )
    assert "UNTRUSTED_MARKER_" not in ctx.user_message
    assert "<UNTRUSTED_PROJECT_DATA>" not in ctx.user_message
    assert "CYCLE PROTOCOL:" in ctx.user_message
    assert "EVID-1" in ctx.user_message
    as_dict = ctx.to_dict()
    assert as_dict["profile_name"] == "CONTROL"
    assert isinstance(as_dict["total_tokens_est"], int)


def test_context_builder_tiny_positive_project_budget_never_expands_payload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: small positive project_data_max_tokens (<= 8 tokens) must truncate
    cleanly rather than computing a negative `half` slice."""
    tiny_profile = budgets.BudgetProfile(
        name="TINY",
        kernel_max_tokens=2000,
        state_max_tokens=500,
        phase_max_tokens=500,
        recent_events_max_tokens=200,
        evidence_index_max_tokens=200,
        project_data_max_tokens=5,  # 20 chars < len(marker)
        output_schema_max_tokens=200,
        total_input_max_tokens=4000,
        max_output_tokens_per_turn=200,
        max_turns=1,
        max_cumulative_output_tokens=200,
        max_invalid_outputs=0,
    )
    monkeypatch.setitem(budgets.PROFILES, "TINY", tiny_profile)
    sm = StateMachine(state_file=tmp_path / "state.json")
    cb = ContextBuilder(sm)
    raw = "Z" * 500
    ctx = cb.build(
        phase_contract={"output_schema": "schemas/operator-turn-v1.yaml"},
        phase_type="TINY",
        project_data=raw,
    )
    assert "Z" * 21 not in ctx.user_message
    assert ctx.over_budget == []


def test_context_builder_missing_cycle_protocol_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import thekey.context_builder as cb_mod

    monkeypatch.setattr(cb_mod, "CYCLE_PROTOCOL_FILE", tmp_path / "nonexistent-protocol.txt")
    sm = StateMachine(state_file=tmp_path / "state.json")
    ctx = ContextBuilder(sm).build(
        phase_contract={},
        phase_type="RECOVERY",
        recent_events=[
            {"kind": "transition", "state": "BLOCKED", "timestamp": "2026-12-10T00:00:00Z"}
        ],
        include_cycle_protocol=True,
    )
    assert "CYCLE PROTOCOL:\n" in ctx.user_message
    assert "transition:BLOCKED" in ctx.user_message


# ===========================================================================
# 2. STATE MACHINE CORRUPTION, TRANSITION & BYPASS ADVERSARIAL SUITE
# ===========================================================================
def test_state_machine_blocks_update_fields_run_state_and_protected_mutations(
    tmp_path: Path,
) -> None:
    """Regression: update_fields must never allow bypassing validate_transition to jump
    to RELEASE_ELIGIBLE, clobbering methods, or rewriting hashes/versions/bound run_id."""
    sm = StateMachine(state_file=tmp_path / "state.json")
    sm.reset_to_submitted("TK-20261210-000002-BBBBBB")
    # Re-resetting an existing state_file exercises .previous backup path.
    sm.reset_to_submitted("TK-20261210-000002-BBBBBB")
    assert sm.prev_file.exists()

    with pytest.raises(InvalidTransitionError):
        sm.update_fields(run_state="RELEASE_ELIGIBLE")
    for protected in ("state_version", "current_state_hash", "previous_state_hash", "updated_at"):
        with pytest.raises(TheKeyError) as exc:
            sm.update_fields(**{protected: "forged"})
        assert exc.value.code == "INVALID_STATE_FIELD"
    with pytest.raises(TheKeyError) as exc_hijack:
        sm.update_fields(run_id="TK-HIJACKED-RUN")
    assert exc_hijack.value.code == "INVALID_STATE_FIELD"
    with pytest.raises(TheKeyError) as exc_method:
        sm.update_fields(recompute_hash="clobbered")
    assert exc_method.value.code == "INVALID_STATE_FIELD"
    with pytest.raises(TheKeyError) as exc_unknown:
        sm.update_fields(nonexistent_field=123)
    assert exc_unknown.value.code == "INVALID_STATE_FIELD"


def test_state_machine_rejects_cross_run_hijack_and_contract_hash_mismatch(
    tmp_path: Path,
) -> None:
    """Regression: apply_transition must enforce run_id binding once bound."""
    sm = StateMachine(state_file=tmp_path / "state.json")
    sm.reset_to_submitted("TK-20261210-000003-CCCCCC")
    sm.apply_transition(
        "BASELINED",
        run_id="TK-20261210-000003-CCCCCC",
        role="orchestrator",
        reason="ok",
        extra={"phase_contract_hash": "contract-v1"},
    )
    with pytest.raises(InvalidTransitionError, match="run_id must be a non-empty string"):
        sm.apply_transition("ANALYZED", run_id="", role="orchestrator", reason="empty")
    with pytest.raises(InvalidTransitionError, match="Run id mismatch"):
        sm.apply_transition("ANALYZED", run_id="TK-OTHER-RUN", role="orchestrator", reason="hijack")

    snap = sm.load()
    with pytest.raises(InvalidTransitionError, match="Transition source"):
        sm.validate_transition("SUBMITTED", "ANALYZED", "orchestrator", "contract-v1", snap)
    with pytest.raises(InvalidTransitionError, match="Phase contract hash mismatch"):
        sm.validate_transition("BASELINED", "ANALYZED", "orchestrator", "contract-v2", snap)


@pytest.mark.parametrize(
    "corrupted_payload",
    [
        "{truncated-json",
        "[]",
        json.dumps({"run_state": "SUBMITTED", "state_version": True, "current_state_hash": "x"}),
        json.dumps({"run_state": "SUBMITTED", "state_version": 0, "current_state_hash": "x"}),
        json.dumps({"run_state": "UNKNOWN_STATE", "state_version": 1, "current_state_hash": "x"}),
        json.dumps({"run_state": "SUBMITTED", "state_version": 1, "current_state_hash": "badhash"}),
    ],
)
def test_state_machine_detects_corrupted_state_json(
    tmp_path: Path, corrupted_payload: str
) -> None:
    state_file = tmp_path / "state.json"
    state_file.write_text(corrupted_payload, encoding="utf-8")
    sm = StateMachine(state_file=state_file)
    with pytest.raises(TheKeyError) as exc:
        sm.load()
    assert exc.value.code == "STATE_INTEGRITY_FAILURE"


def test_state_machine_log_integrity_and_zero_limit_recent_events_regression(
    tmp_path: Path,
) -> None:
    """Regression: recent_events(0) previously returned ALL events due to `lines[-0:]`."""
    sm = StateMachine(state_file=tmp_path / "state.json")
    sm.reset_to_submitted("TK-20261210-000004-DDDDDD")
    sm.apply_transition(
        "BASELINED", run_id="TK-20261210-000004-DDDDDD", role="orchestrator", reason="1"
    )
    sm.apply_transition(
        "ANALYZED", run_id="TK-20261210-000004-DDDDDD", role="orchestrator", reason="2"
    )

    assert sm.recent_events(limit=0) == []
    assert sm.recent_events(limit=-3) == []
    assert len(sm.recent_events(limit=1)) == 1

    # Re-instantiating reloads _seq from transitions_file cleanly (including blank lines).
    with sm.transitions_file.open("a", encoding="utf-8") as fh:
        fh.write("\n")
    reloaded = StateMachine(state_file=tmp_path / "state.json")
    assert reloaded._seq == 2

    # Corrupted history log raises STATE_INTEGRITY_FAILURE.
    sm.history_file.write_text("not-json\n", encoding="utf-8")
    with pytest.raises(TheKeyError) as hist_exc:
        sm.recent_events(limit=3)
    assert hist_exc.value.code == "STATE_INTEGRITY_FAILURE"

    sm.history_file.write_text("123\n", encoding="utf-8")
    with pytest.raises(TheKeyError) as hist_type_exc:
        sm.recent_events(limit=3)
    assert hist_type_exc.value.code == "STATE_INTEGRITY_FAILURE"

    # Corrupted transition log raises STATE_INTEGRITY_FAILURE on init.
    bad_dir = tmp_path / "bad_tx"
    bad_dir.mkdir()
    (bad_dir / "state-transitions.jsonl").write_text('{"sequence": true}\n', encoding="utf-8")
    with pytest.raises(TheKeyError) as tx_exc:
        StateMachine(state_file=bad_dir / "state.json")
    assert tx_exc.value.code == "STATE_INTEGRITY_FAILURE"

    (bad_dir / "state-transitions.jsonl").write_text("[1, 2, 3]\n", encoding="utf-8")
    with pytest.raises(TheKeyError):
        StateMachine(state_file=bad_dir / "state.json")


def test_state_machine_rolled_back_is_terminal_sink() -> None:
    assert LEGAL_TRANSITIONS["ROLLED_BACK"] == set()
    for target in STATES:
        assert target not in LEGAL_TRANSITIONS["ROLLED_BACK"]


# ===========================================================================
# 3. EXECUTOR, PLANNER, VERIFIER, APPROVER & RECEIPT FORGERY SUITE
# ===========================================================================
def test_executor_blocks_null_op_id_action_spoofing_and_target_override_regression(
    tmp_path: Path,
) -> None:
    """Regression:
    1) Null/missing op_id, action_id, target_id must be rejected cleanly (fixes mypy Any|None).
    2) Reusing an approved op_id to spoof action_id or target_id must be denied.
    3) parameters={'target_id': 'tests/test_calculator.py'} must NEVER override ws_relative."""
    coord = RunCoordinator(runs_dir=tmp_path / "runs", workspaces_dir=tmp_path / "workspaces")
    try:
        coord.create("exec-adv")
        coord.baseline()
        plan = coord.plan()
        coord.approve_plan()
        ctx = coord.load_action_context()
        ex = Executor(coord.run.run_id, tmp_path / "workspaces", action_context=ctx)
        ex.prepare_workspace()
        plan_dict = plan.to_dict()

        # Non-dict plan / unapproved plan
        with pytest.raises(IncompatibleRunStateError):
            ex.apply_operation(plan.operations[0], None)  # type: ignore[arg-type]

        # Non-dict operation
        with pytest.raises(UnauthorizedActionError):
            ex.apply_operation("not-a-dict", plan_dict)  # type: ignore[arg-type]

        # Null op_id even if plan also has a malformed null op_id entry
        malformed_plan = {
            "approved": True,
            "operations": [{"op_id": None, "action_id": "REPLACE_EXACT_TEXT"}],
        }
        with pytest.raises(UnauthorizedActionError):
            ex.apply_operation({"op_id": None, "action_id": "REPLACE_EXACT_TEXT"}, malformed_plan)

        # Approved op_id reused with spoofed action_id (e.g. CREATE_DECLARED_FILE or None)
        spoof_action = dict(plan.operations[0], action_id="CREATE_DECLARED_FILE")
        with pytest.raises(UnauthorizedActionError, match="action mismatch"):
            ex.apply_operation(spoof_action, plan_dict)

        null_action = dict(plan.operations[0], action_id=None)
        with pytest.raises(UnauthorizedActionError, match="action mismatch"):
            ex.apply_operation(null_action, plan_dict)

        # Null or spoofed target_id
        null_target = dict(plan.operations[0], target_id=None)
        with pytest.raises(TheKeyError) as exc_null_target:
            ex.apply_operation(null_target, plan_dict)
        assert exc_null_target.value.code == "UNKNOWN_TARGET"

        spoof_target = dict(plan.operations[0], target_id="OTHER_FILE")
        with pytest.raises(UnauthorizedActionError, match="target mismatch"):
            ex.apply_operation(spoof_target, plan_dict)

        unknown_plan = {
            "approved": True,
            "operations": [
                {"op_id": "OP-1", "action_id": "REPLACE_EXACT_TEXT", "target_id": "UNMAPPED_TARGET"}
            ],
        }
        with pytest.raises(TheKeyError) as exc_unmapped:
            ex.apply_operation(unknown_plan["operations"][0], unknown_plan)
        assert exc_unmapped.value.code == "UNKNOWN_TARGET"

        # Non-dict parameters and empty expected string
        bad_params_op = dict(plan.operations[0], parameters="bad")
        with pytest.raises(TheKeyError) as exc_params:
            ex.apply_operation(bad_params_op, plan_dict)
        assert exc_params.value.code == "INVALID_ARGUMENTS"

        empty_expected_op = dict(plan.operations[0], expected="")
        with pytest.raises(TheKeyError) as exc_empty:
            ex.apply_operation(empty_expected_op, plan_dict)
        assert exc_empty.value.code == "INVALID_ARGUMENTS"

        # Target-override attempt on CREATE_DECLARED_FILE: parameters["target_id"] tries to
        # overwrite tests/test_calculator.py, but Executor forces ws_relative -> denied by
        # sovereign receipt (CREATE_DECLARED_FILE not authorized) AND test file stays intact!
        create_plan = {
            "approved": True,
            "operations": [
                {
                    "op_id": "OP-CREATE-1",
                    "action_id": "CREATE_DECLARED_FILE",
                    "target_id": "DEMO_CALCULATOR",
                    "parameters": {
                        "target_id": "tests/test_calculator.py",
                        "content": "def test_hijacked(): assert True\n",
                    },
                }
            ],
        }
        test_file = ex.ws / "tests" / "test_calculator.py"
        before_test = test_file.read_text(encoding="utf-8")
        with pytest.raises(AuthorizationDeniedError):
            ex.apply_operation(create_plan["operations"][0], create_plan)
        assert test_file.read_text(encoding="utf-8") == before_test
    finally:
        coord.close()


def test_planner_rejects_missing_or_clean_or_untested_sources(tmp_path: Path) -> None:
    with pytest.raises(TheKeyError) as missing_exc:
        build_demo_plan("R-PLAN", tmp_path / "missing_calculator.py")
    assert missing_exc.value.code == "MISSING_INPUT"

    clean_src = tmp_path / "calculator.py"
    clean_src.write_text("def add(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8")
    assert detect_demo_defect(clean_src) is None
    with pytest.raises(TheKeyError) as clean_exc:
        build_demo_plan("R-PLAN", clean_src)
    assert clean_exc.value.code == "NO_DEFECT_DETECTED"

    # Defect present, but companion test_calculator.py lacks confirming expectation.
    defective_no_test = tmp_path / "untested" / "calculator.py"
    defective_no_test.parent.mkdir()
    defective_no_test.write_text(DEMO_APP_SOURCE.read_text(encoding="utf-8"), encoding="utf-8")
    assert detect_demo_defect(defective_no_test) is None


def test_verifier_review_plan_resists_malformed_operations_regression(tmp_path: Path) -> None:
    """Regression: non-list operations (e.g. string) or non-dict elements must yield FAIL,
    never AttributeError."""
    policy = PolicyEngine().load_default()
    verifier = Verifier("TK-RUN-VERIFY-1", policy)
    assert verifier.read_diff(tmp_path / "missing.diff") == ""
    diff_file = tmp_path / "present.diff"
    diff_file.write_text("--- a\n+++ b\n", encoding="utf-8")
    assert "+++ b" in verifier.read_diff(diff_file)

    valid_hash = "a" * 64
    for bad_plan in (
        "not-a-dict",
        {"run_id": "TK-RUN-VERIFY-1", "operations": "not-a-list"},
        {"run_id": "TK-RUN-VERIFY-1", "operations": [None]},
        {"run_id": "TK-RUN-VERIFY-1", "operations": [{"action_id": "RUN_BUILD"}]},
        {"run_id": "TK-OTHER-RUN", "operations": [{"action_id": "REPLACE_EXACT_TEXT"}]},
    ):
        receipt = verifier.review_plan(
            transaction_id="tx-123",
            plan=bad_plan,  # type: ignore[arg-type]
            plan_sha256=valid_hash,
        )
        assert receipt.verdict is ActionReviewVerdict.FAIL


def test_approver_rejects_forged_grants_subjects_and_workspaces(tmp_path: Path) -> None:
    policy = PolicyEngine().load_default()
    approver = Approver()
    with pytest.raises(TheKeyError) as no_grant_exc:
        approver.approve_plan("TK-RUN-1", {}, policy)
    assert no_grant_exc.value.code == "MISSING_AUTHORIZATION"

    grant_path = REAL_ROOT / "governance" / "demo-authorizations" / "build-week-judge-mode-v1.json"
    valid_grant = json.loads(grant_path.read_text(encoding="utf-8"))
    ws_root = tmp_path / "workspaces"
    ws_root.mkdir()

    def _call_authorize(**overrides):
        kwargs = {
            "run_id": "TK-RUN-APPROVE-1",
            "transaction_id": "tx-approve-1",
            "plan_sha256": "b" * 64,
            "requested_action_ids": ["REPLACE_EXACT_TEXT"],
            "grant": dict(valid_grant),
            "policy": policy,
            "subject_path": DEMO_APP_SOURCE,
            "canonical_subject_path": DEMO_APP_SOURCE,
            "workspace_root": ws_root,
        }
        kwargs.update(overrides)
        return approver.authorize_plan(**kwargs)

    # Missing key / extra key
    with pytest.raises(TheKeyError) as exc1:
        _call_authorize(grant={"schema_version": "v1"})
    assert exc1.value.code == "INVALID_AUTHORIZATION_GRANT"

    # Incompatible version
    bad_ver = dict(valid_grant, schema_version="v9")
    with pytest.raises(TheKeyError) as exc2:
        _call_authorize(grant=bad_ver)
    assert exc2.value.code == "INVALID_AUTHORIZATION_GRANT"

    # Wrong sovereign identity
    bad_id = dict(valid_grant, sovereign_identity_id="attacker")
    with pytest.raises(TheKeyError) as exc3:
        _call_authorize(grant=bad_id)
    assert exc3.value.code == "INVALID_AUTHORIZATION_GRANT"

    # Scope / production_reuse tampering
    bad_scope = dict(valid_grant, production_reuse=True)
    with pytest.raises(TheKeyError) as exc4:
        _call_authorize(grant=bad_scope)
    assert exc4.value.code == "INVALID_AUTHORIZATION_GRANT"

    # Non-isolated workspace_root (not named "workspaces")
    bad_ws = tmp_path / "not-workspaces"
    bad_ws.mkdir()
    with pytest.raises(TheKeyError) as exc5:
        _call_authorize(workspace_root=bad_ws)
    assert exc5.value.code == "DEMO_AUTHORIZATION_OUTPUT_SCOPE_MISMATCH"

    # Duplicate or empty allowed_action_ids
    dup_actions = dict(valid_grant, allowed_action_ids=["REPLACE_EXACT_TEXT", "REPLACE_EXACT_TEXT"])
    with pytest.raises(TheKeyError) as exc6:
        _call_authorize(grant=dup_actions)
    assert exc6.value.code == "INVALID_AUTHORIZATION_GRANT"

    # Unauthorized requested action outside sovereign grant
    with pytest.raises(TheKeyError) as exc7:
        _call_authorize(requested_action_ids=["CREATE_DECLARED_FILE"])
    assert exc7.value.code == "UNAUTHORIZED_ACTION"

    # Short / invalid authority_basis
    short_basis = dict(valid_grant, authority_basis="too-short")
    with pytest.raises(TheKeyError) as exc8:
        _call_authorize(grant=short_basis)
    assert exc8.value.code == "INVALID_AUTHORIZATION_GRANT"


def test_validate_demo_subject_rejects_forged_judge_mode_layouts(tmp_path: Path) -> None:
    fake_repo = tmp_path / "repo"
    canonical = fake_repo / "examples" / "demo_app" / "calculator.py"
    canonical.parent.mkdir(parents=True)
    canonical.write_text(DEMO_APP_SOURCE.read_text(encoding="utf-8"), encoding="utf-8")

    # Wrong directory name inside .thekey/judge-mode (missing .git)
    judge_dir = (
        fake_repo / ".thekey" / "judge-mode" / "Judge Mode session1" / "Temporary Sample Repository"
    )
    judge_dir.mkdir(parents=True)
    subj = judge_dir / "calculator.py"
    subj.write_text(DEMO_APP_SOURCE.read_text(encoding="utf-8"), encoding="utf-8")
    with pytest.raises(TheKeyError) as no_git_exc:
        validate_demo_subject(subj, canonical)
    assert no_git_exc.value.code == "DEMO_AUTHORIZATION_SUBJECT_MISMATCH"

    # Add .git, but tamper companion test hash
    (judge_dir / ".git").mkdir()
    (judge_dir / "test_calculator.py").write_text("# tampered test\n", encoding="utf-8")
    with pytest.raises(TheKeyError) as bad_test_exc:
        validate_demo_subject(subj, canonical)
    assert bad_test_exc.value.code == "DEMO_AUTHORIZATION_SUBJECT_HASH_MISMATCH"

    # Fix companion test, but tamper calculator.py hash
    real_test = DEMO_APP_SOURCE.parent / "test_calculator.py"
    (judge_dir / "test_calculator.py").write_text(
        real_test.read_text(encoding="utf-8"), encoding="utf-8"
    )
    subj.write_text("# tampered calculator\n", encoding="utf-8")
    with pytest.raises(TheKeyError) as bad_subj_exc:
        validate_demo_subject(subj, canonical)
    assert bad_subj_exc.value.code == "DEMO_AUTHORIZATION_SUBJECT_HASH_MISMATCH"


def test_coordinator_detects_forged_receipts_and_context_provenance_divergence(
    tmp_path: Path,
) -> None:
    coord = RunCoordinator(runs_dir=tmp_path / "runs", workspaces_dir=tmp_path / "workspaces")
    try:
        with pytest.raises(TheKeyError) as no_plan_exc:
            coord.approve_plan()
        assert no_plan_exc.value.code == "NO_PLAN"

        coord.create("forgery-test")
        coord.baseline()
        coord.plan()
        with pytest.raises(TheKeyError) as unapproved_exc:
            coord.execute()
        assert unapproved_exc.value.code == "INCOMPATIBLE_RUN_STATE"

        coord.approve_plan()

        # Attack 1: Tamper baseline.json normalized_source_sha256 -> provenance mismatch
        baseline_path = coord.run.dir / "baseline.json"
        orig_baseline = baseline_path.read_text(encoding="utf-8")
        tampered_baseline = json.loads(orig_baseline)
        tampered_baseline["normalized_source_sha256"] = "f" * 64
        baseline_path.write_text(json.dumps(tampered_baseline), encoding="utf-8")
        with pytest.raises(TheKeyError) as scope_exc:
            coord.load_action_context()
        assert scope_exc.value.code == "AUTHORIZATION_SCOPE_PROVENANCE_MISMATCH"
        baseline_path.write_text(orig_baseline, encoding="utf-8")

        # Attack 2: Tamper state.approved_plan_hash -> CONTEXT_PROVENANCE_MISMATCH
        orig_hash = coord.sm.load().approved_plan_hash
        coord.sm.update_fields(approved_plan_hash="e" * 64)
        with pytest.raises(TheKeyError) as ctx_exc:
            coord.load_action_context()
        assert ctx_exc.value.code == "CONTEXT_PROVENANCE_MISMATCH"
        coord.sm.update_fields(approved_plan_hash=orig_hash)

        # Attack 3: Unknown blocked mode
        with pytest.raises(TheKeyError) as mode_exc:
            coord.run_blocked("nonexistent_mode")
        assert mode_exc.value.code == "UNKNOWN_MODE"
    finally:
        coord.close()


# ===========================================================================
# 4. COMMAND REGISTRY, RBAC GUARD, PRODUCTION BACKEND & MODELS SUITE
# ===========================================================================
def test_command_registry_rejects_unhashable_and_cross_role_escalation_regression() -> None:
    """Regression: unhashable action_id/role from untrusted structures must raise
    UnauthorizedActionError instead of TypeError."""
    assert "REPLACE_EXACT_TEXT" in all_action_ids()
    assert get_spec(["RUN_BUILD"]) is None  # type: ignore[arg-type]
    with pytest.raises(UnauthorizedActionError):
        assert_role_allowed(["RUN_BUILD"], "VERIFIER")  # type: ignore[arg-type]
    with pytest.raises(UnauthorizedActionError):
        assert_role_allowed("UNKNOWN_ACTION", "EXECUTOR")
    with pytest.raises(UnauthorizedActionError):
        assert_role_allowed("RUN_BUILD", ["VERIFIER"])  # type: ignore[arg-type]
    for action_id in all_action_ids():
        with pytest.raises(UnauthorizedActionError):
            assert_role_allowed(action_id, "APPROVER")


def test_rbac_guard_and_production_backend_fail_closed_edges(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import thekey.rbac_guard as guard

    # DenyAllAuthorizationBackend default response
    deny_backend = DenyAllAuthorizationBackend()
    dec = deny_backend.authorize(context=None, action_id="RUN_BUILD", parameters={})
    assert dec.allowed is False
    assert dec.reason_code == "AUTHORIZATION_BACKEND_NOT_CONFIGURED"

    # Reject non-production backend install & double install
    monkeypatch.setattr(guard, "_backend_installed", False)
    with pytest.raises(RuntimeError, match="NON_PRODUCTION_BACKEND_INSTALL_DENIED"):
        _install_production_backend_once(deny_backend)

    monkeypatch.setattr(guard, "_backend_installed", True)
    with pytest.raises(RuntimeError, match="AUTHORIZATION_BACKEND_ALREADY_CONFIGURED"):
        _install_production_backend_once(deny_backend)

    # Validation error reason mapping in enforce_action_context
    with pytest.raises(AuthorizationDeniedError) as proto_exc:
        enforce_action_context(
            raw_context={"protocol_version": "v999"},
            action_id="RUN_BUILD",
            run_id="R1",
            parameters={},
        )
    assert proto_exc.value.reason_code == "PROTOCOL_VERSION_MISMATCH"

    with pytest.raises(AuthorizationDeniedError) as schema_exc:
        enforce_action_context(
            raw_context={"protocol_version": "v1", "schema_version": "v999"},
            action_id="RUN_BUILD",
            run_id="R1",
            parameters={},
        )
    assert schema_exc.value.reason_code == "SCHEMA_VERSION_MISMATCH"

    with pytest.raises(AuthorizationDeniedError) as ctx_exc:
        enforce_action_context(raw_context=None, action_id="RUN_BUILD", run_id="R1", parameters={})
    assert ctx_exc.value.reason_code == "CONTEXT_INVALID_OR_INCOMPLETE"

    # ProductionAuthorizationBackend edge cases
    with pytest.raises(TypeError, match="POLICY_ENGINE_AUTHORIZE_ACTION_REQUIRED"):
        ProductionAuthorizationBackend(object())  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="PARAMETERS_NOT_CANONICAL_JSON"):
        canonical_hash({"bad": float("nan")})

    now = datetime.now(timezone.utc)
    plan_h = "1" * 64
    pol_h = "2" * 64
    valid_ctx = ActionContext(
        schema_version="v1",
        protocol_version="v1",
        actor_id="exec-1",
        role=Role.EXECUTOR,
        transaction_id="tx-100",
        authorization_id="auth-100",
        run_id="run-100",
        plan_sha256=plan_h,
        policy_version="1.0",
        policy_bundle_hash=pol_h,
        requested_at=now,
        review_verdict=ActionReviewVerdict.PASS,
        checkmate_receipt=CheckmateReviewReceipt(
            schema_version="v1",
            protocol_version="v1",
            receipt_id="rev-100",
            reviewer_id="checkmate-local-v1",
            run_id="run-100",
            transaction_id="tx-100",
            plan_sha256=plan_h,
            verdict=ActionReviewVerdict.PASS,
            issued_at=now,
        ),
        sovereign_receipt=SovereignAuthorizationReceipt(
            schema_version="v1",
            protocol_version="v1",
            authorization_id="auth-100",
            grant_id="build-week-judge-mode-v1",
            grant_sha256="3" * 64,
            sovereign_identity_id="usuario",
            run_id="run-100",
            transaction_id="tx-100",
            plan_sha256=plan_h,
            allowed_action_ids=["RUN_BUILD"],
            issued_at=now,
            authority_basis="Explicit test authorization basis.",
            authorization_scope="JUDGE_MODE_DEMO_ONLY",
            subject_relative_path="examples/demo_app/calculator.py",
            subject_sha256="4" * 64,
            output_scope="ISOLATED_RUN_WORKSPACE_ONLY",
            production_reuse=False,
        ),
    )

    class _InvalidEngine:
        def authorize_action(self, request):
            return {"allowed": True, "reason_code": "OK"}  # missing decision_id & hash

    class _RaisingEngine:
        def authorize_action(self, request):
            raise KeyError("boom")

    inv_res = ProductionAuthorizationBackend(_InvalidEngine()).authorize(
        context=valid_ctx, action_id="RUN_BUILD", parameters={}
    )
    assert inv_res.allowed is False
    assert inv_res.reason_code == "POLICY_ENGINE_INVALID_RESPONSE"

    err_res = ProductionAuthorizationBackend(_RaisingEngine()).authorize(
        context=valid_ctx, action_id="RUN_BUILD", parameters={}
    )
    assert err_res.allowed is False
    assert err_res.reason_code == "POLICY_ENGINE_ERROR:KeyError"

    # Model zero-hash and duplicate-action validators
    with pytest.raises(ValidationError):
        CheckmateReviewReceipt(
            schema_version="v1",
            protocol_version="v1",
            receipt_id="rev-zero",
            reviewer_id="checkmate",
            run_id="run-zero",
            transaction_id="tx-zero",
            plan_sha256="0" * 64,
            verdict=ActionReviewVerdict.PASS,
            issued_at=now,
        )
    with pytest.raises(ValidationError):
        SovereignAuthorizationReceipt.model_validate(
            {
                **valid_ctx.sovereign_receipt.model_dump(mode="json"),
                "grant_sha256": "0" * 64,
            }
        )
    with pytest.raises(ValidationError):
        SovereignAuthorizationReceipt.model_validate(
            {
                **valid_ctx.sovereign_receipt.model_dump(mode="json"),
                "allowed_action_ids": ["RUN_BUILD", "RUN_BUILD"],
            }
        )


# ===========================================================================
# 5. NPSC ADAPTER, GATES, OUTPUT VALIDATOR & MIMO LAUNCHER SUITE
# ===========================================================================
def test_npsc_adapter_long_json_string_null_meta_and_schema_validation_regression(
    tmp_path: Path,
) -> None:
    """Regression:
    1) JSON strings > 255 chars previously crashed Path(s).exists() with Errno 36.
    2) constraints_meta=None previously crashed dict(None) with TypeError.
    3) Output always validates against governance/schemas/actor_context.schema.json."""
    schema = json.loads(
        (REAL_ROOT / "governance" / "schemas" / "actor_context.schema.json").read_text(
            encoding="utf-8"
        )
    )
    long_json = json.dumps(
        {
            "constraints": ["c1", "c2", "c1"],
            "output_contract": {"constraints": ["c2", "c3"]},
            "recommended_output_contract": {
                "constraints": ["c3", "c4"],
                "constraints_meta": {
                    "summary": "x" * 320,
                    "dropped_null": None,
                    "dropped_nan": float("nan"),
                },
                "max_tokens": 256,
                "strict": True,
                "ignored_null": None,
            },
        }
    )
    assert len(long_json) > 350
    ctx = npsc.map_npsc_to_context(long_json, mission_id="M-LONG", actor="HY3", role="verifier")
    jsonschema.validate(ctx, schema)
    assert ctx["constraints"]["constraints"] == ["c1", "c2", "c3", "c4"]
    assert "dropped_null" not in ctx["constraints"]
    assert len(npsc.npsc_artifact_hash(long_json)) == 64
    assert len(npsc.npsc_artifact_hash({"k": "v"})) == 64

    # constraints_meta explicitly None
    ctx_null_meta = npsc.map_npsc_to_context(
        {"recommended_output_contract": {"constraints_meta": None}},
        mission_id="M-NULL-META",
    )
    jsonschema.validate(ctx_null_meta, schema)

    # Empty / non-contract dict fallback
    ctx_empty = npsc.map_npsc_to_context({}, mission_id="M-EMPTY")
    jsonschema.validate(ctx_empty, schema)

    # Reject invalid actor, empty mission_id, empty role, missing Path, JSON list, non-JSON types
    with pytest.raises(ValueError, match="Unsupported actor"):
        npsc.map_npsc_to_context({}, mission_id="M1", actor="ROGUE_ACTOR")
    with pytest.raises(ValueError, match="mission_id"):
        npsc.map_npsc_to_context({}, mission_id="   ")
    with pytest.raises(ValueError, match="role"):
        npsc.map_npsc_to_context({}, mission_id="M1", role="")
    with pytest.raises(FileNotFoundError):
        npsc.map_npsc_to_context(tmp_path / "missing.json", mission_id="M1")
    with pytest.raises(FileNotFoundError):
        npsc.npsc_artifact_hash(tmp_path / "missing.json")
    with pytest.raises(TypeError):
        npsc.map_npsc_to_context("[1, 2, 3]", mission_id="M1")
    with pytest.raises(TypeError):
        npsc.map_npsc_to_context(12345, mission_id="M1")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        npsc.npsc_artifact_hash(12345)  # type: ignore[arg-type]

    # build_hy3_turn without evidence_index falls back to EVID-BASELINE
    turn_str = npsc.build_hy3_turn(
        {},
        state_version=1,
        state_hash="h1",
        phase_contract_hash="c1",
        phase="CONTROL",
        evidence_index=None,
    )
    parsed = parse_operator_turn(turn_str)
    assert parsed["observed"][0]["evidence"] == "EVID-BASELINE"
    assert parsed["evidence"] == []


def test_gates_unknown_gate_exception_and_smoke_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    custom_policy = Policy(
        policy_id="custom-gates",
        policy_version="1.0",
        description="test",
        max_files_changed=1,
        max_lines_changed=10,
        max_new_dependencies=0,
        required_gates=["SECURITY_GATE_PASSED", "UNKNOWN_CUSTOM_GATE"],
        required_evidence=[],
        secret_scan_scope={"paths": ["workspaces"], "patterns": []},
        excluded_directories=[],
    )
    # Smoke mode when NO fast gates exist in policy falls back to full required_gates list!
    monkeypatch.setenv("LAUNCH_SMOKE_TEST", "1")
    assert _active_gates(custom_policy) == ["SECURITY_GATE_PASSED", "UNKNOWN_CUSTOM_GATE"]

    monkeypatch.delenv("LAUNCH_SMOKE_TEST", raising=False)
    runner = GateRunner(custom_policy)
    results = runner.run("TK-RUN-GATE-TEST", ctx={})
    by_name = {r.gate: r for r in results}
    assert by_name["UNKNOWN_CUSTOM_GATE"].status == "NO_VERIFICABLE"
    assert by_name["UNKNOWN_CUSTOM_GATE"].passed is False
    assert by_name["SECURITY_GATE_PASSED"].status == "FAILED"
    assert "CONTEXT_INVALID_OR_INCOMPLETE" in by_name["SECURITY_GATE_PASSED"].detail
    summary = runner.gates_json(results)
    assert summary["all_passed"] is False


def test_mimo_launcher_runtime_root_guard_blocked_exit_and_error_mapping_regression(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression:
    1) _guard_allowed_root must guard THEKEY_DIR/runtime root as well as REAL_ROOT.
    2) run() returns exit code 5 when decision != RELEASE_ELIGIBLE and always closes coordinator.
    3) main() preserves TheKeyError.exit_code instead of collapsing to 1."""
    prot_sub = Path(r"E:\KLSX PROYECTS\KlsxMaker\TheKeyCore_Governed_OSS\sub\.thekey")
    monkeypatch.setattr(ml, "THEKEY_DIR", prot_sub)
    with pytest.raises(SystemExit) as guard_exc:
        ml._guard_allowed_root()
    assert guard_exc.value.code == 8

    monkeypatch.setattr(ml, "THEKEY_DIR", tmp_path / ".thekey")
    closed_calls: list[bool] = []

    class _BlockedCoord:
        def __init__(self) -> None:
            self.run = SimpleNamespace(run_id="TK-MIMO-BLOCKED", dir=tmp_path / "run")
            self.sm = SimpleNamespace(load=lambda: SimpleNamespace(run_state="BLOCKED"))

        def create(self, *a, **kw):
            return self

        def baseline(self):
            return {}

        def plan(self):
            return None

        def approve_plan(self):
            return None

        def execute(self):
            return {}

        def verify(self):
            return [GateResult("UNIT_TESTS_PASSED", False, "FAILED", "failed")]

        def decide(self):
            return SimpleNamespace(decision="BLOCKED", review_token="rt-blocked")

        def close(self) -> None:
            closed_calls.append(True)

    monkeypatch.setattr(ml, "RunCoordinator", _BlockedCoord)
    rc = ml.main(["--title", "t", "--description", "d"])
    assert rc == 5
    assert closed_calls == [True]

    def _raise_policy(*_a, **_kw):
        raise InvalidPolicyError("bad policy")

    monkeypatch.setattr(ml, "run", _raise_policy)
    assert ml.main(["--title", "t"]) == 4


def test_output_validator_rejects_malformed_stale_and_forged_turns(tmp_path: Path) -> None:
    with pytest.raises(OutputTruncatedError):
        parse_operator_turn("   ")
    with pytest.raises(InvalidModelOutputError, match="Invalid YAML"):
        parse_operator_turn(":::bad_yaml: [\n---END_TURN---")
    with pytest.raises(InvalidModelOutputError, match="mapping"):
        parse_operator_turn("- item1\n- item2\n---END_TURN---")

    sm = StateMachine(state_file=tmp_path / "state.json")
    snap = sm.load()
    turn_raw = npsc.build_hy3_turn(
        {},
        state_version=snap.state_version,
        state_hash=snap.current_state_hash,
        phase_contract_hash="contract-1",
        phase="WORK",
        evidence_index=["EVID-1"],
    )
    validator = OutputValidator()

    # Wrong state_version -> STALE_MODEL_OUTPUT
    with pytest.raises(StaleModelOutputError, match="State version"):
        validator.validate(
            turn_raw,
            expected_phase="WORK",
            expected_state_version=999,
            expected_state_hash=snap.current_state_hash,
            expected_contract_hash="contract-1",
            role="EXECUTOR",
            state=snap,
            allowed_transitions=[],
            evidence_index=["EVID-1"],
        )

    # Wrong phase -> INVALID_MODEL_OUTPUT
    with pytest.raises(InvalidModelOutputError, match="Phase mismatch"):
        validator.validate(
            turn_raw,
            expected_phase="CONTROL",
            expected_state_version=snap.state_version,
            expected_state_hash=snap.current_state_hash,
            expected_contract_hash="contract-1",
            role="EXECUTOR",
            state=snap,
            allowed_transitions=[],
            evidence_index=["EVID-1"],
        )

    # Unknown evidence reference -> INVALID_MODEL_OUTPUT
    with pytest.raises(InvalidModelOutputError, match="not in known evidence index"):
        validator.validate(
            turn_raw,
            expected_phase="WORK",
            expected_state_version=snap.state_version,
            expected_state_hash=snap.current_state_hash,
            expected_contract_hash="contract-1",
            role="EXECUTOR",
            state=snap,
            allowed_transitions=[],
            evidence_index=["OTHER-EVID"],
        )

    # Disallowed state transition request -> INVALID_MODEL_OUTPUT
    parsed_body = json.loads(turn_raw.split("---END_TURN---")[0])
    parsed_body["state_change_requested"] = {"from": "PLAN_APPROVED", "to": "RELEASE_ELIGIBLE"}
    forged_turn = json.dumps(parsed_body, indent=2) + "\n---END_TURN---\n"
    with pytest.raises(InvalidModelOutputError, match="not in allowed set"):
        validator.validate(
            forged_turn,
            expected_phase="WORK",
            expected_state_version=snap.state_version,
            expected_state_hash=snap.current_state_hash,
            expected_contract_hash="contract-1",
            role="EXECUTOR",
            state=snap,
            allowed_transitions=["PLAN_APPROVED->IMPLEMENTED"],
            evidence_index=["EVID-1"],
        )


# ===========================================================================
# 6. CLI SUBCOMMANDS, EXIT-CODE MAPPING & TAMPERED EVIDENCE SUITE
# ===========================================================================
def test_cli_exit_code_mapping_and_error_guards_regression(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression: _fail must preserve subclass exit_code (6/7/8/9) instead of returning 1,
    and AuthorizationDeniedError must return exit code 8."""
    cli._redact_env()
    assert cli.main([]) == cli.EXIT_CODES["INVALID_ARGUMENTS"]
    assert cli.main(["run"]) == cli.EXIT_CODES["INVALID_ARGUMENTS"]

    cases = [
        (UnsupportedProjectProfileError("unsupported"), 6),
        (BaselineRegressionError("regression"), 7),
        (UnauthorizedActionError("denied action"), 8),
        (UnauthorizedPathError("protected", code="PROTECTED_PATH"), 8),
        (OutputTruncatedError("truncated"), 9),
        (InvalidModelOutputError("bad output"), 9),
        (StaleModelOutputError("stale"), 9),
        (RecoveryBlockedError("blocked recovery"), 10),
        (InvalidArgumentsError("bad args"), 2),
    ]
    for err, expected_code in cases:
        assert cli._fail(err) == expected_code

    monkeypatch.setattr(
        cli,
        "cmd_demo",
        lambda _args: (_ for _ in ()).throw(AuthorizationDeniedError("ROLE_NOT_ALLOWED")),
    )
    assert cli.main(["demo"]) == 8

    monkeypatch.setattr(
        cli,
        "cmd_demo",
        lambda _args: (_ for _ in ()).throw(FileNotFoundError("missing.file")),
    )
    assert cli.main(["demo"]) == 1


def test_cli_full_run_lifecycle_and_tampered_evidence_verify_regression(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Exercises CLI run create/plan/approve-plan/execute/verify/status + evidence verify
    defenses against missing, corrupted, wiped-empty, path-traversal, and state-tampered runs."""
    runs_dir = tmp_path / "runs"
    ws_dir = tmp_path / "workspaces"
    monkeypatch.setattr(cli, "RUNS_DIR", runs_dir)
    monkeypatch.setattr(cli, "WORKSPACES_DIR", ws_dir)
    monkeypatch.setattr("thekey.main.RUNS_DIR", runs_dir)
    monkeypatch.setattr("thekey.main.WORKSPACES_DIR", ws_dir)
    monkeypatch.setattr(history, "RUNS_DIR", runs_dir)
    monkeypatch.setattr(history, "HISTORY_PATH", runs_dir / "history.jsonl")
    _fast_gates_stub(monkeypatch, pass_all=True)

    assert cli.main(["run", "create", "--title", "CLI Run", "--json"]) == 0
    created = json.loads(capsys.readouterr().out)
    run_id = created["run_id"]

    # Before decide(), artifact-hashes.json does not exist -> exit 6
    assert cli.main(["evidence", "verify", "--run-id", run_id, "--json"]) == 6
    capsys.readouterr()

    assert cli.main(["run", "plan", "--run-id", run_id]) == 0
    assert cli.main(["run", "approve-plan", "--run-id", run_id]) == 0
    assert cli.main(["run", "execute", "--run-id", run_id]) == 0
    assert cli.main(["run", "verify", "--run-id", run_id, "--json"]) == 0
    assert cli.main(["run", "status", "--run-id", run_id]) == 0
    capsys.readouterr()

    # Failed gate branch on `run verify` -> exit 5
    _fast_gates_stub(monkeypatch, pass_all=False)
    # Reset back to IMPLEMENTED on a fresh run to test failed verify exit code
    assert cli.main(["run", "create", "--title", "Fail Verify", "--json"]) == 0
    fail_run_id = json.loads(capsys.readouterr().out)["run_id"]
    cli.main(["run", "plan", "--run-id", fail_run_id, "--json"])
    cli.main(["run", "approve-plan", "--run-id", fail_run_id, "--json"])
    cli.main(["run", "execute", "--run-id", fail_run_id, "--json"])
    capsys.readouterr()
    assert cli.main(["run", "verify", "--run-id", fail_run_id, "--json"]) == 5
    capsys.readouterr()

    # Positive canonical demo + evidence verify scenarios
    _fast_gates_stub(monkeypatch, pass_all=True)
    assert cli.main(["demo", "--json"]) == 0
    demo_out = json.loads(capsys.readouterr().out)
    demo_run_id = demo_out["run_id"]
    demo_dir = Path(demo_out["run_path"])

    assert cli.main(["evidence", "verify", "--run-id", demo_run_id, "--json"]) == 0
    ev_ok = json.loads(capsys.readouterr().out)
    assert ev_ok["evidence_ok"] is True

    # Regression 1: Wiped empty hashes map {"hashes": {}} must FAIL (exit 6), never pass!
    hashes_file = demo_dir / "artifact-hashes.json"
    orig_hashes_raw = hashes_file.read_text(encoding="utf-8")
    hashes_file.write_text(json.dumps({"hashes": {}}), encoding="utf-8")
    assert cli.main(["evidence", "verify", "--run-id", demo_run_id, "--json"]) == 6

    # Regression 2: Corrupted JSON in artifact-hashes.json must return exit 6 (not 1)
    hashes_file.write_text("{corrupt-json", encoding="utf-8")
    assert cli.main(["evidence", "verify", "--run-id", demo_run_id, "--json"]) == 6

    # Regression 3: Path traversal + missing + tampered artifact + tampered state.json
    hashes_data = json.loads(orig_hashes_raw)
    hashes_data["hashes"]["../../README.md"] = "a" * 64
    hashes_data["hashes"]["ghost.json"] = "b" * 64
    hashes_file.write_text(json.dumps(hashes_data), encoding="utf-8")
    (demo_dir / "changes.diff").write_text("FORGED_DIFF", encoding="utf-8")
    (demo_dir / "state.json").write_text("{corrupted-state", encoding="utf-8")
    capsys.readouterr()
    assert cli.main(["evidence", "verify", "--run-id", demo_run_id, "--json"]) == 6
    ev_bad = json.loads(capsys.readouterr().out)
    statuses = {m["artifact"]: m["status"] for m in ev_bad["mismatches"]}
    assert statuses["../../README.md"] == "TAMPERED"
    assert statuses["ghost.json"] == "MISSING"
    assert statuses["changes.diff"] == "TAMPERED"
    assert statuses["state.json"] == "TAMPERED"


def test_cli_blocked_modes_history_and_dunder_main(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    runs_dir = tmp_path / "runs"
    ws_dir = tmp_path / "workspaces"
    monkeypatch.setattr(cli, "RUNS_DIR", runs_dir)
    monkeypatch.setattr(cli, "WORKSPACES_DIR", ws_dir)
    monkeypatch.setattr("thekey.main.RUNS_DIR", runs_dir)
    monkeypatch.setattr("thekey.main.WORKSPACES_DIR", ws_dir)
    monkeypatch.setattr(history, "RUNS_DIR", runs_dir)
    monkeypatch.setattr(history, "HISTORY_PATH", runs_dir / "history.jsonl")
    monkeypatch.setattr(history.RunHistory.__init__, "__defaults__", (runs_dir,))

    assert cli.main(["demo", "--blocked", "--blocked-mode", "invalid_policy", "--json"]) == 4
    assert cli.main(["demo", "--blocked", "--blocked-mode", "missing_input", "--json"]) == 5
    _fast_gates_stub(monkeypatch, pass_all=False)
    assert cli.main(["demo", "--blocked", "--blocked-mode", "failed_gate"]) == 5
    _fast_gates_stub(monkeypatch, pass_all=True)
    assert cli.main(["demo", "--blocked", "--blocked-mode", "tampered_evidence"]) == 5
    capsys.readouterr()

    # Create one valid run and rebuild index so history list/show/verify cover human & JSON
    assert cli.main(["demo", "--json"]) == 0
    run_id = json.loads(capsys.readouterr().out)["run_id"]

    assert cli.main(["history", "rebuild"]) == 0
    assert cli.main(["history", "rebuild", "--json"]) == 0
    assert cli.main(["history"]) == 0
    assert cli.main(["history", "--json"]) == 0
    assert cli.main(["history", "show", "--run-id", run_id]) == 0
    assert cli.main(["history", "show", "--run-id", run_id, "--json"]) == 0
    assert cli.main(["history", "show", "--run-id", "TK-NONEXISTENT"]) == 2
    assert cli.main(["history", "verify"]) == 0
    assert cli.main(["history", "verify", "--json"]) == 0
    capsys.readouterr()

    # Exercise `python -m thekey` (__main__.py) via runpy
    monkeypatch.setattr(sys, "argv", ["thekey", "history", "--json"])
    with pytest.raises(SystemExit) as main_exc:
        runpy.run_module("thekey", run_name="__main__")
    assert main_exc.value.code == 0


def test_cli_project_inspect_verify_and_repair_human_and_json_modes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import thekey.project_repair as pr_mod
    import thekey.project_verification as pv_mod

    monkeypatch.setattr(
        pv_mod,
        "inspect_application",
        lambda source, output=None: {
            "profile": {"project_name": "app", "detected_profile": "python-cli"},
            "checkmate_review": {"verdict": "PASS"},
            "policy_decision": {"allowed": True, "reason_code": "ALLOWED"},
            "inspection": {"test_roots": [], "external_tests": {"path": "ext_tests"}},
            "source": {"access_mode": "READ_ONLY"},
            "next_action": "verify",
            "evidence_path": str(tmp_path / "inspect.json"),
        },
    )
    assert cli.main(["project", "inspect", "--source", str(tmp_path)]) == 0
    assert cli.main(["project", "inspect", "--source", str(tmp_path), "--json"]) == 0

    monkeypatch.setattr(
        pv_mod,
        "verify_application",
        lambda source, consent, output=None: {
            "profile": {"project_name": "app", "detected_profile": "python-cli"},
            "checkmate_review": {"verdict": "PASS"},
            "policy_decision": {"reason_code": "ALLOWED"},
            "final_verdict": "BLOCKED",
            "source": {"unchanged": True},
            "gates": [{"gate": "UNIT_TESTS_PASSED", "status": "FAILED"}],
            "diagnostics": [{"code": "TEST_FAIL", "summary": "1 failed"}],
            "evidence_path": str(tmp_path / "verify.json"),
        },
    )
    assert (
        cli.main(
            [
                "project",
                "verify",
                "--source",
                str(tmp_path),
                "--consent",
                "execute_trusted_tests",
            ]
        )
        == 5
    )
    assert (
        cli.main(
            [
                "project",
                "verify",
                "--source",
                str(tmp_path),
                "--consent",
                "execute_trusted_tests",
                "--json",
            ]
        )
        == 5
    )

    monkeypatch.setattr(
        pr_mod,
        "repair_application",
        lambda source, **kwargs: {
            "initial_verification": {
                "verdict": "BLOCKED",
                "diagnostics": [{"code": "D1", "summary": "broken"}],
            },
            "outcome": "REPAIRED_AND_VERIFIED",
            "source_changed": True,
            "repair": {"path": "app.py", "line": 3, "before": "a - b", "after": "a + b"},
            "repair_policy_decision": {"reason_code": "REPAIR_ALLOWED"},
            "message": "Repaired cleanly",
            "backup_path": str(tmp_path / "bak"),
            "evidence_path": str(tmp_path / "repair.json"),
        },
    )
    assert (
        cli.main(
            [
                "project",
                "repair",
                "--source",
                str(tmp_path),
                "--consent",
                "execute_trusted_tests",
                "--apply-consent",
                "apply_verified_repairs",
            ]
        )
        == 0
    )
    assert (
        cli.main(
            [
                "project",
                "repair",
                "--source",
                str(tmp_path),
                "--consent",
                "execute_trusted_tests",
                "--json",
            ]
        )
        == 0
    )


# ===========================================================================
# 7. EVENT STORE TAMPER DETECTION, RECOVERY, ACTIONS & PROJECT PROFILER SUITE
# ===========================================================================
def test_event_store_hash_chain_verification_and_tamper_detection(tmp_path: Path) -> None:
    store = EventStore(tmp_path / "events.db")
    try:
        assert store.verify_chain() == {
            "event_count": 0,
            "integrity_status": "VALID",
            "breaks": [],
        }
        e1 = store.append(
            "transition", "RUN-A", "orchestrator", {"from": "SUBMITTED", "to": "BASELINED"}
        )
        e2 = store.append("gate", "RUN-B", "verifier", {"gate": "BUILD_PASSED", "passed": True})
        assert e1["prev_hash"] == "0" * 64
        assert e2["prev_hash"] == e1["body_hash"]

        all_events = store.events()
        assert len(all_events) == 2
        run_a_events = store.events(run_id="RUN-A")
        assert len(run_a_events) == 1
        assert run_a_events[0]["payload"]["to"] == "BASELINED"
        assert store.verify_chain()["integrity_status"] == "VALID"

        # Adversary mutates SQLite payload + prev_hash directly -> chain breaks caught!
        store._conn.execute(
            "UPDATE events SET payload = ?, prev_hash = ? WHERE seq = ?",
            ('{"tampered": true}', "f" * 64, e2["seq"]),
        )
        report = store.verify_chain()
        assert report["integrity_status"] == "BROKEN"
        assert len(report["breaks"]) == 2
    finally:
        store.close()


def test_recovery_controller_reconciles_corrupt_logs_and_workspace_artifacts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import thekey.recovery as rec_mod

    runs_dir = tmp_path / "runs"
    ws_dir = tmp_path / "workspaces"
    tx_file = tmp_path / "state-transitions.jsonl"
    sm = StateMachine(state_file=tmp_path / "state.json", transitions_file=tx_file)
    sm.reset_to_submitted("RUN-REC-1")
    for st in ("BASELINED", "ANALYZED", "PLAN_PROPOSED", "PLAN_APPROVED", "IMPLEMENTED"):
        sm.apply_transition(st, run_id="RUN-REC-1", role="orchestrator", reason="step")

    monkeypatch.setattr(rec_mod, "RUNS_DIR", runs_dir)
    monkeypatch.setattr(rec_mod, "TRANSITIONS_FILE", tx_file)
    rc = RecoveryController(sm)
    rc.wm.root = ws_dir

    # Create logs (one valid JSON, one unreadable JSON) + a workspace artifact
    logs_dir = runs_dir / "RUN-REC-1" / "logs"
    logs_dir.mkdir(parents=True)
    (logs_dir / "ok.json").write_text('{"status": "OK"}', encoding="utf-8")
    (logs_dir / "corrupt.json").write_text("{corrupt", encoding="utf-8")
    ws_run = ws_dir / "RUN-REC-1"
    ws_run.mkdir(parents=True)
    (ws_run / "repaired.py").write_text("x = 1\n", encoding="utf-8")

    result = rc.reconcile("RUN-REC-1")
    assert result.outcome == "RECOVERED_NO_CHANGE"
    assert result.to_dict()["evidence"]["command_results"]["corrupt.json"] == {"unreadable": True}
    rc.require_blocked(result)  # Does not raise when not ambiguous


def test_actions_path_traversal_syntax_secret_scan_and_missing_workspace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(actions._wm, "root", tmp_path / "workspaces")
    run_id = "RUN-ACT-1"

    # Missing workspace branches
    assert actions.list_declared_files(run_id, {})["status"] == "MISSING_WORKSPACE"
    assert actions.run_build(run_id, {})["status"] == "MISSING_WORKSPACE"
    assert actions.run_unit_tests(run_id, {})["status"] == "MISSING_WORKSPACE"
    assert actions.run_targeted_tests(run_id, {})["status"] == "MISSING_WORKSPACE"
    assert actions.scan_secrets(run_id, {})["status"] == "MISSING_WORKSPACE"

    # Populate workspace and test path traversal rejection + handlers
    ws = actions._wm.create(run_id)
    with pytest.raises(TheKeyError) as trav_exc:
        actions.read_declared_file(run_id, {"target_id": "../../outside.py"})
    assert trav_exc.value.code == "PATH_OUTSIDE_ALLOWED_ROOTS"

    assert actions.read_declared_file(run_id, {"target_id": "missing.py"})["status"] == "NOT_FOUND"
    assert (
        actions.compute_declared_file_hash(run_id, {"target_id": "missing.py"})["status"]
        == "NOT_FOUND"
    )
    assert (
        actions.check_declared_python_syntax(run_id, {"target_id": "missing.py"})["status"]
        == "NOT_FOUND"
    )
    assert (
        actions.replace_exact_text(
            run_id, {"target_id": "missing.py", "expected": "a", "replacement": "b"}
        )["status"]
        == "NOT_FOUND"
    )

    created = actions.create_declared_file(
        run_id, {"target_id": "src/good.py", "content": "def ok() -> int:\n    return 1\n"}
    )
    assert created["status"] == "CREATED"
    assert actions.list_declared_files(run_id, {})["files"] == ["src/good.py"]
    assert actions.read_declared_file(run_id, {"target_id": "src/good.py"})["status"] == "OK"
    assert (
        actions.compute_declared_file_hash(run_id, {"target_id": "src/good.py"})["status"] == "OK"
    )
    assert (
        actions.check_declared_python_syntax(run_id, {"target_id": "src/good.py"})["status"]
        == "SYNTAX_OK"
    )

    actions.create_declared_file(run_id, {"target_id": "src/bad.py", "content": "def broken(:\n"})
    assert (
        actions.check_declared_python_syntax(run_id, {"target_id": "src/bad.py"})["status"]
        == "SYNTAX_ERROR"
    )

    # Dynamic 32-hex digest triggers policy secret regex without embedding any static secret
    (ws / "leak.txt").write_text("digest=" + ("a" * 32) + "\n", encoding="utf-8")
    scan_res = actions.scan_secrets(run_id, {})
    assert scan_res["status"] == "FOUND"
    assert scan_res["findings"]


def test_project_profiler_complex_profiles_ambiguity_and_overrides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import thekey.project_loader as pl_mod

    monkeypatch.setattr(pl_mod, "THEKEY_DIR", tmp_path / "rt-guard")
    monkeypatch.setattr(pl_mod, "REAL_ROOT", tmp_path / "fake-real-root")

    # 1) .NET console project + test csproj
    dotnet_console = tmp_path / "dotnet_console"
    dotnet_console.mkdir()
    (dotnet_console / "Tool.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
        "<OutputType>Exe</OutputType><TargetFramework>net8.0</TargetFramework>"
        "</PropertyGroup></Project>",
        encoding="utf-8",
    )
    (dotnet_console / "Program.cs").write_text("Console.WriteLine(1);\n", encoding="utf-8")
    (dotnet_console / "Tool.Tests.csproj").write_text("<Project></Project>", encoding="utf-8")
    p_console = profile_project(dotnet_console)
    assert p_console.detected_profile == "dotnet-console"
    assert "Tool.Tests.csproj" in p_console.test_configuration["test_projects"]

    # 2) .NET class library
    dotnet_lib = tmp_path / "dotnet_lib"
    dotnet_lib.mkdir()
    (dotnet_lib / "Lib.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
        "<TargetFramework>net8.0</TargetFramework></PropertyGroup></Project>",
        encoding="utf-8",
    )
    assert profile_project(dotnet_lib).detected_profile == "dotnet-library"

    # 3) Node with corrupted package.json
    node_bad = tmp_path / "node_bad"
    node_bad.mkdir()
    (node_bad / "package.json").write_text("{corrupted-json", encoding="utf-8")
    p_node = profile_project(node_bad)
    assert p_node.detected_profile == "node-javascript"
    assert p_node.test_configuration["has_test_script"] is False

    # 4) Python web + desktop ambiguity + explicit profile override + setup.py/setup.cfg packaging
    mixed_py = tmp_path / "mixed_py"
    mixed_py.mkdir()
    (mixed_py / "pyproject.toml").write_text(
        "[project]\nname='m'\n[build-system]\n", encoding="utf-8"
    )
    (mixed_py / "setup.py").write_text("from setuptools import setup\nsetup()\n", encoding="utf-8")
    (mixed_py / "setup.cfg").write_text("[metadata]\nname = m\n", encoding="utf-8")
    (mixed_py / "app.py").write_text("import fastapi\nimport tkinter\n", encoding="utf-8")

    p_ambig = profile_project(mixed_py)
    assert p_ambig.detected_profile in {"python-web", "python-desktop"}
    assert p_ambig.packaging["setup_py"] is True
    assert p_ambig.packaging["setup_cfg"] is True

    p_override = profile_project(mixed_py, explicit_profile="python-cli")
    assert p_override.detected_profile == "python-cli"

    with pytest.raises(UnsupportedProjectProfileError):
        profile_project(mixed_py, explicit_profile="invalid-profile-name")

    # 5) Packaged generic Python (no framework signals) + empty unsupported directory
    generic_py = tmp_path / "generic_py"
    generic_py.mkdir()
    (generic_py / "pyproject.toml").write_text("[project]\nname='g'\n", encoding="utf-8")
    (generic_py / "mod.py").write_text("def f(x):\n    return x + 1\n", encoding="utf-8")
    assert profile_project(generic_py).detected_profile == "generic-python"

    empty_dir = tmp_path / "empty_dir"
    empty_dir.mkdir()
    (empty_dir / "notes.txt").write_text("plain text\n", encoding="utf-8")
    with pytest.raises(UnsupportedProjectProfileError):
        profile_project(empty_dir)

    # Verify review_token malformed dict handling
    assert decisions.verify_review_token({}) is False


def test_policy_engine_malformed_yaml_and_missing_file_edges(tmp_path: Path) -> None:
    with pytest.raises(InvalidPolicyError):
        PolicyEngine(schema_file=tmp_path / "missing-schema.json")

    engine = PolicyEngine()
    with pytest.raises(InvalidPolicyError):
        engine.load_file(tmp_path / "missing-policy.yaml")

    bad_yaml = tmp_path / "bad.yaml"
    bad_yaml.write_text(":::invalid: [\n", encoding="utf-8")
    with pytest.raises(InvalidPolicyError):
        engine.load_file(bad_yaml)

    non_dict = tmp_path / "list.yaml"
    non_dict.write_text("- item1\n- item2\n", encoding="utf-8")
    with pytest.raises(InvalidPolicyError):
        engine.load_file(non_dict)


def test_history_corrupt_run_and_missing_decision_detection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runs_dir = tmp_path / "runs"
    runs_dir.mkdir()
    monkeypatch.setattr(history, "RUNS_DIR", runs_dir)
    monkeypatch.setattr(history, "HISTORY_PATH", runs_dir / "history.jsonl")
    monkeypatch.setattr(history.RunHistory.__init__, "__defaults__", (runs_dir,))

    # Orphan TK-* directory without manifest.json is preserved as CORRUPT
    orphan = runs_dir / "TK-20261210-999999-ORPHAN"
    orphan.mkdir()
    rb = history.history_rebuild()
    assert rb["integrity_status"] == "CORRUPT"
    assert "TK-20261210-999999-ORPHAN" in rb["corrupt"]

    ver = history.history_verify()
    assert ver["integrity_status"] == "CORRUPT"
    assert "TK-20261210-999999-ORPHAN" in ver["corrupt"]


def test_runs_invalid_id_and_missing_lookup(tmp_path: Path) -> None:
    from thekey.runs import RunManager, RunRequest

    req = RunRequest.from_dict({"title": "test-req"})
    assert req.title == "test-req"
    rm = RunManager(runs_dir=tmp_path / "runs")
    with pytest.raises(InvalidArgumentsError):
        rm.get_run("TK-DOES-NOT-EXIST")
    with pytest.raises(InvalidArgumentsError):
        rm.get_run("../escape")


def test_evidence_key_bootstrap_and_unsigned_record_forgery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import thekey.config as cfg_mod
    from thekey.evidence import EvidenceManager, EvidenceRecord, verify_record_signature

    monkeypatch.setattr(cfg_mod, "THEKEY_DIR", tmp_path / ".thekey")
    assert verify_record_signature({"evidence_id": "E1"}) is False

    em = EvidenceManager(tmp_path / "evidence")
    assert em.verify_artifact(tmp_path / "missing.bin", "0" * 64) is False
    rec = EvidenceRecord(
        evidence_id="EVID-BOOT-1",
        kind="command-result",
        producer="RUN_BUILD",
        artifact_path="out.txt",
        artifact_hash="a" * 64,
        summary="ok",
        verified=True,
    )
    em.record(rec)
    assert em.index() == ["EVID-BOOT-1.json"]
    assert em.load_record("EVID-BOOT-1")["verified"] is True


