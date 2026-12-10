"""Append-only SQLite event store + minimal state machine (task 5).

This is the AUDIT event store of THEKEY Core: every governed action emits an
integrity-checked event appended to a SQLite database. Events are hash-chained
(each record commits the SHA-256 of the previous event body) so the log is
tamper-evident. The existing ``StateMachine`` remains the authoritative run-state
machine; this module is the durable, queryable audit trail that backs it.

No model output may write here directly -- only the deterministic orchestrator
appends events. Reads are unrestricted (audit).

Concurrency and Windows safety:
* Connections configure ``WAL``, ``synchronous=NORMAL``, and ``busy_timeout`` so
  concurrent writers across threads and processes wait cleanly instead of failing
  with spurious ``database is locked`` errors.
* ``append()`` wraps ``prev_hash`` lookup + ``INSERT`` inside an explicit
  ``BEGIN IMMEDIATE`` transaction, eliminating linearizability races on
  ``(seq, prev_hash)``.
* ``EventStore`` implements the context-manager protocol (``with EventStore(...)``)
  and deterministic ``close()`` so SQLite descriptors are released before
  temporary directories are removed on Windows.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from types import TracebackType
from typing import Any

_DB_LOCKS_GUARD = threading.Lock()
_DB_LOCKS: dict[str, threading.RLock] = {}
_GENESIS_HASH = "0" * 64


def _utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _lock_for_db(db_path: Path) -> threading.RLock:
    key = str(db_path.resolve())
    with _DB_LOCKS_GUARD:
        lock = _DB_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _DB_LOCKS[key] = lock
        return lock


class EventStore:
    """Append-only, hash-chained event store backed by SQLite."""

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = _lock_for_db(self.db_path)
        self._closed = False
        conn = sqlite3.connect(
            str(self.db_path),
            timeout=30.0,
            isolation_level=None,
            check_same_thread=False,
        )
        try:
            with self._lock:
                conn.execute("PRAGMA busy_timeout=30000;")
                conn.execute("PRAGMA journal_mode=WAL;")
                conn.execute("PRAGMA synchronous=NORMAL;")
                conn.execute("PRAGMA foreign_keys=ON;")
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS events (
                        seq         INTEGER PRIMARY KEY AUTOINCREMENT,
                        event_type  TEXT NOT NULL,
                        run_id      TEXT NOT NULL,
                        actor       TEXT NOT NULL,
                        prev_hash   TEXT NOT NULL,
                        body_hash   TEXT NOT NULL,
                        payload     TEXT NOT NULL,
                        created_at  TEXT NOT NULL
                    );
                    """
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_events_run ON events(run_id);"
                )
        except BaseException:
            conn.close()
            raise
        self._conn: sqlite3.Connection | None = conn

    @property
    def closed(self) -> bool:
        return self._closed

    def __enter__(self) -> EventStore:
        self._require_conn()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass

    def _require_conn(self) -> sqlite3.Connection:
        conn = self._conn
        if self._closed or conn is None:
            raise sqlite3.ProgrammingError("Cannot operate on a closed EventStore")
        return conn

    def _begin_immediate(self, conn: sqlite3.Connection, max_retries: int = 8) -> None:
        for attempt in range(max_retries):
            try:
                conn.execute("BEGIN IMMEDIATE")
                return
            except sqlite3.OperationalError as exc:
                msg = str(exc).lower()
                if ("locked" in msg or "busy" in msg) and attempt + 1 < max_retries:
                    time.sleep(0.01 * (attempt + 1))
                    continue
                raise

    def append(
        self,
        event_type: str,
        run_id: str,
        actor: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        body = json.dumps(payload, sort_keys=True, ensure_ascii=False)
        body_hash = _sha256_text(body)
        created_at = _utcnow()

        with self._lock:
            conn = self._require_conn()
            self._begin_immediate(conn)
            try:
                prev_hash = self._last_body_hash_unlocked(conn)
                cur = conn.execute(
                    "INSERT INTO events "
                    "(event_type, run_id, actor, prev_hash, body_hash, payload, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (event_type, run_id, actor, prev_hash, body_hash, body, created_at),
                )
                seq = cur.lastrowid
                conn.execute("COMMIT")
            except BaseException:
                if conn.in_transaction:
                    try:
                        conn.execute("ROLLBACK")
                    except sqlite3.Error:
                        pass
                raise

        return {
            "seq": seq,
            "event_type": event_type,
            "run_id": run_id,
            "actor": actor,
            "prev_hash": prev_hash,
            "body_hash": body_hash,
            "payload": payload,
            "created_at": created_at,
        }

    @staticmethod
    def _last_body_hash_unlocked(conn: sqlite3.Connection) -> str:
        row = conn.execute(
            "SELECT body_hash FROM events ORDER BY seq DESC LIMIT 1"
        ).fetchone()
        return row[0] if row else _GENESIS_HASH

    def _last_body_hash(self) -> str:
        with self._lock:
            conn = self._require_conn()
            return self._last_body_hash_unlocked(conn)

    def events(self, run_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._require_conn()
            if run_id is None:
                cur = conn.execute(
                    "SELECT seq, event_type, run_id, actor, prev_hash, "
                    "body_hash, payload, created_at "
                    "FROM events ORDER BY seq ASC"
                )
            else:
                cur = conn.execute(
                    "SELECT seq, event_type, run_id, actor, prev_hash, "
                    "body_hash, payload, created_at "
                    "FROM events WHERE run_id = ? ORDER BY seq ASC",
                    (run_id,),
                )
            return [
                {
                    "seq": seq,
                    "event_type": et,
                    "run_id": rid,
                    "actor": actor,
                    "prev_hash": prev,
                    "body_hash": bhash,
                    "payload": json.loads(payload),
                    "created_at": ts,
                }
                for seq, et, rid, actor, prev, bhash, payload, ts in cur
            ]

    def verify_chain(self) -> dict[str, Any]:
        """Re-walk the chain; confirm each event's prev_hash matches the body
        hash of the preceding event. Returns an integrity report."""
        prev_expected = _GENESIS_HASH
        breaks: list[dict[str, Any]] = []
        event_count = 0
        sha256 = hashlib.sha256

        with self._lock:
            conn = self._require_conn()
            cur = conn.execute(
                "SELECT seq, prev_hash, body_hash, payload FROM events ORDER BY seq ASC"
            )
            for seq, prev, bhash, payload in cur:
                event_count += 1
                if prev != prev_expected:
                    breaks.append(
                        {
                            "seq": seq,
                            "expected_prev": prev_expected,
                            "found_prev": prev,
                        }
                    )
                computed_body_hash = sha256(payload.encode("utf-8")).hexdigest()
                if computed_body_hash != bhash:
                    breaks.append(
                        {
                            "seq": seq,
                            "expected_body_hash": computed_body_hash,
                            "found_body_hash": bhash,
                        }
                    )
                prev_expected = bhash

        return {
            "event_count": event_count,
            "integrity_status": "VALID" if not breaks else "BROKEN",
            "breaks": breaks,
        }

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            conn = self._conn
            self._closed = True
            self._conn = None
            if conn is not None:
                try:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
