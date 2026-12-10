"""Entry point for the Windows 10/11 portable THEKEY bundle.

The source package keeps its normal CLI.  This wrapper adds only packaging
commands and the two bounded Python-module invocations used by Judge Mode's
real build and unit-test gates.
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
from pathlib import Path
from typing import Any
from uuid import uuid4

ALLOWED_BOUNDED_MODULES = frozenset({"pytest", "compileall"})


def _configure_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            with contextlib.suppress(OSError, ValueError):
                reconfigure(encoding="utf-8", errors="replace")


def _coerce_exit_code(code: object) -> int:
    if code is None:
        return 0
    if isinstance(code, bool):
        return int(code)
    if isinstance(code, int):
        return code
    if isinstance(code, str) and code:
        print(code, file=sys.stderr)
    return 1


def _run_bounded_module(arguments: list[str]) -> int:
    if len(arguments) < 2 or not arguments[1]:
        print("error: -m requires a module", file=sys.stderr)
        return 2
    module = arguments[1]
    module_args = arguments[2:]
    if module not in ALLOWED_BOUNDED_MODULES:
        print(f"error: bundled module is not allowed: {module}", file=sys.stderr)
        return 2

    # A normal ``python -m`` invocation places the working directory on
    # ``sys.path``.  PyInstaller's bootloader does not, so restore that narrow
    # interpreter behavior for the bundled build/test gates without leaking
    # global ``sys.path`` state across in-process calls.
    working_directory = str(Path.cwd())
    previous_sys_path = list(sys.path)
    try:
        if working_directory not in sys.path:
            sys.path.insert(0, working_directory)
        if module == "pytest":
            import pytest

            try:
                return int(pytest.main(module_args))
            except SystemExit as exc:
                return _coerce_exit_code(exc.code)

        import compileall

        previous_argv = list(sys.argv)
        try:
            sys.argv = ["compileall", *module_args]
            return 0 if compileall.main() else 1
        except SystemExit as exc:
            return _coerce_exit_code(exc.code)
        finally:
            sys.argv = previous_argv
    finally:
        sys.path[:] = previous_sys_path


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def _load_json(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    _require(isinstance(payload, dict), f"expected JSON object in {path}")
    return payload


def _mapping(payload: dict[str, Any], key: str) -> dict[str, Any]:
    value = payload.get(key)
    return value if isinstance(value, dict) else {}


def verify_evidence(evidence_path: Path) -> dict[str, Any]:
    resolved_evidence = Path(evidence_path).expanduser().resolve()
    _require(resolved_evidence.is_file(), f"evidence file missing: {resolved_evidence}")
    evidence = _load_json(resolved_evidence)

    _require(evidence.get("judge_mode") == "THEKEY Build Week Judge Mode", "kind")
    allow = _mapping(evidence, "allow")
    _require(allow.get("status") == "APPLIED", "ALLOW status")
    _require(allow.get("handler_call_count") == 1, "ALLOW handlers")
    deny = _mapping(evidence, "deny")
    _require(deny.get("reason_code") == "ROLE_NOT_ALLOWED", "DENY")
    _require(deny.get("handler_call_count") == 0, "DENY handlers")
    _require(bool(deny.get("workspace_hash_unchanged")), "DENY hash")
    source = _mapping(evidence, "source")
    _require(bool(source.get("hash_unchanged")), "source hash")
    bindings = _mapping(evidence, "receipt_binding")
    _require(
        all(
            bindings.get(name) is True
            for name in ("run_id_match", "transaction_id_match", "plan_sha256_match")
        ),
        "receipt binding",
    )
    _require(evidence.get("production_reuse") is False, "production reuse")
    gates = evidence.get("gates")
    _require(
        isinstance(gates, list)
        and len(gates) == 4
        and all(isinstance(gate, dict) and gate.get("passed") is True for gate in gates),
        "gates",
    )
    _require(evidence.get("release_decision") == "RELEASE_ELIGIBLE", "decision")

    for identity_field in ("run_id", "transaction_id", "plan_sha256"):
        value = evidence.get(identity_field)
        _require(isinstance(value, str) and bool(value.strip()), identity_field)

    raw_run_path = evidence.get("run_path")
    _require(isinstance(raw_run_path, str) and bool(raw_run_path.strip()), "run_path")
    run_path = Path(raw_run_path).expanduser().resolve()

    review = _load_json(run_path / "checkmate-review-receipt.json")
    authorization = _load_json(run_path / "sovereign-authorization-receipt.json")
    decision = _load_json(run_path / "decision.json")
    for receipt in (review, authorization):
        _require(receipt.get("run_id") == evidence.get("run_id"), "persisted run ID")
        _require(
            receipt.get("transaction_id") == evidence.get("transaction_id"),
            "persisted transaction ID",
        )
        _require(receipt.get("plan_sha256") == evidence.get("plan_sha256"), "plan hash")
    _require(authorization.get("production_reuse") is False, "persisted reuse")
    _require(decision.get("decision") == "RELEASE_ELIGIBLE", "persisted decision")
    persisted_gates = decision.get("gates")
    _require(
        isinstance(persisted_gates, list)
        and len(persisted_gates) == 4
        and all(
            isinstance(gate, dict) and gate.get("passed") is True for gate in persisted_gates
        ),
        "persisted gates",
    )
    return evidence


def _latest_evidence(thekey_dir: Path) -> Path:
    candidates = [
        path
        for path in Path(thekey_dir).expanduser().resolve().glob("**/judge-mode-evidence.json")
        if path.is_file()
    ]
    if not candidates:
        raise FileNotFoundError("No Judge Mode evidence found. Run the governed demo first.")
    return max(candidates, key=lambda path: (path.stat().st_mtime_ns, str(path)))


def _print_verified_summary(evidence: dict[str, Any], evidence_path: Path) -> None:
    print("THEKEY - THE KING OF CHECKMATE")
    print("Governed Codex Transactions for Coding Agents")
    print()
    print("ALLOW: APPLIED, handlers=1")
    print("DENY: ROLE_NOT_ALLOWED, handlers=0")
    print("GATES: 4/4 PASS")
    print("DECISION: RELEASE_ELIGIBLE")
    print("SOURCE: unchanged=True")
    print("RECEIPTS: bound=True")
    print("PRODUCTION REUSE: False")
    print(f"RUN ID: {evidence['run_id']}")
    print(f"EVIDENCE: {evidence_path}")


def portable_demo(arguments: list[str] | None = None) -> int:
    extra = list(arguments or [])
    if extra in (["-h"], ["--help"]):
        print("usage: THEKEY-Core portable-demo")
        return 0
    if extra:
        print(f"error: portable-demo takes no arguments (got: {' '.join(extra)})", file=sys.stderr)
        return 2

    from thekey.cli import main as cli_main
    from thekey.config import DEMO_APP_SOURCE, THEKEY_DIR

    output_dir = THEKEY_DIR / "portable" / f"Portable Demo {uuid4().hex}"
    evidence_path = output_dir / "judge-mode-evidence.json"
    captured = io.StringIO()
    try:
        with contextlib.redirect_stdout(captured):
            result = cli_main(
                [
                    "judge-mode",
                    "--source",
                    str(DEMO_APP_SOURCE),
                    "--output",
                    str(evidence_path),
                    "--json",
                ]
            )
    except BaseException:
        buffered = captured.getvalue()
        if buffered:
            print(buffered, file=sys.stderr)
        raise

    if result != 0:
        print(captured.getvalue(), file=sys.stderr)
        return int(result)
    evidence = verify_evidence(evidence_path)
    _print_verified_summary(evidence, evidence_path.resolve())
    return 0


def portable_verify(arguments: list[str]) -> int:
    if arguments in (["-h"], ["--help"]):
        print("usage: THEKEY-Core portable-verify [EVIDENCE_PATH]")
        return 0
    if len(arguments) > 1:
        print(
            "error: portable-verify accepts at most one evidence path "
            "(quote paths containing spaces)",
            file=sys.stderr,
        )
        return 2

    from thekey.config import THEKEY_DIR

    evidence_path = (
        Path(arguments[0]).expanduser() if arguments else _latest_evidence(THEKEY_DIR)
    )
    resolved_path = evidence_path.resolve()
    evidence = verify_evidence(resolved_path)
    print("EVIDENCE VERIFY: VALID")
    _print_verified_summary(evidence, resolved_path)
    return 0


def main(argv: list[str] | None = None) -> int:
    _configure_console()
    arguments = list(sys.argv[1:] if argv is None else argv)
    try:
        if arguments[:1] == ["-m"]:
            return _run_bounded_module(arguments)
        if arguments[:1] == ["portable-demo"]:
            return portable_demo(arguments[1:])
        if arguments[:1] == ["portable-verify"]:
            return portable_verify(arguments[1:])

        from thekey.cli import main as cli_main

        return int(cli_main(arguments))
    except KeyboardInterrupt:
        print("error: operation interrupted", file=sys.stderr)
        return 130
    except SystemExit as exc:
        return _coerce_exit_code(exc.code)
    except Exception as exc:
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
