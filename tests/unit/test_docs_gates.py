"""Use the real CLI entry points on normative fixtures, without editing the checkout."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def doc_root(tmp_path):
    scripts = tmp_path / "scripts" / "ci"
    scripts.mkdir(parents=True)
    for script in ("docs_claims", "parity_gate"):
        shutil.copy2(ROOT / "scripts" / "ci" / f"{script}.py", scripts)
    for pattern in ("README*.md", "THREAT_MODEL*.md", "CONTRIBUTING*.md", "SECURITY.md"):
        for doc in ROOT.glob(pattern):
            shutil.copy2(doc, tmp_path)
    return tmp_path


def run(root, gate):
    return subprocess.run(
        [sys.executable, str(root / "scripts" / "ci" / f"{gate}.py")],
        capture_output=True, text=True, timeout=15, check=False,
    )


@pytest.mark.parametrize(("filename", "before", "after", "diagnostic"), [
    ("README.es.md", "cd The-Key", "cd THEKEY", "quickstart_cd"),
    ("README.md", "0.2.0", "0.1.0", "version"),
    ("README.md", "](README.es.md)", "](README.md)", "missing link to README.es.md"),
    ("README.es.md", "](README.md)", "](README.es.md)", "missing link to README.md"),
    ("README.md", "deterministic policy authorization", "policy checks",
     "deterministic_policy_auth"),
])
def test_missing_invariant_blocks_parity(doc_root, filename, before, after, diagnostic):
    file = doc_root / filename
    content = file.read_text(encoding="utf-8")
    assert before in content
    file.write_text(content.replace(before, after), encoding="utf-8")
    result = run(doc_root, "parity_gate")
    assert result.returncode == 1
    assert diagnostic in result.stdout


@pytest.mark.parametrize("gate", ["docs_claims", "parity_gate"])
@pytest.mark.parametrize(("prose", "expected"), [
    ("This is **not\nan operating-system sandbox**.", 0),
    ("No tokens required. This is\nan operating-system sandbox.", 1),
    ("No se requiere clave, pero es un sandbox de sistema operativo.", 1),
    ("El producto es sin riesgo.", 1),
])
def test_claim_decisions_in_actual_spanish_readme(doc_root, gate, prose, expected):
    with (doc_root / "README.es.md").open("a", encoding="utf-8") as file:
        file.write("\n\n" + prose + "\n")
    result = run(doc_root, gate)
    assert result.returncode == expected, result.stdout
    if expected:
        assert "README.es.md:" in result.stdout
