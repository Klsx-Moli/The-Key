"""Resolved repository paths and global constants.

Two roots are distinguished:
* REAL_ROOT  - immutable assets in the checkout, frozen bundle or installed wheel.
              Read-only assets used at runtime; never mutated by runs.
* RUNTIME_ROOT - where mutable run state lives (.thekey, runs/, workspaces/).
              Defaults to the checkout for source runs or user state for
              installed builds. It can be redirected via the
              THEKEY_REPO_ROOT env var (used by the test suite for
              deterministic, isolated state).

No path here points at the protected historical THEKEY framework.
"""

from __future__ import annotations

import os
import sys
from importlib.metadata import distribution
from pathlib import Path

# Real checkout root (src/thekey/config.py -> parents[2] = repo root).  In the
# Windows portable build PyInstaller places imported modules below its
# ``_internal`` directory, while the immutable governance assets live beside
# the executable.  Resolve that layout explicitly without changing source-run
# behavior.
_package = Path(__file__).resolve().parent
_source_layout = (
    _package.parent.name == "src" and (_package.parents[1] / "pyproject.toml").is_file()
)
if getattr(sys, "frozen", False):
    REAL_ROOT = Path(sys.executable).resolve().parent
elif _source_layout:
    REAL_ROOT = _package.parents[1]
else:
    # RECORD paths describe the actual install scheme (venv, user or prefix).
    # Never choose policy assets based on the working directory.
    _dist = distribution("thekey-core-governed-run")
    _marker = ("share", "thekey", "governance", "schemas", "policy.schema.json")
    _schema = next((p for p in _dist.files or () if p.parts[-5:] == _marker), None)
    if _schema is None:
        raise RuntimeError("The installed THEKEY distribution is missing its policy schema")
    REAL_ROOT = Path(_schema.locate()).resolve().parents[2]


def _env_path(name: str, default: Path) -> Path:
    val = os.environ.get(name)
    if val:
        return Path(val).resolve()
    return default


# Mutable runtime root (state + workspaces). Overridable for tests.  A frozen
# Windows app must not place nested verification workspaces beside the
# executable: an extracted package can already have a long path and Windows
# would then reject otherwise valid project paths.  LocalApplicationData is a
# persistent, user-writable and substantially shorter default.
if (getattr(sys, "frozen", False) or not _source_layout) and os.name == "nt":
    _local_app_data = Path(
        os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))
    )
    _default_runtime_root = _local_app_data / "THEKEY"
elif not _source_layout and not getattr(sys, "frozen", False):
    _state_dir = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
    _default_runtime_root = _state_dir / "thekey"
else:
    _default_runtime_root = REAL_ROOT
RUNTIME_ROOT = _env_path("THEKEY_REPO_ROOT", _default_runtime_root)

# Source tree (real checkout; the package itself is read-only at runtime).
SRC_ROOT = REAL_ROOT / "src"
THEKEY_PKG = SRC_ROOT / "thekey"

# Governance artifacts (real checkout).
GOVERNANCE_ROOT = REAL_ROOT / "governance"
POLICIES_DIR = GOVERNANCE_ROOT / "policies"
SCHEMAS_DIR = GOVERNANCE_ROOT / "schemas"

# Prompts / kernel (real checkout).
PROMPTS_DIR = REAL_ROOT / "prompts"
SYSTEM_KERNEL_FILE = PROMPTS_DIR / "system-kernel.txt"
CYCLE_PROTOCOL_FILE = PROMPTS_DIR / "cycle-protocol.txt"
CONTEXT_TEMPLATE_FILE = PROMPTS_DIR / "context-template.txt"

# Phase contracts (real checkout).
PHASES_DIR = REAL_ROOT / "phases"

# Runtime artifact roots (mutable; redirected in tests).
RUNS_DIR = RUNTIME_ROOT / "runs"
WORKSPACES_DIR = RUNTIME_ROOT / "workspaces"
THEKEY_DIR = RUNTIME_ROOT / ".thekey"

# Default policy used by the canonical demo.
DEFAULT_POLICY_ID = "local-python-demo"
DEFAULT_POLICY_FILE = POLICIES_DIR / "local-python-demo.yaml"

# Schema files (real checkout).
POLICY_SCHEMA_FILE = SCHEMAS_DIR / "policy.schema.json"
PHASE_CONTRACT_SCHEMA_FILE = SCHEMAS_DIR / "phase-contract.schema.json"
OPERATOR_TURN_SCHEMA_FILE = SCHEMAS_DIR / "operator-turn.schema.json"

# Example demo app (intentionally contains a defect in the ORIGINAL file; it
# must never be modified by any run).
DEMO_APP_DIR = REAL_ROOT / "examples" / "demo_app"
DEMO_APP_SOURCE = DEMO_APP_DIR / "calculator.py"

# MVP release version.
VERSION = "0.2.0"

# Backward-compatible alias: the pre-seeded 0.2.0 modules import REPO_ROOT.
REPO_ROOT = REAL_ROOT
