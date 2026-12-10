# Status

| Item | Status |
|------|--------|
| Release version | 0.2.0 |
| Canonical demo | PASS (`RELEASE_ELIGIBLE` via `python -m thekey demo`) |
| Blocked demos | PASS (`invalid_policy` / `failed_gate` / `tampered_evidence` / `missing_input` via `python -m thekey demo --blocked --blocked-mode <MODE>`) |
| Tests | PASS (196+ automated tests across unit, integration, RBAC v2, and E2E suites; verify with `pytest -q`) |
| Governance schemas & phase contracts | PASS (11 JSON Schemas in `governance/schemas/`, `local-python-demo.yaml`, and 9 phase contracts in `phases/`) |
| Original demo | Intentionally broken, unchanged (`examples/demo_app/calculator.py`) |
| Historical THEKEY path | Read-only, unmodified |
| Evidence & history verification | Enforced (`thekey evidence verify --run-id <RUN_ID>` and `thekey history verify`) |
| CLI | Implemented with stable exit codes (`thekey`, `thekey-mimo`, `python -m thekey`, `python -m thekey.launchers.mimo_launcher`) |
| Application inspection | PASS (read-only profile + CHECKMATE + policy via `thekey project inspect`) |
| Application diagnostics | PASS (compile/pytest findings, redacted output via `thekey project verify`) |
| Bounded repair | PASS (isolated gates, consent, backup, reverify, rollback via `thekey project repair`) |
| Frozen Windows repair E2E | PASS (`REPAIRED_AND_VERIFIED`) |
| Portable package manifest | PASS (124/124 file hashes verified in `BUILD_MANIFEST.json`, 0 mismatches; see [PORTABLE_ARTIFACT_REPORT.md](artifacts/build-week/release/PORTABLE_ARTIFACT_REPORT.md)) |

This file is a human-readable snapshot. Authoritative per-run state lives in
`runs/<RUN_ID>/state.json` alongside per-run artifacts under `runs/<RUN_ID>/`,
`runs/history.jsonl` indexes completed runs, and `.thekey/` stores the
hash-chained SQLite audit log (`events.db`), local HMAC evidence-signing key
(`evidence.key`), and default standalone state file (`state.json`).
