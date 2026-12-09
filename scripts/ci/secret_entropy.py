"""Entropy- and signature-based secret scanner (improvement B, hardened).

Complements the regex secret scan in CI:
  1. High-Shannon-entropy strings that look like randomly-generated secrets
     (long hex / base64 / base62 tokens) in source, config, and docs files,
     evaluated with a bounded context window so long/minified lines cannot
     suppress findings via distant benign words.
  2. Deterministic high-confidence credential signatures (JWTs, PEM private
     keys, provider API prefixes, and JSON/assignment session or access tokens)
     across all text and saved markup files, including `.html` / `.htm` / `.txt`.

Design constraints (match THEKEY's no-dependency CI scripts):
  - stdlib only.
  - deterministic; never prints secret values (only path, line, rule/kind, length, entropy).
  - returns exit code 0 (clean) / 1 (findings).

Usage:
  python scripts/ci/secret_entropy.py [--root .] [--threshold 4.3] [--min-len 20]
"""

from __future__ import annotations

import argparse
import math
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# File types scanned for both structured signatures and Shannon entropy.
ENTROPY_GLOBS = [
    "*.py",
    "*.ps1",
    "*.toml",
    "*.md",
    "*.json",
    "*.yaml",
    "*.yml",
    "*.cs",
    "*.sh",
    "*.cmd",
    "*.bat",
    ".env*",
]

# Additional markup/text globs scanned for deterministic credential signatures
# (saved browser pages contain benign CDN asset hashes that would trip raw entropy,
# but must never contain JWTs, session tokens, private keys, or client IPs).
SIGNATURE_ONLY_GLOBS = [
    "*.html",
    "*.htm",
    "*.xml",
    "*.txt",
]

EXCLUDE_DIRS = {
    ".git",
    ".thekey",
    ".venv",
    "runs",
    "workspaces",
    "node_modules",
    "__pycache__",
    "tests/fixtures",
    "development-audit",
    "release_evidence",
}

# Files whose entire purpose is storing hashes / digests (never secrets).
HASH_FILE_MARKERS = ("hashes.json", "hashes.sha256", "file_hashes", "pytest_count")

# Test modules that deliberately embed synthetic fixtures for the scanner itself.
SELF_TEST_MARKERS = ("test_secret_entropy.py", "test_version_parity.py")

# Context window (characters before/after a candidate token) used for benign hints.
# Bounded so a single word like "example" on a 500 KB minified line never masks secrets.
CONTEXT_RADIUS = 80

# Tokens/contexts that are high-entropy by nature but benign in this repo.
ALLOWLIST = {
    "review_token",
    "0123456789abcdef",
    "abcdef0123456789",
    "thekey-portable-windows-x64",
}

BENIGN_HINTS = ("example", "dummy", "placeholder", "[redacted")

# Candidate secret shapes: long runs of hex / base64url / base62.
TOKEN_RE = re.compile(r"[A-Za-z0-9_\-]{20,}")

# Full SHA-256 / hex digests and standard UUIDs are identifiers/hashes, not secrets.
HEX64_RE = re.compile(r"^[0-9a-f]{40,}$")
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")

# Deterministic structured credential rules (applied across ENTROPY_GLOBS + SIGNATURE_ONLY_GLOBS).
JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")
PRIVATE_KEY_RE = re.compile(r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----")
PROVIDER_TOKEN_RE = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{20,}|github_pat_[A-Za-z0-9_]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|"
    r"(?:AKIA|ASIA)[A-Z0-9]{16}|xox[baprs]-[A-Za-z0-9-]{15,}|AIza[A-Za-z0-9_-]{32,})\b"
)
CREDENTIAL_KV_RE = re.compile(
    r"""(?i)["']?(accessToken|sessionToken|refreshToken|access_token|session_token|"""
    r"""refresh_token|id_token|client_secret|private_key|webDeploymentAttestation|"""
    r"""cfConnectingIp)["']?\s*[:=]\s*["']([^"'\s]{7,})["']"""
)


def shannon_entropy(s: str) -> float:
    if not s:
        return 0.0
    freq: dict[str, int] = {}
    for ch in s:
        freq[ch] = freq.get(ch, 0) + 1
    n = len(s)
    return -sum((c / n) * math.log2(c / n) for c in freq.values())


def _looks_like_hash(token: str) -> bool:
    return bool(HEX64_RE.match(token)) or bool(UUID_RE.match(token))


def _is_redacted_or_placeholder(val: str) -> bool:
    low = val.strip().lower()
    if not low:
        return True
    if low.startswith(("[redacted", "<redacted", "redacted", "***", "<", "${")):
        return True
    if any(h in low for h in ("example", "dummy", "placeholder", "changeme", "none", "null")):
        return True
    return False


