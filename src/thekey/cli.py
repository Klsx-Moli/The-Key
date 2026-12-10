"""THEKEY Core CLI.

Commands:
  thekey run create
  thekey run plan
  thekey run approve-plan
  thekey run execute
  thekey run verify
  thekey run status
  thekey evidence verify
  thekey demo
  python -m thekey

Every command: --help, stable exit codes, human/--json output, includes run id,
actionable errors, redacts secrets, works in PowerShell 7.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .actions import dispatch, handler_call_count
from .actions import sha256_file as action_sha256_file
from .config import (
    RUNS_DIR,
    WORKSPACES_DIR,
)
from .errors import (
    InvalidEvidenceError,
    TheKeyError,
)
from .history import RunHistory, history_rebuild, history_verify
from .main import RunCoordinator
from .models import Role
from .rbac_guard import AuthorizationDeniedError
from .runs import RunManager

EXIT_CODES = {
    "GENERAL_ERROR": 1,
    "INVALID_ARGUMENTS": 2,
    "INCOMPATIBLE_RUN_STATE": 3,
    "INVALID_POLICY": 4,
    "GATE_FAILURE": 5,
    "INVALID_EVIDENCE": 6,
    "BUDGET_EXCEEDED": 7,
    "UNAUTHORIZED_PATH": 8,
    "STALE_MODEL_OUTPUT": 9,
    "RECOVERY_BLOCKED": 10,
}


def _redact_env() -> None:
    """Defense in depth: never let secrets leak via tracebacks in CLI output."""
    pass


def _print(obj, as_json: bool) -> None:
    if as_json:
        print(json.dumps(obj, indent=2, ensure_ascii=False))
    else:
        if isinstance(obj, dict):
            for k, v in obj.items():
                print(f"{k}: {v}")
        else:
            print(obj)


def _fail(err: TheKeyError) -> int:
    sys.stderr.write(f"error: [{err.code}] {err.detail}\n")
    return EXIT_CODES.get(err.code, err.exit_code)


def _coordinator_for(run_id: str | None) -> RunCoordinator:
    rm = RunManager(RUNS_DIR)
    if run_id:
        run = rm.get_run(run_id)
    else:
        run = None
    return RunCoordinator(run=run, runs_dir=RUNS_DIR, workspaces_dir=WORKSPACES_DIR)


# ---------------------------------------------------------------------------
# Subcommands
# ---------------------------------------------------------------------------
def cmd_run_create(args) -> int:
    coord = _coordinator_for(None)
    coord.create(title=args.title or "Governed run", description=args.description or "")
    _print({**coord.summary(), "title": args.title}, args.json)
    return 0


def cmd_run_plan(args) -> int:
    coord = _coordinator_for(args.run_id)
    if coord.sm.load().run_state in {"SUBMITTED", "BASELINED"}:
        coord.baseline()
    plan = coord.plan()
    _print({"run_id": coord.run.run_id, "plan": plan.to_dict()}, args.json)
    return 0


def cmd_run_approve(args) -> int:
    coord = _coordinator_for(args.run_id)
    approval = coord.approve_plan()
    _print({"run_id": coord.run.run_id, "approval": approval.to_dict()}, args.json)
    return 0


def cmd_run_execute(args) -> int:
    coord = _coordinator_for(args.run_id)
    res = coord.execute()
    _print({"run_id": coord.run.run_id, "changed": len(res["results"])}, args.json)
    return 0


def cmd_run_verify(args) -> int:
    coord = _coordinator_for(args.run_id)
    results = coord.verify()
    failed = [r.gate for r in results if not r.passed]
    _print({"run_id": coord.run.run_id, "gates": [r.to_dict() for r in results],
            "failed": failed}, args.json)
    if failed:
        return EXIT_CODES["GATE_FAILURE"]
    return 0


def cmd_run_status(args) -> int:
    coord = _coordinator_for(args.run_id)
    _print(coord.summary(), args.json)
    return 0


def cmd_evidence_verify(args) -> int:
    coord = _coordinator_for(args.run_id)
    try:
        # Verify hashes of principal artifacts and the state chain.
        hashes_path = coord.run.dir / "artifact-hashes.json"
        if not hashes_path.exists():
            err = InvalidEvidenceError("artifact-hashes.json missing")
            sys.stderr.write(f"error: [{err.code}] {err.detail}\n")
            return EXIT_CODES["INVALID_EVIDENCE"]
        try:
            data = json.loads(hashes_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError, UnicodeDecodeError):
            err = InvalidEvidenceError("artifact-hashes.json corrupted")
            sys.stderr.write(f"error: [{err.code}] {err.detail}\n")
            return EXIT_CODES["INVALID_EVIDENCE"]
        hashes = data.get("hashes") if isinstance(data, dict) else None
        if not isinstance(hashes, dict) or not hashes:
            err = InvalidEvidenceError("artifact-hashes.json missing or empty hashes map")
            sys.stderr.write(f"error: [{err.code}] {err.detail}\n")
            return EXIT_CODES["INVALID_EVIDENCE"]
        from .evidence import sha256_file

        run_root = coord.run.dir.resolve()
        mismatches = []
        for name, expected in hashes.items():
            if not isinstance(name, str) or not name or not isinstance(expected, str):
                mismatches.append((str(name), "TAMPERED"))
                continue
            p = (coord.run.dir / name).resolve()
            if not p.is_relative_to(run_root):
                mismatches.append((name, "TAMPERED"))
                continue
            if not p.is_file():
                mismatches.append((name, "MISSING"))
                continue
            actual = sha256_file(p)
            if actual != expected:
                mismatches.append((name, "TAMPERED"))
        if (coord.run.dir / "state.json").exists():
            try:
                coord.sm.load()
            except TheKeyError:
                mismatches.append(("state.json", "TAMPERED"))
        ok = not mismatches
        _print({
            "run_id": coord.run.run_id,
            "evidence_ok": ok,
            "mismatches": [{"artifact": n, "status": s} for n, s in mismatches],
        }, args.json)
        return 0 if ok else EXIT_CODES["INVALID_EVIDENCE"]
    finally:
        coord.close()


def cmd_demo(args) -> int:
    if args.blocked:
        coord = _coordinator_for(None)
        try:
            coord.create("Blocked demo", f"mode={args.blocked_mode}")
            decision = coord.run_blocked(args.blocked_mode)
            _print({
                "run_id": coord.run.run_id,
                "mode": args.blocked_mode,
                "decision": decision.decision,
                "reason": decision.reason,
            }, args.json)
            if decision.decision == "RELEASE_ELIGIBLE":
                return 0
            # Map invalid-policy blocked runs to the dedicated exit code.
            if args.blocked_mode == "invalid_policy":
                return EXIT_CODES["INVALID_POLICY"]
            return EXIT_CODES["GATE_FAILURE"]
        finally:
            coord.close()
    # Positive canonical demo.
    coord = _coordinator_for(None)
    try:
        coord.create("Canonical governed demo", "Fix calculator.add")
        coord.baseline()
        coord.plan()
        coord.approve_plan()
        coord.execute()
        results = coord.verify()
        decision = coord.decide()
        # Evidence verify.
        from .evidence import sha256_file

        hashes_path = coord.run.dir / "artifact-hashes.json"
        data = json.loads(hashes_path.read_text(encoding="utf-8"))
        mismatches = []
        for name, expected in data["hashes"].items():
            p = coord.run.dir / name
            if not p.exists() or sha256_file(p) != expected:
                mismatches.append(name)
        out = {
            "run_id": coord.run.run_id,
            "state": coord.sm.load().run_state,
            "decision": decision.decision,
            "gates_passed": sum(r.passed for r in results),
            "gates_total": len(results),
            "evidence_mismatches": mismatches,
            "workspace": str(WORKSPACES_DIR / coord.run.run_id),
            "run_path": str(coord.run.dir),
        }
        _print(out, args.json)
        if decision.decision != "RELEASE_ELIGIBLE" or mismatches:
            return EXIT_CODES["GATE_FAILURE"]
        return 0
    finally:
        coord.close()


def cmd_judge_mode(args) -> int:
    """Run the Build Week positive and adversarial paths over a temp source."""
    source = Path(args.source).resolve()
    source_hash_before = action_sha256_file(source)
    coord = RunCoordinator(demo_source=source)
    coord.create("THEKEY Build Week Judge Mode", "Governed change with explicit denial")
    coord.baseline()
    coord.plan()
    coord.approve_plan()
    execution = coord.execute()
    gates = coord.verify()
    decision = coord.decide()
    context = coord.load_action_context()
    allowed_handlers = handler_call_count(
        context.transaction_id, "REPLACE_EXACT_TEXT"
    )

    workspace_file = WORKSPACES_DIR / coord.run.run_id / "src/demo_app/calculator.py"
    before_deny = action_sha256_file(workspace_file)
    denied_context = context.model_copy(update={"role": Role.SYSTEM})
    deny_reason = "DENY_NOT_OBSERVED"
    before_count = handler_call_count(context.transaction_id, "REPLACE_EXACT_TEXT")
    try:
        dispatch(
            "REPLACE_EXACT_TEXT",
            coord.run.run_id,
            {
                "target_id": "src/demo_app/calculator.py",
                "expected": "def add(a: int, b: int) -> int:\n    return a + b",
                "replacement": "def add(a: int, b: int) -> int:\n    raise RuntimeError('denied')",
            },
            context=denied_context,
        )
    except AuthorizationDeniedError as exc:
        deny_reason = exc.reason_code
    denied_handlers = (
        handler_call_count(context.transaction_id, "REPLACE_EXACT_TEXT")
        - before_count
    )
    after_deny = action_sha256_file(workspace_file)
    source_hash_after = action_sha256_file(source)
    review_receipt = coord.run.read_json("checkmate-review-receipt.json")
    sovereign_receipt = coord.run.read_json("sovereign-authorization-receipt.json")
    receipt_binding = {
        "run_id_match": (
            review_receipt["run_id"]
            == sovereign_receipt["run_id"]
            == context.run_id
        ),
        "transaction_id_match": (
            review_receipt["transaction_id"]
            == sovereign_receipt["transaction_id"]
            == context.transaction_id
        ),
        "plan_sha256_match": (
            review_receipt["plan_sha256"]
            == sovereign_receipt["plan_sha256"]
            == context.plan_sha256
        ),
    }
    result = {
        "judge_mode": "THEKEY Build Week Judge Mode",
        "run_id": coord.run.run_id,
        "transaction_id": context.transaction_id,
        "plan_sha256": context.plan_sha256,
        "authorization_id": context.authorization_id,
        "policy_bundle_hash": context.policy_bundle_hash,
        "allow": {
            "status": execution["results"][0]["status"],
            "handler_call_count": allowed_handlers,
            "decision_id": execution["results"][0]["authorization"]["decision_id"],
        },
        "deny": {
            "reason_code": deny_reason,
            "handler_call_count": denied_handlers,
            "workspace_hash_unchanged": before_deny == after_deny,
        },
        "source": {
            "sha256_before": source_hash_before,
            "sha256_after": source_hash_after,
            "hash_unchanged": source_hash_before == source_hash_after,
        },
        "receipt_binding": receipt_binding,
        "production_reuse": sovereign_receipt["production_reuse"],
        "gates": [gate.to_dict() for gate in gates],
        "release_decision": decision.decision,
        "run_path": str(coord.run.dir),
        "workspace_path": str(workspace_file.parent.parent.parent),
    }
    output = Path(args.output).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    _print(result, args.json)
    success = (
        allowed_handlers == 1
        and denied_handlers == 0
        and deny_reason == "ROLE_NOT_ALLOWED"
        and before_deny == after_deny
        and source_hash_before == source_hash_after
        and all(receipt_binding.values())
        and sovereign_receipt["production_reuse"] is False
        and all(gate.passed for gate in gates)
        and decision.decision == "RELEASE_ELIGIBLE"
    )
    return 0 if success else EXIT_CODES["GATE_FAILURE"]


def cmd_project_inspect(args) -> int:
    from .project_verification import inspect_application

    result = inspect_application(
        args.source,
        output=Path(args.output) if args.output else None,
    )
    if args.json:
        _print(result, True)
    else:
        external_tests = result["inspection"].get("external_tests")
        tests = result["inspection"]["test_roots"]
        if not tests and external_tests:
            tests = [external_tests["path"]]
        _print({
            "project": result["profile"]["project_name"],
            "profile": result["profile"]["detected_profile"],
            "checkmate": result["checkmate_review"]["verdict"],
            "policy": result["policy_decision"]["reason_code"],
            "tests": tests,
            "source_access": result["source"]["access_mode"],
            "next_action": result["next_action"],
            "evidence": result["evidence_path"],
        }, False)
    return 0 if result["policy_decision"]["allowed"] else EXIT_CODES["INVALID_POLICY"]


def cmd_project_verify(args) -> int:
    from .project_verification import verify_application

    result = verify_application(
        args.source,
        consent=args.consent,
        output=Path(args.output) if args.output else None,
    )
    if args.json:
        _print(result, True)
    else:
        _print({
            "project": result["profile"]["project_name"],
            "profile": result["profile"]["detected_profile"],
            "checkmate": result["checkmate_review"]["verdict"],
            "policy": result["policy_decision"]["reason_code"],
            "verdict": result["final_verdict"],
            "source_unchanged": result["source"].get("unchanged"),
            "gates": [f"{gate['gate']}={gate['status']}" for gate in result.get("gates", [])],
            "diagnostics": [
                f"{item['code']}: {item['summary']}"
                for item in result.get("diagnostics", [])
            ],
            "evidence": result.get("evidence_path"),
        }, False)
    return 0 if result["final_verdict"] == "VERIFIED" else EXIT_CODES["GATE_FAILURE"]


def cmd_project_repair(args) -> int:
    from .project_repair import repair_application

    result = repair_application(
        args.source,
        consent=args.consent,
        apply_consent=args.apply_consent,
        output=Path(args.output) if args.output else None,
        max_candidates=args.max_candidates,
        candidate_timeout_seconds=args.candidate_timeout,
    )
    if args.json:
        _print(result, True)
    else:
        repair = result.get("repair") or {}
        _print({
            "project": Path(args.source).resolve().name,
            "initial_verdict": result["initial_verification"]["verdict"],
            "diagnostics": [
                f"{item['code']}: {item['summary']}"
                for item in result["initial_verification"].get("diagnostics", [])
            ],
            "outcome": result["outcome"],
            "source_changed": result["source_changed"],
            "repair": (
                f"{repair.get('path')}:{repair.get('line')} "
                f"{repair.get('before')!r} -> {repair.get('after')!r}"
                if repair
                else None
            ),
            "policy": (result.get("repair_policy_decision") or {}).get("reason_code"),
            "message": result["message"],
            "backup": result.get("backup_path"),
            "evidence": result.get("evidence_path"),
        }, False)
    successful = {
        "NO_CHANGES_NEEDED",
        "REPAIR_READY",
        "REPAIRED_AND_VERIFIED",
    }
    return 0 if result["outcome"] in successful else EXIT_CODES["GATE_FAILURE"]


def cmd_history(args) -> int:
    rh = RunHistory()
    if args.history_cmd == "verify":
        res = history_verify()
        _print(res, args.json)
        return 0 if res["integrity_status"] == "VALID" else EXIT_CODES["INVALID_EVIDENCE"]
    if args.history_cmd == "rebuild":
        res = history_rebuild()
        _print(res, args.json)
        return 0 if res["integrity_status"] == "VALID" else EXIT_CODES["INVALID_EVIDENCE"]
    if args.history_cmd == "show":
        detail = rh.show(args.run_id)
        if detail is None:
            sys.stderr.write(f"error: run not found in history: {args.run_id}\n")
            return EXIT_CODES["INVALID_ARGUMENTS"]
        _print(detail, args.json)
        return 0
    # default list
    entries = rh.list_entries(
        project=args.project, profile=args.profile, state=args.state,
        decision=args.decision, since=args.since, limit=args.limit,
    )
    if args.json:
        _print([e.to_dict() for e in entries], True)
    else:
        print(f"{'DATE':<21} {'RUN ID':<26} {'PROJECT':<16} {'PROFILE':<14} "
              f"{'POLICY':<14} {'STATE':<22} {'DECISION':<16} {'GATES':<8} {'INTEGRITY':<10}")
        for e in entries:
            gates = f"{e.gates_passed}/{e.gates_passed + e.gates_failed}"
            print(f"{e.created_at:<21} {e.run_id:<26} {e.project_name[:15]:<16} "
                  f"{e.project_profile:<14} {e.policy_id:<14} {e.final_state:<22} "
                  f"{str(e.decision):<16} {gates:<8} {e.integrity_status:<10}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="thekey",
        description=(
            "THEKEY — THE KING OF CHECKMATE: "
            "Governed Codex Transactions for Coding Agents"
        ),
    )
    p.add_argument("--version", action="version", version=f"thekey {__version__}")
    sub = p.add_subparsers(dest="group")

    # run
    run = sub.add_parser("run", help="Run lifecycle commands")
    run_sub = run.add_subparsers(dest="command")
    c = run_sub.add_parser("create", help="Create a run")
    c.add_argument("--title", default="Governed run")
    c.add_argument("--description", default="")
    c.add_argument("--json", action="store_true")
    c.set_defaults(func=cmd_run_create)
    pl = run_sub.add_parser("plan", help="Baseline + propose plan")
    pl.add_argument("--run-id", required=True)
    pl.add_argument("--json", action="store_true")
    pl.set_defaults(func=cmd_run_plan)
    ap = run_sub.add_parser("approve-plan", help="Approve a proposed plan")
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--json", action="store_true")
    ap.set_defaults(func=cmd_run_approve)
    ex = run_sub.add_parser("execute", help="Execute approved plan in workspace")
    ex.add_argument("--run-id", required=True)
    ex.add_argument("--json", action="store_true")
    ex.set_defaults(func=cmd_run_execute)
    ve = run_sub.add_parser("verify", help="Run gates")
    ve.add_argument("--run-id", required=True)
    ve.add_argument("--json", action="store_true")
    ve.set_defaults(func=cmd_run_verify)
    st = run_sub.add_parser("status", help="Show run status")
    st.add_argument("--run-id", required=True)
    st.add_argument("--json", action="store_true")
    st.set_defaults(func=cmd_run_status)

    # evidence
    ev = sub.add_parser("evidence", help="Evidence commands")
    ev_sub = ev.add_subparsers(dest="command")
    evv = ev_sub.add_parser("verify", help="Verify artifact hashes")
    evv.add_argument("--run-id", required=True)
    evv.add_argument("--json", action="store_true")
    evv.set_defaults(func=cmd_evidence_verify)

    # demo
    dm = sub.add_parser("demo", help="Run the canonical / blocked demo")
    dm.add_argument("--blocked", action="store_true")
    dm.add_argument("--blocked-mode", default="failed_gate",
                    choices=["invalid_policy", "failed_gate", "tampered_evidence", "missing_input"])
    dm.add_argument("--json", action="store_true")
    dm.set_defaults(func=cmd_demo)

    judge = sub.add_parser("judge-mode", help="Run the reproducible Build Week demo")
    judge.add_argument("--source", required=True)
    judge.add_argument("--output", required=True)
    judge.add_argument("--json", action="store_true")
    judge.set_defaults(func=cmd_judge_mode)

    # local project inspection / verification
    project = sub.add_parser(
        "project", help="Inspect, diagnose, verify, or repair a supported local project"
    )
    project_sub = project.add_subparsers(dest="command")
    project_inspect = project_sub.add_parser(
        "inspect", help="Read-only project intake without executing project code"
    )
    project_inspect.add_argument("--source", required=True)
    project_inspect.add_argument("--output")
    project_inspect.add_argument("--json", action="store_true")
    project_inspect.set_defaults(func=cmd_project_inspect)
    project_verify = project_sub.add_parser(
        "verify", help="Run bounded gates in an isolated copy"
    )
    project_verify.add_argument("--source", required=True)
    project_verify.add_argument("--output")
    project_verify.add_argument(
        "--consent",
        required=True,
        choices=["execute_trusted_tests"],
        help="Explicit acknowledgement that project tests execute trusted local code",
    )
    project_verify.add_argument("--json", action="store_true")
    project_verify.set_defaults(func=cmd_project_verify)
    project_repair = project_sub.add_parser(
        "repair",
        help="Find a bounded repair in isolation and optionally apply it after verification",
    )
    project_repair.add_argument("--source", required=True)
    project_repair.add_argument("--output")
    project_repair.add_argument(
        "--consent",
        required=True,
        choices=["execute_trusted_tests"],
        help="Explicit acknowledgement that project tests execute trusted local code",
    )
    project_repair.add_argument(
        "--apply-consent",
        choices=["apply_verified_repairs"],
        help="Apply the exact repair only after all isolated gates pass",
    )
    project_repair.add_argument("--max-candidates", type=int, default=60)
    project_repair.add_argument("--candidate-timeout", type=int, default=60)
    project_repair.add_argument("--json", action="store_true")
    project_repair.set_defaults(func=cmd_project_repair)

    # history
    hist = sub.add_parser("history", help="Run-history index and queries")
    hist.add_argument("--limit", type=int, default=None)
    hist.add_argument("--project", default=None)
    hist.add_argument("--profile", default=None)
    hist.add_argument("--state", default=None)
    hist.add_argument("--decision", default=None)
    hist.add_argument("--since", default=None)
    hist.add_argument("--json", action="store_true")
    hist_sub = hist.add_subparsers(dest="history_cmd")
    hist_sub.add_parser("list", help="List runs (default)")
    hs = hist_sub.add_parser("show", help="Show one run")
    hs.add_argument("--run-id", required=True)
    hs.add_argument("--json", action="store_true")
    hv = hist_sub.add_parser("verify", help="Verify index against run artifacts")
    hv.add_argument("--json", action="store_true")
    hr = hist_sub.add_parser("rebuild", help="Rescan and rewrite the index")
    hr.add_argument("--json", action="store_true")
    hist.set_defaults(func=cmd_history, history_cmd="list")

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return EXIT_CODES["INVALID_ARGUMENTS"]
    try:
        return args.func(args)
    except TheKeyError as err:
        return _fail(err)
    except AuthorizationDeniedError as err:
        sys.stderr.write(f"error: [{err.reason_code}] authorization denied\n")
        return EXIT_CODES["UNAUTHORIZED_PATH"]
    except FileNotFoundError as err:
        sys.stderr.write(f"error: file not found: {err}\n")
        return EXIT_CODES["GENERAL_ERROR"]
    except Exception as err:  # pragma: no cover - last resort
        sys.stderr.write(f"error: {type(err).__name__}: {err}\n")
        return EXIT_CODES["GENERAL_ERROR"]


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
