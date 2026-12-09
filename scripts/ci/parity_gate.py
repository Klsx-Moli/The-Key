"""ES/EN parity gate for THEKEY normative documentation.

Compares paired documents on NORMATIVE invariants only (not sentence-by-
sentence). Fails the build if a material divergence is detected.

Pairs and their invariants:
  README.es.md / README.md:
    version, quickstart_clone, quickstart_cd, demo_ps1, main_demo_cmd,
    workflow_isolation, no_os_sandbox_claim, deterministic_policy_auth,
    mutual_link
  THREAT_MODEL.md / THREAT_MODEL.en.md:
    version, workflow_isolation, no_os_sandbox_claim, deterministic_policy_auth,
    mutual_link (links to README / SECURITY)
  CONTRIBUTING.md / CONTRIBUTING.en.md:
    version, workflow_isolation, no_os_sandbox_claim, deterministic_policy_auth,
    mutual_link (links to README / SECURITY)

Exit code 0 = PASS, 1 = FAIL. Prints a readable report.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

if __package__:
    from .docs_claims import FORBIDDEN_CLAIMS, violations
else:  # Direct invocation from the repository root in CI.
    from docs_claims import FORBIDDEN_CLAIMS, violations

ROOT = Path(__file__).resolve().parents[2]

VERSION = "0.2.0"

COMMON = [
    ("version", re.compile(re.escape(VERSION))),
    ("workflow_isolation", re.compile(r"aislamiento de flujo de trabajo|workflow isolation", re.I)),
    ("deterministic_policy_auth",
     re.compile(r"autorización de política|deterministic policy authorization", re.I)),
]
SAFETY_DOC_LINK = ("safety_doc_link", re.compile(r"\]\((?:README|SECURITY)\.md\)"))

PAIRS = {
    ("README.es.md", "README.md"): [
        *COMMON,
        ("quickstart_clone", re.compile(r"^git clone https://github\.com/Klsx-Moli/The-Key\.git$",
                                       re.MULTILINE)),
        ("quickstart_cd", re.compile(r"^cd The-Key$", re.MULTILINE)),
        ("demo_ps1", re.compile(r"scripts[\\/]demo\.ps1")),
        ("main_demo_cmd", re.compile(r"python -m thekey demo")),
    ],
    ("THREAT_MODEL.md", "THREAT_MODEL.en.md"): [*COMMON, SAFETY_DOC_LINK],
    ("CONTRIBUTING.md", "CONTRIBUTING.en.md"): [*COMMON, SAFETY_DOC_LINK],
}

def main() -> int:
    problems: list[str] = []
    for (es_name, en_name), invariants in PAIRS.items():
        es_path = ROOT / es_name
        en_path = ROOT / en_name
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
        for name, peer, prose in ((es_name, en_name, es), (en_name, es_name, en)):
            if not re.search(r"\[[^\]\n]+\]\((?:\./)?" + re.escape(peer) + r"\)", prose):
                problems.append(f"{name}: missing link to {peer}")
            if any(list(violations(rx, prose)) for rx in FORBIDDEN_CLAIMS):
                problems.append(f"{name}: affirmative disallowed claim present")

    print("=" * 60)
    print("THEKEY ES/EN PARITY GATE")
    print("=" * 60)
    if problems:
        print("RESULT: FAIL")
        for p in problems:
            print(f"  - {p}")
        return 1
    print("RESULT: PASS")
    print(f"Checked {len(PAIRS)} pairs on normative invariants.")
    print("Version 0.2.0 consistent; no affirmative OS-sandbox claim; "
          "workflow isolation + deterministic policy authorization present.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
