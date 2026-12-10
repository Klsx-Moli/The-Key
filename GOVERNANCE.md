# Governance

THEKEY Core separates **control plane** from **execution plane**. The control
plane validates, enforces pre-execution authorization, executes privileged
operations, records evidence, and changes authoritative state. The execution
plane may request work inside bounded workspaces but never persists
authoritative state or evidence directly.

## Control plane

* Run Coordinator (`src/thekey/main.py`)
* State Machine (`src/thekey/state_machine.py`)
* Policy Engine (`src/thekey/policies.py`)
* RBAC v2 Fail-Closed Guard (`src/thekey/rbac_guard.py`)
* CHECKMATE Pre-Execution Adversarial Review (`CheckmateReviewReceipt`)
* Context Builder (`src/thekey/context_builder.py`)
* Output Validator (`src/thekey/output_validator.py`)
* Approval Handler (`src/thekey/roles/approver.py`)
* Evidence Manager & Append-Only Event Store (`src/thekey/evidence.py`, `src/thekey/event_store.py`)
* Release Decision Engine (`src/thekey/decisions.py`)
* Recovery Controller (`src/thekey/recovery.py`)

## Execution plane

* Planner (`src/thekey/roles/planner.py`)
* Executor (`src/thekey/roles/executor.py`)
* Verifier (`src/thekey/roles/verifier.py`)
* Workspace Manager (`src/thekey/workspaces.py`)
* Closed action handlers (`src/thekey/actions.py`)
* Safe command handlers (`src/thekey/command_registry.py`)

## Role separation

Permissions declared across `phases/phase-*.yaml`:

| Role | Reads original | Reads workspace | Writes workspace | Approves | Decides |
|------|---------------|-----------------|------------------|----------|---------|
| PLANNER | yes | no | no | no | no |
| EXECUTOR | yes | yes | yes (workspace only) | no | no |
| VERIFIER | no | yes | no | no | no |
| APPROVER | no | no | no | yes | yes |

The **Executor never modifies the policy, framework, original source, or
approvals**. The **Verifier never modifies product code, weakens tests, or
repairs the implementation**. The **Approver never implements changes**.

## Pre-execution RBAC v2 and CHECKMATE enforcement

Before any physical action handler is resolved (`actions.dispatch`),
`rbac_guard.enforce_action_context` validates a typed `ActionContext`
([governance/schemas/action-context.schema.json](governance/schemas/action-context.schema.json)):

1. Only `Role.EXECUTOR` is permitted to invoke physical handlers; any other role
   is rejected with `ROLE_NOT_ALLOWED` before handler lookup.
2. `CHECKMATE` performs pre-execution adversarial risk review without physical
   writes ([governance/schemas/checkmate-review-receipt.schema.json](governance/schemas/checkmate-review-receipt.schema.json));
   verdicts `FAIL`, `DEFER`, or `PENDING` veto execution deterministically.
3. The requested `action_id` must be explicitly listed in the bound
   `SovereignAuthorizationReceipt`
   ([governance/schemas/sovereign-authorization-receipt.schema.json](governance/schemas/sovereign-authorization-receipt.schema.json)),
   and the `PolicyEngine` `policy_bundle_hash` must match the active
   `GovernedTransaction`
   ([governance/schemas/governed-transaction.schema.json](governance/schemas/governed-transaction.schema.json)).

## Decision ownership

The Release Decision Engine — not any individual role, and not the HY3 operator —
owns the final `RELEASE_ELIGIBLE` / `BLOCKED` decision. It is a deterministic
function of `(mandatory gates, required evidence, policy)` bound by a
tamper-evident `review_token`
([governance/schemas/review_decision.schema.json](governance/schemas/review_decision.schema.json)).

## Why implementation and verification are separate

If the same actor implements and verifies, a defect can be hidden by a
self-approved gate. Separating Executor from Verifier makes the gate result
trustworthy: the verifier reads the workspace and the diff, runs the gates, and
reports what it observes — it cannot silently "fix" a failing test.

## Schemas, policies, and phase contracts

* **JSON Schemas (`11` files in [governance/schemas/](governance/schemas/)):**
  `action-context.schema.json`, `actor_context.schema.json`,
  `checkmate-review-receipt.schema.json`, `execution_evidence.schema.json`,
  `governed-transaction.schema.json`, `mission.schema.json`,
  `operator-turn.schema.json`, `phase-contract.schema.json`,
  `policy.schema.json`, `review_decision.schema.json`, and
  `sovereign-authorization-receipt.schema.json`.
* **Canonical policy:** [governance/policies/local-python-demo.yaml](governance/policies/local-python-demo.yaml),
  validated against [governance/schemas/policy.schema.json](governance/schemas/policy.schema.json).
* **Scoped demo grant:** [governance/demo-authorizations/build-week-judge-mode-v1.json](governance/demo-authorizations/build-week-judge-mode-v1.json)
  (`production_reuse: false`, `ISOLATED_RUN_WORKSPACE_ONLY`).
* **Phase contracts (`9` templates in [phases/](phases/)):**
  `phase-01-create-run.yaml` through `phase-07-decide.yaml`, validated against
  [governance/schemas/phase-contract.schema.json](governance/schemas/phase-contract.schema.json).

## Minimal framework-change process

Changing the state machine, validator, or contract schema requires:

1. A GitHub issue describing the change and its governance impact.
2. Updated JSON Schema + tests (`pytest -q`).
3. Passing CI governance gates (`parity_gate.py`, `docs_claims.py`,
   `version_parity.py`, `secret_entropy.py`).
4. A [CHANGELOG.md](CHANGELOG.md) entry and review by a maintainer.

Framework changes MUST NOT grant the model the ability to write authoritative
state or evidence directly.

See [THEKEY_CONTRACT.md](THEKEY_CONTRACT.md),
[docs/architecture/README.md](docs/architecture/README.md),
[THREAT_MODEL.md](THREAT_MODEL.md), and [SECURITY.md](SECURITY.md).
