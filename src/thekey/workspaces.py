"""Workspace creation, path authorization, and streaming workspace hashing.

All model-visible paths are relative *IDs* resolved against a single allowed
root. We never use startswith()/commonprefix() for security; we use
Path.resolve() + Path.relative_to() and reject reparse points / symlinks /
junctions in write paths. (section 21)
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

from .config import WORKSPACES_DIR
from .errors import UnauthorizedPathError
from .evidence import sha256_file

EPHEMERAL_WORKSPACE_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        "__pycache__",
        ".pytest_cache",
        ".venv",
        "node_modules",
        ".ruff_cache",
        ".mypy_cache",
    }
)


def _is_reparse_point(path: Path) -> bool:
    """Detect Windows reparse points (symlinks, junctions, symlink dirs)."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    # FILE_ATTRIBUTE_REPARSE_POINT = 0x400
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return bool(getattr(st, "st_file_attributes", 0) & reparse_flag)


def _is_symlink(path: Path) -> bool:
    try:
        return path.is_symlink()
    except OSError:
        return False


def _normalize_relative_parts(relative_id: str) -> tuple[str, ...]:
    """Normalize a relative workspace identifier without touching disk.

    Raises ``UnauthorizedPathError`` immediately on absolute paths, drive-rooted
    paths, or parent-directory traversal escaping the workspace root.
    """
    if not isinstance(relative_id, str) or not relative_id:
        raise UnauthorizedPathError(
            f"Invalid workspace path: {relative_id!r}",
            code="PATH_OUTSIDE_ALLOWED_ROOTS",
        )
    rel_path = Path(relative_id)
    if (
        rel_path.is_absolute()
        or relative_id.startswith(("/", "\\"))
        or (len(relative_id) >= 2 and relative_id[1] == ":")
    ):
        raise UnauthorizedPathError(
            f"Path outside allowed root: {relative_id!r}",
            code="PATH_OUTSIDE_ALLOWED_ROOTS",
        )
    stack: list[str] = []
    for raw_part in relative_id.replace("\\", "/").split("/"):
        if not raw_part or raw_part == ".":
            continue
        if raw_part == "..":
            if not stack:
                raise UnauthorizedPathError(
                    f"Path outside allowed root: {relative_id!r}",
                    code="PATH_OUTSIDE_ALLOWED_ROOTS",
                )
            stack.pop()
        else:
            stack.append(raw_part)
    return tuple(stack)


