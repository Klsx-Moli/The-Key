# Architecture

**THEKEY — THE KING OF CHECKMATE**

**Governed Codex Transactions for Coding Agents**

THEKEY is the product and governed-transaction core. THE KING orchestrates
phases and context, but cannot approve itself or bypass the PolicyEngine.
CHECKMATE performs adversarial pre-execution review: it analyzes risk and emits
a verdict, but performs no physical writes. Codex with GPT-5.6 is the agent used
to analyze, build, test, and improve the project.

`THEKEY Core Governed Run` is a legacy technical label, not the current public
brand. The corresponding implementation splits authority between a **control
plane** (the orchestrator that validates and persists) and an **execution
plane** (the roles that request and perform work).

```
                         ┌─────────────────────────────┐
   thekey CLI ─────────► │ THE KING / Run Coordinator   │  (control plane)
                         │  - validates every step      │
                         │  - applies state transitions │
                         │  - writes evidence + state   │
                         └──────┬───────────┬───────────┘
                                │           │
              ┌─────────────────┘           └─────────────────┐
              ▼                                               ▼
   ┌──────────────────┐                        ┌──────────────────────┐
   │ State Machine     │                        │ Context Builder       │
   │ (legal transitions│                        │ (minified state,      │
   │  + SHA-256 chain) │                        │  token budgets,       │
   └──────────────────┘                        │  no chat history)     │
                                               └──────────┬───────────┘
                                                          │ builds context
                                                          ▼
                                               ┌──────────────────────┐
                                               │ HY3 Operator (opt.)   │
                                               │  stateless phase agent│
                                               │  returns restricted   │
                                               │  YAML only            │
                                               └──────────┬───────────┘
                                                          │ restricted YAML
                                                          ▼
                                               ┌──────────────────────┐
                                               │ Output Validator       │
                                               │  (terminator, schema,  │
                                               │   binding, role,       │
                                               │   action, transition)  │
                                               └──────────────────────┘

   Execution plane (request work, never persist):
     PLANNER → EXECUTOR → VERIFIER            APPROVER (decision owner)

   Adversarial review + fail-closed dispatch before physical execution:
     CHECKMATE → risk analysis + verdict       (no physical writes)
     RBAC Guard → ActionContext + Sovereign Grant + PolicyEngine bundle hash
```

## Authoritative state and audit logs

* `runs/<RUN_ID>/state.json` — per-run atomic, canonical, SHA-256 hashed state
  written by `RunCoordinator` (with `state.previous.json`,
  `state-transitions.jsonl`, and `state-history.jsonl` holding recent validated
  events, max 3 injected into context), enabling concurrent local runs without
  shared-file contention.
* `.thekey/state.json` — default standalone `StateMachine` state location when
  not bound to a run directory.
* `.thekey/events.db` — append-only, hash-chained SQLite audit trail written by
  the control plane (`EventStore`).
* `runs/history.jsonl` — derived run-history index verified against on-disk run
  artifacts via `python -m thekey history verify`.

## Evidence and pre-execution receipts

* `runs/<RUN_ID>/evidence/*.json` — one atomic record per produced artifact,
  carrying the artifact SHA-256 and a repo-local HMAC-SHA256 signature
  (`.thekey/evidence.key`).
* `runs/<RUN_ID>/artifact-hashes.json` — SHA-256 digests of principal artifacts,
  verified via `python -m thekey evidence verify --run-id <RUN_ID>`.
* `runs/<RUN_ID>/checkmate-review-receipt.json`,
  `sovereign-authorization-receipt.json`, and `governed-transaction.json` —
  pre-execution RBAC v2 receipts validated fail-closed by
  `rbac_guard.enforce_action_context` before any physical handler is resolved.
* Sealed artifacts (`changes.diff`, `baseline.json`, `approvals.json`) are
  re-checked before the release decision; tampering blocks the run.

## Policy as code and phase contracts

* [governance/policies/local-python-demo.yaml](../../governance/policies/local-python-demo.yaml)
  validated against
  [governance/schemas/policy.schema.json](../../governance/schemas/policy.schema.json).
* Phase contract templates in [phases/](../../phases/) (`phase-01-create-run`
  through `phase-07-decide`) validated against
  [governance/schemas/phase-contract.schema.json](../../governance/schemas/phase-contract.schema.json).
* Transaction, receipt, mission, and decision schemas in
  [governance/schemas/](../../governance/schemas/).
* An invalid policy stops execution (`INVALID_POLICY`, exit code `4`) and never
  executes the plan.

See [GOVERNANCE.md](../../GOVERNANCE.md) for role separation and decision
ownership, [THEKEY_CONTRACT.md](../../THEKEY_CONTRACT.md) for actor commitments,
[THREAT_MODEL.md](../../THREAT_MODEL.md) for trust boundaries, and
[docs/demo/README.md](../demo/README.md) for the canonical demo walkthrough.
