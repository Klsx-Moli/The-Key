"""Forbidden-language and disallowed-claim gate for THEKEY normative docs.

Scans README*, THREAT_MODEL*, CONTRIBUTING*, SECURITY.md for:
  - the forbidden term "auto-approval" / "auto-approve" / "autoaprobaci"
  - ABSOLUTE security claims (tamper-proof, invulnerable, risk-free,
    impossible to manipulate, total security, full OS sandbox)

Negated contexts are NOT flagged. A line is only a violation when it asserts
the claim positively (no nearby negation token such as "no", "not", "never",
"sin", "does not", "isn't", "without").

Exit code 0 = PASS, 1 = FAIL. Prints findings with file:line.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

TARGETS = [
    "README.md", "README.es.md", "README.en.md",
    "THREAT_MODEL.md", "THREAT_MODEL.en.md",
    "CONTRIBUTING.md", "CONTRIBUTING.en.md",
    "SECURITY.md",
]

# Only a negation attached to this claim counts. A different sentence,
# an unrelated negative statement or the "sin" inside "sin riesgo" must
# not mask an affirmative claim.
NEGATED_PREFIX = re.compile(
    r"\b(?:no|not|never|without|sin|ni|doesn't|isn't|aren't)\b"
    r"(?:\s+(?:an?|the|provide|promise|guarantee|claim|use|term|es|un[oa]?|el|"
    r"proporciona|provee|promete|garantiza|afirma|uses|término)){0,6}"
    r"[\s*`_\"'«»]*$",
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
        r"sandbox(?:ing)? (?:a nivel de |at the level of |de )?sistema operativo|"
        r"os[- ]level sandbox|operating[- ]\s*system sandbox", re.IGNORECASE,
    ),
]


def violations(rx: re.Pattern, text: str):
    """Yield original line numbers, treating soft-wrapped prose as one sentence."""
    for block in re.finditer(r"[^\n]+(?:\n(?![ \t]*\n)[^\n]+)*", text):
        prose = block.group().replace("\n", " ")
        for claim in rx.finditer(prose):
            prefix = prose[:claim.start()].replace("**", "")
            if not NEGATED_PREFIX.search(prefix):
                yield 1 + text.count("\n", 0, block.start() + claim.start())


def main() -> int:
    problems: list[str] = []
    for name in TARGETS:
        p = ROOT / name
        if not p.exists():
            problems.append(f"missing {name}")
            continue
        text = p.read_text(encoding="utf-8")
        for kind, patterns in (("forbidden term", FORBIDDEN_TERMS),
                               ("disallowed claim", FORBIDDEN_CLAIMS)):
            for rx in patterns:
                for line in violations(rx, text):
                    problems.append(f"{name}:{line}: {kind} '{rx.pattern}'")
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
