"""Run identifiers, manifests, and request records.

A *run* is the authoritative record of one governed change attempt. The run id
is globally unique (TK-YYYYMMDD-HHMMSS-XXXXXX) and every artifact for the run
lives under runs/<RUN_ID>/.
"""

from __future__ import annotations

import copy
import hashlib
import json
import secrets
import string
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import RUNS_DIR
from .errors import InvalidArgumentsError, InvalidEvidenceError, TheKeyError
from .io_atomic import atomic_write_json

_RUN_ID_ALPHABET = string.ascii_uppercase + string.digits


def _utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _rand_suffix(n: int = 6) -> str:
    return "".join(secrets.choice(_RUN_ID_ALPHABET) for _ in range(n))


def generate_run_id() -> str:
    """TK-YYYYMMDD-HHMMSS-XXXXXX - deterministic format, random suffix."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return f"TK-{stamp}-{_rand_suffix(6)}"


def _validate_run_id(run_id: str) -> None:
    if (
        not isinstance(run_id, str)
        or not run_id.startswith("TK-")
        or "/" in run_id
        or "\\" in run_id
        or ".." in run_id
        or Path(run_id).name != run_id
    ):
        raise InvalidArgumentsError(f"Malformed run id: {run_id!r}")


@dataclass
class RunRequest:
    """The submitted change request."""

    title: str
    description: str = ""
    source_inputs: list[dict] = field(default_factory=list)
    request_id: str = field(default_factory=lambda: f"REQ-{uuid.uuid4().hex[:8]}")

    def to_dict(self) -> dict:
        return {
            "request_id": self.request_id,
            "title": self.title,
            "description": self.description,
            "source_inputs": self.source_inputs,
        }

    @classmethod
    def from_dict(cls, data: dict) -> RunRequest:
        if not isinstance(data, dict) or "title" not in data:
            raise InvalidArgumentsError("RunRequest payload must be a dict containing 'title'")
        return cls(
            title=data["title"],
            description=data.get("description", ""),
            source_inputs=data.get("source_inputs", []),
            request_id=data.get("request_id", f"REQ-{uuid.uuid4().hex[:8]}"),
        )


class RunManager:
    """Creates and reads run directories under runs/.

    The manager only deals with filesystem layout and atomic JSON writes for
    run-level artifacts. It does NOT own authoritative state transitions (see
    state_machine.py). Every action is logged via an explicit audit trail.
    """

    def __init__(self, runs_dir: Path = RUNS_DIR):
        self.runs_dir = Path(runs_dir)
        self.runs_dir.mkdir(parents=True, exist_ok=True)

    def create_run(self, request: RunRequest) -> Run:
        run_id = generate_run_id()
        while (self.runs_dir / run_id).exists():
            run_id = generate_run_id()
        run = Run(run_id=run_id, runs_dir=self.runs_dir)
        run.ensure_dirs()
        created_at = _utcnow()
        run.write_json(
            "request.json",
            {"created_at": created_at, **request.to_dict()},
        )
        run.write_json(
            "manifest.json",
            {
                "run_id": run.run_id,
                "schema_version": "1.0",
                "created_at": created_at,
                "engine_version": "0.1.0",
                "status": "CREATED",
            },
        )
        return run

    def get_run(self, run_id: str) -> Run:
        _validate_run_id(run_id)
        run = Run(run_id=run_id, runs_dir=self.runs_dir)
        if not run.dir.exists():
            raise InvalidArgumentsError(f"Run does not exist: {run_id}")
        return run


class Run:
    """A single run's artifact directory."""

    def __init__(self, run_id: str, runs_dir: Path = RUNS_DIR):
        self.run_id = run_id
        self.dir = Path(runs_dir) / run_id
        self.evidence_dir = self.dir / "evidence"
        self.logs_dir = self.dir / "logs"
        self.policy_snapshot_dir = self.dir / "policy-snapshot"
        self._json_cache: dict[str, tuple[bytes, dict[str, Any]]] = {}

    def _artifact_path(self, name: str) -> Path:
        if not isinstance(name, str) or not name or Path(name).is_absolute():
            raise InvalidArgumentsError(f"Invalid artifact name: {name!r}")
        base = self.dir.resolve()
        candidate = (base / name).resolve()
        try:
            candidate.relative_to(base)
        except ValueError as exc:
            raise InvalidArgumentsError(
                f"Artifact name escapes run directory: {name!r}"
            ) from exc
        return self.dir / name

    def ensure_dirs(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        self.evidence_dir.mkdir(parents=True, exist_ok=True)
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        self.policy_snapshot_dir.mkdir(parents=True, exist_ok=True)

    def write_json(self, name: str, payload: dict, *, atomic: bool = True) -> Path:
        path = self._artifact_path(name)
        self._json_cache.pop(name, None)
        self._write_payload(path, payload, atomic=atomic)
        return path

    def read_json(self, name: str) -> dict:
        path = self._artifact_path(name)
        try:
            raw_bytes = path.read_bytes()
        except FileNotFoundError as exc:
            self._json_cache.pop(name, None)
            raise TheKeyError(
                f"Missing run artifact: {name}", code="MISSING_ARTIFACT"
            ) from exc
        except OSError as exc:
            self._json_cache.pop(name, None)
            raise TheKeyError(
                f"Unreadable run artifact {name}: {exc}", code="UNREADABLE_ARTIFACT"
            ) from exc

        digest = hashlib.sha256(raw_bytes).digest()
        cached = self._json_cache.get(name)
        if cached is not None and cached[0] == digest:
            return copy.deepcopy(cached[1])

        try:
            parsed = json.loads(raw_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            self._json_cache.pop(name, None)
            raise InvalidEvidenceError(
                f"Corrupt run artifact {name}: {exc}", code="CORRUPT_ARTIFACT"
            ) from exc
        if not isinstance(parsed, dict):
            self._json_cache.pop(name, None)
            raise InvalidEvidenceError(
                f"Corrupt run artifact {name}: expected JSON object",
                code="CORRUPT_ARTIFACT",
            )
        self._json_cache[name] = (digest, copy.deepcopy(parsed))
        return parsed

    def append_line(self, name: str, line: str) -> None:
        path = self._artifact_path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(line.rstrip("\n") + "\n")
            fh.flush()

    @staticmethod
    def _write_payload(path: Path, payload: dict, *, atomic: bool) -> None:
        if atomic:
            atomic_write_json(path, payload)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            text = json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True)
            path.write_text(text, encoding="utf-8")
