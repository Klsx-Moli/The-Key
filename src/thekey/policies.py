"""Policy engine: load, validate, snapshot, and gate against policy as code.

An invalid policy STOPS the run with a deterministic decision, a non-zero exit
code, and never executes the plan (section 26).

Performance & determinism:
* Compiled JSON Schema validators (``validator_for`` with ``Draft202012Validator``
  fallback, preserving ``Draft7Validator`` for Draft-07 schemas) and validated
  policy templates are cached in memory by content SHA-256.
* Content-addressed caching guarantees immediate cache invalidation whenever a
  schema or policy file changes on disk -- even within the same filesystem
  timestamp tick -- while eliminating repeated YAML parsing and validator
  recompilation across governed runs.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from jsonschema.validators import validator_for

from .config import (
    DEFAULT_POLICY_FILE,
    DEFAULT_POLICY_ID,
    POLICY_SCHEMA_FILE,
)
from .errors import InvalidPolicyError
from .io_atomic import atomic_write_text
from .models import ActionContext, AuthorizationDecision, Role

_SHA256_HEX_RE = re.compile(r"[0-9a-f]{64}")
_ALLOWED_GATES: frozenset[str] = frozenset(
    {
        "BUILD_PASSED",
        "UNIT_TESTS_PASSED",
        "SECURITY_GATE_PASSED",
        "DOCUMENTATION_GATE_PASSED",
    }
)
_ACTION_REQUEST_FIELDS: frozenset[str] = frozenset(ActionContext.model_fields) | {
    "action_id",
    "parameters_sha256",
}


@dataclass
class Policy:
    """A validated, frozen policy document."""

    policy_id: str
    policy_version: str
    description: str
    max_files_changed: int
    max_lines_changed: int
    max_new_dependencies: int
    required_gates: list[str]
    required_evidence: list[str]
    secret_scan_scope: dict[str, Any]
    excluded_directories: list[str]
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "policy_id": self.policy_id,
            "policy_version": self.policy_version,
            "description": self.description,
            "max_files_changed": self.max_files_changed,
            "max_lines_changed": self.max_lines_changed,
            "max_new_dependencies": self.max_new_dependencies,
            "required_gates": list(self.required_gates),
            "required_evidence": list(self.required_evidence),
            "secret_scan_scope": copy.deepcopy(self.secret_scan_scope),
            "excluded_directories": list(self.excluded_directories),
        }


def _clone_scope(scope: dict[str, Any]) -> dict[str, Any]:
    return {
        k: list(v) if isinstance(v, list) else copy.deepcopy(v)
        for k, v in scope.items()
    }


def _clone_policy(template: Policy) -> Policy:
    return Policy(
        policy_id=template.policy_id,
        policy_version=template.policy_version,
        description=template.description,
        max_files_changed=template.max_files_changed,
        max_lines_changed=template.max_lines_changed,
        max_new_dependencies=template.max_new_dependencies,
        required_gates=list(template.required_gates),
        required_evidence=list(template.required_evidence),
        secret_scan_scope=_clone_scope(template.secret_scan_scope),
        excluded_directories=list(template.excluded_directories),
        raw=dict(template.raw),
    )


def _compile_validator_from_schema(schema: dict[str, Any]) -> Any:
    validator_cls = validator_for(schema, default=Draft202012Validator)
    try:
        validator_cls.check_schema(schema)
    except SchemaError as exc:
        raise InvalidPolicyError(f"Invalid policy JSON schema: {exc.message}") from exc
    return validator_cls(schema)


@lru_cache(maxsize=32)
def _cached_schema_from_bytes(
    schema_sha256: str,
    raw_bytes: bytes,
    prefer_json: bool,
) -> tuple[dict[str, Any], Any]:
    del schema_sha256  # cache key discriminator
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise InvalidPolicyError(f"Invalid UTF-8 in schema: {exc}") from exc
    try:
        parsed = json.loads(text) if prefer_json else yaml.safe_load(text)
    except (json.JSONDecodeError, yaml.YAMLError) as exc:
        # Fallback to YAML if a .json file contained YAML comments, or raise cleanly.
        if prefer_json:
            try:
                parsed = yaml.safe_load(text)
            except yaml.YAMLError as yaml_exc:
                raise InvalidPolicyError(f"Invalid schema document: {yaml_exc}") from yaml_exc
        else:
            raise InvalidPolicyError(f"Invalid schema document: {exc}") from exc
    if not isinstance(parsed, dict):
        raise InvalidPolicyError("Policy schema root must be a mapping")
    validator = _compile_validator_from_schema(parsed)
    return parsed, validator


def _validate_raw_with_validator(raw: Any, validator: Any) -> Policy:
    if not isinstance(raw, dict):
        raise InvalidPolicyError("Policy root must be a mapping")
    errors = sorted(validator.iter_errors(raw), key=lambda e: list(e.path))
    if errors:
        msgs = [f"{list(e.path)}: {e.message}" for e in errors]
        raise InvalidPolicyError("Policy failed schema validation:\n" + "\n".join(msgs))
    # Negative-limit guard (schema enforces minimum, but keep explicit).
    for key in ("max_files_changed", "max_lines_changed", "max_new_dependencies"):
        if raw[key] < 0:
            raise InvalidPolicyError(f"Policy field {key} must not be negative")
    # Unknown gate guard.
    for g in raw["required_gates"]:
        if g not in _ALLOWED_GATES:
            raise InvalidPolicyError(f"Unknown gate in policy: {g!r}")
    return Policy(
        policy_id=raw["policy_id"],
        policy_version=str(raw["policy_version"]),
        description=raw.get("description", ""),
        max_files_changed=int(raw["max_files_changed"]),
        max_lines_changed=int(raw["max_lines_changed"]),
        max_new_dependencies=int(raw["max_new_dependencies"]),
        required_gates=list(raw["required_gates"]),
        required_evidence=list(raw.get("required_evidence", [])),
        secret_scan_scope=copy.deepcopy(raw["secret_scan_scope"]),
        excluded_directories=list(raw.get("excluded_directories", [])),
        raw=copy.deepcopy(raw),
    )


def _compute_bundle_hash(policy: Policy) -> str:
    body = json.dumps(
        policy.to_dict(),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(body).hexdigest()


@lru_cache(maxsize=64)
def _cached_policy_from_bytes(
    schema_sha256: str,
    policy_sha256: str,
    schema_bytes: bytes,
    prefer_json_schema: bool,
    policy_bytes: bytes,
    policy_label: str,
) -> tuple[Policy, str]:
    del policy_sha256  # cache key discriminator
    _, validator = _cached_schema_from_bytes(
        schema_sha256,
        schema_bytes,
        prefer_json_schema,
    )
    try:
        text = policy_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise InvalidPolicyError(f"Invalid UTF-8 in {policy_label}: {exc}") from exc
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise InvalidPolicyError(f"Invalid YAML in {policy_label}: {exc}") from exc
    template = _validate_raw_with_validator(raw, validator)
    return template, _compute_bundle_hash(template)


class PolicyEngine:
    """Loads and validates policies against the JSON Schema."""

    def __init__(self, schema_file: Path = POLICY_SCHEMA_FILE):
        self.schema_file = Path(schema_file)
        self._schema_bytes: bytes = b""
        self._schema_sha256: str = ""
        self._prefer_json_schema: bool = self.schema_file.suffix.lower() == ".json"
        self._schema: dict[str, Any] = self._load_schema()
        self._initial_schema_ref: dict[str, Any] = self._schema

    def _read_schema_state(self) -> tuple[bytes, str, dict[str, Any], Any]:
        if not self.schema_file.exists():
            raise InvalidPolicyError(f"Missing schema: {self.schema_file}")
        try:
            raw_bytes = self.schema_file.read_bytes()
        except OSError as exc:
            raise InvalidPolicyError(f"Unreadable schema {self.schema_file}: {exc}") from exc
        digest = hashlib.sha256(raw_bytes).hexdigest()
        prefer_json = self.schema_file.suffix.lower() == ".json"
        schema_dict, validator = _cached_schema_from_bytes(digest, raw_bytes, prefer_json)
        self._schema_bytes = raw_bytes
        self._schema_sha256 = digest
        self._prefer_json_schema = prefer_json
        return raw_bytes, digest, schema_dict, validator

    def _load_schema(self) -> dict[str, Any]:
        _, _, schema_dict, _ = self._read_schema_state()
        return schema_dict

    def _active_validator(self) -> tuple[bytes, str, Any] | tuple[None, None, Any]:
        # If a caller replaced self._schema directly in memory, honor it.
        cached_schema = _cached_schema_from_bytes(
            self._schema_sha256,
            self._schema_bytes,
            self._prefer_json_schema,
        )[0]
        if self._schema is not self._initial_schema_ref or (
            self._schema is not cached_schema and self._schema != cached_schema
        ):
            if not isinstance(self._schema, dict):
                raise InvalidPolicyError("Policy schema root must be a mapping")
            return None, None, _compile_validator_from_schema(self._schema)

        if self.schema_file.exists():
            raw_bytes, digest, schema_dict, validator = self._read_schema_state()
            if schema_dict is not self._schema:
                self._schema = schema_dict
                self._initial_schema_ref = schema_dict
            return raw_bytes, digest, validator

        validator = _cached_schema_from_bytes(
            self._schema_sha256,
            self._schema_bytes,
            self._prefer_json_schema,
        )[1]
        return self._schema_bytes, self._schema_sha256, validator

    def _load_file_with_hash(self, path: Path) -> tuple[Policy, str]:
        target = Path(path)
        if not target.exists():
            raise InvalidPolicyError(f"Policy file not found: {target}")
        try:
            policy_bytes = target.read_bytes()
        except OSError as exc:
            raise InvalidPolicyError(f"Policy file unreadable: {target}: {exc}") from exc

        schema_bytes, schema_sha256, validator = self._active_validator()
        if schema_bytes is None or schema_sha256 is None:
            try:
                raw = yaml.safe_load(policy_bytes.decode("utf-8"))
            except (UnicodeDecodeError, yaml.YAMLError) as exc:
                raise InvalidPolicyError(f"Invalid YAML in {target}: {exc}") from exc
            pol = _validate_raw_with_validator(raw, validator)
            return pol, _compute_bundle_hash(pol)

        policy_sha256 = hashlib.sha256(policy_bytes).hexdigest()
        template, bundle_hash = _cached_policy_from_bytes(
            schema_sha256,
            policy_sha256,
            schema_bytes,
            self._prefer_json_schema,
            policy_bytes,
            str(target),
        )
        return _clone_policy(template), bundle_hash

    def load_file(self, path: Path) -> Policy:
        policy, _ = self._load_file_with_hash(path)
        return policy

    def load_default(self) -> Policy:
        return self.load_file(DEFAULT_POLICY_FILE)

    def _load_default_fast_meta(self) -> tuple[str, str]:
        """Return ``(policy_version, bundle_hash)`` for ``DEFAULT_POLICY_FILE``
        without cloning mutable lists when only authorization metadata is needed."""
        target = Path(DEFAULT_POLICY_FILE)
        if not target.exists():
            raise InvalidPolicyError(f"Policy file not found: {target}")
        try:
            policy_bytes = target.read_bytes()
        except OSError as exc:
            raise InvalidPolicyError(f"Policy file unreadable: {target}: {exc}") from exc

        schema_bytes, schema_sha256, validator = self._active_validator()
        if schema_bytes is None or schema_sha256 is None:
            pol = self.load_file(target)
            return pol.policy_version, _compute_bundle_hash(pol)

        policy_sha256 = hashlib.sha256(policy_bytes).hexdigest()
        template, bundle_hash = _cached_policy_from_bytes(
            schema_sha256,
            policy_sha256,
            schema_bytes,
            self._prefer_json_schema,
            policy_bytes,
            str(target),
        )
        return template.policy_version, bundle_hash

    def validate_dict(self, raw: Any) -> Policy:
        _, _, validator = self._active_validator()
        return _validate_raw_with_validator(raw, validator)

    def snapshot(self, policy: Policy, run_policy_dir: Path) -> Path:
        """Write a frozen copy of the policy into the run's policy-snapshot dir
        for auditability. Returns the snapshot path."""
        run_policy_dir = Path(run_policy_dir)
        run_policy_dir.mkdir(parents=True, exist_ok=True)
        dest = run_policy_dir / f"{policy.policy_id}.yaml"
        atomic_write_text(
            dest,
            yaml.safe_dump(policy.raw, sort_keys=True, allow_unicode=True),
        )
        return dest

    def default_policy_path(self) -> Path:
        return DEFAULT_POLICY_FILE

    def policy_id(self) -> str:
        return DEFAULT_POLICY_ID

    @staticmethod
    def bundle_hash(policy: Policy) -> str:
        """Hash the complete validated policy using canonical JSON."""
        return _compute_bundle_hash(policy)

    def authorize_action(self, request: dict[str, Any]) -> dict[str, Any]:
        """Evaluate a bound physical-action request deterministically.

        Invalid inputs never raise into the handler path: every branch returns
        an explicit denial carrying the currently loaded policy bundle hash.
        """
        policy_version, bundle_hash = self._load_default_fast_meta()

        def deny(reason: str) -> dict[str, Any]:
            return AuthorizationDecision(
                allowed=False,
                reason_code=reason,
                policy_bundle_hash=bundle_hash,
            ).model_dump(mode="json")

        if not isinstance(request, dict):
            return deny("POLICY_REQUEST_INVALID")
        if set(request) != _ACTION_REQUEST_FIELDS:
            return deny("POLICY_REQUEST_FIELDS_INVALID")
        try:
            context = ActionContext.model_validate(
                {key: request[key] for key in ActionContext.model_fields}
            )
        except Exception:
            return deny("POLICY_CONTEXT_INVALID")
        if context.role is not Role.EXECUTOR:
            return deny("POLICY_ROLE_DENIED")
        if context.policy_version != policy_version:
            return deny("POLICY_VERSION_MISMATCH")
        if context.policy_bundle_hash != bundle_hash:
            return deny("POLICY_BUNDLE_HASH_MISMATCH")
        if context.sovereign_receipt.sovereign_identity_id != "usuario":
            return deny("SOVEREIGN_IDENTITY_MISMATCH")
        if (
            context.sovereign_receipt.authorization_scope != "JUDGE_MODE_DEMO_ONLY"
            or context.sovereign_receipt.output_scope != "ISOLATED_RUN_WORKSPACE_ONLY"
            or context.sovereign_receipt.production_reuse is not False
        ):
            return deny("SOVEREIGN_SCOPE_DENIED")
        if request["action_id"] not in context.sovereign_receipt.allowed_action_ids:
            return deny("ACTION_NOT_SOVEREIGN_AUTHORIZED")
        parameters_hash = request.get("parameters_sha256")
        if not isinstance(parameters_hash, str) or len(parameters_hash) != 64:
            return deny("PARAMETERS_HASH_INVALID")
        decision_material = json.dumps(
            request,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
        decision_id = "policy-decision-" + hashlib.sha256(decision_material).hexdigest()[:32]
        return AuthorizationDecision(
            allowed=True,
            reason_code="AUTHORIZED_BY_BOUND_RECEIPTS",
            decision_id=decision_id,
            policy_bundle_hash=bundle_hash,
        ).model_dump(mode="json")

    def authorize_project_verification(self, request: dict[str, Any]) -> dict[str, Any]:
        """Authorize only read-only inspection plus isolated verification.

        This does not authorize a product-source write and does not reuse the
        demo sovereign grant. Test execution still requires separate explicit
        consent from the local user because workflow isolation is not an OS
        sandbox.
        """
        _, bundle_hash = self._load_default_fast_meta()

        def deny(reason: str) -> dict[str, Any]:
            return AuthorizationDecision(
                allowed=False,
                reason_code=reason,
                policy_bundle_hash=bundle_hash,
            ).model_dump(mode="json")

        expected = {
            "source_tree_hash",
            "profile",
            "access_mode",
            "output_scope",
            "checkmate_verdict",
        }
        if not isinstance(request, dict) or set(request) != expected:
            return deny("PROJECT_VERIFICATION_REQUEST_INVALID")
        tree_hash = request.get("source_tree_hash")
        if not isinstance(tree_hash, str) or not _SHA256_HEX_RE.fullmatch(tree_hash):
            return deny("PROJECT_TREE_HASH_INVALID")
        if request.get("access_mode") != "READ_ONLY":
            return deny("PROJECT_SOURCE_WRITE_DENIED")
        if request.get("output_scope") != "THEKEY_ISOLATED_VERIFICATION_ONLY":
            return deny("PROJECT_OUTPUT_SCOPE_DENIED")
        if request.get("checkmate_verdict") != "PASS":
            return deny("CHECKMATE_PROJECT_REVIEW_DENIED")
        from .project_models import SUPPORTED_PROFILES

        if request.get("profile") not in SUPPORTED_PROFILES:
            return deny("PROJECT_PROFILE_UNSUPPORTED")
        material = json.dumps(
            request,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
        return AuthorizationDecision(
            allowed=True,
            reason_code="READ_ONLY_ISOLATED_VERIFICATION_AUTHORIZED",
            decision_id="project-policy-" + hashlib.sha256(material).hexdigest()[:32],
            policy_bundle_hash=bundle_hash,
        ).model_dump(mode="json")

    def authorize_verified_project_repair(self, request: dict[str, Any]) -> dict[str, Any]:
        """Authorize one bounded repair only after it passes isolated gates."""
        _, bundle_hash = self._load_default_fast_meta()

        def deny(reason: str) -> dict[str, Any]:
            return AuthorizationDecision(
                allowed=False,
                reason_code=reason,
                policy_bundle_hash=bundle_hash,
            ).model_dump(mode="json")

        expected = {
            "source_tree_hash",
            "profile",
            "checkmate_verdict",
            "access_mode",
            "output_scope",
            "repair_sha256",
            "changed_files",
            "verification_verdict",
        }
        if not isinstance(request, dict) or set(request) != expected:
            return deny("PROJECT_REPAIR_REQUEST_INVALID")
        for field_name in ("source_tree_hash", "repair_sha256"):
            value = request.get(field_name)
            if not isinstance(value, str) or not _SHA256_HEX_RE.fullmatch(value):
                return deny("PROJECT_REPAIR_HASH_INVALID")
        from .project_models import SUPPORTED_PROFILES

        profile = request.get("profile")
        if profile not in SUPPORTED_PROFILES:
            return deny("PROJECT_PROFILE_UNSUPPORTED")
        if request.get("checkmate_verdict") != "PASS":
            return deny("CHECKMATE_PROJECT_REPAIR_DENIED")
        if request.get("verification_verdict") != "VERIFIED":
            return deny("UNVERIFIED_PROJECT_REPAIR_DENIED")
        if request.get("output_scope") != "SINGLE_FILE_DETERMINISTIC_MUTATION":
            return deny("PROJECT_REPAIR_SCOPE_DENIED")
        if request.get("access_mode") not in {"ISOLATED_ONLY", "APPLY_VERIFIED_CHANGE"}:
            return deny("PROJECT_REPAIR_ACCESS_MODE_DENIED")
        changed_files = request.get("changed_files")
        if not isinstance(changed_files, list) or len(changed_files) != 1:
            return deny("PROJECT_REPAIR_FILE_COUNT_DENIED")
        relative = changed_files[0]
        allowed_suffixes: tuple[str, ...] = (
            (".js", ".mjs", ".cjs") if profile == "node-javascript" else (".py",)
        )
        if (
            not isinstance(relative, str)
            or not relative.endswith(allowed_suffixes)
            or Path(relative).is_absolute()
            or ".." in Path(relative).parts
            or Path(relative).name.startswith("test_")
            or any(part.casefold() in {"test", "tests"} for part in Path(relative).parts)
        ):
            return deny("PROJECT_REPAIR_TARGET_DENIED")
        material = json.dumps(
            request,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
        reason = (
            "VERIFIED_PROJECT_REPAIR_APPLICATION_AUTHORIZED"
            if request["access_mode"] == "APPLY_VERIFIED_CHANGE"
            else "ISOLATED_PROJECT_REPAIR_AUTHORIZED"
        )
        return AuthorizationDecision(
            allowed=True,
            reason_code=reason,
            decision_id="project-repair-policy-" + hashlib.sha256(material).hexdigest()[:32],
            policy_bundle_hash=bundle_hash,
        ).model_dump(mode="json")
