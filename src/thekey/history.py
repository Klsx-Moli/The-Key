"""Run History index (section 40/41/42).

A derived, append-only index of runs at runs/history.jsonl. Each run directory
remains the authoritative record; this index is rebuilt/verified against the
actual run artifacts. Corrupt runs are marked CORRUPT, never silently dropped.
"""

from __future__ import annotations

import copy
import hashlib
import json
import shutil
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import RUNS_DIR
from .io_atomic import atomic_write_text

HISTORY_PATH = RUNS_DIR / "history.jsonl"

_INDEX_LOCKS_GUARD = threading.Lock()
_INDEX_LOCKS: dict[str, threading.RLock] = {}
# Keyed by str(history_path.resolve()) -> (sha256_digest_bytes, tuple_of_entries)
_INDEX_CACHE: dict[str, tuple[bytes, tuple[HistoryEntry, ...]]] = {}


def _utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _lock_for_index(path: Path) -> threading.RLock:
    key = str(path.resolve())
    with _INDEX_LOCKS_GUARD:
        lock = _INDEX_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _INDEX_LOCKS[key] = lock
        return lock


def _read_json_artifact(path: Path) -> tuple[dict[str, Any] | None, bool]:
    """Read an optional run JSON artifact, distinguishing expected absence from
    verifiable corruption.

    Returns ``(payload_or_none, is_corrupt)``:
    * Missing file -> ``(None, False)``
    * Unreadable file, invalid UTF-8, invalid JSON, or non-object JSON -> ``(None, True)``
    """
    try:
        raw_bytes = path.read_bytes()
    except FileNotFoundError:
        return None, False
    except OSError:
        return None, True
    try:
        parsed = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None, True
    if not isinstance(parsed, dict):
        return None, True
    return parsed, False


def _read_json(path: Path) -> dict[str, Any] | None:
    data, _ = _read_json_artifact(path)
    return data


@dataclass
class HistoryEntry:
    schema_version: str = "1.0"
    run_id: str = ""
    mission_id: str = ""
    project_id: str = ""
    project_name: str = ""
    source_root_display: str = ""
    created_at: str = ""
    updated_at: str = ""
    completed_at: str | None = None
    project_profile: str = ""
    policy_id: str = ""
    final_state: str = ""
    decision: str | None = None
    gates_passed: int = 0
    gates_failed: int = 0
    plan_sha256: str = ""
    source_baseline_sha256: str = ""
    decision_path: str | None = None
    integrity_status: str = "VALID"

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "run_id": self.run_id,
            "mission_id": self.mission_id,
            "project_id": self.project_id,
            "project_name": self.project_name,
            "source_root_display": self.source_root_display,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "completed_at": self.completed_at,
            "project_profile": self.project_profile,
            "policy_id": self.policy_id,
            "final_state": self.final_state,
            "decision": self.decision,
            "gates_passed": self.gates_passed,
            "gates_failed": self.gates_failed,
            "plan_sha256": self.plan_sha256,
            "source_baseline_sha256": self.source_baseline_sha256,
            "decision_path": self.decision_path,
            "integrity_status": self.integrity_status,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> HistoryEntry:
        if not isinstance(d, dict):
            raise TypeError("HistoryEntry source must be a dict")
        return cls(**{k: v for k, v in d.items() if k in _HISTORY_ENTRY_FIELDS})


_HISTORY_ENTRY_FIELDS: frozenset[str] = frozenset(HistoryEntry.__dataclass_fields__)


def _parse_history_bytes(raw_bytes: bytes) -> tuple[HistoryEntry, ...]:
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return (HistoryEntry(run_id="<corrupt-history-utf8>", integrity_status="CORRUPT"),)

    out: list[HistoryEntry] = []
    for lineno, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        try:
            parsed = json.loads(line)
            if not isinstance(parsed, dict):
                raise TypeError("History line must be a JSON object")
            out.append(HistoryEntry.from_dict(parsed))
        except (json.JSONDecodeError, TypeError, ValueError):
            out.append(
                HistoryEntry(
                    run_id=f"<corrupt-line-{lineno}>",
                    integrity_status="CORRUPT",
                )
            )
    return tuple(out)


def _load_index_at(history_path: Path) -> list[HistoryEntry]:
    lock = _lock_for_index(history_path)
    key = str(history_path.resolve())
    with lock:
        try:
            raw_bytes = history_path.read_bytes()
        except FileNotFoundError:
            _INDEX_CACHE.pop(key, None)
            return []
        except OSError:
            return [HistoryEntry(run_id="<unreadable-history>", integrity_status="CORRUPT")]

        digest = hashlib.sha256(raw_bytes).digest()
        cached = _INDEX_CACHE.get(key)
        if cached is not None and cached[0] == digest:
            return [copy.copy(entry) for entry in cached[1]]

        parsed_entries = _parse_history_bytes(raw_bytes)
        _INDEX_CACHE[key] = (digest, parsed_entries)
        return [copy.copy(entry) for entry in parsed_entries]


