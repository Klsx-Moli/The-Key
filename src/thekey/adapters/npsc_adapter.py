"""NPSC -> THEKEY adapter (READ-ONLY, task 4).

This adapter does NOT execute NeuroPromptSemanticCompiler. It reads an NPSC
output artifact (a JSON file produced by NPSC's compile/export) and maps it
into a THEKEY ``ActorContext`` so a THEKEY actor (e.g. MiMo) can consume a
normalized, governed view.

Robustness: the NPSC export contract has drifted across versions. The audit
(2026-07-15) found NPSC emits ``recommended_output_contract`` while some
consumers expect ``output_contract`` / ``constraints``. This adapter accepts
BOTH shapes and normalizes them. It never writes to the NPSC source and never
evaluates arbitrary code from the artifact.

NPSC output variants handled:
  * {"recommended_output_contract": {...}, "constraints": [...], ...}
  * {"output_contract": {...}, "constraints": [...]}
  * {"output_contract": {"constraints": [...]}}
"""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any

_ALLOWED_ACTORS = frozenset(
    {"MiMo", "THEKEY", "HY3", "planner", "executor", "verifier", "approver"}
)


def _extract_constraints(obj: dict) -> list[str]:
    """Pull constraint strings from any of the known NPSC layouts."""
    out: list[str] = []
    top = obj.get("constraints")
    if isinstance(top, list):
        out.extend(str(c) for c in top)
    oc = obj.get("output_contract")
    if isinstance(oc, dict):
        nested = oc.get("constraints")
        if isinstance(nested, list):
            out.extend(str(c) for c in nested)
    rec = obj.get("recommended_output_contract")
    if isinstance(rec, dict):
        nested = rec.get("constraints")
        if isinstance(nested, list):
            out.extend(str(c) for c in nested)
    seen: set[str] = set()
    uniq: list[str] = []
    for c in out:
        if c not in seen:
            seen.add(c)
            uniq.append(c)
    return uniq


def _contract_dict(obj: dict) -> dict:
    rec = obj.get("recommended_output_contract")
    if isinstance(rec, dict):
        return rec
    oc = obj.get("output_contract")
    if isinstance(oc, dict):
        return oc
    return {}


def _load_npsc_payload(npsc_artifact: dict | Path | str) -> Any:
    if isinstance(npsc_artifact, dict):
        return npsc_artifact
    if isinstance(npsc_artifact, Path):
        if not npsc_artifact.is_file():
            raise FileNotFoundError(f"NPSC artifact file not found: {npsc_artifact}")
        return json.loads(npsc_artifact.read_text(encoding="utf-8"))
    if isinstance(npsc_artifact, str):
        stripped = npsc_artifact.strip()
        if stripped.startswith(("{", "[")):
            return json.loads(npsc_artifact)
        try:
            p = Path(npsc_artifact)
            is_file = p.is_file()
        except OSError:
            is_file = False
        if is_file:
            return json.loads(Path(npsc_artifact).read_text(encoding="utf-8"))
        return json.loads(npsc_artifact)
    raise TypeError("NPSC artifact must be a dict, JSON file path, or JSON string")


def _is_valid_constraint_scalar(val: Any) -> bool:
    if isinstance(val, bool):
        return True
    if isinstance(val, (str, int)):
        return True
    if isinstance(val, float):
        return not (math.isnan(val) or math.isinf(val))
    return False


