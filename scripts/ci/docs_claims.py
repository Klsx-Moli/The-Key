"""Forbidden-language and disallowed-claim gate for THEKEY normative docs.

Scans README*, THREAT_MODEL*, CONTRIBUTING*, SECURITY.md for:
  - the forbidden term "auto-approval" / "auto-approve" / "autoaprobaci"
  - ABSOLUTE security claims (tamper-proof, invulnerable, risk-free,
    impossible to manipulate, total security, full OS sandbox)

Negated contexts are NOT flagged. A line is only a violation when it asserts
the claim positively: no negation token ("no", "not", "never", "sin", "does
not", "isn't", "without") may appear on the matching line or on either of the
two lines before it. The window exists because hard-wrapped prose splits claims
such as "That is **not**\nan operating-system sandbox" across lines, which a
single-line check reported as a violation.

Exit code 0 = PASS, 1 = FAIL. Prints findings with file:line.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

TARGETS = [
    "README.md", "README.en.md",
    "THREAT_MODEL.md", "THREAT_MODEL.en.md",
    "CONTRIBUTING.md", "CONTRIBUTING.en.md",
    "SECURITY.md",
]

NEGATION = re.compile(
    r"\b(no|not|never|sin|without|does not|doesn't|isn't|aren't|is not|are not|"
    r"no proporciona|no promete|no garantiza|no afirma|no es|no provee|ni)\b",
    re.IGNORECASE,
)

FORBIDDEN_TERMS = [
    re.compile(r"auto[- ]?approval|auto[- ]?approve|autoaprobaci", re.IGNORECASE),
]

FORBIDDEN_CLAIMS = [
    re.compile(r"a prueba de manipulaci[oó]n|tamper[- ]proof", re.IGNORECASE),
    re.compile(r"invulnerab", re.IGNORECASE),
    re.compile(r"sin riesgo|risk[- ]free", re.IGNORECASE),
    re.compile(r"imposible de manipular|impossible to manipulate", re.IGNORECASE),
    re.compile(r"seguridad total|total security|full security", re.IGNORECASE),
    re.compile(
        r"sandbox(ing)? (a nivel de |at the level of |de )?sistema operativo"
        r"|os[- ]level sandbox|operating[- ]system sandbox",
        re.IGNORECASE,
    ),
]


# Lines of look-back used to decide whether a wrapped claim is negated.
NEGATION_WINDOW = 2


def line_violates(rx: re.Pattern, line: str, context: tuple[str, ...] = ()) -> bool:
    """True when `line` asserts a forbidden claim *affirmatively*.

    `context` holds the immediately preceding lines (closest last) so a negated,
    hard-wrapped sentence is not reported as an affirmative claim.
    """
    if not rx.search(line):
        return False
    for candidate in (*context, line):
        if NEGATION.search(candidate):
            return False
    return True


def scan_lines(name: str, lines: list[str], problems: list[str]) -> None:
    for i, line in enumerate(lines, 1):
        context = tuple(lines[max(0, i - 1 - NEGATION_WINDOW): i - 1])
        for rx in FORBIDDEN_TERMS:
            if line_violates(rx, line, context):
                problems.append(f"{name}:{i}: forbidden term '{rx.pattern}'")
        for rx in FORBIDDEN_CLAIMS:
            if line_violates(rx, line, context):
                problems.append(f"{name}:{i}: disallowed claim '{rx.pattern}'")


def check(root: Path = ROOT) -> list[str]:
    """Return every finding under `root` (empty list means PASS)."""
    problems: list[str] = []
    for name in TARGETS:
        p = root / name
        if not p.exists():
            continue
        scan_lines(name, p.read_text(encoding="utf-8").splitlines(), problems)
    return problems


def main() -> int:
    problems = check()
    print("=" * 60)
    print("THEKEY DOCS CLAIMS GATE")
    print("=" * 60)
    if problems:
        print("RESULT: FAIL")
        for pr in problems:
            print(f"  - {pr}")
        return 1
    print("RESULT: PASS")
    print("No forbidden 'auto-approval' term and no affirmative absolute/sandbox claims.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