def _save_index_at(
    history_path: Path,
    entries: list[HistoryEntry],
    *,
    backup: bool = True,
) -> None:
    lock = _lock_for_index(history_path)
    key = str(history_path.resolve())
    lines = [json.dumps(e.to_dict(), ensure_ascii=False) for e in entries]
    content = "\n".join(lines) + ("\n" if lines else "")
    with lock:
        history_path.parent.mkdir(parents=True, exist_ok=True)
        if backup and history_path.exists():
            try:
                shutil.copy2(history_path, history_path.with_suffix(".jsonl.bak"))
            except OSError:
                pass
        atomic_write_text(history_path, content, encoding="utf-8")
        try:
            digest = hashlib.sha256(history_path.read_bytes()).digest()
            _INDEX_CACHE[key] = (digest, tuple(copy.copy(e) for e in entries))
        except OSError:
            _INDEX_CACHE.pop(key, None)


def _load_index() -> list[HistoryEntry]:
    return _load_index_at(HISTORY_PATH)


def _save_index(entries: list[HistoryEntry], backup: bool = True) -> None:
    _save_index_at(HISTORY_PATH, entries, backup=backup)


def _derive_from_run(run_dir: Path) -> HistoryEntry | None:
    """Build a history entry by reading the authoritative run artifacts."""
    if not run_dir.exists() or not run_dir.is_dir():
        return None
    run_id = run_dir.name

    manifest, manifest_corrupt = _read_json_artifact(run_dir / "manifest.json")
    request, request_corrupt = _read_json_artifact(run_dir / "request.json")
    plan, plan_corrupt = _read_json_artifact(run_dir / "plan.json")
    approvals, approvals_corrupt = _read_json_artifact(run_dir / "approvals.json")
    profile, profile_corrupt = _read_json_artifact(run_dir / "project-profile.json")
    decision, decision_corrupt = _read_json_artifact(run_dir / "decision.json")
    gates, gates_corrupt = _read_json_artifact(run_dir / "gates.json")

    any_corrupt = (
        manifest is None
        or manifest_corrupt
        or request_corrupt
        or plan_corrupt
        or approvals_corrupt
        or profile_corrupt
        or decision_corrupt
        or gates_corrupt
    )

    manifest_data = manifest or {}
    request_data = request or {}
    created_at = str(manifest_data.get("created_at", ""))

    entry = HistoryEntry(
        run_id=run_id,
        created_at=created_at,
        updated_at=created_at,
        integrity_status="CORRUPT" if any_corrupt else "VALID",
    )
    entry.mission_id = str(request_data.get("request_id", ""))
    if profile:
        entry.project_id = str(profile.get("project_id", ""))
        entry.project_name = str(profile.get("project_name", ""))
        entry.source_root_display = str(profile.get("source_root", ""))
        entry.project_profile = str(profile.get("detected_profile", ""))
    if approvals:
        history_items = approvals.get("history")
        if isinstance(history_items, list):
            for h in history_items:
                if isinstance(h, dict) and h.get("plan_sha256"):
                    entry.plan_sha256 = str(h["plan_sha256"])
                    break
        elif history_items is not None:
            entry.integrity_status = "CORRUPT"
        if not entry.plan_sha256 and isinstance(approvals.get("plan_sha256"), str):
            entry.plan_sha256 = approvals["plan_sha256"]
    if not entry.plan_sha256 and plan and isinstance(plan.get("plan_sha256"), str):
        entry.plan_sha256 = plan["plan_sha256"]
    if gates:
        results = gates.get("results", [])
        if isinstance(results, list):
            entry.gates_passed = sum(
                1 for g in results if isinstance(g, dict) and g.get("passed")
            )
            entry.gates_failed = sum(
                1 for g in results if isinstance(g, dict) and not g.get("passed")
            )
        else:
            entry.integrity_status = "CORRUPT"
    if decision:
        raw_decision = decision.get("decision")
        entry.decision = str(raw_decision) if raw_decision is not None else None
        entry.policy_id = str(decision.get("policy_id", ""))
        entry.decision_path = str(run_dir / "decision.json")
        reason = decision.get("reason", "")
        if isinstance(reason, str) and reason.startswith("SOURCE_BASELINE_CHANGED"):
            entry.integrity_status = "CORRUPT"
    entry.final_state = str(manifest_data.get("status", "UNKNOWN"))
    # Corrupt detection: manifest present but decision references missing file.
    if entry.decision and entry.decision_path and not Path(entry.decision_path).exists():
        entry.integrity_status = "CORRUPT"
    return entry


