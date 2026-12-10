"""Automated contract, governance schema, CLI surface, and bilingual parity tests.

Verifies:
1. All 11 JSON Schemas under ``governance/schemas/`` are valid JSON Schema definitions.
2. Policies under ``governance/policies/`` validate against ``policy.schema.json``.
3. All 9 phase contract templates under ``phases/`` validate against
   ``phase-contract.schema.json`` and declare legal state-machine states.
4. Scoped governance/security/contributor/architecture/demo docs have zero broken
   relative Markdown links and zero invalid CLI invocations (e.g. ``python -m thekey-mimo``).
5. ``THREAT_MODEL(.en).md``, ``CONTRIBUTING(.en).md``, and ``SECURITY.md`` maintain
   structural bilingual parity and pass ``docs_claims.py`` and ``parity_gate.py``.
6. ``STATUS.md`` stays aligned with ``version_parity.py`` and ``PORTABLE_ARTIFACT_REPORT.json``.
"""

from __future__ import annotations

import importlib.util
import json
import re
import tomllib
from pathlib import Path
from urllib.parse import unquote

import pytest
import yaml
from jsonschema import Draft202012Validator
from jsonschema.validators import validator_for

from thekey.cli import build_parser
from thekey.policies import PolicyEngine
from thekey.state_machine import STATES, is_legal

ROOT = Path(__file__).resolve().parents[2]

SCOPED_DOCS = [
    ROOT / "THEKEY_CONTRACT.md",
    ROOT / "CONTRIBUTING.md",
    ROOT / "CONTRIBUTING.en.md",
    ROOT / "SECURITY.md",
    ROOT / "THREAT_MODEL.md",
    ROOT / "THREAT_MODEL.en.md",
    ROOT / "GOVERNANCE.md",
    ROOT / "STATUS.md",
    ROOT / "docs" / "architecture" / "README.md",
    ROOT / "docs" / "demo" / "README.md",
]

EXPECTED_SCHEMAS = {
    "action-context.schema.json",
    "actor_context.schema.json",
    "checkmate-review-receipt.schema.json",
    "execution_evidence.schema.json",
    "governed-transaction.schema.json",
    "mission.schema.json",
    "operator-turn.schema.json",
    "phase-contract.schema.json",
    "policy.schema.json",
    "review_decision.schema.json",
    "sovereign-authorization-receipt.schema.json",
}

EXPECTED_PHASES = {
    "phase-01-create-run.yaml",
    "phase-02-baseline.yaml",
    "phase-03-plan.yaml",
    "phase-04-approve.yaml",
    "phase-05a-prepare-workspace.yaml",
    "phase-05b-apply-operation.yaml",
    "phase-05c-generate-diff.yaml",
    "phase-06-verify.yaml",
    "phase-07-decide.yaml",
}

LOCAL_LINK_RE = re.compile(r"(?<!!)\[[^\]]+\]\(([^)]+)\)")
INVALID_HYPHEN_MODULE_RE = re.compile(r"\bpython(?:3)?\s+-m\s+[A-Za-z0-9_.]*-[A-Za-z0-9_.-]+")


