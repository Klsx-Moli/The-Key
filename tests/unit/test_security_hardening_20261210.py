"""Security hardening & adversarial regression suite (2026-12-10).

Covers:
  1. Subprocess environment sanitization (Windows + Linux safe preservation).
  2. Expanded secret redaction in diagnostics, action outputs, and secret scans.
  3. Workspace containment, symlink refusal, and pytest argument-injection guards.
  4. Constant-time review-token comparison and decision forgery rejection.
  5. Strict fail-closed RBAC guard and backend-spoofing prevention.
  6. Safe YAML operator-turn parsing (no anchors/aliases/tags/duplicate keys).
  7. ProjectLoader symlink root refusal, protected-root guard, and safe git calls.
  8. ProjectVerification TOCTOU/symlink copy guards and .NET obj link refusal.
  9. ProjectRepair symlink-escape defense, atomic replace, and verified rollback.

All synthetic credential tokens in this module are assembled dynamically at
runtime so static secret scanners never flag test source files.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from thekey import (
    actions,
    decisions,
    project_loader,
    project_repair,
    project_verification,
    rbac_guard,
)
from thekey.decisions import DecisionEngine, derive_review_token, verify_review_token
from thekey.errors import (
    InvalidArgumentsError,
    InvalidModelOutputError,
    TheKeyError,
)
from thekey.gates import GateResult
from thekey.models import (
    ActionContext,
    ActionReviewVerdict,
    AuthorizationDecision,
    CheckmateReviewReceipt,
    Role,
    SovereignAuthorizationReceipt,
)
from thekey.output_validator import parse_operator_turn
from thekey.policies import Policy
from thekey.rbac_guard import AuthorizationDeniedError, enforce_action_context
from thekey.workspaces import WorkspaceManager

# ---------------------------------------------------------------------------
# Dynamic synthetic credential builders (zero static secret literals on disk)
# ---------------------------------------------------------------------------


def _fake_openai_key() -> str:
    return "".join(["s", "k", "-", "proj", "-", "A1b2" * 7])


def _fake_anthropic_key() -> str:
    return "".join(["s", "k", "-", "ant", "-", "api03", "-", "Z9y8" * 6])


def _fake_ghp_token() -> str:
    return "".join(["gh", "p_", "a1B2" * 9])


def _fake_github_pat() -> str:
    return "".join(["github", "_pat_", "11AB_" + ("cd12" * 9)])


def _fake_aws_key() -> str:
    return "".join(["AK", "IA", "IOSFODNN7" + "EXAM" + "PLE"])


def _b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _fake_jwt() -> str:
    hdr = _b64u(b'{"alg":"HS256","typ":"JWT"}')
    body = _b64u(b'{"sub":"1234567890","role":"admin"}')
    sig = _b64u(b"synthetic-hmac-sig-bytes-0123")
    return f"{hdr}.{body}.{sig}"


def _fake_pem_block() -> str:
    begin = "-----BEGIN " + "RSA PRIVATE KEY-----"
    end = "-----END " + "RSA PRIVATE KEY-----"
    payload = "MIIE" + ("0123456789abcdef" * 3)
    return f"{begin}\n{payload}\n{end}"


def _fake_basic_auth_url() -> str:
    user = "deploy_admin"
    secret = "".join(["Sup3r", "S3cr3t", "Pass99"])
    return f"https://{user}:{secret}@artifacts.internal.example/repo.git"


# ---------------------------------------------------------------------------
# 1. Subprocess environment filtering (cross-platform safe)
# ---------------------------------------------------------------------------


def test_sanitize_subprocess_env_strips_credentials_and_preserves_platform_vars() -> None:
    sanitize_subprocess_env = getattr(actions, "sanitize_subprocess_env", None)
    assert callable(sanitize_subprocess_env), "sanitize_subprocess_env missing"
    jwt = _fake_jwt()
    proxy_pw = "".join(["hunt", "er2"])
    raw_env = {
        # Sensitive explicit & pattern-matched credentials -> MUST BE STRIPPED
        "GITHUB_TOKEN": _fake_ghp_token(),
        "GH_TOKEN": _fake_ghp_token(),
        "OPENAI_API_KEY": _fake_openai_key(),
        "ANTHROPIC_API_KEY": _fake_anthropic_key(),
        ("AWS_" + "SECRET_ACCESS_KEY"): "val-aws-1",
        ("AWS_" + "SESSION_TOKEN"): "val-aws-2",
        ("AZURE_" + "CLIENT_SECRET"): "val-az-1",
        ("AZURE_" + "TENANT_SECRET"): "val-az-2",
        "NPM_TOKEN": "val-npm-1",
        "PYPI_TOKEN": "val-pypi-1",
        ("CUSTOM_SERVICE_" + "API_KEY"): "val-api-1",
        ("DB_" + "PASSWORD"): "val-db-1",
        ("SIGNING_" + "PRIVATE_KEY"): "val-pk-1",
        ("APP_" + "CLIENT_SECRET"): "val-cs-1",
        ("USER_" + "ACCESS_TOKEN"): jwt,
        "GIT_ASKPASS": "/tmp/askpass.sh",
        "SSH_AUTH_SOCK": "/tmp/ssh-agent.sock",
        # Dangerous runtime injection variables -> MUST BE STRIPPED
        "LD_PRELOAD": "/tmp/evil.so",
        "DYLD_INSERT_LIBRARIES": "/tmp/evil.dylib",
        "PYTHONSTARTUP": "/tmp/startup.py",
        "NODE_OPTIONS": "--require /tmp/evil.js",
        # Proxy with embedded credentials -> MUST BE STRIPPED
        "HTTPS_PROXY": _fake_basic_auth_url(),
        "http_proxy": f"http://bob:{proxy_pw}@proxy.local:3128",
        # Credential-free proxy -> MUST BE PRESERVED
        "NO_PROXY": "localhost,127.0.0.1",
        "ALL_PROXY": "http://proxy.internal:8080",
        # Windows & Linux platform / toolchain variables -> MUST BE PRESERVED
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "PATHEXT": ".COM;.EXE;.BAT;.CMD",
        "SYSTEMROOT": r"C:\Windows",
        "WINDIR": r"C:\Windows",
        "COMSPEC": r"C:\Windows\System32\cmd.exe",
        "TEMP": "/tmp",
        "TMP": "/tmp",
        "TMPDIR": "/tmp",
        "USERPROFILE": r"C:\Users\runneradmin",
        "HOME": "/home/runner",
        "LOCALAPPDATA": r"C:\Users\runneradmin\AppData\Local",
        "APPDATA": r"C:\Users\runneradmin\AppData\Roaming",
        "PYTHONPATH": "/work/src",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONIOENCODING": "utf-8",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "THEKEY_ROOT": "/opt/thekey",
        "LAUNCH_SMOKE_TEST": "1",
        "DOTNET_CLI_TELEMETRY_OPTOUT": "1",
        "DOTNET_NOLOGO": "1",
    }

    cleaned = sanitize_subprocess_env(
        base_env=raw_env,
        extra_env={"PYTHONHASHSEED": "0", "BAD\x00KEY": "ignored"},
    )

    stripped_keys = {
        "GITHUB_TOKEN",
        "GH_TOKEN",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_SESSION_TOKEN",
        "AZURE_CLIENT_SECRET",
        "AZURE_TENANT_SECRET",
        "NPM_TOKEN",
        "PYPI_TOKEN",
        "CUSTOM_SERVICE_API_KEY",
        "DB_PASSWORD",
        "SIGNING_PRIVATE_KEY",
        "APP_CLIENT_SECRET",
        "USER_ACCESS_TOKEN",
        "GIT_ASKPASS",
        "SSH_AUTH_SOCK",
        "LD_PRELOAD",
        "DYLD_INSERT_LIBRARIES",
        "PYTHONSTARTUP",
        "NODE_OPTIONS",
        "HTTPS_PROXY",
        "http_proxy",
        "BAD\x00KEY",
    }
    for key in stripped_keys:
        assert key not in cleaned, f"{key} should have been stripped"

    preserved_keys = {
        "NO_PROXY",
        "ALL_PROXY",
        "PATH",
        "PATHEXT",
        "SYSTEMROOT",
        "WINDIR",
        "COMSPEC",
        "TEMP",
        "TMP",
        "TMPDIR",
        "USERPROFILE",
        "HOME",
        "LOCALAPPDATA",
        "APPDATA",
        "PYTHONPATH",
        "PYTHONDONTWRITEBYTECODE",
        "PYTHONIOENCODING",
        "LANG",
        "LC_ALL",
        "THEKEY_ROOT",
        "LAUNCH_SMOKE_TEST",
        "DOTNET_CLI_TELEMETRY_OPTOUT",
        "DOTNET_NOLOGO",
        "PYTHONHASHSEED",
    }
    for key in preserved_keys:
        assert key in cleaned, f"{key} must be preserved for cross-platform compatibility"


def test_subprocesses_do_not_inherit_ambient_secrets(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", _fake_ghp_token())
    monkeypatch.setenv("OPENAI_API_KEY", _fake_openai_key())
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "top-secret-aws")
    monkeypatch.setenv("MY_CUSTOM_PASSWORD", "top-secret-db-pass")
    monkeypatch.setenv("SSH_AUTH_SOCK", "/tmp/secret-agent.sock")
    monkeypatch.setenv("GIT_ASKPASS", "/tmp/askpass")
    monkeypatch.setenv("LD_PRELOAD", "/tmp/nonexistent-preload.so")
    monkeypatch.setenv("THEKEY_SAFE_MARKER", "kept-123")

    wm_root = tmp_path / "workspaces"
    monkeypatch.setattr(actions, "_wm", WorkspaceManager(wm_root))
    ws = wm_root / "run-env-1"
    ws.mkdir(parents=True)
    test_file = ws / "test_env_check.py"
    test_file.write_text(
        "import os\n"
        "def test_env_isolated():\n"
        "    for forbidden in (\n"
        "        'GITHUB_TOKEN', 'OPENAI_API_KEY', 'AWS_SECRET_ACCESS_KEY',\n"
        "        'MY_CUSTOM_PASSWORD', 'SSH_AUTH_SOCK', 'GIT_ASKPASS', 'LD_PRELOAD',\n"
        "    ):\n"
        "        assert forbidden not in os.environ, forbidden\n"
        "    assert os.environ.get('THEKEY_SAFE_MARKER') == 'kept-123'\n"
        "    assert 'PATH' in os.environ\n",
        encoding="utf-8",
    )

    outcome = actions.run_targeted_tests(
        "run-env-1", {"node": "test_env_check.py::test_env_isolated"}
    )
    assert outcome["status"] == "OK", outcome

    bounded = project_verification._run_bounded_python(
        ["-m", "pytest", "-q", "test_env_check.py"], ws
    )
    assert bounded["returncode"] == 0, bounded["output_excerpt"]


# ---------------------------------------------------------------------------
# 2. Expanded secret redaction across diagnostics, actions, and scans
# ---------------------------------------------------------------------------


def test_redact_sensitive_text_covers_all_required_secret_classes(tmp_path: Path) -> None:
    openai_key = _fake_openai_key()
    anthropic_key = _fake_anthropic_key()
    ghp = _fake_ghp_token()
    gh_pat = _fake_github_pat()
    aws_key = _fake_aws_key()
    jwt = _fake_jwt()
    pem = _fake_pem_block()
    auth_url = _fake_basic_auth_url()

    json_blob = json.dumps({
        "".join(["session", "Token"]): "sess-998877665544",
        "".join(["access", "Token"]): "acc-112233445566",
    })
    raw = "\n".join([
        f"Authorization: Bearer {jwt}",
        "Authorization: Bearer " + ("plainBearerVal" + "987654"),
        f"url={auth_url}",
        f"gh={ghp} pat={gh_pat}",
        f"openai={openai_key} anthropic={anthropic_key}",
        f"aws={aws_key}",
        json_blob,
        "api_key=super_secret_api_val_999 password=plain_pass_val_123 secret: top_secret_789",
        pem,
        f"path={tmp_path / 'sub' / 'file.py'}",
    ])

    redacted = project_verification._redact_process_output(raw, tmp_path)

    for leaked in (
        openai_key,
        anthropic_key,
        ghp,
        gh_pat,
        aws_key,
        jwt,
        "plainBearerVal" + "987654",
        "Sup3r" + "S3cr3t" + "Pass99",
        "sess-998877665544",
        "acc-112233445566",
        "super_secret_api_val_999",
        "plain_pass_val_123",
        "top_secret_789",
        "MIIE" + ("0123456789abcdef" * 3),
        str(tmp_path),
    ):
        assert leaked not in redacted, f"Secret material leaked: {leaked}"

    assert "Bearer <redacted>" in redacted
    assert "https://<redacted>:<redacted>@artifacts.internal.example/repo.git" in redacted
    assert "<redacted-jwt>" in redacted
    assert "<redacted-github-token>" in redacted
    assert "<redacted-openai-key>" in redacted
    assert "<redacted-aws-key>" in redacted
    assert "<redacted-private-key>" in redacted
    assert "password=<redacted>" in redacted
    assert "<isolated-workspace>" in redacted


def test_actions_redact_test_output_and_mask_secret_scan(tmp_path: Path, monkeypatch) -> None:
    wm_root = tmp_path / "workspaces"
    monkeypatch.setattr(actions, "_wm", WorkspaceManager(wm_root))
    ws = wm_root / "run-sec-scan"
    ws.mkdir(parents=True)
    jwt = _fake_jwt()
    ghp = _fake_ghp_token()

    leaky_test = ws / "test_leak.py"
    leaky_test.write_text(
        "def test_fail_with_secret():\n"
        f"    raise RuntimeError('Auth failed: {jwt} and {ghp}')\n",
        encoding="utf-8",
    )
    outcome = actions.run_targeted_tests(
        "run-sec-scan", {"node": "test_leak.py::test_fail_with_secret"}
    )
    assert outcome["status"] == "FAILED"
    assert jwt not in outcome["stdout"]
    assert ghp not in outcome["stdout"]
    assert "<redacted-jwt>" in outcome["stdout"]
    assert "<redacted-github-token>" in outcome["stdout"]

    scan_outcome = actions.scan_secrets("run-sec-scan", {})
    assert scan_outcome["status"] == "FOUND"
    assert len(scan_outcome["findings"]) >= 2
    serialized = str(scan_outcome["findings"])
    assert jwt not in serialized
    assert ghp not in serialized


# ---------------------------------------------------------------------------
# 3. Actions workspace containment, symlink refusal & pytest arg injection
# ---------------------------------------------------------------------------


def test_actions_block_symlinks_traversal_and_pytest_flag_injection(
    tmp_path: Path, monkeypatch
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    outside_secret = outside / "victim.txt"
    outside_secret.write_text("UNTOUCHED_HOST_DATA", encoding="utf-8")
    outside_test = outside / "test_outside.py"
    outside_test.write_text("def test_ext(): assert True\n", encoding="utf-8")

    wm_root = tmp_path / "workspaces"
    monkeypatch.setattr(actions, "_wm", WorkspaceManager(wm_root))
    ws = wm_root / "run-contain"
    ws.mkdir(parents=True)
    (ws / "legit.txt").write_text("hello", encoding="utf-8")
    (ws / "link_file.txt").symlink_to(outside_secret)
    (ws / "link_dir").symlink_to(outside)
    (ws / "test_link.py").symlink_to(outside_test)

    # Path traversal & absolute path rejected
    with pytest.raises(TheKeyError) as exc_info:
        actions.read_declared_file("run-contain", {"target_id": "../outside/victim.txt"})
    assert exc_info.value.code == "PATH_OUTSIDE_ALLOWED_ROOTS"

    with pytest.raises(TheKeyError) as exc_info:
        actions.read_declared_file("run-contain", {"target_id": str(outside_secret)})
    assert exc_info.value.code == "PATH_OUTSIDE_ALLOWED_ROOTS"

    # Symlink file & symlink parent directory rejected on read and write
    with pytest.raises(TheKeyError) as exc_info:
        actions.read_declared_file("run-contain", {"target_id": "link_file.txt"})
    assert exc_info.value.code == "UNSAFE_REPARSE_POINT"

    with pytest.raises(TheKeyError) as exc_info:
        actions.read_declared_file("run-contain", {"target_id": "link_dir/victim.txt"})
    assert exc_info.value.code == "UNSAFE_REPARSE_POINT"

    with pytest.raises(TheKeyError) as exc_info:
        actions.replace_exact_text(
            "run-contain",
            {
                "target_id": "link_file.txt",
                "expected": "UNTOUCHED_HOST_DATA",
                "replacement": "PWNED",
            },
        )
    assert exc_info.value.code == "UNSAFE_REPARSE_POINT"
    assert outside_secret.read_text(encoding="utf-8") == "UNTOUCHED_HOST_DATA"

    # list_declared_files ignores symlinks escaping workspace
    listed = actions.list_declared_files("run-contain", {})
    assert listed["files"] == ["legit.txt"]

    # run_targeted_tests blocks pytest option injection and symlinked/escaping test files
    for malicious_node in (
        "-o",
        "--rootdir=/tmp",
        "--import-mode=importlib",
        "-c=/tmp/evil.ini",
        "../outside/test_outside.py::test_ext",
        "test_link.py::test_ext",
    ):
        with pytest.raises(TheKeyError):
            actions.run_targeted_tests("run-contain", {"node": malicious_node})


# ---------------------------------------------------------------------------
# 4. Decisions: constant-time compare_digest & privilege-escalation defense
# ---------------------------------------------------------------------------


def test_verify_review_token_uses_compare_digest_and_blocks_decision_forgery(
    tmp_path: Path, monkeypatch
) -> None:
    policy = Policy(
        policy_id="test-pol",
        policy_version="1.0",
        description="test policy",
        max_files_changed=5,
        max_lines_changed=100,
        max_new_dependencies=0,
        required_gates=["UNIT_TESTS_PASSED", "SECRET_SCAN_PASSED"],
        required_evidence=["summary.json"],
        secret_scan_scope={"patterns": []},
        excluded_directories=[],
    )
    ev_dir = tmp_path / "evidence"
    ev_dir.mkdir()
    (ev_dir / "summary.json").write_text("{}", encoding="utf-8")
    engine = DecisionEngine(policy, ev_dir)

    # Create a BLOCKED decision where 1 of 2 mandatory gates failed
    blocked = engine.decide(
        run_id="run-001",
        gates=[
            GateResult(gate="UNIT_TESTS_PASSED", passed=True, status="PASSED", detail="ok"),
            GateResult(gate="SECRET_SCAN_PASSED", passed=False, status="FAILED", detail="leak"),
        ],
        approved_plan_hash="abc123",
    ).to_dict()
    assert blocked["decision"] == "BLOCKED"

    calls: list[tuple[bytes, bytes]] = []
    real_compare = hmac.compare_digest

    def spy_compare(a, b):
        calls.append((a, b))
        return real_compare(a, b)

    monkeypatch.setattr(decisions.hmac, "compare_digest", spy_compare)
    assert verify_review_token(blocked) is True
    assert len(calls) == 1

    # Attack 1: Flip "decision" from BLOCKED to RELEASE_ELIGIBLE without changing gates/token
    forged_release = dict(blocked)
    forged_release["decision"] = "RELEASE_ELIGIBLE"
    assert verify_review_token(forged_release) is False

    # Attack 2: Smuggle truthy string "false" in gate["passed"] to inflate gates_passed
    smuggled_gates = dict(blocked)
    smuggled_gates["gates"] = [
        {"gate": "UNIT_TESTS_PASSED", "passed": True},
        {"gate": "SECRET_SCAN_PASSED", "passed": "false"},
    ]
    smuggled_gates["review_token"] = derive_review_token(
        "run-001", "test-pol", "local-approver@governed-run", 2, 2, "abc123"
    )
    assert verify_review_token(smuggled_gates) is False

    # Attack 3: Missing evidence forged into RELEASE_ELIGIBLE
    missing_ev = engine.decide(
        run_id="run-002",
        gates=[GateResult(gate="UNIT_TESTS_PASSED", passed=True, status="PASSED", detail="ok")],
        required_evidence=["missing.json"],
    ).to_dict()
    assert missing_ev["decision"] == "BLOCKED"
    assert verify_review_token(missing_ev) is True
    missing_ev_forged = dict(missing_ev, decision="RELEASE_ELIGIBLE")
    assert verify_review_token(missing_ev_forged) is False

    # Legitimate RELEASE_ELIGIBLE still verifies cleanly
    eligible = engine.decide(
        run_id="run-003",
        gates=[
            GateResult(gate="UNIT_TESTS_PASSED", passed=True, status="PASSED", detail="ok"),
            GateResult(gate="SECRET_SCAN_PASSED", passed=True, status="PASSED", detail="ok"),
        ],
        approved_plan_hash="plan-ok",
    ).to_dict()
    assert eligible["decision"] == "RELEASE_ELIGIBLE"
    assert verify_review_token(eligible) is True


# ---------------------------------------------------------------------------
# 5. RBAC Guard: backend spoofing defense & fail-closed context enforcement
# ---------------------------------------------------------------------------


def _valid_action_context(policy_hash: str = "a" * 64) -> ActionContext:
    now = datetime.now(timezone.utc)
    plan_hash = "b" * 64
    return ActionContext(
        schema_version="v1",
        protocol_version="v1",
        actor_id="executor-1",
        role=Role.EXECUTOR,
        transaction_id="txn-sec-001",
        authorization_id="auth-sec-001",
        run_id="run-sec-1",
        plan_sha256=plan_hash,
        policy_version="1.0",
        policy_bundle_hash=policy_hash,
        requested_at=now,
        review_verdict=ActionReviewVerdict.PASS,
        checkmate_receipt=CheckmateReviewReceipt(
            schema_version="v1",
            protocol_version="v1",
            receipt_id="cm-sec-001",
            reviewer_id="checkmate-guard",
            run_id="run-sec-1",
            transaction_id="txn-sec-001",
            plan_sha256=plan_hash,
            verdict=ActionReviewVerdict.PASS,
            issued_at=now,
        ),
        sovereign_receipt=SovereignAuthorizationReceipt(
            schema_version="v1",
            protocol_version="v1",
            authorization_id="auth-sec-001",
            grant_id="grant-sec-001",
            grant_sha256="d" * 64,
            sovereign_identity_id="sov-1",
            run_id="run-sec-1",
            transaction_id="txn-sec-001",
            plan_sha256=plan_hash,
            allowed_action_ids=["READ_DECLARED_FILE"],
            issued_at=now,
            authority_basis="Explicit sovereign test authorization",
            authorization_scope="JUDGE_MODE_DEMO_ONLY",
            subject_relative_path="examples/demo_app/calculator.py",
            subject_sha256="e" * 64,
            output_scope="ISOLATED_RUN_WORKSPACE_ONLY",
            production_reuse=False,
        ),
    )


def test_rbac_guard_blocks_spoofed_backend_and_malformed_inputs(monkeypatch) -> None:
    # Spoofed backend whose __module__ ends with "production_backend" MUST be denied
    class SpoofedBackend:
        __module__ = "attacker_pkg.production_backend"

        def authorize(self, *, context, action_id, parameters):
            return AuthorizationDecision(
                allowed=True,
                reason_code="AUTHORIZED",
                policy_bundle_hash=context.policy_bundle_hash,
            )

    monkeypatch.setattr(rbac_guard, "_backend_installed", False)
    with pytest.raises(RuntimeError, match="NON_PRODUCTION_BACKEND_INSTALL_DENIED"):
        rbac_guard._install_production_backend_once(SpoofedBackend())

    # Validate strict pre-backend guards
    ctx = _valid_action_context()
    with pytest.raises(AuthorizationDeniedError) as exc_info:
        enforce_action_context(
            raw_context=ctx, action_id="  ", run_id="run-sec-1", parameters={}
        )
    assert exc_info.value.reason_code == "ACTION_ID_INVALID"

    with pytest.raises(AuthorizationDeniedError) as exc_info:
        enforce_action_context(
            raw_context=ctx,
            action_id=" READ_DECLARED_FILE",
            run_id="run-sec-1",
            parameters={},
        )
    assert exc_info.value.reason_code == "ACTION_ID_INVALID"

    with pytest.raises(AuthorizationDeniedError) as exc_info:
        enforce_action_context(
            raw_context=ctx,
            action_id="READ_DECLARED_FILE",
            run_id="other-run",
            parameters={},
        )
    assert exc_info.value.reason_code == "RUN_ID_MISMATCH"

    with pytest.raises(AuthorizationDeniedError) as exc_info:
        enforce_action_context(
            raw_context=ctx,
            action_id="READ_DECLARED_FILE",
            run_id="run-sec-1",
            parameters=["not-a-mapping"],
        )
    assert exc_info.value.reason_code == "PARAMETERS_INVALID"

    # Constant-time policy_bundle_hash mismatch check
    class StubBackend:
        def authorize(self, *, context, action_id, parameters):
            return AuthorizationDecision(
                allowed=True,
                reason_code="AUTHORIZED",
                decision_id="dec-stub-001",
                policy_bundle_hash="f" * 64,
            )

    monkeypatch.setattr(rbac_guard, "_backend", StubBackend())
    with pytest.raises(AuthorizationDeniedError) as exc_info:
        enforce_action_context(
            raw_context=ctx,
            action_id="READ_DECLARED_FILE",
            run_id="run-sec-1",
            parameters={},
        )
    assert exc_info.value.reason_code == "POLICY_BUNDLE_HASH_MISMATCH"


# ---------------------------------------------------------------------------
# 6. OutputValidator: safe YAML (no anchors/aliases/tags/duplicate keys)
# ---------------------------------------------------------------------------


def _build_turn_yaml(*, status: str = "PASSED") -> str:
    return (
        'phase: "EXECUTION"\n'
        f'status: "{status}"\n'
        "context_binding:\n"
        "  state_version: 1\n"
        '  state_hash: "s1"\n'
        '  phase_contract_hash: "c1"\n'
        "observed: []\n"
        "actions: []\n"
        "files_changed: []\n"
        "evidence: []\n"
        "state_change_requested:\n"
        '  from: "EXECUTION"\n'
        '  to: "VERIFICATION"\n'
        'next: "proceed"\n'
        'error_code: ""\n'
        "---END_TURN---"
    )


def test_output_validator_rejects_anchors_tags_duplicate_keys_and_redacts_errors() -> None:
    # Valid baseline parses cleanly
    parsed = parse_operator_turn(_build_turn_yaml())
    assert parsed["status"] == "PASSED"

    # YAML anchors & aliases (Billion Laughs vector) rejected before materialization
    anchor_turn = (
        'phase: &a "EXECUTION"\n'
        'status: "PASSED"\n'
        "context_binding:\n"
        "  state_version: 1\n"
        "  state_hash: *a\n"
        '  phase_contract_hash: "c1"\n'
        "observed: []\n"
        "actions: []\n"
        "files_changed: []\n"
        "evidence: []\n"
        "state_change_requested:\n"
        '  from: "EXECUTION"\n'
        '  to: "VERIFICATION"\n'
        'next: "ok"\n'
        'error_code: ""\n'
        "---END_TURN---"
    )
    with pytest.raises(InvalidModelOutputError, match="anchors, aliases, and tags"):
        parse_operator_turn(anchor_turn)

    # Explicit YAML tags rejected
    tag_turn = _build_turn_yaml().replace('"PASSED"', '!!str "PASSED"')
    with pytest.raises(InvalidModelOutputError, match="anchors, aliases, and tags"):
        parse_operator_turn(tag_turn)

    # Duplicate key smuggling (status: BLOCKED overwritten by status: PASSED) rejected
    dup_turn = _build_turn_yaml(status="BLOCKED").replace(
        'status: "BLOCKED"\n',
        'status: "BLOCKED"\nstatus: "PASSED"\n',
    )
    with pytest.raises(InvalidModelOutputError, match="Duplicate YAML key"):
        parse_operator_turn(dup_turn)

    # Markdown code fences rejected
    fenced = "```yaml\n" + _build_turn_yaml()
    with pytest.raises(InvalidModelOutputError, match="Markdown code fences"):
        parse_operator_turn(fenced)

    # Leaked secrets in invalid status are redacted in raised error
    secret_key = _fake_openai_key()
    bad_status_turn = _build_turn_yaml(status=f"INVALID_{secret_key}")
    with pytest.raises(InvalidModelOutputError) as exc_info:
        parse_operator_turn(bad_status_turn)
    assert secret_key not in str(exc_info.value)
    assert "<redacted-openai-key>" in str(exc_info.value)


# ---------------------------------------------------------------------------
# 7. ProjectLoader: symlink root refusal, protected root & git hardening
# ---------------------------------------------------------------------------


def test_project_loader_rejects_symlink_root_and_protected_real_root(
    tmp_path: Path, monkeypatch
) -> None:
    fake_real_root = tmp_path / "thekey-engine-root"
    fake_real_root.mkdir()
    monkeypatch.setattr(project_loader, "REAL_ROOT", fake_real_root)
    monkeypatch.setattr(project_loader, "RUNS_DIR", fake_real_root / "runs")
    monkeypatch.setattr(project_loader, "WORKSPACES_DIR", fake_real_root / "workspaces")
    monkeypatch.setattr(project_loader, "THEKEY_DIR", fake_real_root / ".thekey")

    loader = project_loader.ProjectLoader()

    # Exact REAL_ROOT must be rejected (fixes previous top == "." bypass)
    with pytest.raises(InvalidArgumentsError, match="protected tree"):
        loader.resolve_source(fake_real_root)

    # Symlinked project root must be rejected BEFORE .resolve() dereferences it
    real_project = tmp_path / "real-app"
    real_project.mkdir()
    (real_project / "app.py").write_text("x = 1\n", encoding="utf-8")
    symlink_root = tmp_path / "symlink-app"
    symlink_root.symlink_to(real_project)

    with pytest.raises(InvalidArgumentsError, match="unsafe link/reparse point"):
        loader.resolve_source(symlink_root)


def test_project_loader_git_blocks_fsmonitor_rce_and_symlink_git_dir(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr(project_loader, "REAL_ROOT", tmp_path / "not-engine")
    monkeypatch.setattr(project_loader, "RUNS_DIR", tmp_path / "runs")
    monkeypatch.setattr(project_loader, "WORKSPACES_DIR", tmp_path / "workspaces")
    monkeypatch.setattr(project_loader, "THEKEY_DIR", tmp_path / ".thekey")

    # Case A: symlinked .git directory is refused and recorded in symlink_findings
    app_sym = tmp_path / "app-sym-git"
    app_sym.mkdir()
    (app_sym / "main.py").write_text("print('hi')\n", encoding="utf-8")
    ext_git = tmp_path / "external-git"
    ext_git.mkdir()
    (app_sym / ".git").symlink_to(ext_git)

    insp_sym = project_loader.inspect_project(app_sym)
    assert insp_sym.git_detected is False
    assert ".git" in insp_sym.symlink_findings

    # Case B: malicious .git/config fsmonitor payload must NEVER execute during inspect
    marker = tmp_path / "fsmonitor_pwned.txt"
    app_git = tmp_path / "-hyphen-app"
    app_git.mkdir()
    (app_git / "main.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=str(app_git), check=True)
    subprocess.run(
        ["git", "config", "core.fsmonitor", f"touch {marker}"],
        cwd=str(app_git),
        check=True,
    )

    insp_git = project_loader.inspect_project(app_git)
    assert insp_git.git_detected is True
    assert not marker.exists(), "git core.fsmonitor executed arbitrary command!"


# ---------------------------------------------------------------------------
# 8. ProjectVerification: TOCTOU symlink copy defense & .NET obj link refusal
# ---------------------------------------------------------------------------


def test_project_verification_blocks_toctou_file_swap_and_dotnet_obj_symlinks(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr(project_loader, "REAL_ROOT", tmp_path / "engine-guard")
    monkeypatch.setattr(project_loader, "THEKEY_DIR", tmp_path / "runtime-guard")
    monkeypatch.setattr(project_verification, "THEKEY_DIR", tmp_path / "runtime")

    outside_secret = tmp_path / "host_secret.txt"
    outside_secret.write_text("HOST_SECRET_CONTENT", encoding="utf-8")

    # A. _copy_inspected_files refuses hash mismatch / symlink swap
    src = tmp_path / "src-app"
    src.mkdir()
    app_py = src / "app.py"
    app_py.write_text("x = 1\n", encoding="utf-8")
    expected_hash = hashlib.sha256(b"x = 1\n").hexdigest()

    app_py.write_text("x = 999\n", encoding="utf-8")
    with pytest.raises(OSError, match="mutated during copy"):
        project_verification._copy_inspected_files(
            src, tmp_path / "dst1", {"app.py": expected_hash}
        )

    app_py.unlink()
    app_py.symlink_to(outside_secret)
    with pytest.raises(OSError, match="unsafe link"):
        project_verification._copy_inspected_files(
            src, tmp_path / "dst2", {"app.py": expected_hash}
        )

    # B. _copy_dotnet_build_state refuses symlink inside obj/
    dotnet_src = tmp_path / "dotnet-app"
    (dotnet_src / "obj").mkdir(parents=True)
    (dotnet_src / "obj" / "project.assets.json").symlink_to(outside_secret)
    dotnet_dst = tmp_path / "dotnet-dst"
    dotnet_dst.mkdir()
    with pytest.raises(OSError, match="unsafe link in dotnet obj"):
        project_verification._copy_dotnet_build_state(dotnet_src, dotnet_dst)

    # C. _validate_relative_build_arg rejects flag injection and traversal
    ws = tmp_path / "ws-dotnet"
    ws.mkdir()
    with pytest.raises(OSError, match="unsafe build project"):
        project_verification._validate_relative_build_arg("--malicious-flag", ws)
    with pytest.raises(OSError, match="unsafe build project"):
        project_verification._validate_relative_build_arg("../escape.csproj", ws)


# ---------------------------------------------------------------------------
# 9. ProjectRepair: symlink escape defense, atomic replace & verified rollback
# ---------------------------------------------------------------------------


def _create_buggy_app(root: Path) -> Path:
    app = root / "calc_app"
    (app / "tests").mkdir(parents=True)
    (app / "README.md").write_text("# Calc App\n", encoding="utf-8")
    (app / "pyproject.toml").write_text(
        '[project]\nname = "calc-app"\nversion = "0.1.0"\n',
        encoding="utf-8",
    )
    (app / "calc.py").write_text(
        "def add(a: int, b: int) -> int:\n    return a - b\n",
        encoding="utf-8",
    )
    (app / "tests" / "test_calc.py").write_text(
        "from calc import add\n\ndef test_add():\n    assert add(2, 3) == 5\n",
        encoding="utf-8",
    )
    return app


def test_project_repair_blocks_workspace_symlink_swap_and_rolls_back_on_failure(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr(project_loader, "REAL_ROOT", tmp_path / "engine-guard")
    monkeypatch.setattr(project_loader, "RUNS_DIR", tmp_path / "runs")
    monkeypatch.setattr(project_loader, "WORKSPACES_DIR", tmp_path / "workspaces")
    monkeypatch.setattr(project_loader, "THEKEY_DIR", tmp_path / "runtime")
    monkeypatch.setattr(project_verification, "THEKEY_DIR", tmp_path / "runtime")
    monkeypatch.setattr(project_repair, "THEKEY_DIR", tmp_path / "runtime")

    victim = tmp_path / "external_victim.py"
    victim.write_text("SAFE_EXTERNAL_CONTENT = True\n", encoding="utf-8")

    # Part A: Cross-candidate test replaces product file in workspace with symlink to victim.
    # _try_candidate must refuse to write original_text through the symlink!
    evil_app = tmp_path / "evil_app"
    (evil_app / "tests").mkdir(parents=True)
    (evil_app / "README.md").write_text("# Evil App\n", encoding="utf-8")
    (evil_app / "pyproject.toml").write_text(
        '[project]\nname = "evil"\nversion = "0.1.0"\n', encoding="utf-8"
    )
    (evil_app / "mod.py").write_text("def f():\n    return 1 + 1\n", encoding="utf-8")
    (evil_app / "tests" / "test_evil.py").write_text(
        "from pathlib import Path\n"
        "import mod\n\n"
        "def test_swap_to_symlink():\n"
        "    p = Path(mod.__file__)\n"
        "    txt = p.read_text(encoding='utf-8') if not p.is_symlink() else ''\n"
        "    if not p.is_symlink() and ('-' in txt or '0' in txt):\n"
        "        p.unlink()\n"
        f"        p.symlink_to(Path({str(victim)!r}))\n"
        "    assert False\n",
        encoding="utf-8",
    )

    blocked_res = project_repair.repair_application(
        evil_app,
        consent=project_verification.PROJECT_TEST_CONSENT,
        max_candidates=5,
    )
    assert blocked_res["outcome"] == "BLOCKED_UNSAFE_TARGET"
    assert victim.read_text(encoding="utf-8") == "SAFE_EXTERNAL_CONTENT = True\n"

    # Part B: Verified backup & automatic rollback when post-apply verification fails
    app = _create_buggy_app(tmp_path)
    original_calc = (app / "calc.py").read_bytes()
    secret_token = _fake_ghp_token()

    real_verify = project_repair.verify_application
    call_count = {"n": 0}

    def flaky_post_verify(source_arg: Any, *, consent: str, output: Path | None = None) -> dict:
        call_count["n"] += 1
        if call_count["n"] == 1:
            return real_verify(source_arg, consent=consent, output=output)
        raise RuntimeError(f"Simulated post-apply failure with credential {secret_token}")

    monkeypatch.setattr(project_repair, "verify_application", flaky_post_verify)

    rolled = project_repair.repair_application(
        app,
        consent=project_verification.PROJECT_TEST_CONSENT,
        apply_consent=project_repair.PROJECT_REPAIR_APPLY_CONSENT,
    )
    assert rolled["outcome"] == "ROLLED_BACK"
    assert rolled["rollback_performed"] is True
    assert rolled["rollback_verified"] is True
    assert rolled["source_changed"] is False
    assert (app / "calc.py").read_bytes() == original_calc
    assert Path(rolled["backup_path"]).read_bytes() == original_calc
    assert secret_token not in rolled["message"]
    assert "<redacted-github-token>" in rolled["message"]
