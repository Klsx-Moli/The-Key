"""Regression tests for the forbidden-language / disallowed-claims gate.

The gate went red on `main` in September 2026 because it judged each line in
isolation: the repository's own disclaimer is hard-wrapped as

    THEKEY uses an isolated workflow copy ... That is **not
    an operating-system sandbox**: selected project tests remain trusted code.

so the claim landed on a line with no negation token and was reported as a
forbidden absolute claim. These tests pin both directions: wrapped negations
pass, and real affirmations still fail.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = ROOT / "scripts" / "ci" / "docs_claims.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location("docs_claims", GATE_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gate = _load_gate()


def test_gate_passes_on_the_real_repository():
    """CI asserts this; a failure means the documents really assert a banned claim."""
    assert gate.check(ROOT) == []
    assert gate.main() == 0


def test_auto_approval_is_still_forbidden():
    problems: list[str] = []
    gate.scan_lines("SECURITY.md", ["THEKEY enables auto-approval of plans."], problems)
    assert problems and problems[0].startswith("SECURITY.md:1: forbidden term")


def test_negated_auto_approval_is_allowed():
    problems: list[str] = []
    gate.scan_lines("SECURITY.md", ["THEKEY never enables auto-approval."], problems)
    assert problems == []


def test_wrapped_negated_sandbox_claim_is_allowed():
    problems: list[str] = []
    gate.scan_lines(
        "README.md",
        [
            "THEKEY uses an isolated workflow copy. That is **not",
            "an operating-system sandbox**: selected tests stay trusted.",
        ],
        problems,
    )
    assert problems == []


def test_unqualified_sandbox_claim_is_rejected():
    problems: list[str] = []
    gate.scan_lines("README.md", ["THEKEY offers an operating-system sandbox."], problems)
    assert problems and "disallowed claim" in problems[0]


def test_negation_window_is_bounded():
    """A negation far from the claim must not excuse it."""
    problems: list[str] = []
    gate.scan_lines(
        "README.md",
        [
            "Nothing here promises anything.",
            "",
            "Unrelated paragraph.",
            "",
            "THEKEY offers a full OS-level sandbox.",
        ],
        problems,
    )
    assert problems, "an affirmative claim five lines below a negation must be reported"


@pytest.mark.parametrize("claim", ["tamper-proof", "invulnerable", "risk-free", "total security"])
def test_absolute_security_claims_are_rejected(claim):
    problems: list[str] = []
    gate.scan_lines("SECURITY.md", [f"THEKEY is {claim}."], problems)
    assert problems
