# Contributing guide — THEKEY 0.2.0

> Spanish version: [CONTRIBUTING.md](CONTRIBUTING.md)

Thank you for your interest in THEKEY. This guide is short and serious.

THEKEY applies workflow isolation and deterministic policy authorization; it does not provide OS-level sandboxing.

## Set up the development environment

THEKEY supports development and verification on both **Linux / macOS (Bash)**
and **Windows 11 (PowerShell 7)** with Python 3.11 or 3.12.

### Linux / macOS (Bash)

```bash
git clone https://github.com/Klsx-Moli/The-Key.git
cd The-Key
python3 -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
```

### Windows 11 (PowerShell 7)

```powershell
git clone https://github.com/Klsx-Moli/The-Key.git
cd The-Key
pwsh -NoProfile -File .\scripts\demo.ps1
.venv\Scripts\python -m pip install -e ".[dev]"
```

The `.\scripts\demo.ps1` script creates `.venv`, installs with `pip install -e .`,
and runs the canonical demo; the second command installs development tooling
(`pytest`, `pytest-cov`, `ruff`, `Pillow`, `numpy`).

## Run tests, bytecode check, and lint

### Linux / macOS (Bash)

```bash
.venv/bin/python -m compileall src
.venv/bin/python -m pytest -q
.venv/bin/python -m ruff check src tests scripts/ci
```

### Windows 11 (PowerShell 7)

```powershell
.venv\Scripts\python -m compileall src
.venv\Scripts\python -m pytest -q
.venv\Scripts\python -m ruff check src tests scripts/ci
```

## Run the demo and verify integrity

### Linux / macOS (Bash)

```bash
.venv/bin/python -m thekey demo
.venv/bin/python -m thekey.launchers.mimo_launcher   # equivalent to: .venv/bin/thekey-mimo
.venv/bin/python -m thekey history verify
.venv/bin/python -m thekey evidence verify --run-id <RUN_ID>
```

### Windows 11 (PowerShell 7)

```powershell
.venv\Scripts\python -m thekey demo
.venv\Scripts\python -m thekey.launchers.mimo_launcher   # equivalent to: .venv\Scripts\thekey-mimo
.venv\Scripts\python -m thekey history verify
.venv\Scripts\python -m thekey evidence verify --run-id <RUN_ID>
```

## Run governance and CI gates locally

Before opening a PR, run the four deterministic CI verifiers defined in
`.github/workflows/tests.yml`:

```bash
python scripts/ci/parity_gate.py          # ES/EN normative parity
python scripts/ci/docs_claims.py          # absence of forbidden or unverified claims
python scripts/ci/version_parity.py       # version parity (__init__.py, pyproject.toml, STATUS.md, CHANGELOG.md)
python scripts/ci/secret_entropy.py --root .  # entropy and credential-signature scan
```

Use `.venv\Scripts\python` on Windows or `.venv/bin/python` on Linux/macOS.

## Small changes vs. architectural changes

- **Small change:** bug fix, message improvement, new policy, new verifier
  profile, external read-only adapter.
- **Architectural change:** modification of the transaction core, the state
  machine, the event store, the RBAC v2 guard, or the mandatory gates. Requires
  an RFC and follows [GOVERNANCE.md](GOVERNANCE.md).

## Propose RFCs

RFCs describe future designs (e.g. Phase C/D, adapter contract). They are filed
as issues labeled `rfc`. An RFC may exist as design without forcing its
implementation in this release.

## Report bugs

Use the bug template on GitHub. Include reproduction steps, environment
(Linux or Windows 11, Python version, Bash or `pwsh`), and relevant output. For
vulnerabilities, follow [SECURITY.md](SECURITY.md); do not open a public issue.

## Choose issues by label

- `good first issue`: suitable for newcomers.
- `help wanted`: practical extensions.
- `enhancement` / `documentation` / `bug` / `security`: targeted improvements.
- `rfc` / `phase-c` / `phase-d`: future design.
- `adapter`: external read-only adapters.
- `windows` / `ci`: platform- or automation-specific.

## Expected labels

`good first issue`, `help wanted`, `enhancement`, `documentation`, `bug`,
`security`, `rfc`, `phase-c`, `phase-d`, `adapter`, `windows`, `ci`.

## Acceptance criteria for PRs

- Tests pass (`pytest -q`) and `ruff check` introduces no lint errors.
- The demo reaches `RELEASE_ELIGIBLE` (or the change does not break it).
- `parity_gate.py`, `docs_claims.py`, `version_parity.py`, and
  `secret_entropy.py` all pass.
- No unverified security or marketing claims are added.
- ES/EN parity is maintained when touching normative documentation.
- The core is not grown unnecessarily in this release.

## ES/EN parity

When modifying normative documentation ([README.md](README.md) /
[README.en.md](README.en.md), [THREAT_MODEL.md](THREAT_MODEL.md) /
[THREAT_MODEL.en.md](THREAT_MODEL.en.md), [CONTRIBUTING.md](CONTRIBUTING.md) /
`CONTRIBUTING.en.md`) you must update the corresponding counterpart in the other
language. `scripts/ci/parity_gate.py` verifies this in CI.

## Prohibitions

- Do not add unverified security or marketing claims.
- Do not expand the core unnecessarily in this release.
- Do not integrate NPSC into the core; NPSC is an optional read-only adapter.
- Do not use the term "auto-approval"; use "deterministic policy authorization".

## When a contribution touches the core and when it should be an external adapter

If the contribution changes the governed transaction flow, the state machine,
the event store, or the mandatory gates, it touches the core and requires an RFC
([THEKEY_CONTRACT.md](THEKEY_CONTRACT.md), [GOVERNANCE.md](GOVERNANCE.md)). If
it provides an external provider (e.g. another compiler such as NPSC), it must
live as an external read-only adapter, without coupling to the core.
