"""Performance, concurrency, and cross-platform reliability tests (2026-12-10).

Covers:
1. Real multi-thread and multi-process SQLite concurrency on ``EventStore``
   (``BEGIN IMMEDIATE`` hash-chain linearizability + ``WAL`` + ``busy_timeout``).
2. Deterministic SQLite descriptor closure (context manager, idempotent
   ``close()``, post-close guard, clean directory deletion for Windows safety).
3. ``io_atomic`` temp-file hygiene on serialization/encoding/fsync/rename errors
   and transient ``PermissionError`` retry semantics on Windows.
4. ``PolicyEngine`` compiled JSON Schema + policy caching, defensive cloning
   against caller mutation, and immediate cache invalidation on disk edits
   (including same-size sub-millisecond overwrites and Draft 2020-12 schemas).
5. Streaming ``sha256_file`` on empty and multi-megabyte files with bounded
   Python heap memory, thread-safe ``evidence.key`` initialization, ephemeral
   directory pruning in ``WorkspaceManager`` / ``RecoveryController``, and
   explicit corruption detection in ``Run`` / ``RunHistory``.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
import tracemalloc
from pathlib import Path

import pytest

from thekey import io_atomic
from thekey.config import POLICY_SCHEMA_FILE
from thekey.errors import (
    InvalidArgumentsError,
    InvalidEvidenceError,
    InvalidPolicyError,
    TheKeyError,
    UnauthorizedPathError,
)
from thekey.event_store import EventStore
from thekey.evidence import (
    EvidenceManager,
    EvidenceRecord,
    sha256_file,
    verify_record_signature,
)
from thekey.history import RunHistory
from thekey.io_atomic import atomic_write_json, atomic_write_text
from thekey.policies import PolicyEngine
from thekey.recovery import RecoveryController
from thekey.runs import RunManager, RunRequest
from thekey.state_machine import StateMachine
from thekey.workspaces import WorkspaceManager


# ---------------------------------------------------------------------------
# 1. EventStore concurrency & deterministic descriptor lifecycle
# ---------------------------------------------------------------------------
def test_event_store_multithreaded_append_preserves_hash_chain(tmp_path: Path) -> None:
    db_path = tmp_path / "mt_events.db"
    num_threads = 8
    events_per_thread = 25
    barrier = threading.Barrier(num_threads)
    errors: list[BaseException] = []

    def worker(tid: int) -> None:
        try:
            with EventStore(db_path) as store:
                barrier.wait(timeout=10.0)
                for idx in range(events_per_thread):
                    store.append(
                        "transition",
                        f"TK-MT-{tid}",
                        "orchestrator",
                        {"thread": tid, "idx": idx},
                    )
        except BaseException as exc:  # pragma: no cover - failure capture
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(t,)) for t in range(num_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30.0)

    assert not errors, f"Worker exceptions: {errors!r}"

    with EventStore(db_path) as verifier_store:
        report = verifier_store.verify_chain()
        all_events = verifier_store.events()
        run0_events = verifier_store.events(run_id="TK-MT-0")

    expected_total = num_threads * events_per_thread
    assert report == {
        "event_count": expected_total,
        "integrity_status": "VALID",
        "breaks": [],
    }
    assert [ev["seq"] for ev in all_events] == list(range(1, expected_total + 1))
    assert len({ev["prev_hash"] for ev in all_events}) == expected_total
    assert len(run0_events) == events_per_thread


def test_event_store_multiprocess_append_preserves_hash_chain(tmp_path: Path) -> None:
    db_path = tmp_path / "mp_events.db"
    src_root = Path(__file__).resolve().parents[2] / "src"
    env = os.environ.copy()
    existing_py_path = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = (
        f"{src_root}{os.pathsep}{existing_py_path}" if existing_py_path else str(src_root)
    )

    worker_code = (
        "import sys\n"
        "from pathlib import Path\n"
        "from thekey.event_store import EventStore\n"
        "db = Path(sys.argv[1])\n"
        "wid = int(sys.argv[2])\n"
        "with EventStore(db) as st:\n"
        "    for i in range(25):\n"
        "        st.append('gate', f'TK-MP-{wid}', 'verifier', {'wid': wid, 'i': i})\n"
    )

    procs = [
        subprocess.Popen(
            [sys.executable, "-c", worker_code, str(db_path), str(wid)],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for wid in range(4)
    ]
    for proc in procs:
        out, err = proc.communicate(timeout=30)
        assert proc.returncode == 0, f"Child failed: stdout={out!r} stderr={err!r}"

    with EventStore(db_path) as store:
        report = store.verify_chain()
    assert report["event_count"] == 100
    assert report["integrity_status"] == "VALID"
    assert report["breaks"] == []


def test_event_store_context_manager_and_handle_release(tmp_path: Path) -> None:
    isolated_dir = tmp_path / "sqlite_cleanup_dir"
    db_path = isolated_dir / "events.db"

    with EventStore(db_path) as store:
        assert store.closed is False
        rec = store.append("review", "TK-1", "approver", {"verdict": "PASS"})
        assert rec["seq"] == 1

    assert store.closed is True
    # Idempotent second close must never raise.
    store.close()

    with pytest.raises(sqlite3.ProgrammingError):
        store.append("review", "TK-1", "approver", {"verdict": "FAIL"})
    with pytest.raises(sqlite3.ProgrammingError):
        store.events()
    with pytest.raises(sqlite3.ProgrammingError):
        store.verify_chain()

    # On POSIX /proc/self/fd, verify zero open descriptors point into isolated_dir.
    proc_fd = Path("/proc/self/fd")
    if proc_fd.is_dir():
        open_targets: list[str] = []
        for entry in proc_fd.iterdir():
            try:
                open_targets.append(os.readlink(entry))
            except OSError:
                continue
        assert not any(str(isolated_dir) in target for target in open_targets)

    # Strict directory removal without ignore_errors proves Windows/POSIX handle hygiene.
    shutil.rmtree(isolated_dir, ignore_errors=False)
    assert not isolated_dir.exists()


def test_event_store_detects_tampered_chain(tmp_path: Path) -> None:
    db_path = tmp_path / "tamper.db"
    with EventStore(db_path) as store:
        store.append("transition", "TK-T", "orchestrator", {"step": 1})
        store.append("transition", "TK-T", "orchestrator", {"step": 2})

    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("UPDATE events SET payload = '{\"step\": 999}' WHERE seq = 1")
        conn.commit()
    finally:
        conn.close()

    with EventStore(db_path) as store:
        report = store.verify_chain()
    assert report["integrity_status"] == "BROKEN"
    assert len(report["breaks"]) == 1
    assert report["breaks"][0]["seq"] == 1


# ---------------------------------------------------------------------------
# 2. io_atomic cleanup & Windows PermissionError retry tests
# ---------------------------------------------------------------------------
def test_atomic_write_json_cleans_up_on_serialization_failure(tmp_path: Path) -> None:
    target = tmp_path / "state.json"
    atomic_write_json(target, {"version": 1})

    with pytest.raises(TypeError):
        atomic_write_json(target, {"unserializable": object()})

    assert json.loads(target.read_text(encoding="utf-8")) == {"version": 1}
    assert list(tmp_path.glob("*.tmp")) == []


def test_atomic_write_text_cleans_up_temp_on_fsync_and_encoding_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "artifact.txt"
    atomic_write_text(target, "baseline-ok")

    with pytest.raises(LookupError):
        atomic_write_text(target, "new-content", encoding="not-a-real-encoding-2026")
    assert list(tmp_path.glob("*.tmp")) == []

    with pytest.raises(UnicodeEncodeError):
        atomic_write_text(target, "café-π", encoding="ascii")
    assert list(tmp_path.glob("*.tmp")) == []

    def failing_fsync(_fd: int) -> None:
        raise OSError("simulated I/O failure during fsync")

    monkeypatch.setattr(io_atomic.os, "fsync", failing_fsync)
    with pytest.raises(OSError, match="simulated I/O failure"):
        atomic_write_text(target, "partial-write-attempt")

    assert target.read_text(encoding="utf-8") == "baseline-ok"
    assert list(tmp_path.glob("*.tmp")) == []


def test_atomic_write_text_retries_transient_permission_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "windows_locked.json"
    real_replace = os.replace
    calls = 0

    def flaky_replace(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
        nonlocal calls
        calls += 1
        if calls <= 2:
            raise PermissionError("simulated Windows Defender transient lock")
        real_replace(src, dst)

    monkeypatch.setattr(io_atomic.os, "replace", flaky_replace)
    monkeypatch.setattr(io_atomic.time, "sleep", lambda _s: None)

    atomic_write_text(target, '{"ok": true}', max_retries=5)
    assert calls == 3
    assert target.read_text(encoding="utf-8") == '{"ok": true}'
    assert list(tmp_path.glob("*.tmp")) == []

    # Exhausting retries must raise PermissionError and still leave zero .tmp files.
    monkeypatch.setattr(
        io_atomic.os,
        "replace",
        lambda _s, _d: (_ for _ in ()).throw(PermissionError("permanent lock")),
    )
    with pytest.raises(PermissionError, match="permanent lock"):
        atomic_write_text(target, '{"ok": false}', max_retries=3)

    assert target.read_text(encoding="utf-8") == '{"ok": true}'
    assert list(tmp_path.glob("*.tmp")) == []


# ---------------------------------------------------------------------------
# 3. PolicyEngine caching, defensive cloning, & on-disk invalidation
# ---------------------------------------------------------------------------
def test_policy_cache_invalidation_and_mutation_isolation(tmp_path: Path) -> None:
    pe = PolicyEngine()
    base_dict = pe.load_default().to_dict()

    policy_file = tmp_path / "custom-policy.yaml"
    import yaml

    base_dict["max_files_changed"] = 3
    policy_file.write_text(yaml.safe_dump(base_dict, sort_keys=True), encoding="utf-8")

    loaded_1 = pe.load_file(policy_file)
    hash_1 = pe.bundle_hash(loaded_1)
    assert loaded_1.max_files_changed == 3

    # Mutating returned Policy or to_dict() must NOT pollute cached template.
    loaded_1.required_gates.append("MUTATED_IN_MEMORY")
    loaded_1.to_dict()["excluded_directories"].append("mutated_dir")

    loaded_2 = pe.load_file(policy_file)
    assert "MUTATED_IN_MEMORY" not in loaded_2.required_gates
    assert pe.bundle_hash(loaded_2) == hash_1

    # Immediate same-byte-length overwrite on disk must invalidate cache instantly.
    raw_text = policy_file.read_text(encoding="utf-8")
    updated_text = raw_text.replace("max_files_changed: 3", "max_files_changed: 7")
    assert len(raw_text) == len(updated_text)
    policy_file.write_text(updated_text, encoding="utf-8")

    loaded_3 = pe.load_file(policy_file)
    assert loaded_3.max_files_changed == 7
    assert pe.bundle_hash(loaded_3) != hash_1


def test_policy_schema_cache_invalidation_and_draft202012(tmp_path: Path) -> None:
    schema_copy = tmp_path / "policy.schema.json"
    schema_data = json.loads(POLICY_SCHEMA_FILE.read_text(encoding="utf-8"))
    schema_copy.write_text(json.dumps(schema_data, indent=2), encoding="utf-8")

    pe = PolicyEngine(schema_file=schema_copy)
    valid_raw = pe.load_default().to_dict()
    valid_raw["max_files_changed"] = 5
    assert pe.validate_dict(valid_raw).max_files_changed == 5

    # Tighten schema on disk (maximum: 2) and ensure existing engine detects it.
    schema_data["properties"]["max_files_changed"]["maximum"] = 2
    schema_copy.write_text(json.dumps(schema_data, indent=2), encoding="utf-8")

    with pytest.raises(InvalidPolicyError):
        pe.validate_dict(valid_raw)

    # Also verify Draft 2020-12 schema compilation via validator_for.
    schema_202012 = dict(schema_data)
    schema_202012["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    schema_202012_path = tmp_path / "policy-202012.schema.json"
    schema_202012_path.write_text(json.dumps(schema_202012), encoding="utf-8")

    pe_2020 = PolicyEngine(schema_file=schema_202012_path)
    valid_raw["max_files_changed"] = 2
    assert pe_2020.validate_dict(valid_raw).max_files_changed == 2


# ---------------------------------------------------------------------------
# 4. Streaming SHA-256, Evidence concurrency, & Ephemeral workspace pruning
# ---------------------------------------------------------------------------
def test_sha256_file_streaming_empty_and_large_bounded_ram(tmp_path: Path) -> None:
    empty_file = tmp_path / "empty.bin"
    empty_file.write_bytes(b"")
    assert sha256_file(empty_file) == hashlib.sha256(b"").hexdigest()

    # Build a 9 MiB deterministic file without holding 9 MiB in a single buffer.
    block = b"abcd" * 16384  # 64 KiB
    repeats = 144  # 9 MiB
    expected_hasher = hashlib.sha256()
    large_file = tmp_path / "large_9mib.bin"
    with large_file.open("wb") as fh:
        for _ in range(repeats):
            fh.write(block)
            expected_hasher.update(block)
    expected_digest = expected_hasher.hexdigest()

    tracemalloc.start()
    try:
        tracemalloc.reset_peak()
        observed_digest = sha256_file(large_file)
        _, peak_bytes = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert observed_digest == expected_digest
    # Streaming digest must never allocate the 9 MiB file in Python heap.
    assert peak_bytes < 512 * 1024, f"Unexpectedly high peak heap: {peak_bytes} bytes"


def test_evidence_concurrent_signing_and_corrupt_json_detection(tmp_path: Path) -> None:
    ev_dir = tmp_path / "evidence"
    em = EvidenceManager(ev_dir)
    barrier = threading.Barrier(6)
    failures: list[BaseException] = []

    def sign_worker(idx: int) -> None:
        try:
            barrier.wait(timeout=10.0)
            rec = EvidenceRecord(
                evidence_id=f"EV-CONC-{idx}",
                kind="state-file",
                producer="orchestrator",
                artifact_path="plan.json",
                artifact_hash="a" * 64,
                summary=f"worker-{idx}",
            )
            em.record(rec)
            loaded = em.load_record(f"EV-CONC-{idx}")
            assert verify_record_signature(loaded)
        except BaseException as exc:  # pragma: no cover
            failures.append(exc)

    threads = [threading.Thread(target=sign_worker, args=(i,)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=15.0)
    assert not failures

    # Truncated JSON in evidence file must raise InvalidEvidenceError cleanly.
    (ev_dir / "EV-BROKEN.json").write_text("{truncated", encoding="utf-8")
    with pytest.raises(InvalidEvidenceError):
        em.load_record("EV-BROKEN")


def test_workspace_and_recovery_prune_ephemeral_dirs_and_tolerate_truncated_tx(
    tmp_path: Path,
) -> None:
    ws_root = tmp_path / "workspaces"
    wm = WorkspaceManager(ws_root)
    ws = wm.create("TK-REC-EPHEM")

    productive = ws / "src" / "app.py"
    productive.parent.mkdir(parents=True, exist_ok=True)
    productive.write_text("x = 42\n", encoding="utf-8")

    for ephem in (".git", "__pycache__", ".pytest_cache", ".venv", "node_modules"):
        ephem_file = ws / ephem / "junk.bin"
        ephem_file.parent.mkdir(parents=True, exist_ok=True)
        ephem_file.write_bytes(b"ephemeral-cache-bytes")

    hashes = wm.hash_workspace_files("TK-REC-EPHEM")
    assert set(hashes.keys()) == {str(Path("src") / "app.py")}
    assert hashes[str(Path("src") / "app.py")] == sha256_file(productive)

    with pytest.raises(UnauthorizedPathError):
        wm.create("../outside")

    state_dir = tmp_path / "state_dir"
    sm = StateMachine(state_file=state_dir / "state.json")
    sm.reset_to_submitted("TK-REC-EPHEM")
    sm.apply_transition("BASELINED", run_id="TK-REC-EPHEM", role="orchestrator", reason="ok")
    # Append a simulated crash-truncated trailing line to state-transitions.jsonl.
    with sm.transitions_file.open("a", encoding="utf-8") as fh:
        fh.write('{"sequence": 2, "truncated": ')

    rc = RecoveryController(sm)
    rc.wm = wm
    last_tx = rc.last_valid_transition()
    assert last_tx is not None and last_tx["to"] == "BASELINED"
    rec_res = rc.reconcile("TK-REC-EPHEM")
    assert rec_res.outcome == "RECOVERED_NO_CHANGE"
    assert set(rec_res.evidence["workspace_file_hashes"].keys()) == {
        str(Path("src") / "app.py")
    }


# ---------------------------------------------------------------------------
# 5. Run & RunHistory explicit corruption detection + read cache coherence
# ---------------------------------------------------------------------------
def test_runs_and_history_detect_corrupt_artifacts_and_index_lines(
    tmp_path: Path,
) -> None:
    runs_dir = tmp_path / "runs"
    rm = RunManager(runs_dir)

    with pytest.raises(InvalidArgumentsError):
        rm.get_run("TK-../../escape")

    run = rm.create_run(RunRequest(title="Valid run"))
    # Warm read_json cache, then mutate returned dict -> cache must remain pure.
    m1 = run.read_json("manifest.json")
    m1["status"] = "MUTATED_CALLER_COPY"
    assert run.read_json("manifest.json")["status"] == "CREATED"

    # External tampering on disk invalidates digest-keyed cache immediately.
    run.write_json(
        "decision.json",
        {
            "run_id": run.run_id,
            "decision": "RELEASE_ELIGIBLE",
            "policy_id": "local-python-demo",
            "approver_identity": "usuario",
            "reason": "ok",
            "gates": [],
            "evidence_missing": [],
        },
    )
    assert run.read_json("decision.json")["decision"] == "RELEASE_ELIGIBLE"

    with pytest.raises(TheKeyError) as missing_exc:
        run.read_json("does-not-exist.json")
    assert missing_exc.value.code == "MISSING_ARTIFACT"

    # Corrupt JSON artifact on disk must raise InvalidEvidenceError (never silent).
    (run.dir / "corrupt.json").write_text("{not-valid-json", encoding="utf-8")
    with pytest.raises(InvalidEvidenceError) as corrupt_exc:
        run.read_json("corrupt.json")
    assert corrupt_exc.value.code == "CORRUPT_ARTIFACT"

    # Index valid run, then corrupt gates.json in a second run -> verify flags CORRUPT.
    rh = RunHistory(runs_dir)
    entry_ok = rh.index_run(run.run_id)
    assert entry_ok is not None and entry_ok.integrity_status == "VALID"
    assert rh.verify()["integrity_status"] == "VALID"

    bad_run = rm.create_run(RunRequest(title="Corrupted gates run"))
    (bad_run.dir / "gates.json").write_text("{truncated-gates", encoding="utf-8")
    bad_entry = rh.index_run(bad_run.run_id)
    assert bad_entry is not None and bad_entry.integrity_status == "CORRUPT"

    v_report = rh.verify()
    assert v_report["integrity_status"] == "CORRUPT"
    assert bad_run.run_id in v_report["corrupt"]

    # Rebuild repairs index from authoritative dirs while keeping corrupt run flagged.
    rb_report = rh.rebuild()
    assert rb_report["rebuilt"] == 2
    assert bad_run.run_id in rb_report["corrupt"]

    # Appending a malformed JSONL line directly to history.jsonl must be caught on verify.
    clean_runs = tmp_path / "clean_runs"
    rm_clean = RunManager(clean_runs)
    r_clean = rm_clean.create_run(RunRequest(title="Clean"))
    rh_clean = RunHistory(clean_runs)
    rh_clean.index_run(r_clean.run_id)
    assert rh_clean.verify()["integrity_status"] == "VALID"

    with rh_clean.history_path.open("a", encoding="utf-8") as fh:
        fh.write("{corrupted-jsonl-line\n")
    v_corrupt_line = rh_clean.verify()
    assert v_corrupt_line["integrity_status"] == "CORRUPT"
    assert any(item.startswith("<corrupt-line-") for item in v_corrupt_line["corrupt"])