def _is_benign(token: str, context_window: str) -> bool:
    low = context_window.lower()
    if any(a in low for a in ALLOWLIST):
        return True
    if _looks_like_hash(token):
        return True
    if re.fullmatch(r"[0-9a-f]{32,}", token) and "hash" in low:
        return True
    if any(h in low for h in BENIGN_HINTS):
        return True
    return False


def _is_excluded(relative: Path) -> bool:
    relative_posix = relative.as_posix()
    for item in EXCLUDE_DIRS:
        if "/" not in item:
            if item in relative.parts:
                return True
        elif relative_posix == item or relative_posix.startswith(item + "/"):
            return True
    if any(m in relative.name for m in HASH_FILE_MARKERS):
        return True
    if any(m in relative.name for m in SELF_TEST_MARKERS):
        return True
    return False


def _scan_signatures(relative: Path, lineno: int, line: str) -> list[dict]:
    hits: list[dict] = []
    for kind, regex in (
        ("jwt", JWT_RE),
        ("private-key", PRIVATE_KEY_RE),
        ("provider-token", PROVIDER_TOKEN_RE),
    ):
        for m in regex.finditer(line):
            tok = m.group(0)
            win = line[
                max(0, m.start() - CONTEXT_RADIUS) : min(len(line), m.end() + CONTEXT_RADIUS)
            ]
            if _is_redacted_or_placeholder(tok) or any(h in win.lower() for h in BENIGN_HINTS):
                continue
            hits.append(
                {
                    "path": str(relative),
                    "line": lineno,
                    "kind": kind,
                    "length": len(tok),
                    "entropy": round(shannon_entropy(tok), 3),
                }
            )
    for m in CREDENTIAL_KV_RE.finditer(line):
        val = m.group(2)
        if _is_redacted_or_placeholder(val):
            continue
        hits.append(
            {
                "path": str(relative),
                "line": lineno,
                "kind": f"credential-field:{m.group(1)}",
                "length": len(val),
                "entropy": round(shannon_entropy(val), 3),
            }
        )
    return hits


def scan_tree(root: Path, threshold: float, min_len: int) -> list[dict]:
    findings: list[dict] = []
    seen_paths: set[Path] = set()

    all_specs = [(ext, True) for ext in ENTROPY_GLOBS] + [
        (ext, False) for ext in SIGNATURE_ONLY_GLOBS
    ]
    for ext, check_entropy in all_specs:
        for path in sorted(root.rglob(ext)):
            if not path.is_file() or path in seen_paths:
                continue
            seen_paths.add(path)
            relative = path.relative_to(root)
            if _is_excluded(relative):
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for lineno, line in enumerate(text.splitlines(), 1):
                findings.extend(_scan_signatures(relative, lineno, line))
                if not check_entropy:
                    continue
                for m in TOKEN_RE.finditer(line):
                    token = m.group(0)
                    if len(token) < min_len:
                        continue
                    if _looks_like_hash(token):
                        continue
                    has_upper = any(c.isupper() for c in token)
                    has_lower = any(c.islower() for c in token)
                    has_digit = any(c.isdigit() for c in token)
                    if sum([has_upper, has_lower, has_digit]) < 2:
                        continue
                    win = line[
                        max(0, m.start() - CONTEXT_RADIUS) : min(
                            len(line), m.end() + CONTEXT_RADIUS
                        )
                    ]
                    if _is_benign(token, win):
                        continue
                    ent = shannon_entropy(token)
                    if ent >= threshold:
                        findings.append(
                            {
                                "path": str(relative),
                                "line": lineno,
                                "kind": "high-entropy",
                                "length": len(token),
                                "entropy": round(ent, 3),
                            }
                        )
    return findings


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--threshold", type=float, default=4.3)
    ap.add_argument("--min-len", type=int, default=20)
    args = ap.parse_args()

    findings = scan_tree(Path(args.root), args.threshold, args.min_len)
    print("=" * 60)
    print("THEKEY ENTROPY SECRET SCAN")
    print("=" * 60)
    if not findings:
        print("RESULT: PASS")
        print("No high-entropy or structured candidate secrets found.")
        return 0
    print("RESULT: FAIL")
    for f in findings:
        kind = f.get("kind", "high-entropy")
        print(
            f"  - {f['path']}:{f['line']} kind={kind} len={f['length']} entropy={f['entropy']}"
        )
    return 1


if __name__ == "__main__":
    sys.exit(main())