class WorkspaceManager:
    """Creates isolated run workspaces and authorizes path access."""

    def __init__(self, root: Path = WORKSPACES_DIR):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _workspace_dir(self, run_id: str, *, ensure_exists: bool = True) -> Path:
        if (
            not isinstance(run_id, str)
            or not run_id
            or run_id in {".", ".."}
            or "/" in run_id
            or "\\" in run_id
        ):
            candidate_ws = (self.root / str(run_id)).resolve()
            try:
                candidate_ws.relative_to(self.root)
            except ValueError as exc:
                raise UnauthorizedPathError(
                    f"Workspace run_id outside allowed root: {run_id!r}",
                    code="PATH_OUTSIDE_ALLOWED_ROOTS",
                ) from exc
            if candidate_ws == self.root:
                raise UnauthorizedPathError(
                    f"Invalid workspace run_id: {run_id!r}",
                    code="PATH_OUTSIDE_ALLOWED_ROOTS",
                )
            ws = candidate_ws
        else:
            ws = self.root / run_id
            if _is_symlink(ws):
                ws = ws.resolve()
                try:
                    ws.relative_to(self.root)
                except ValueError as exc:
                    raise UnauthorizedPathError(
                        f"Workspace symlink outside allowed root: {run_id!r}",
                        code="PATH_OUTSIDE_ALLOWED_ROOTS",
                    ) from exc
        if ensure_exists and not ws.exists():
            ws.mkdir(parents=True, exist_ok=True)
        return ws

    def create(self, run_id: str) -> Path:
        return self._workspace_dir(run_id, ensure_exists=True)

    def path_for(self, run_id: str, relative_id: str) -> Path:
        """Resolve a relative id inside the run workspace.

        Raises UnauthorizedPathError on traversal, sibling-prefix attack,
        protected path, or unsafe reparse point.
        """
        ws = self._workspace_dir(run_id, ensure_exists=True)
        parts = _normalize_relative_parts(relative_id)
        cur = ws
        has_symlink = False
        for part in parts:
            cur = cur / part
            try:
                st = os.lstat(cur)
            except FileNotFoundError:
                cur = ws.joinpath(*parts)
                break
            except OSError:
                has_symlink = True
                break
            if stat.S_ISLNK(st.st_mode):
                has_symlink = True
                break
        if has_symlink:
            candidate = (ws / relative_id).resolve()
            try:
                candidate.relative_to(ws)
            except ValueError as exc:
                raise UnauthorizedPathError(
                    f"Path outside allowed root: {relative_id!r}",
                    code="PATH_OUTSIDE_ALLOWED_ROOTS",
                ) from exc
            return candidate
        return cur

    def authorize_write(
        self,
        run_id: str,
        relative_id: str,
        *,
        allow_create_parents: bool = True,
    ) -> Path:
        """Authorize an absolute write path inside the run workspace.

        Rejects reparse points, symlinks, and junctions anywhere on the
        workspace path (except the final target may be created fresh).
        """
        ws = self._workspace_dir(run_id, ensure_exists=True)
        parts = _normalize_relative_parts(relative_id)

        if ws.exists() and (_is_reparse_point(ws) or _is_symlink(ws)):
            raise UnauthorizedPathError(
                f"Unsafe reparse point in path: {ws}",
                code="UNSAFE_REPARSE_POINT",
            )

        cur = ws
        last_idx = len(parts) - 1
        for idx, part in enumerate(parts):
            cur = cur / part
            try:
                st = os.lstat(cur)
            except FileNotFoundError:
                break
            except OSError as exc:
                raise UnauthorizedPathError(
                    f"Cannot inspect path component: {cur}",
                    code="UNSAFE_REPARSE_POINT",
                ) from exc
            is_link = stat.S_ISLNK(st.st_mode) or _is_symlink(cur)
            if is_link or _is_reparse_point(cur):
                msg = (
                    f"Target is a reparse point: {cur}"
                    if idx == last_idx
                    else f"Unsafe reparse point in path: {cur}"
                )
                raise UnauthorizedPathError(msg, code="UNSAFE_REPARSE_POINT")

        target = ws.joinpath(*parts)
        if allow_create_parents:
            target.parent.mkdir(parents=True, exist_ok=True)
        return target

    def is_inside(self, run_id: str, candidate: Path) -> bool:
        ws = (self.root / run_id).resolve()
        try:
            Path(candidate).resolve().relative_to(ws)
            return True
        except ValueError:
            return False

    def hash_workspace_files(
        self,
        run_id: str,
        *,
        exclude_ephemeral: bool = True,
    ) -> dict[str, str]:
        """Stream-hash regular files inside ``workspaces/<run_id>``.

        Skips symlinks/reparse points and prunes ephemeral tool caches
        (``.git``, ``__pycache__``, ``.pytest_cache``, ``.venv``, ``node_modules``)
        before descending so recovery/inspection remains fast and bounded in RAM.
        """
        ws = self.root / run_id
        if not ws.exists() or _is_symlink(ws) or _is_reparse_point(ws):
            return {}
        excluded = EPHEMERAL_WORKSPACE_DIRS if exclude_ephemeral else frozenset()
        hashes: dict[str, str] = {}
        for dirpath, dirnames, filenames in os.walk(ws, topdown=True, followlinks=False):
            parent = Path(dirpath)
            dirnames[:] = sorted(
                d
                for d in dirnames
                if d not in excluded
                and not _is_symlink(parent / d)
                and not _is_reparse_point(parent / d)
            )
            for fname in sorted(filenames):
                fpath = parent / fname
                if _is_symlink(fpath) or _is_reparse_point(fpath):
                    continue
                try:
                    rel_key = str(fpath.relative_to(ws))
                    hashes[rel_key] = sha256_file(fpath)
                except OSError:
                    continue
        return hashes
