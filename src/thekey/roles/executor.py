"""EXECUTOR role.

Requires an approved plan. Works ONLY inside workspaces/<RUN_ID>/. Applies
approved structured operations (never arbitrary shell). Produces change
evidence and a diff. Does NOT modify the original project, THEKEY, policies, or
approvals. Rejects unapproved plans, ambiguous replacements, operations not in
the plan, and exceeded budgets (sections 5, 17).
"""

from __future__ import annotations

import difflib
from pathlib import Path

from ..actions import dispatch
from ..config import DEMO_APP_SOURCE, WORKSPACES_DIR
from ..errors import IncompatibleRunStateError, TheKeyError, UnauthorizedActionError
from ..workspaces import WorkspaceManager


class Executor:
    def __init__(self, run_id: str, workspace_root: Path = WORKSPACES_DIR, action_context=None):
        self.run_id = run_id
        self.wm = WorkspaceManager(workspace_root)
        self.ws = self.wm.create(run_id)
        self.action_context = action_context

    def _assert_approved(self, plan: dict) -> None:
        if not isinstance(plan, dict) or not plan.get("approved"):
            raise IncompatibleRunStateError(
                "Executor requires an approved plan", code="INCOMPATIBLE_RUN_STATE"
            )

    def prepare_workspace(self, demo_source: Path = DEMO_APP_SOURCE) -> dict:
        """Copy the original demo into the isolated workspace (read-only copy of
        the original; the workspace copy is the only thing ever modified)."""
        self.ws.mkdir(parents=True, exist_ok=True)
        src_dir = self.ws / "src" / "demo_app"
        src_dir.mkdir(parents=True, exist_ok=True)
        dest = src_dir / "calculator.py"
        dest.write_text(demo_source.read_text(encoding="utf-8"), encoding="utf-8")

        tests_dir = self.ws / "tests"
        tests_dir.mkdir(parents=True, exist_ok=True)
        # Minimal test module referencing the fixed behavior.
        (self.ws / "README.md").write_text(
            "# Demo App (governed workspace copy)\n\n"
            "This workspace copy is repaired by the governed run.\n"
            "Original source at examples/demo_app remains intentionally broken.\n",
            encoding="utf-8",
        )
        test_file = tests_dir / "test_calculator.py"
        test_file.write_text(
            "from src.demo_app.calculator import add\n\n"
            "def test_add_uses_addition():\n"
            "    assert add(2, 3) == 5\n",
            encoding="utf-8",
        )
        # Make src importable.
        (self.ws / "src" / "__init__.py").write_text("", encoding="utf-8")
        (self.ws / "src" / "demo_app" / "__init__.py").write_text("", encoding="utf-8")
        return {
            "status": "PREPARED",
            "workspace": str(self.ws),
            "copied_from": str(demo_source),
        }

    def apply_operation(self, operation: dict, plan: dict) -> dict:
        self._assert_approved(plan)
        if not isinstance(operation, dict):
            raise UnauthorizedActionError(
                "Operation must be a mapping", code="UNAUTHORIZED_ACTION"
            )
        # Operation must be in the approved plan and match its action + target binding.
        approved_ops: dict[str, dict] = {}
        for item in plan.get("operations", []):
            if isinstance(item, dict):
                item_id = item.get("op_id")
                if isinstance(item_id, str) and item_id:
                    approved_ops[item_id] = item
        op_id = operation.get("op_id")
        if not isinstance(op_id, str) or not op_id or op_id not in approved_ops:
            raise UnauthorizedActionError(
                f"Operation {op_id!r} not in approved plan",
                code="UNAUTHORIZED_ACTION",
            )
        approved_op = approved_ops[op_id]
        action_id = operation.get("action_id")
        if (
            not isinstance(action_id, str)
            or not action_id
            or action_id != approved_op.get("action_id")
        ):
            raise UnauthorizedActionError(
                f"Operation {op_id!r} action mismatch: {action_id!r}",
                code="UNAUTHORIZED_ACTION",
            )
        target_id = operation.get("target_id")
        if not isinstance(target_id, str) or not target_id:
            raise TheKeyError(f"Unknown target id: {target_id!r}", code="UNKNOWN_TARGET")
        if target_id != approved_op.get("target_id"):
            raise UnauthorizedActionError(
                f"Operation {op_id!r} target mismatch: {target_id!r}",
                code="UNAUTHORIZED_ACTION",
            )
        # Map declared target id -> workspace relative path.
        ws_relative = {
            "DEMO_CALCULATOR": "src/demo_app/calculator.py",
        }.get(target_id)
        if ws_relative is None:
            raise TheKeyError(f"Unknown target id: {target_id!r}", code="UNKNOWN_TARGET")
        raw_params = operation.get("parameters", {})
        if not isinstance(raw_params, dict):
            raise TheKeyError("Operation parameters must be a mapping", code="INVALID_ARGUMENTS")
        params = dict(raw_params)
        params["target_id"] = ws_relative
        if action_id == "REPLACE_EXACT_TEXT":
            expected = operation.get("expected")
            replacement = operation.get("replacement")
            if not isinstance(expected, str) or not expected or not isinstance(replacement, str):
                raise TheKeyError(
                    "REPLACE_EXACT_TEXT requires non-empty expected and string replacement",
                    code="INVALID_ARGUMENTS",
                )
            params["expected"] = expected
            params["replacement"] = replacement
        result = dispatch(
            action_id,
            self.run_id,
            params,
            context=self.action_context,
        )
        return {
            "status": result.get("status"),
            "action_id": action_id,
            "result": result,
            "authorization": result["authorization"],
            "transaction_id": result["transaction_id"],
        }

    def generate_diff(self, demo_source: Path = DEMO_APP_SOURCE) -> str:
        original = demo_source.read_text(encoding="utf-8").splitlines()
        workspace_file = self.ws / "src" / "demo_app" / "calculator.py"
        modified = workspace_file.read_text(encoding="utf-8").splitlines()
        diff = difflib.unified_diff(
            original,
            modified,
            fromfile="examples/demo_app/calculator.py (original, untouched)",
            tofile="workspaces/{}/src/demo_app/calculator.py (repaired)".format(self.run_id),
            lineterm="",
        )
        return "\n".join(diff)
