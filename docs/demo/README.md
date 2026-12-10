# Canonical Demo Walkthrough

The canonical demo fixes one intentional defect in
[examples/demo_app/calculator.py](../../examples/demo_app/calculator.py):

```python
def add(a: int, b: int) -> int:
    return a - b   # DEFECT: should be addition
```

while the test expects `add(2, 3) == 5`.

## Reproduce the canonical demo

```bash
python -m thekey demo                          # positive governed run (exit 0)
python -m thekey demo --json                   # machine-readable JSON output
python -m thekey.launchers.mimo_launcher       # autonomous MiMo run (or: thekey-mimo)
python -m thekey history verify                # verify runs/history.jsonl against runs/
python -m thekey evidence verify --run-id <RUN_ID>
```

## Step by step

1. **Create run** — `RunCoordinator.create()` generates `TK-...`, writes
   `request.json`, and transitions `SUBMITTED -> BASELINED`.
2. **Baseline** — the original source is hashed (`baseline.json`) and the run
   transitions `BASELINED -> ANALYZED`.
3. **Plan** — the deterministic Planner detects `return a - b` inside `add`,
   proposes exactly one `REPLACE_EXACT_TEXT` operation
   (`return a - b` → `return a + b`) in `plan.json`, and transitions
   `ANALYZED -> PLAN_PROPOSED`. The Planner writes nothing to the source.
4. **Approve** — `CHECKMATE` emits `checkmate-review-receipt.json` (`PASS`), the
   Approver binds the plan's SHA-256 to the explicit demo grant
   ([build-week-judge-mode-v1.json](../../governance/demo-authorizations/build-week-judge-mode-v1.json))
   producing `sovereign-authorization-receipt.json`,
   `governed-transaction.json`, and `approvals.json`, and transitions
   `PLAN_PROPOSED -> PLAN_APPROVED`.
5. **Execute** — `rbac_guard.enforce_action_context` verifies `Role.EXECUTOR`,
   the `CHECKMATE` verdict, the sovereign grant, and `policy_bundle_hash` before
   handler resolution; the Executor copies the original into the isolated
   workspace `workspaces/<RUN_ID>/`, applies the replacement **only there**, and
   transitions `PLAN_APPROVED -> IMPLEMENTED`.
6. **Diff** — `changes.diff` records original (untouched) vs repaired workspace.
7. **Verify** — the Verifier runs the four mandatory gates declared in
   [local-python-demo.yaml](../../governance/policies/local-python-demo.yaml)
   (`BUILD_PASSED`, `UNIT_TESTS_PASSED`, `SECURITY_GATE_PASSED`,
   `DOCUMENTATION_GATE_PASSED`), writes `gates.json`, and transitions
   `IMPLEMENTED -> TESTED`. It never modifies workspace code.
8. **Decide** — the Release Decision Engine re-verifies sealed artifacts
   (`changes.diff`, `baseline.json`, `approvals.json`), confirms all mandatory
   gates and required evidence, writes `decision.json` with a deterministic
   `review_token`, and transitions `TESTED -> RELEASE_ELIGIBLE`.
9. **Evidence verify** — artifact digests are checked against
   `artifact-hashes.json` (`python -m thekey evidence verify --run-id <RUN_ID>`);
   any tamper blocks the run or fails verification with exit code `6`.

## What stays intact

* [examples/demo_app/calculator.py](../../examples/demo_app/calculator.py)
  remains defective (the engine never modifies the original — only the isolated
  workspace copy).
* The historical THEKEY path is never touched.

## Blocked variants

Pass `--blocked` alongside `--blocked-mode` to exercise deterministic failure
paths:

```bash
python -m thekey demo --blocked --blocked-mode invalid_policy     # policy schema failure, exit 4
python -m thekey demo --blocked --blocked-mode failed_gate        # UNIT_TESTS_PASSED fails, exit 5
python -m thekey demo --blocked --blocked-mode tampered_evidence  # changes.diff tamper detected, exit 5
python -m thekey demo --blocked --blocked-mode missing_input      # required source input missing, exit 5
```

See [THEKEY_CONTRACT.md](../../THEKEY_CONTRACT.md),
[GOVERNANCE.md](../../GOVERNANCE.md), and
[docs/architecture/README.md](../architecture/README.md).
