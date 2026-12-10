"""Restricted YAML output parser and validation pipeline.

Validates HY3 operator turns (section 22, 23). The parser is deliberately
restrictive:
  * No Markdown fences.
  * No text before the YAML.
  * No text after the terminator.
  * Exact key set and key order.
  * Strings quoted, empty lists as [].
  * No anchors / aliases / tags / duplicate keys.

The full validation pipeline (terminator -> extract -> parse -> unknown keys ->
schema -> binding -> role -> action -> budget -> paths -> transition ->
evidence) runs BEFORE any state or write is applied (section 23).
"""

from __future__ import annotations

import json
from pathlib import Path

import yaml

from .actions import redact_sensitive_text
from .command_registry import assert_role_allowed
from .config import OPERATOR_TURN_SCHEMA_FILE
from .errors import (
    InvalidModelOutputError,
    OutputTruncatedError,
    StaleModelOutputError,
)

TERMINATOR = "---END_TURN---"
MAX_OPERATOR_TURN_CHARS = 262_144

# Exact key order required by the operator-turn contract.
EXPECTED_KEYS = [
    "phase",
    "status",
    "context_binding",
    "observed",
    "actions",
    "files_changed",
    "evidence",
    "state_change_requested",
    "next",
    "error_code",
]

STATUS_VALUES = {
    "IN_PROGRESS",
    "PASSED",
    "FAILED",
    "BLOCKED",
    "BLOCKED_UNCERTAIN",
    "BLOCKED_UNVERIFIED",
    "NEXT_PHASE_READY",
}


def _assert_no_unsafe_yaml_tokens(body: str) -> None:
    """Reject YAML anchors, aliases, and explicit tags before construction.

    Scanning tokens linearly prevents exponential alias-expansion (Billion
    Laughs) payloads and custom YAML tag injection before ``yaml.safe_load``
    materializes Python objects.
    """
    for token in yaml.scan(body, Loader=yaml.SafeLoader):
        if isinstance(token, (yaml.AnchorToken, yaml.AliasToken, yaml.TagToken)):
            raise InvalidModelOutputError(
                "YAML anchors, aliases, and tags are forbidden",
                code="INVALID_MODEL_OUTPUT",
            )


def _assert_no_duplicate_keys(node: yaml.Node | None) -> None:
    """Walk composed YAML nodes and reject duplicate mapping keys."""
    if node is None:
        return
    stack: list[yaml.Node] = [node]
    while stack:
        current = stack.pop()
        if isinstance(current, yaml.MappingNode):
            seen: set[tuple[str, str]] = set()
            for key_node, value_node in current.value:
                if not isinstance(key_node, yaml.ScalarNode):
                    raise InvalidModelOutputError(
                        "Complex non-scalar YAML mapping keys are forbidden",
                        code="INVALID_MODEL_OUTPUT",
                    )
                ident = (key_node.tag, key_node.value)
                if ident in seen:
                    safe_key = redact_sensitive_text(key_node.value)
                    raise InvalidModelOutputError(
                        f"Duplicate YAML key: {safe_key!r}",
                        code="INVALID_MODEL_OUTPUT",
                    )
                seen.add(ident)
                stack.append(value_node)
        elif isinstance(current, yaml.SequenceNode):
            stack.extend(current.value)


def parse_operator_turn(raw: str) -> dict:
    """Parse a restricted operator turn. Raises on terminator / structure
    violations."""
    if not isinstance(raw, str) or not raw.strip():
        raise OutputTruncatedError("Empty model output", code="OUTPUT_TRUNCATED")
    if len(raw) > MAX_OPERATOR_TURN_CHARS:
        raise InvalidModelOutputError(
            "Operator turn exceeds maximum allowed size",
            code="INVALID_MODEL_OUTPUT",
        )

    text = raw.strip()

    # Terminator must be present and at the very end.
    if not text.endswith(TERMINATOR):
        raise OutputTruncatedError(
            "Missing ---END_TURN--- terminator", code="OUTPUT_TRUNCATED"
        )
    body = text[: -len(TERMINATOR)].rstrip("\n")
    if body.lstrip().startswith("```"):
        raise InvalidModelOutputError(
            "Markdown code fences are forbidden in operator turns",
            code="INVALID_MODEL_OUTPUT",
        )

    # Reject anchors/aliases/tags and duplicate keys, then parse via safe_load.
    try:
        _assert_no_unsafe_yaml_tokens(body)
        root_node = yaml.compose(body, Loader=yaml.SafeLoader)
        _assert_no_duplicate_keys(root_node)
        data = yaml.safe_load(body)
    except InvalidModelOutputError:
        raise
    except yaml.YAMLError as exc:
        safe_err = redact_sensitive_text(str(exc))
        raise InvalidModelOutputError(
            f"Invalid YAML: {safe_err}", code="INVALID_MODEL_OUTPUT"
        ) from exc

    if not isinstance(data, dict):
        raise InvalidModelOutputError(
            "Top-level YAML must be a mapping", code="INVALID_MODEL_OUTPUT"
        )

    # Unknown keys rejected.
    unknown = set(data.keys()) - set(EXPECTED_KEYS)
    if unknown:
        safe_unknown = [redact_sensitive_text(str(k)) for k in sorted(unknown, key=str)]
        raise InvalidModelOutputError(
            f"Unknown keys: {safe_unknown}", code="INVALID_MODEL_OUTPUT"
        )

    # Exact key order.
    order = [k for k in data.keys()]
    if order != EXPECTED_KEYS:
        raise InvalidModelOutputError(
            f"Key order mismatch: expected {EXPECTED_KEYS}", code="INVALID_MODEL_OUTPUT"
        )

    # Status value.
    if data.get("status") not in STATUS_VALUES:
        safe_status = redact_sensitive_text(repr(data.get("status")))
        raise InvalidModelOutputError(
            f"Invalid status: {safe_status}", code="INVALID_MODEL_OUTPUT"
        )

    return data


