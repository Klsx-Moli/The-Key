"""Regression tests for the ES/EN documentation parity gate.

The gate is a CI control, so it needs its own tests: it previously went red on
`main` because of two bugs that no test covered —

1. it paired README.md (the English judge-facing entry point) with README.en.md
   (a long-form English reference), so genuine divergence could never be
   resolved by translating anything; and
2. it treated a hard-wrapped negative claim ("That is **not**\\nan
   operating-system sandbox") as an affirmative OS-sandbox claim.

These tests pin the repaired contract: the gate must PASS on the repository's
real documents, and must FAIL on injected divergence.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = ROOT / "scripts" / "ci" / "parity_gate.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location("parity_gate", GATE_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gate = _load_gate()


def test_gate_passes_on_the_real_repository():
    """CI asserts this; a failure here means the documents really diverged."""
    assert gate.check_pairs(ROOT) == []
    assert gate.main() == 0


def test_readme_pair_is_english_entry_point_and_spanish_landing():
    """The README pair must be README.md/README.es.md, not the legacy EN doc."""
    readme_pairs = [pair for pair in gate.PAIRS if "README.md" in pair]
    assert readme_pairs == [("README.md", "README.es.md")]


def test_gate_detects_a_missing_invariant(tmp_path):
    for pair in gate.PAIRS:
        for name in pair:
            source = ROOT / name
            target = tmp_path / name
            target.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")

    broken = tmp_path / "README.es.md"
    text = broken.read_text(encoding="utf-8").replace("git clone", "descarga")
    broken.write_text(text, encoding="utf-8")

    problems = gate.check_pairs(tmp_path)
    assert "README.es.md: missing invariant 'quickstart_clone'" in problems


def test_gate_detects_a_version_drift(tmp_path):
    for pair in gate.PAIRS:
        for name in pair:
            (tmp_path / name).write_text(
                (ROOT / name).read_text(encoding="utf-8"), encoding="utf-8"
            )

    threat = tmp_path / "THREAT_MODEL.en.md"
    threat.write_text(
        threat.read_text(encoding="utf-8").replace("0.2.0", "0.3.0"), encoding="utf-8"
    )

    problems = gate.check_pairs(tmp_path)
    assert "THREAT_MODEL.en.md: missing invariant 'version'" in problems


def test_gate_detects_a_missing_document(tmp_path):
    problems = gate.check_pairs(tmp_path)
    assert any(problem.startswith("missing ") for problem in problems)


@pytest.mark.parametrize(
    "sentence",
    [
        "That is **not**\nan operating-system sandbox.",
        "This is not an OS-level sandbox.",
        "No es un sandbox de sistema operativo.",
        "THEKEY does not promise an operating-system sandbox.",
    ],
)
def test_wrapped_or_negated_sandbox_claims_are_not_affirmative(sentence):
    assert gate.has_positive(gate.FORBIDDEN_SANDBOX[2], sentence) is False
    assert gate.has_positive(gate.FORBIDDEN_SANDBOX[1], sentence) is False
    assert gate.has_positive(gate.FORBIDDEN_SANDBOX[0], sentence) is False


def test_unqualified_sandbox_claim_is_still_rejected():
    assert gate.has_positive(
        gate.FORBIDDEN_SANDBOX[2], "THEKEY provides an operating-system sandbox."
    )


def test_negation_does_not_leak_far_away():
    """A negation three lines earlier must not excuse a later affirmative claim."""
    text = (
        "No, we do not promise anything like that.\n"
        "\n"
        "Unrelated paragraph continues here.\n"
        "\n"
        "THEKEY runs inside an operating-system sandbox."
    )
    assert gate.has_positive(gate.FORBIDDEN_SANDBOX[2], text)