def _load_ci_module(module_name: str, relative_path: str):
    path = ROOT / relative_path
    spec = importlib.util.spec_from_file_location(module_name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_all_governance_schemas_are_valid_json_schema():
    schemas_dir = ROOT / "governance" / "schemas"
    schema_files = sorted(schemas_dir.glob("*.schema.json"))
    assert {p.name for p in schema_files} == EXPECTED_SCHEMAS

    for schema_path in schema_files:
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        declared_cls = validator_for(schema)
        declared_cls.check_schema(schema)
        Draft202012Validator.check_schema(schema)


def test_governance_policies_validate_against_policy_schema():
    policy_schema = json.loads(
        (ROOT / "governance" / "schemas" / "policy.schema.json").read_text(encoding="utf-8")
    )
    validator = validator_for(policy_schema)(policy_schema)

    policy_files = sorted((ROOT / "governance" / "policies").glob("*.yaml"))
    assert len(policy_files) >= 1

    for policy_path in policy_files:
        payload = yaml.safe_load(policy_path.read_text(encoding="utf-8"))
        validator.validate(payload)

    default_policy = PolicyEngine().load_default()
    validator.validate(default_policy.to_dict())


def test_all_phase_contracts_validate_against_phase_contract_schema():
    phase_schema = json.loads(
        (ROOT / "governance" / "schemas" / "phase-contract.schema.json").read_text(
            encoding="utf-8"
        )
    )
    validator = validator_for(phase_schema)(phase_schema)

    phase_files = sorted((ROOT / "phases").glob("phase-*.yaml"))
    assert {p.name for p in phase_files} == EXPECTED_PHASES

    for phase_path in phase_files:
        raw = phase_path.read_text(encoding="utf-8")
        rendered = (
            raw.replace("{{RUN_ID}}", "TK-TEST-0001")
            .replace("{{RUN_STATE}}", "SUBMITTED")
            .replace("{{STATE_VERSION}}", "1")
            .replace("{{STATE_HASH}}", "0" * 64)
        )
        contract = yaml.safe_load(rendered)
        validator.validate(contract)
        assert contract["phase_contract"]["phase_id"] == phase_path.stem

        for edge in contract["allowed_transitions"]:
            from_state, to_state = edge.split("->", 1)
            assert from_state in STATES, f"{phase_path.name}: unknown state {from_state}"
            assert to_state in STATES, f"{phase_path.name}: unknown state {to_state}"
            assert from_state == to_state or is_legal(from_state, to_state), (
                f"{phase_path.name}: illegal transition {edge}"
            )


def test_scoped_docs_relative_links_resolve():
    missing: list[str] = []
    for doc in SCOPED_DOCS:
        assert doc.is_file(), f"Missing expected document: {doc}"
        text = doc.read_text(encoding="utf-8")
        for raw_target in LOCAL_LINK_RE.findall(text):
            target = raw_target.strip().strip("<>")
            if target.startswith(("http://", "https://", "mailto:", "#")):
                continue
            relative = unquote(target.split("#", 1)[0])
            if relative and not (doc.parent / relative).exists():
                missing.append(f"{doc.relative_to(ROOT)}: {target}")

    assert missing == []


def test_scoped_docs_have_valid_cli_invocations_and_entry_points():
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    scripts = pyproject["project"]["scripts"]
    assert scripts["thekey"] == "thekey.cli:main"
    assert scripts["thekey-mimo"] == "thekey.launchers.mimo_launcher:main"
    assert importlib.util.find_spec("thekey.__main__") is not None
    assert importlib.util.find_spec("thekey.launchers.mimo_launcher") is not None

    bad_invocations: list[str] = []
    for doc in SCOPED_DOCS:
        text = doc.read_text(encoding="utf-8")
        for lineno, line in enumerate(text.splitlines(), 1):
            if INVALID_HYPHEN_MODULE_RE.search(line):
                bad_invocations.append(f"{doc.relative_to(ROOT)}:{lineno}: {line.strip()}")
            if "evidence verify" in line and "--run-id" not in line:
                bad_invocations.append(
                    f"{doc.relative_to(ROOT)}:{lineno}: 'evidence verify' missing --run-id"
                )

    # Check multiline wrap in THEKEY_CONTRACT.md as well: every occurrence of
    # `thekey evidence` followed by `verify` must carry `--run-id`.
    for doc in SCOPED_DOCS:
        normalized = " ".join(doc.read_text(encoding="utf-8").split())
        for match in re.finditer(r"thekey\s+evidence\s+verify(?!\s+--run-id)", normalized):
            rel = doc.relative_to(ROOT)
            bad_invocations.append(
                f"{rel}: 'thekey evidence verify' without --run-id ({match.group(0)})"
            )

    demo_readme = (ROOT / "docs" / "demo" / "README.md").read_text(encoding="utf-8")
    for lineno, line in enumerate(demo_readme.splitlines(), 1):
        has_demo_blocked_mode = "--blocked-mode" in line and "python -m thekey demo" in line
        if has_demo_blocked_mode and "--blocked " not in line:
            bad_invocations.append(
                f"docs/demo/README.md:{lineno}: '--blocked-mode' without '--blocked'"
            )

    assert bad_invocations == []

    contract_text = (ROOT / "THEKEY_CONTRACT.md").read_text(encoding="utf-8")
    assert "python -m thekey.launchers.mimo_launcher" in contract_text
    assert "thekey-mimo" in contract_text

    parser = build_parser()
    valid_argvs = [
        ["demo"],
        ["demo", "--json"],
        ["demo", "--blocked", "--blocked-mode", "invalid_policy"],
        ["demo", "--blocked", "--blocked-mode", "failed_gate"],
        ["demo", "--blocked", "--blocked-mode", "tampered_evidence"],
        ["demo", "--blocked", "--blocked-mode", "missing_input"],
        ["history", "verify"],
        ["evidence", "verify", "--run-id", "TK-TEST-0001"],
    ]
    for argv in valid_argvs:
        parsed = parser.parse_args(argv)
        assert callable(getattr(parsed, "func", None))

    with pytest.raises(SystemExit):
        parser.parse_args(["evidence", "verify"])


def test_contributing_and_threat_model_bilingual_parity_and_docs_claims():
    docs_claims = _load_ci_module("docs_claims_gate", "scripts/ci/docs_claims.py")
    parity_gate = _load_ci_module("parity_gate_mod", "scripts/ci/parity_gate.py")

    claim_violations: list[str] = []
    for rel_name in (
        "THREAT_MODEL.md",
        "THREAT_MODEL.en.md",
        "CONTRIBUTING.md",
        "CONTRIBUTING.en.md",
        "SECURITY.md",
    ):
        text = (ROOT / rel_name).read_text(encoding="utf-8")
        for lineno, line in enumerate(text.splitlines(), 1):
            for rx in docs_claims.FORBIDDEN_TERMS:
                if docs_claims.line_violates(rx, line):
                    claim_violations.append(f"{rel_name}:{lineno}: forbidden term {rx.pattern}")
            for rx in docs_claims.FORBIDDEN_CLAIMS:
                if docs_claims.line_violates(rx, line):
                    claim_violations.append(f"{rel_name}:{lineno}: disallowed claim {rx.pattern}")
    assert claim_violations == []

    parity_problems: list[str] = []
    for pair in (
        ("THREAT_MODEL.md", "THREAT_MODEL.en.md"),
        ("CONTRIBUTING.md", "CONTRIBUTING.en.md"),
    ):
        invariants = parity_gate.PAIRS[pair]
        es_text = (ROOT / pair[0]).read_text(encoding="utf-8")
        en_text = (ROOT / pair[1]).read_text(encoding="utf-8")
        for label, rx in invariants:
            if not rx.search(es_text):
                parity_problems.append(f"{pair[0]}: missing invariant {label}")
            if not rx.search(en_text):
                parity_problems.append(f"{pair[1]}: missing invariant {label}")
        for srx in parity_gate.FORBIDDEN_SANDBOX:
            if parity_gate.has_positive(srx, es_text):
                parity_problems.append(f"{pair[0]}: affirmative OS-sandbox claim")
            if parity_gate.has_positive(srx, en_text):
                parity_problems.append(f"{pair[1]}: affirmative OS-sandbox claim")

        es_h2 = [ln for ln in es_text.splitlines() if ln.startswith("## ")]
        en_h2 = [ln for ln in en_text.splitlines() if ln.startswith("## ")]
        assert len(es_h2) == len(en_h2) >= 10, f"H2 count mismatch in {pair}"

        es_h3 = [ln for ln in es_text.splitlines() if ln.startswith("### ")]
        en_h3 = [ln for ln in en_text.splitlines() if ln.startswith("### ")]
        assert len(es_h3) == len(en_h3), f"H3 count mismatch in {pair}"

    assert parity_problems == []

    for contrib_name in ("CONTRIBUTING.md", "CONTRIBUTING.en.md"):
        contrib_text = (ROOT / contrib_name).read_text(encoding="utf-8")
        for required_token in (
            "Linux",
            "Windows 11",
            ".venv/bin/python",
            r".venv\Scripts\python",
            "pytest -q",
            "ruff check",
            "scripts/ci/parity_gate.py",
            "scripts/ci/docs_claims.py",
            "scripts/ci/version_parity.py",
            "scripts/ci/secret_entropy.py",
        ):
            assert required_token in contrib_text, f"{contrib_name} missing {required_token!r}"


def test_status_matches_version_parity_and_portable_manifest_report():
    version_parity = _load_ci_module("version_parity_mod", "scripts/ci/version_parity.py")
    ok, problems = version_parity.check(ROOT)
    assert ok is True, problems

    report = json.loads(
        (ROOT / "artifacts" / "build-week" / "release" / "PORTABLE_ARTIFACT_REPORT.json").read_text(
            encoding="utf-8"
        )
    )
    expected_count = report["manifest_file_count"]
    assert expected_count == 124
    assert report["manifest_mismatch_count"] == 0

    status_text = (ROOT / "STATUS.md").read_text(encoding="utf-8")
    assert f"{expected_count}/{expected_count} file hashes" in status_text
    assert "123/123" not in status_text
    assert "170 passed" not in status_text