class RunHistory:
    def __init__(self, runs_dir: Path | None = None):
        if runs_dir is None:
            self.runs_dir = Path(RUNS_DIR)
            self.history_path = (
                HISTORY_PATH
                if HISTORY_PATH != RUNS_DIR / "history.jsonl"
                else self.runs_dir / "history.jsonl"
            )
        else:
            self.runs_dir = Path(runs_dir)
            self.history_path = self.runs_dir / "history.jsonl"

    # -- indexing ------------------------------------------------------
    def index_run(self, run_id: str) -> HistoryEntry | None:
        run_dir = self.runs_dir / run_id
        if not run_dir.exists():
            return None
        entry = _derive_from_run(run_dir)
        if entry is None:
            return None
        lock = _lock_for_index(self.history_path)
        with lock:
            entries = _load_index_at(self.history_path)
            replaced = False
            for i, e in enumerate(entries):
                if e.run_id == run_id:
                    entries[i] = entry
                    replaced = True
                    break
            if not replaced:
                entries.append(entry)
            _save_index_at(self.history_path, entries, backup=False)
        return entry

    def list_entries(
        self,
        *,
        project: str | None = None,
        profile: str | None = None,
        state: str | None = None,
        decision: str | None = None,
        since: str | None = None,
        limit: int | None = None,
    ) -> list[HistoryEntry]:
        entries = _load_index_at(self.history_path)
        if project:
            entries = [e for e in entries if e.project_id == project]
        if profile:
            entries = [e for e in entries if e.project_profile == profile]
        if state:
            entries = [e for e in entries if e.final_state == state]
        if decision:
            entries = [e for e in entries if e.decision == decision]
        if since:
            entries = [e for e in entries if (e.created_at or "") >= since]
        entries.sort(key=lambda e: e.created_at)
        if limit:
            entries = entries[-limit:]
        return entries

    def show(self, run_id: str) -> dict[str, Any] | None:
        for e in _load_index_at(self.history_path):
            if e.run_id == run_id:
                run_dir = self.runs_dir / run_id
                detail: dict[str, Any] = e.to_dict()
                detail["artifacts"] = (
                    sorted(p.name for p in run_dir.iterdir() if p.is_file())
                    if run_dir.exists()
                    else []
                )
                return detail
        return None

    # -- verify / rebuild ---------------------------------------------
    def verify(self) -> dict[str, Any]:
        entries = _load_index_at(self.history_path)
        corrupt: list[str] = []
        checked = 0
        for e in entries:
            if e.integrity_status == "CORRUPT" and e.run_id.startswith("<"):
                corrupt.append(e.run_id)
                continue
            run_dir = self.runs_dir / e.run_id
            if not run_dir.exists():
                e.integrity_status = "CORRUPT"
                corrupt.append(e.run_id)
                continue
            checked += 1
            derived = _derive_from_run(run_dir)
            if derived is None or derived.integrity_status == "CORRUPT":
                e.integrity_status = "CORRUPT"
                corrupt.append(e.run_id)
                continue
            # Corruption: an indexed decision exists but the on-disk
            # decision artifact is missing (tampered/removed run).
            if e.decision and not (run_dir / "decision.json").exists():
                e.integrity_status = "CORRUPT"
                corrupt.append(e.run_id)
                continue
            if e.integrity_status == "CORRUPT":
                corrupt.append(e.run_id)
        return {
            "indexed": len(entries),
            "checked": checked,
            "corrupt": corrupt,
            "integrity_status": "VALID" if not corrupt else "CORRUPT",
        }

    def rebuild(self) -> dict[str, Any]:
        """Rescan all run directories, validate, and rewrite the index."""
        entries: list[HistoryEntry] = []
        corrupt: list[str] = []
        if self.runs_dir.exists():
            for run_dir in sorted(self.runs_dir.iterdir()):
                if not run_dir.is_dir() or not run_dir.name.startswith("TK-"):
                    continue
                derived = _derive_from_run(run_dir)
                if derived is None:
                    derived = HistoryEntry(run_id=run_dir.name, integrity_status="CORRUPT")
                if derived.integrity_status == "CORRUPT":
                    corrupt.append(run_dir.name)
                entries.append(derived)
        _save_index_at(self.history_path, entries, backup=True)
        return {
            "rebuilt": len(entries),
            "corrupt": corrupt,
            "integrity_status": "VALID" if not corrupt else "CORRUPT",
        }


def index_run(run_id: str) -> HistoryEntry | None:
    return RunHistory().index_run(run_id)


def history_verify() -> dict[str, Any]:
    return RunHistory().verify()


def history_rebuild() -> dict[str, Any]:
    return RunHistory().rebuild()
