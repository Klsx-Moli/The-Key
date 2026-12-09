"""ES/EN parity gate for THEKEY normative documentation.

Compares paired documents on NORMATIVE invariants only (not sentence-by-
sentence). Fails the build if a material divergence is detected.

Pairs and their invariants:
  README.md / README.es.md (canonical entry point: English primary, Spanish
    landing page):
    version, quickstart_clone, quickstart_cd, demo_ps1, main_demo_cmd,
    workflow_isolation, no_os_sandbox_claim, deterministic_policy_auth,
    mutual_link
  THREAT_MODEL.md / THREAT_MODEL.en.md:
    version, workflow_isolation, no_os_sandbox_claim, deterministic_policy_auth,
    mutual_link (links to README / SECURITY)
  CONTRIBUTING.md / CONTRIBUTING.en.md:
    version, workflow_isolation, no_os_sandbox_claim, deterministic_policy_auth,
    mutual_link (links to README / SECURITY)

README.en.md is a long-form English reference kept for provenance links. It is
intentionally NOT paired with a Spanish translation: pairing it with README.es.md
(eight lines long) produced false divergence reports, which is how the gate went
red on `main` in September 2026.

Exit code 0 = PASS, 1 = FAIL. Prints a readable report.

Run the gate's own regression suite with:
    python -m pytest tests/unit/test_parity_gate.py -q
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

VERSION = "0.2.0"

NEGATION = re.compile(
    r"\b(no|not|never|sin|without|does not|doesn't|isn't|aren't|is not|are not|"
    r"no proporciona|no promete|no garantiza|no afirma|no es|no provee)\b",
    re.IGNORECASE,
)

# A negated claim is frequently line-wrapped in both languages, so a claim is
# only "affirmative" when neither the sentence nor the two preceding lines
# carry a negation. Window is in physical lines because the documents are
# hard-wrapped prose.
NEGATION_WINDOW = 2

PAIRS = {
    ("README.md", "README.es.md"): [
        ("version", re.compile(r"\b" + re.escape(VERSION).replace(r"\.", r"\.") + r"\b")),
        ("quickstart_clone", re.compile(r"git\s+clone", re.IGNORECASE)),
        # The clone directory is `The-Key`; older docs spelled it `THEKEY`, so
        # accept either spelling rather than forcing one.
        ("quickstart_cd", re.compile(r"cd\s+the[-_ ]?key", re.IGNORECASE)),
        ("demo_ps1", re.compile(r"demo\.ps1", re.IGNORECASE)),
        ("main_demo_cmd", re.compile(r"python\s+-m\s+thekey\s+demo", re.IGNORECASE)),
        (
            "workflow_isolation",
            re.compile(
                r"aislamiento\s+(?:de|del)\s+(?:flujo de trabajo|workflow)|workflow isolation",
                re.IGNORECASE,
            ),
        ),
        (
            "deterministic_policy_auth",
            re.compile(
                r"autorizaci[oó]n\s+(?:de|por)\s+pol[ií]tica|pol[ií]tica determinista|"
                r"deterministic policy authorization",
                re.IGNORECASE,
            ),
        ),
        (
            "mutual_link",
            re.compile(r"README\.md|README\.es\.md|README\.en\.md", re.IGNORECASE),
        ),
    ],
    ("THREAT_MODEL.md", "THREAT_MODEL.en.md"): [
        ("version", re.compile(r"\b" + re.escape(VERSION).replace(r"\.", r"\.") + r"\b")),
        (
            "workflow_isolation",
            re.compile(
                r"aislamiento\s+(?:de|del)\s+(?:flujo de trabajo|workflow)|workflow isolation",
                re.IGNORECASE,
            ),
        ),
        (
            "deterministic_policy_auth",
            re.compile(
                r"autorizaci[oó]n\s+(?:de|por)\s+pol[ií]tica|pol[ií]tica determinista|"
                r"deterministic policy authorization",
                re.IGNORECASE,
            ),
        ),
        ("mutual_link", re.compile(r"README\.md|SECURITY\.md")),
    ],
    ("CONTRIBUTING.md", "CONTRIBUTING.en.md"): [
        ("version", re.compile(r"\b" + re.escape(VERSION).replace(r"\.", r"\.") + r"\b")),
        (
            "workflow_isolation",
            re.compile(
                r"aislamiento\s+(?:de|del)\s+(?:flujo de trabajo|workflow)|workflow isolation",
                re.IGNORECASE,
            ),
        ),
        (
            "deterministic_policy_auth",
            re.compile(
                r"autorizaci[oó]n\s+(?:de|por)\s+pol[ií]tica|pol[ií]tica determinista|"
                r"deterministic policy authorization",
                re.IGNORECASE,
            ),
        ),
        ("mutual_link", re.compile(r"README\.md|SECURITY\.md")),
    ],
}

# Affirmative OS-sandbox claims must be ABSENT in both sides.
FORBIDDEN_SANDBOX = [
    re.compile(
        r"sandbox(?:ing)? (?:a nivel de|at the level of|de) sistema operativo",
        re.IGNORECASE,
    ),
    re.compile(r"os[- ]level sandbox", re.IGNORECASE),
    re.compile(r"operating[- ]system sandbox", re.IGNORECASE),
]


def has_positive(rx: re.Pattern, text: str, window: int = NEGATION_WINDOW) -> bool:
    """True when `rx` matches a line that is not part of a negated claim.

    A match counts as negated when the matching line or any of the `window`
    lines before it contains a negation word. This covers hard-wrapped prose
    such as "That is not\\nan operating-system sandbox", which the previous
    single-line check reported as an affirmative claim.
    """
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if not rx.search(line):
            continue
        context = lines[max(0, index - window): index + 1]
        if any(NEGATION.search(item) for item in context):
            continue
        return True
    return False


def check_pairs(root: Path = ROOT) -> list[str]:
    """Return the list of divergences found under `root` (empty means PASS)."""
    problems: list[str] = []
    for (es_name, en_name), invariants in PAIRS.items():
        es_path = root / es_name
        en_path = root / en_name
        if not es_path.exists():
            problems.append(f"missing {es_name}")
            continue
        if not en_path.exists():
            problems.append(f"missing {en_name}")
            continue
        es = es_path.read_text(encoding="utf-8")
        en = en_path.read_text(encoding="utf-8")
        for label, rx in invariants:
            if not rx.search(es):
                problems.append(f"{es_name}: missing invariant '{label}'")
            if not rx.search(en):
                problems.append(f"{en_name}: missing invariant '{label}'")
        for srx in FORBIDDEN_SANDBOX:
            if has_positive(srx, es):
                problems.append(f"{es_name}: affirmative OS-sandbox claim present")
            if has_positive(srx, en):
                problems.append(f"{en_name}: affirmative OS-sandbox claim present")
    return problems


def main() -> int:
    problems = check_pairs()

    print("=" * 60)
    print("THEKEY ES/EN PARITY GATE")
    print("=" * 60)
    if problems:
        print("RESULT: FAIL")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    print("RESULT: PASS")
    print(f"Checked {len(PAIRS)} pairs on normative invariants.")
    print(
        f"Version {VERSION} consistent; no affirmative OS-sandbox claim; "
        "workflow isolation + deterministic policy authorization present."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
