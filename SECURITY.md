# Security Policy — THEKEY 0.2.0

THEKEY is a governance engine for coding agents. It provides **workflow
isolation**, not an OS-level sandbox. Read [THREAT_MODEL.md](THREAT_MODEL.md)
(or [THREAT_MODEL.en.md](THREAT_MODEL.en.md)) for the full analysis.

## How to report a vulnerability

Use GitHub **private security advisories** if available in the repository, or
open a GitHub issue labeled `security` with a minimal reproduction. Do not
include live secrets, credentials, or exploit code in public issues.

There is no separate email or bug-bounty program. The repository's security
advisory / `security` issue is the real, safest available channel.

## What kinds of reports are accepted

- Bypasses of workflow isolation (writes outside the controlled
  `workspaces/<RUN_ID>/` directory).
- Bypasses of fail-closed RBAC v2 dispatch (`rbac_guard.enforce_action_context`),
  `CHECKMATE` pre-execution vetoes, or `SovereignAuthorizationReceipt` scope.
- Evidence or history tampering that escapes
  `thekey evidence verify --run-id <RUN_ID>` or `thekey history verify`.
- Secret leakage through the demo, the gates, provenance artifacts, or optional
  adapters.
- Determinism breaks in the policy authorization or gate evaluation.
- Injection through the optional read-only adapters (e.g. NPSC).

## Responsible disclosure

Please give the maintainers a reasonable time to triage and release a fix before
public disclosure. For a public preview with a single maintainer, a window of
**at least 7 days** is appreciated, but this is a request, not a contractual
SLA.

## Response times

No fixed response-time SLA is promised for this public preview. Reports are
reviewed on a best-effort basis.

## Limitations of the security model

- **No OS-level sandbox.** Code runs as a normal process; workspace isolation
  bounds *where* changes are written, not what the process can do on the host.
- **Simplified local authorization and signing keys.** Plan authorization in
  the canonical demo is deterministic and hash-bound to an explicit local grant
  (`governance/demo-authorizations/build-week-judge-mode-v1.json`), and evidence
  records are signed with a repo-local HMAC-SHA256 key (`.thekey/evidence.key`),
  not backed by external hardware/KMS or cryptographic human identities.
- **Limited secret scanning.** The `SECURITY_GATE_PASSED` (`SCAN_SECRETS`) gate
  is a regex scan over the workspace. It will miss obfuscated, encoded, or novel
  secret formats. Absence of a finding is not proof of absence of secrets.
- **No strong process isolation**, no container, no seccomp, no MAC by default.
- **External adapters are optional and read-only**; a poorly written adapter can
  still feed untrusted input into the core.

## Secret scanning in this repository

This repo ships two deterministic CI checks in `.github/workflows/tests.yml`:

1. A lightweight regex scan over source, PowerShell, Markdown, and TOML files.
2. `python scripts/ci/secret_entropy.py --root .`, which scans source, config,
   and documentation files for high-Shannon-entropy tokens and scans text and
   saved markup files (`.html`, `.htm`, `.xml`, `.txt`) for structured
   credential signatures (JWTs, PEM private keys, provider API tokens, and
   session/access token fields).

For a maintained platform control, **enable GitHub Secret Scanning and Push
Protection** in the repository settings. Those repository-level controls are the
recommended real mechanism and are not active until enabled by the repository
owner.

## Do not run untrusted code on a sensitive host

Because there is no strong sandbox and the authorization identity is simplified,
do not point THEKEY at repositories containing real credentials or production
code without additional isolation (container, VM, restricted account) and human
review.

## References

- [THREAT_MODEL.md](THREAT_MODEL.md) / [THREAT_MODEL.en.md](THREAT_MODEL.en.md)
- [GOVERNANCE.md](GOVERNANCE.md) / [THEKEY_CONTRACT.md](THEKEY_CONTRACT.md)
- [README.md](README.md) / [README.en.md](README.en.md)
