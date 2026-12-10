# Threat model — THEKEY 0.2.0

> Spanish version: [THREAT_MODEL.md](THREAT_MODEL.md)

This document is honest and technical; it makes no absolute claims about
THEKEY's security. THEKEY is a small core for governed code transactions.

## Realistic security objectives

- Make an automated code change **reproducible and auditable**.
- Never modify the original source in the canonical governed flow (workflow
  isolation).
- Require pre-execution adversarial review (`CHECKMATE`), scoped authorization,
  and policy verification before resolving physical handlers.
- Make a failed mandatory gate stop the release deterministically.
- Let the evidence detect accidental or post-run tampering on disk.

## Protected assets

- The original source of the project under change (read-only for the canonical
  governed flow).
- Per-run authoritative state, RBAC v2 receipts, and evidence artifacts
  (`runs/<RUN_ID>/`, plus the derived index `runs/history.jsonl`).
- The append-only, hash-chained SQLite event store (`.thekey/events.db`) and
  repo-local HMAC record-integrity key (`.thekey/evidence.key`).
- Gate policies, JSON Schemas, explicit grants, and phase contracts
  ([governance/policies/](governance/policies/),
  [governance/schemas/](governance/schemas/),
  [governance/demo-authorizations/](governance/demo-authorizations/), and
  [phases/](phases/)).

## Trust boundaries

- **Inside:** the THEKEY process, the isolated workspace
  (`workspaces/<RUN_ID>/`), governed transaction receipts, and the
  schema-validated local policy.
- **Outside:** the host system, other processes, the network, the user running
  the tool, external providers (e.g. NPSC as an adapter).

THEKEY trusts that the host system is not compromised. That boundary is out of
its scope.

## Relevant attack surface

- Tampering with the policy, authorization receipts, or run parameters.
- Attempting physical handler dispatch with a disallowed role or a `CHECKMATE`
  verdict other than `PASS`.
- Writing outside the isolated workspace (path escape or symlinks).
- Altering evidence artifacts or the run-history index after the run.
- Injection through the read-only adapter (untrusted input).
- Environment misconfiguration (Python, permissions, `PATH`).

## Plausible threats

- **T1 — Write outside the workspace:** a path defect could write outside the
  isolated space. Current mitigation: the workspace manager authorizes paths
  relative to `workspaces/<RUN_ID>/` and rejects escapes; the original source is
  never touched by design in the governed flow.
- **T2 — Evidence forgery:** an actor with disk access could rewrite artifacts.
  Current mitigation: SHA-256 digests in `artifact-hashes.json`, records signed
  with repo-local HMAC-SHA256, and a hash-chained event store; verification
  (`thekey evidence verify --run-id <RUN_ID>` and `thekey history verify`)
  detects mismatches. It does not protect against an attacker with full control
  of both the disk and `.thekey/evidence.key`.
- **T3 — Weak or divergent policy:** a misconfigured policy could relax gates.
  Current mitigation: `PolicyEngine` validates against
  `governance/schemas/policy.schema.json`, binds `policy_bundle_hash` into the
  action context, and never offsets a failed mandatory gate. It still depends on
  the policy loaded by the operator.
- **T4 — Untrusted input via adapter:** a read-only adapter could receive
  manipulated data. Current mitigation: the adapter is read-only and does not
  execute the provider; input validation is the consumer's responsibility.
- **T5 — Role escalation at action dispatch:** an actor other than `EXECUTOR` or
  lacking valid receipts might attempt to invoke a physical handler. Current
  mitigation: `rbac_guard.enforce_action_context` fails closed before resolving
  any handler.

## Present mitigations

- Workflow isolation (controlled workspace per `run_id`).
- Deterministic policy authorization (plan hash bound to an explicit grant,
  `CHECKMATE` receipt, and `policy_bundle_hash`, with no implicit interactive
  approval).
- Fail-closed RBAC v2 guard before physical handler resolution.
- Append-only, hash-chained SQLite event store (`.thekey/events.db`) plus atomic
  per-run state (`runs/<RUN_ID>/state.json`).
- SHA-256 digests of principal artifacts and repo-local HMAC-SHA256 signatures
  on evidence records.
- Limited, honest secret scan over the workspace (`SCAN_SECRETS`) and
  entropy/signature scanning in CI (`scripts/ci/secret_entropy.py`).
- Reproducible verification of build + tests in isolation.

## Mitigations not yet present

- External cryptographic human identities (PKI / hardware tokens).
- Process isolation via container or VM (not yet implemented).
- Distributed multi-developer locking (per-run state isolates concurrent local
  runs on one host, but does not coordinate across machines).
- Exhaustive secret scanning (not a replacement for dedicated tools).
- Evidence signing with an external key held off-host (KMS / HSM).

## Explicit limitations

THEKEY **does not provide OS-level sandboxing**. The isolation is **workflow
isolation**: the code runs on the same host as the user. It must not be
presented as an OS security boundary.

## Relationship between workflow isolation and absence of OS sandbox

Workflow isolation protects the **original source** and bounds **where changes
are written**. It does not isolate the process from the operating system: a
compromised workspace shares the privileges of the user running THEKEY. Anyone
needing OS isolation should run THEKEY inside their own sandbox (container, VM,
restricted account).

## Evidence integrity and its assumptions

Integrity relies on:
- the event store, the local `.thekey/evidence.key`, and artifacts not being
  coordinately rewritten after the run;
- the hashes being computed over the real content;
- the applied policy being the expected one.

If an attacker controls the disk or the policy, the evidence can be regenerated
coherently and detection fails. Therefore the evidence is **auditable**,
not **tamper-proof**.

## Threats from the optional read-only adapter

NPSC and other external adapters are read-only and optional. They are not part
of the core. One threat is a poorly written adapter injecting data into the
core's input. Mitigation: the adapter does not execute the provider and the core
validates what it consumes. NPSC is not integrated into the core.

## Misconfiguration risks

- Running THEKEY with unnecessary administrator privileges.
- Using a policy that omits mandatory gates.
- Skipping review of secret-scan findings before releasing.
- Mixing runtime state (`.thekey/`, `runs/`, `workspaces/`) into the project's
  version control.

## Residual risks

- Dependence on host-system integrity.
- Simplified local authorization identity and repo-local HMAC key.
- Limited secret-scan coverage.
- No guarantee against an attacker with full environment control.

## Out of scope

- Built-in container or VM process isolation inside THEKEY.
- Multi-tenant enterprise authorization.
- Remote agent execution.
- Integration of NPSC into the core.

## References

- [SECURITY.md](SECURITY.md)
- [GOVERNANCE.md](GOVERNANCE.md) / [THEKEY_CONTRACT.md](THEKEY_CONTRACT.md)
- [README.en.md](README.en.md)