def map_npsc_to_context(
    npsc_artifact: dict | Path | str,
    *,
    actor: str = "MiMo",
    mission_id: str,
    role: str = "executor",
) -> dict:
    """Map an NPSC output artifact into a THEKEY ActorContext.

    ``npsc_artifact`` may be a dict, a JSON file path, or a JSON string.
    Returns a dict conforming to ``actor_context.schema.json``.
    """
    if not isinstance(actor, str) or actor not in _ALLOWED_ACTORS:
        raise ValueError(f"Unsupported actor: {actor!r}")
    if not isinstance(mission_id, str) or not mission_id.strip():
        raise ValueError("mission_id must be a non-empty string")
    if not isinstance(role, str) or not role.strip():
        raise ValueError("role must be a non-empty string")

    loaded = _load_npsc_payload(npsc_artifact)
    if not isinstance(loaded, dict):
        raise TypeError("NPSC artifact must be a JSON object")

    contract = _contract_dict(loaded)
    constraints = _extract_constraints(loaded)

    raw_meta = contract.get("constraints_meta")
    constraints_obj: dict[str, Any] = {}
    if isinstance(raw_meta, dict):
        for mk, mv in raw_meta.items():
            if isinstance(mk, str) and (
                _is_valid_constraint_scalar(mv) or isinstance(mv, (list, dict))
            ):
                constraints_obj[mk] = mv
    constraints_obj["constraints"] = constraints
    for k, v in contract.items():
        if k in ("constraints", "constraints_meta"):
            continue
        if isinstance(k, str) and _is_valid_constraint_scalar(v):
            constraints_obj.setdefault(k, v)

    return {
        "actor": actor,
        "mission_id": mission_id,
        "role": role,
        "allowed_actions": ["READ_NPSC_ARTIFACT", "PRODUCE_CONTEXT"],
        "constraints": constraints_obj,
        "evidence_scope": ["npsc_artifact_hash"],
        "read_only": True,
        "generated_at": "",
    }


def npsc_artifact_hash(artifact: dict | Path | str) -> str:
    """Stable SHA-256 of the NPSC artifact (canonical JSON)."""
    if isinstance(artifact, Path):
        if not artifact.is_file():
            raise FileNotFoundError(f"NPSC artifact file not found: {artifact}")
        data = artifact.read_bytes()
    elif isinstance(artifact, str):
        stripped = artifact.strip()
        is_file = False
        if not stripped.startswith(("{", "[")):
            try:
                is_file = Path(artifact).is_file()
            except OSError:
                is_file = False
        data = Path(artifact).read_bytes() if is_file else artifact.encode("utf-8")
    elif isinstance(artifact, dict):
        serialized = json.dumps(artifact, sort_keys=True, ensure_ascii=False, allow_nan=False)
        data = serialized.encode("utf-8")
    else:
        raise TypeError("NPSC artifact must be a dict, Path, or str")
    return hashlib.sha256(data).hexdigest()


def build_hy3_turn(
    context: Any,
    *,
    state_version: int,
    state_hash: str,
    phase_contract_hash: str,
    phase: str,
    allowed_transitions: list[str] | None = None,
    evidence_index: list[str] | None = None,
) -> str:
    """Package a governed BuiltContext into a restricted operator-turn YAML.

    The produced string is exactly what ``output_validator.parse_operator_turn``
    expects: the 10 required keys in the exact required order, terminated by
    ``---END_TURN---``. This closes the loop ContextBuilder -> adapter ->
    OutputValidator without touching the deterministic control plane.

    The HY3 operator receives this as the *template* it must fill; the function
    itself emits a NEXT_PHASE_READY turn with no file writes, so it is safe to
    produce without an actual model call (useful for offline verification).
    """
    from ..output_validator import TERMINATOR

    evidence_refs = evidence_index or []
    turn = {
        "phase": phase,
        "status": "NEXT_PHASE_READY",
        "context_binding": {
            "state_version": int(state_version),
            "state_hash": state_hash,
            "phase_contract_hash": phase_contract_hash,
        },
        "observed": [
            {
                "fact": "Context built from minified authoritative state (no chat history).",
                "source": "state-file",
                "evidence": evidence_refs[0] if evidence_refs else "EVID-BASELINE",
            }
        ],
        "actions": [],
        "files_changed": [],
        "evidence": [{"evidence": r} for r in evidence_refs] or [],
        "state_change_requested": {"from": "", "to": ""},
        "next": "await_operator_input",
        "error_code": "",
    }
    # Ensure exact key order required by the operator-turn contract.
    ordered = {k: turn[k] for k in (
        "phase", "status", "context_binding", "observed", "actions",
        "files_changed", "evidence", "state_change_requested", "next", "error_code",
    )}
    body = json.dumps(ordered, ensure_ascii=False, indent=2)
    return body + "\n" + TERMINATOR + "\n"
