"""Evidence manager: atomic writes and SHA-256 verification.

Evidence is created ONLY from observed execution results - never from model
output. Each evidence record carries the producing command/action, its result
hash, and the path it validates. Missing evidence resolves to NO_VERIFICABLE,
never PASS (section 16 of kernel rules).

Integrity (improvement A): every evidence record is signed with HMAC-SHA256
using a local deterministic key stored at THEKEY_DIR/evidence.key. The
signature binds the canonical record payload, so a record edited in place (not
just the referenced artifact) is detected on verify.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import threading
from dataclasses import dataclass
from pathlib import Path

from .errors import InvalidEvidenceError
from .io_atomic import atomic_write_json, atomic_write_text

_KEY_LOCK = threading.Lock()
_KEY_CACHE: tuple[str, int, int, bytes] | None = None


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    """Stream-hash ``path`` with SHA-256 without loading the whole file in RAM."""
    with Path(path).open("rb", buffering=0) as fh:
        if hasattr(hashlib, "file_digest"):
            return hashlib.file_digest(fh, "sha256").hexdigest()
        h = hashlib.sha256()
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
        return h.hexdigest()


def _key_path() -> Path:
    from .config import THEKEY_DIR

    return THEKEY_DIR / "evidence.key"


def _load_or_create_key() -> bytes:
    """Return the local evidence-signing key, creating it deterministically
    if absent. The key is repo-local and never committed (see .gitignore)."""
    global _KEY_CACHE
    kp = _key_path()
    kp_str = str(kp)

    try:
        st = kp.stat()
    except OSError:
        st = None

    if st is not None and st.st_size > 0:
        cached = _KEY_CACHE
        if (
            cached is not None
            and cached[0] == kp_str
            and cached[1] == st.st_mtime_ns
            and cached[2] == st.st_size
        ):
            return cached[3]

    with _KEY_LOCK:
        try:
            st = kp.stat()
        except OSError:
            st = None

        if st is not None and st.st_size > 0:
            data = kp.read_bytes()
            _KEY_CACHE = (kp_str, st.st_mtime_ns, st.st_size, data)
            return data

        # Deterministic seed from the repo root path so a fresh clone on the same
        # machine reproduces the same key without a secrets store. This is evidence
        # integrity, not confidentiality: it prevents silent edits, not disclosure.
        from .config import REAL_ROOT

        seed_text = sha256_text(f"thekey-evidence:{REAL_ROOT}")
        seed = seed_text.encode("utf-8")
        kp.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(kp.parent, 0o700)
        except OSError:
            pass
        atomic_write_text(kp, seed_text, encoding="utf-8")
        try:
            os.chmod(kp, 0o600)
        except OSError:
            pass
        try:
            st_after = kp.stat()
            _KEY_CACHE = (kp_str, st_after.st_mtime_ns, st_after.st_size, seed)
        except OSError:
            pass
        return seed


def _sign(payload: dict) -> str:
    key = _load_or_create_key()
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hmac.new(key, canonical.encode("utf-8"), hashlib.sha256).hexdigest()


def verify_record_signature(rec: dict) -> bool:
    """Recompute the HMAC over the stored payload and compare to 'signature'."""
    if not isinstance(rec, dict) or "signature" not in rec:
        return False
    stored = rec.get("signature")
    if not isinstance(stored, str):
        return False
    signed = dict(rec)
    signed.pop("signature", None)
    return hmac.compare_digest(_sign(signed), stored)


@dataclass
class EvidenceRecord:
    evidence_id: str
    kind: str  # 'command-result' | 'state-file' | 'policy-file' | 'generated-proposal'
    producer: str  # action id / orchestrator op
    artifact_path: str
    artifact_hash: str
    summary: str
    verified: bool = False

    def to_dict(self) -> dict:
        d = {
            "evidence_id": self.evidence_id,
            "kind": self.kind,
            "producer": self.producer,
            "artifact_path": self.artifact_path,
            "artifact_hash": self.artifact_hash,
            "summary": self.summary,
            "verified": self.verified,
        }
        # Signature binds the canonical payload; computed last and excluded
        # from the signed content.
        d["signature"] = _sign(d)
        return d


class EvidenceManager:
    """Writes evidence atomically into a run's evidence/ directory and verifies
    artifact hashes and record signatures."""

    def __init__(self, run_evidence_dir: Path):
        self.dir = Path(run_evidence_dir)
        self.dir.mkdir(parents=True, exist_ok=True)

    def write_atomic(self, name: str, payload: dict) -> Path:
        return atomic_write_json(self.dir / name, payload)

    def record(self, rec: EvidenceRecord) -> Path:
        return self.write_atomic(f"{rec.evidence_id}.json", rec.to_dict())

    def verify_artifact(self, path: Path, expected_hash: str) -> bool:
        target = Path(path)
        if not target.is_file():
            return False
        try:
            return sha256_file(target) == expected_hash
        except OSError:
            return False

    def load_record(self, evidence_id: str) -> dict:
        path = self.dir / f"{evidence_id}.json"
        if not path.exists():
            raise InvalidEvidenceError(f"Missing evidence: {evidence_id}")
        try:
            rec = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise InvalidEvidenceError(
                f"Corrupt evidence record: {evidence_id} ({exc})"
            ) from exc
        if not isinstance(rec, dict) or not verify_record_signature(rec):
            raise InvalidEvidenceError(
                f"Evidence signature mismatch: {evidence_id} (record tampered)"
            )
        return rec

    def index(self) -> list[str]:
        return sorted(p.name for p in self.dir.glob("*.json"))