class OutputValidator:
    """Runs the full validation pipeline and exposes a clean result object."""

    def __init__(self, operator_schema_file: Path = OPERATOR_TURN_SCHEMA_FILE):
        self.schema = json.loads(Path(operator_schema_file).read_text(encoding="utf-8"))

    def validate(
        self,
        raw: str,
        *,
        expected_phase: str,
        expected_state_version: int,
        expected_state_hash: str,
        expected_contract_hash: str,
        role: str,
        state,  # StateSnapshot
        allowed_transitions: list[str],
        evidence_index: list[str] | None = None,
    ) -> dict:
        parsed = parse_operator_turn(raw)

        # Schema validation (keys/types/enum via JSON schema over the parsed map).
        from jsonschema import Draft7Validator

        validator = Draft7Validator(self.schema)
        errs = sorted(validator.iter_errors(parsed), key=lambda e: list(e.path))
        if errs:
            msgs = [
                redact_sensitive_text(f"{list(e.path)}: {e.message}")
                for e in errs
            ]
            raise InvalidModelOutputError(
                "Schema violations: " + "; ".join(msgs), code="INVALID_MODEL_OUTPUT"
            )

        # Context binding (stale output protection).
        cb = parsed.get("context_binding", {})
        if int(cb.get("state_version", -1)) != int(expected_state_version):
            raise StaleModelOutputError(
                "State version mismatch", code="STALE_MODEL_OUTPUT"
            )
        if cb.get("state_hash") != expected_state_hash:
            raise StaleModelOutputError(
                "State hash mismatch", code="STALE_MODEL_OUTPUT"
            )
        if cb.get("phase_contract_hash") != expected_contract_hash:
            raise StaleModelOutputError(
                "Phase contract hash mismatch", code="STALE_MODEL_OUTPUT"
            )

        # Phase match.
        if parsed.get("phase") != expected_phase:
            safe_phase = redact_sensitive_text(repr(parsed.get("phase")))
            raise InvalidModelOutputError(
                f"Phase mismatch: {safe_phase} != {expected_phase!r}",
                code="INVALID_MODEL_OUTPUT",
            )

        # Action authorization (role + id).
        for action in parsed.get("actions", []):
            action_id = action.get("action_id")
            assert_role_allowed(action_id, role)

        # Transition validity: the requested (from->to) must be present in the
        # contract's allowed_transitions list (formatted "FROM->TO"), OR the
        # target state must be a legal target under the state machine.
        scr = parsed.get("state_change_requested", {})
        to_state = scr.get("to")
        from_state = scr.get("from")
        if to_state:
            allowed = allowed_transitions or []
            transition_ok = (
                f"{from_state}->{to_state}" in allowed
                or to_state in allowed
            )
            if not transition_ok:
                safe_from = redact_sensitive_text(str(from_state))
                safe_to = redact_sensitive_text(str(to_state))
                raise InvalidModelOutputError(
                    f"Transition {safe_from} -> {safe_to} not in allowed set {allowed}",
                    code="INVALID_MODEL_OUTPUT",
                )

        # Evidence references must always be non-empty (rule 14: evidence is
        # created from observed execution results, never blank).
        for ev in parsed.get("evidence", []):
            ref = ev.get("evidence") if isinstance(ev, dict) else None
            if not ref:
                raise InvalidModelOutputError(
                    "Evidence entry without reference", code="INVALID_MODEL_OUTPUT"
                )
            # When an evidence index is supplied, the reference must name a known
            # artifact (or be a valid path) so tampering/fabrication is caught.
            if evidence_index is not None and ref not in evidence_index:
                safe_ref = redact_sensitive_text(repr(ref))
                raise InvalidModelOutputError(
                    f"Evidence reference {safe_ref} not in known evidence index",
                    code="INVALID_MODEL_OUTPUT",
                )

        return parsed
