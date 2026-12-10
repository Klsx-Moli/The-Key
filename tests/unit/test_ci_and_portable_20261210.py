from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_PATH = ROOT / ".github" / "workflows" / "tests.yml"
PORTABLE_ENTRY_PATH = ROOT / "scripts" / "portable_entry.py"
PS1_SCRIPTS = (
    ROOT / "scripts" / "demo.ps1",
    ROOT / "scripts" / "bootstrap.ps1",
    ROOT / "scripts" / "bootstrap-and-demo.ps1",
    ROOT / "scripts" / "clean-demo.ps1",
    ROOT / "scripts" / "run-demo.ps1",
)


def _load_portable_entry():
    spec = importlib.util.spec_from_file_location(
        "thekey_portable_entry_hardened", PORTABLE_ENTRY_PATH
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _load_workflow() -> dict:
    data = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _extract_regex_secret_scan_script(workflow: dict) -> str:
    steps = workflow["jobs"]["secret-scan"]["steps"]
    for step in steps:
        if "regex secret scan" in step.get("name", "").lower():
            return step["run"]
    raise AssertionError("Regex secret scan step not found in secret-scan job")


def test_workflow_enforces_least_privilege_concurrency_and_timeouts():
    workflow = _load_workflow()

    assert workflow.get("permissions") == {"contents": "read"}

    concurrency = workflow.get("concurrency")
    assert isinstance(concurrency, dict)
    assert concurrency.get("group")
    assert (
        concurrency.get("cancel-in-progress")
        == "${{ github.event_name == 'pull_request' }}"
    )

    triggers = workflow.get("on") or workflow.get(True)
    assert isinstance(triggers, dict)
    assert "push" in triggers and "pull_request" in triggers

    jobs = workflow.get("jobs", {})
    expected_jobs = {"windows", "linux", "docs-gates", "secret-scan"}
    assert expected_jobs <= set(jobs.keys())

    for job_name, job in jobs.items():
        timeout = job.get("timeout-minutes")
        assert isinstance(timeout, int) and 0 < timeout <= 15, (
            f"job {job_name} missing bounded timeout-minutes"
        )
        checkout_steps = [
            step
            for step in job.get("steps", [])
            if str(step.get("uses", "")).startswith("actions/checkout@")
        ]
        assert checkout_steps, f"job {job_name} must check out repository"
        for step in checkout_steps:
            assert step.get("with", {}).get("persist-credentials") is False, (
                f"job {job_name} checkout must disable persist-credentials"
            )


def test_workflow_linux_matrix_and_required_jobs_contract():
    workflow = _load_workflow()
    jobs = workflow["jobs"]

    windows = jobs["windows"]
    assert windows["runs-on"] == "windows-latest"
    win_runs = "\n".join(step.get("run", "") for step in windows["steps"])
    assert "compileall src" in win_runs
    assert "pytest -q" in win_runs
    assert ".\\scripts\\demo.ps1" in win_runs

    linux = jobs["linux"]
    assert linux["runs-on"] == "ubuntu-latest"
    strategy = linux["strategy"]
    assert strategy.get("fail-fast") is False
    assert strategy["matrix"]["python-version"] == ["3.11", "3.12"]
    linux_runs = "\n".join(step.get("run", "") for step in linux["steps"])
    assert "compileall src" in linux_runs
    assert "pytest -q" in linux_runs
    assert "-m thekey demo" in linux_runs

    docs_runs = "\n".join(step.get("run", "") for step in jobs["docs-gates"]["steps"])
    assert "scripts/ci/parity_gate.py" in docs_runs
    assert "scripts/ci/docs_claims.py" in docs_runs
    assert "scripts/ci/version_parity.py" in docs_runs

    secret_job = jobs["secret-scan"]
    assert secret_job["steps"][0]["with"]["fetch-depth"] == 0
    regex_script = _extract_regex_secret_scan_script(workflow)
    for ext in (
        "*.py",
        "*.ps1",
        "*.md",
        "*.toml",
        "*.json",
        "*.yaml",
        "*.yml",
        "*.html",
        "*.cs",
        "*.txt",
    ):
        assert f"--include='{ext}'" in regex_script
    for allow_marker in (
        "[REDACTED",
        "review_token",
        "hashes\\.json",
        "BASELINE\\.json",
        "decision\\.json",
    ):
        assert allow_marker in regex_script
    entropy_runs = "\n".join(step.get("run", "") for step in secret_job["steps"])
    assert "scripts/ci/secret_entropy.py" in entropy_runs


@pytest.mark.skipif(
    not sys.platform.startswith("linux"),
    reason="Ubuntu CI bash + GNU grep -P step is executed natively on Linux",
)
def test_workflow_secret_scan_bash_step_passes_clean_tree_and_catches_simulated_leaks(
    tmp_path,
):
    workflow = _load_workflow()
    script = _extract_regex_secret_scan_script(workflow)

    # 1. Must exit 0 on the real repository worktree.
    clean_repo = subprocess.run(
        ["bash", "-c", script],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert clean_repo.returncode == 0, clean_repo.stdout + clean_repo.stderr

    # 2. Must exit 0 on known benign redactions and deterministic evidence files.
    benign_dir = tmp_path / "benign_tree"
    benign_dir.mkdir()
    (benign_dir / "decision.json").write_text(
        '{"token": "0123456789abcdef0123"}\n', encoding="utf-8"
    )
    (benign_dir / "BASELINE.json").write_text(
        '{"secret": "0123456789abcdef0123"}\n', encoding="utf-8"
    )
    (benign_dir / "hashes.json").write_text(
        '{"api_key": "0123456789abcdef0123"}\n', encoding="utf-8"
    )
    (benign_dir / "sanitized.html").write_text(
        '<div>{"accessToken":"[REDACTED_ACCESS_TOKEN]"}</div>\n', encoding="utf-8"
    )
    (benign_dir / "check.py").write_text(
        'review_token = "0123456789abcdef0123"\n', encoding="utf-8"
    )
    benign_res = subprocess.run(
        ["bash", "-c", script],
        cwd=benign_dir,
        capture_output=True,
        text=True,
        check=False,
    )
    assert benign_res.returncode == 0, benign_res.stdout + benign_res.stderr

    # 3. Must exit 1 on simulated credential in JSON/HTML even with [REDACTED] on same line,
    #    and must NOT echo the secret literal to logs.
    secret_literal = "synthetic_" + ("Key9" * 5)
    (benign_dir / "sanitized.html").write_text(
        f'<div>{{"sessionToken":"[REDACTED]"}} {{"api_key":"{secret_literal}"}}</div>\n',
        encoding="utf-8",
    )
    leak_res = subprocess.run(
        ["bash", "-c", script],
        cwd=benign_dir,
        capture_output=True,
        text=True,
        check=False,
    )
    assert leak_res.returncode == 1
    assert "sanitized.html:1" in leak_res.stdout
    assert secret_literal not in leak_res.stdout
    assert secret_literal not in leak_res.stderr


def test_portable_entry_bounded_modules_preserve_sys_state_and_handle_spaces(
    tmp_path, monkeypatch, capsys
):
    entry = _load_portable_entry()
    before_path = list(sys.path)
    before_argv = list(sys.argv)

    assert entry._run_bounded_module(["-m"]) == 2
    assert "requires a module" in capsys.readouterr().err
    assert sys.path == before_path

    assert entry._run_bounded_module(["-m", "http.server"]) == 2
    assert "not allowed" in capsys.readouterr().err
    assert sys.path == before_path

    spaced_dir = tmp_path / "Workspace With Spaces"
    spaced_dir.mkdir()
    good_py = spaced_dir / "ok_mod.py"
    good_py.write_text("def value() -> int:\n    return 7\n", encoding="utf-8")
    test_py = spaced_dir / "test_ok_mod.py"
    test_py.write_text(
        "from ok_mod import value\n\ndef test_val():\n    assert value() == 7\n",
        encoding="utf-8",
    )

    monkeypatch.chdir(spaced_dir)
    assert entry._run_bounded_module(["-m", "compileall", "-q", str(spaced_dir)]) == 0
    assert sys.argv == before_argv
    assert sys.path == before_path

    assert entry._run_bounded_module(["-m", "pytest", "-q", str(test_py)]) == 0
    assert sys.path == before_path

    bad_dir = tmp_path / "Broken Dir With Spaces"
    bad_dir.mkdir()
    (bad_dir / "broken.py").write_text("def broken(\n", encoding="utf-8")
    assert entry._run_bounded_module(["-m", "compileall", "-q", str(bad_dir)]) == 1
    assert sys.argv == before_argv
    assert sys.path == before_path


def test_portable_entry_rejects_vacuous_persisted_gates_and_malformed_json(tmp_path):
    entry = _load_portable_entry()
    run_dir = tmp_path / "run-vacuous"
    run_dir.mkdir()

    receipt_common = {
        "run_id": "TK-TEST-1",
        "transaction_id": "TX-TEST-1",
        "plan_sha256": "a" * 64,
        "production_reuse": False,
    }
    (run_dir / "checkmate-review-receipt.json").write_text(
        json.dumps(receipt_common), encoding="utf-8"
    )
    (run_dir / "sovereign-authorization-receipt.json").write_text(
        json.dumps(receipt_common), encoding="utf-8"
    )
    # Vacuous empty gates list in persisted decision.json must be rejected!
    (run_dir / "decision.json").write_text(
        json.dumps({"decision": "RELEASE_ELIGIBLE", "gates": []}),
        encoding="utf-8",
    )

    evidence = {
        "judge_mode": "THEKEY Build Week Judge Mode",
        "allow": {"status": "APPLIED", "handler_call_count": 1},
        "deny": {
            "reason_code": "ROLE_NOT_ALLOWED",
            "handler_call_count": 0,
            "workspace_hash_unchanged": True,
        },
        "source": {"hash_unchanged": True},
        "receipt_binding": {
            "run_id_match": True,
            "transaction_id_match": True,
            "plan_sha256_match": True,
        },
        "production_reuse": False,
        "gates": [{"passed": True}] * 4,
        "release_decision": "RELEASE_ELIGIBLE",
        "run_path": str(run_dir),
        "run_id": "TK-TEST-1",
        "transaction_id": "TX-TEST-1",
        "plan_sha256": "a" * 64,
    }
    evidence_path = tmp_path / "judge-mode-evidence.json"
    evidence_path.write_text(json.dumps(evidence), encoding="utf-8")

    with pytest.raises(ValueError, match="persisted gates"):
        entry.verify_evidence(evidence_path)

    # Null nested mappings or empty run_path must raise ValueError cleanly (never AttributeError).
    malformed = dict(evidence, allow=None)
    evidence_path.write_text(json.dumps(malformed), encoding="utf-8")
    with pytest.raises(ValueError, match="ALLOW status"):
        entry.verify_evidence(evidence_path)

    empty_run_path = dict(evidence, run_path="   ")
    evidence_path.write_text(json.dumps(empty_run_path), encoding="utf-8")
    with pytest.raises(ValueError, match="run_path"):
        entry.verify_evidence(evidence_path)


def test_portable_entry_demo_and_verify_cli_contracts_with_spaced_paths(
    tmp_path, capsys
):
    entry = _load_portable_entry()
    assert entry.main(["portable-demo", "--help"]) == 0
    assert "usage:" in capsys.readouterr().out
    assert entry.main(["portable-verify", "--help"]) == 0
    assert "usage:" in capsys.readouterr().out

    assert entry.main(["portable-demo", "--unexpected"]) == 2
    assert "takes no arguments" in capsys.readouterr().err

    assert entry.main(["portable-verify", "C:\\Path With", "Spaces\\evidence.json"]) == 2
    assert "quote paths containing spaces" in capsys.readouterr().err

    # End-to-end portable-demo + portable-verify subprocess inside a runtime path with spaces.
    spaced_runtime = tmp_path / "THEKEY Portable Runtime"
    env = dict(os.environ)
    env["THEKEY_REPO_ROOT"] = str(spaced_runtime)
    existing_py = env.get("PYTHONPATH", "")
    src_path = str(ROOT / "src")
    env["PYTHONPATH"] = f"{src_path}{os.pathsep}{existing_py}" if existing_py else src_path

    demo_proc = subprocess.run(
        [sys.executable, str(PORTABLE_ENTRY_PATH), "portable-demo"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert demo_proc.returncode == 0, demo_proc.stdout + demo_proc.stderr
    assert "DECISION: RELEASE_ELIGIBLE" in demo_proc.stdout

    verify_auto = subprocess.run(
        [sys.executable, str(PORTABLE_ENTRY_PATH), "portable-verify"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert verify_auto.returncode == 0, verify_auto.stdout + verify_auto.stderr
    assert "EVIDENCE VERIFY: VALID" in verify_auto.stdout

    latest = entry._latest_evidence(spaced_runtime / ".thekey")
    assert " " in str(latest)
    verify_explicit = subprocess.run(
        [sys.executable, str(PORTABLE_ENTRY_PATH), "portable-verify", str(latest)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert verify_explicit.returncode == 0, verify_explicit.stdout + verify_explicit.stderr
    assert "EVIDENCE VERIFY: VALID" in verify_explicit.stdout


def _strip_powershell_comments(source: str) -> str:
    without_blocks = re.sub(r"<#.*?#>", "", source, flags=re.DOTALL)
    return "\n".join(
        line for line in without_blocks.splitlines() if not line.lstrip().startswith("#")
    )


@pytest.mark.parametrize("script_path", PS1_SCRIPTS, ids=lambda p: p.name)
def test_powershell_scripts_enforce_stop_preference_literal_paths_and_lastexitcode(
    script_path: Path,
):
    content = script_path.read_text(encoding="utf-8")
    executable_code = _strip_powershell_comments(content)
    lines = content.splitlines()

    # 1. Strict error action preference and CmdletBinding.
    assert "[CmdletBinding()]" in executable_code
    assert re.search(r'\$ErrorActionPreference\s*=\s*["\']Stop["\']', executable_code)

    # 2. Safe path handling for spaces and bracket wildcards, plus balanced Pop-Location in finally.
    assert 'Split-Path -Parent "$PSScriptRoot"' in executable_code
    assert 'Push-Location -LiteralPath "$RepoRoot"' in executable_code
    assert re.search(r"finally\s*\{[^}]*Pop-Location", executable_code, re.DOTALL)

    # 3. Never mutate execution policy or leave unreachable code after Write-Error.
    assert "Set-ExecutionPolicy" not in executable_code
    assert "Write-Error" not in executable_code

    # 4. Every native Python invocation (& python or & "$VenvPython") must check $LASTEXITCODE
    #    within the next 3 lines so non-zero native exit codes never pass silently.
    invocation_pattern = re.compile(r'^\s*(?:\$\w+\s*=\s*\(?)*&\s+(?:python|"\$VenvPython")\b')
    for idx, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("#"):
            continue
        if invocation_pattern.search(line):
            window = "\n".join(lines[idx + 1 : idx + 4])
            assert "$LASTEXITCODE" in window, (
                f"{script_path.name}:{idx + 1} invokes native Python without checking "
                f"$LASTEXITCODE:\n  {line}"
            )
