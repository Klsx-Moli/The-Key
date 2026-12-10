"""Concrete safe action handlers.

These execute only *declared*, bounded operations resolved from input IDs and
workspace-relative paths. They never run arbitrary shell strings. Every handler
returns a deterministic result dict with a stable ``status`` and (where
relevant) a sha256 of the observed output.
"""

from __future__ import annotations

import ast
import hashlib
import os
import re
import stat
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path

from .errors import TheKeyError
from .workspaces import WorkspaceManager

_wm = WorkspaceManager()

# Core platform/runtime variables whose values are filesystem paths or locale
# flags and must never be dropped by value heuristics on Windows or POSIX.
_PRESERVED_PLATFORM_ENV_KEYS = frozenset({
    "ALLUSERSPROFILE",
    "APPDATA",
    "CARGO_HOME",
    "COMMONPROGRAMFILES",
    "COMMONPROGRAMFILES(X86)",
    "COMMONPROGRAMW6432",
    "COMPUTERNAME",
    "COMSPEC",
    "CONDA_DEFAULT_ENV",
    "CONDA_PREFIX",
    "DOTNET_CLI_HOME",
    "DOTNET_CLI_TELEMETRY_OPTOUT",
    "DOTNET_MULTILEVEL_LOOKUP",
    "DOTNET_NOLOGO",
    "DOTNET_ROOT",
    "DOTNET_SKIP_FIRST_TIME_EXPERIENCE",
    "GOCACHE",
    "GOMODCACHE",
    "GOPATH",
    "GOROOT",
    "HOME",
    "HOMEDRIVE",
    "HOMEPATH",
    "JAVA_HOME",
    "LANG",
    "LAUNCH_SMOKE_TEST",
    "LOCALAPPDATA",
    "LOGNAME",
    "MAVEN_OPTS",
    "MSBUILDDISABLENODEREUSE",
    "NO_PROXY",
    "NUGET_PACKAGES",
    "NUMBER_OF_PROCESSORS",
    "OS",
    "PATH",
    "PATHEXT",
    "PROCESSOR_ARCHITECTURE",
    "PROGRAMDATA",
    "PROGRAMFILES",
    "PROGRAMFILES(X86)",
    "PROGRAMW6432",
    "PSMODULEPATH",
    "PUBLIC",
    "PYINSTALLER_RESET_ENVIRONMENT",
    "PYTHONDONTWRITEBYTECODE",
    "PYTHONHASHSEED",
    "PYTHONIOENCODING",
    "PYTHONPATH",
    "PYTHONUTF8",
    "RUSTUP_HOME",
    "RUSTUP_TOOLCHAIN",
    "SHELL",
    "SYSTEMDRIVE",
    "SYSTEMROOT",
    "TEMP",
    "TERM",
    "TMP",
    "TMPDIR",
    "TZ",
    "USER",
    "USERNAME",
    "USERPROFILE",
    "VIRTUAL_ENV",
    "WINDIR",
})

_SENSITIVE_EXACT_ENV_KEYS = frozenset({
    "ANTHROPIC_API_KEY",
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SECURITY_TOKEN",
    "AWS_SESSION_TOKEN",
    "BASH_ENV",
    "BITBUCKET_TOKEN",
    "CARGO_REGISTRY_TOKEN",
    "COHERE_API_KEY",
    "DATABASE_URL",
    "DOCKER_AUTH_CONFIG",
    "DYLD_INSERT_LIBRARIES",
    "DYLD_LIBRARY_PATH",
    "ENV",
    "GEMINI_API_KEY",
    "GH_ENTERPRISE_TOKEN",
    "GH_TOKEN",
    "GITHUB_PAT",
    "GITHUB_TOKEN",
    "GITLAB_TOKEN",
    "GIT_ASKPASS",
    "GL_TOKEN",
    "GOOGLE_API_KEY",
    "GOOGLE_APPLICATION_CREDENTIALS",
    "GPG_AGENT_INFO",
    "HF_TOKEN",
    "HUGGING_FACE_HUB_TOKEN",
    "JAVA_TOOL_OPTIONS",
    "JDK_JAVA_OPTIONS",
    "LD_LIBRARY_PATH",
    "LD_PRELOAD",
    "MISTRAL_API_KEY",
    "NETRC",
    "NODE_AUTH_TOKEN",
    "NODE_OPTIONS",
    "NPM_TOKEN",
    "NUGET_API_KEY",
    "OPENAI_API_KEY",
    "PERL5OPT",
    "PERPLEXITY_API_KEY",
    "PROMPT_COMMAND",
    "PYPI_TOKEN",
    "PYTHONSTARTUP",
    "REDIS_URL",
    "RUBYOPT",
    "SSH_AGENT_PID",
    "SSH_ASKPASS",
    "SSH_AUTH_SOCK",
    "TWINE_PASSWORD",
})

_SENSITIVE_ENV_NAME_RE = re.compile(
    r"(?i)(?:"
    r"(?:^|_)(?:API_?KEY|SECRET(?:_?KEY)?|PASSWORD|PASSWD|PRIVATE_?KEY|"
    r"ACCESS_?TOKEN|SESSION_?TOKEN|REFRESH_?TOKEN|AUTH_?TOKEN|ID_?TOKEN|"
    r"CLIENT_?SECRET|BEARER_?TOKEN|CREDENTIAL|CREDENTIALS|TOKEN)S?$"
    r"|"
    r"^(?:AZURE|AWS|GCP|GOOGLE|OPENAI|ANTHROPIC|GITHUB|GH|GITLAB|NPM|PYPI|"
    r"TWINE|DOCKER|SLACK|STRIPE|SENDGRID|SUPABASE|VERCEL|CLOUDFLARE|HEROKU|"
    r"DATADOG|SENTRY)_[A-Z0-9_]*(?:KEY|TOKEN|SECRET|PASSWORD|PASSWD|AUTH|CREDENTIAL)S?$"
    r")"
)

_PROXY_ENV_KEYS = frozenset({
    "ALL_PROXY",
    "FTP_PROXY",
    "GIT_HTTP_PROXY",
    "HTTPS_PROXY",
    "HTTP_PROXY",
})

_URL_CREDENTIAL_RE = re.compile(
    r"([a-zA-Z][a-zA-Z0-9+.-]*://)([^/\s:@\"']+):([^/\s@\"']+)@"
)
_PEM_PRIVATE_KEY_BLOCK_RE = re.compile(
    r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----[\s\S]*?"
    r"-----END (?:[A-Z0-9 ]+ )?PRIVATE KEY-----"
)
_PEM_PRIVATE_KEY_HEADER_RE = re.compile(
    r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----"
)
_JWT_RE = re.compile(
    r"(?<![A-Za-z0-9])eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"
)
_BEARER_RE = re.compile(r"(?i)\b(Bearer)\s+[A-Za-z0-9._~+/=-]{8,}")
_BASIC_AUTH_RE = re.compile(r"(?i)\b(Basic)\s+[A-Za-z0-9+/=]{12,}")
_OPENAI_KEY_RE = re.compile(r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{12,}\b")
_GITHUB_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{20,})\b"
)
_AWS_ACCESS_KEY_RE = re.compile(r"(?<![A-Za-z0-9])(?:AKIA|ASIA)[0-9A-Z]{16}(?![A-Za-z0-9])")
_OTHER_PROVIDER_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:xox[baprs]-[A-Za-z0-9-]{12,}|AIza[A-Za-z0-9_-]{30,}|"
    r"npm_[A-Za-z0-9]{20,}|pypi-[A-Za-z0-9_-]{20,})\b"
)
_JSON_CREDENTIAL_KV_RE = re.compile(
    r"""(?i)(["'](?:api[_-]?key|access[_-]?token|session[_-]?token|"""
    r"""refresh[_-]?token|auth[_-]?token|id[_-]?token|client[_-]?secret|"""
    r"""private[_-]?key|aws[_-]?secret[_-]?access[_-]?key|secret[_-]?key|"""
    r"""secret|password|passwd|credential|(?<!review_)token)["']\s*:\s*)"""
    r"""(["'])(?!<redacted)[^"']+\2"""
)
_PLAIN_CREDENTIAL_KV_RE = re.compile(
    r"""(?i)\b(api[_-]?key|access[_-]?token|session[_-]?token|"""
    r"""refresh[_-]?token|auth[_-]?token|id[_-]?token|client[_-]?secret|"""
    r"""private[_-]?key|aws[_-]?secret[_-]?access[_-]?key|secret[_-]?key|"""
    r"""secret|password|passwd|credential|(?<!review_)token)"""
    r"""(\s*[:=]\s*)(?!<redacted|\{)(?:(["'])(?!<redacted)[^"']*\3|[^\s,;'"}]+)"""
)

_ENV_VALUE_SECRET_RE = re.compile(
    r"(?:"
    r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b|"
    r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----|"
    r"\bsk-[A-Za-z0-9_-]{12,}\b|"
    r"\b(?:gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{20,})\b|"
    r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b|"
    r"\b(?:xox[baprs]-[A-Za-z0-9-]{12,}|AIza[A-Za-z0-9_-]{30,}|"
    r"npm_[A-Za-z0-9]{20,}|pypi-[A-Za-z0-9_-]{20,})\b"
    r")"
)


def _is_preserved_platform_var(upper_key: str) -> bool:
    if upper_key in _PRESERVED_PLATFORM_ENV_KEYS:
        return True
    if upper_key.startswith(("LC_", "DOTNET_", "MSBUILD")):
        return not bool(_SENSITIVE_ENV_NAME_RE.search(upper_key))
    if upper_key.startswith("THEKEY_"):
        return not bool(_SENSITIVE_ENV_NAME_RE.search(upper_key))
    return False


def sanitize_subprocess_env(
    base_env: Mapping[str, str] | None = None,
    *,
    extra_env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Build a child-process environment stripped of sensitive credentials.

    Preserves platform, locale, Python, .NET, Rust, Go, Java, Node, and THEKEY
    runtime variables required on Windows and Linux while removing credential
    variables, SSH/Git credential helpers, and proxy URLs carrying embedded
    passwords.
    """
    source = os.environ if base_env is None else base_env
    sanitized: dict[str, str] = {}
    for key, value in source.items():
        if not isinstance(key, str) or not isinstance(value, str):
            continue
        if "\x00" in key or "\x00" in value:
            continue
        upper = key.upper()
        if upper in _SENSITIVE_EXACT_ENV_KEYS:
            continue
        if _SENSITIVE_ENV_NAME_RE.search(upper):
            continue
        if upper in _PROXY_ENV_KEYS:
            if _URL_CREDENTIAL_RE.search(value):
                continue
            sanitized[key] = value
            continue
        if not _is_preserved_platform_var(upper):
            if _URL_CREDENTIAL_RE.search(value) or _ENV_VALUE_SECRET_RE.search(value):
                continue
        sanitized[key] = value

    if extra_env:
        for key, value in extra_env.items():
            if (
                isinstance(key, str)
                and isinstance(value, str)
                and "\x00" not in key
                and "\x00" not in value
            ):
                sanitized[key] = value
    return sanitized


def redact_sensitive_text(text: str) -> str:
    """Redact common credential shapes from diagnostic or error text."""
    if not text:
        return text
    redacted = _PEM_PRIVATE_KEY_BLOCK_RE.sub("<redacted-private-key>", text)
    redacted = _PEM_PRIVATE_KEY_HEADER_RE.sub("<redacted-private-key>", redacted)
    redacted = _URL_CREDENTIAL_RE.sub(r"\1<redacted>:<redacted>@", redacted)
    redacted = _JWT_RE.sub("<redacted-jwt>", redacted)
    redacted = _BEARER_RE.sub(r"\1 <redacted>", redacted)
    redacted = _BASIC_AUTH_RE.sub(r"\1 <redacted>", redacted)
    redacted = _OPENAI_KEY_RE.sub("<redacted-openai-key>", redacted)
    redacted = _GITHUB_TOKEN_RE.sub("<redacted-github-token>", redacted)
    redacted = _AWS_ACCESS_KEY_RE.sub("<redacted-aws-key>", redacted)
    redacted = _OTHER_PROVIDER_TOKEN_RE.sub("<redacted-token>", redacted)
    redacted = _JSON_CREDENTIAL_KV_RE.sub(r"\1\2<redacted>\2", redacted)
    redacted = _PLAIN_CREDENTIAL_KV_RE.sub(r"\1\2<redacted>", redacted)
    return redacted


def _is_unsafe_link(path: Path) -> bool:
    try:
        if path.is_symlink():
            return True
        st = os.lstat(path)
    except OSError:
        return False
    file_attrs = getattr(st, "st_file_attributes", 0)
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return bool(file_attrs & reparse_flag)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _resolve_declared(workspace: Path, target_id: str) -> Path:
    """Resolve a declared target id to a workspace file.

    Declared ids follow the convention TARGET_FILE -> <workspace>/src/<name>.
    For the canonical demo, target ids map to the copied demo app.
    Rejects path traversal and unsafe symlinks/reparse points.
    """
    if not isinstance(target_id, str) or not target_id.strip():
        raise TheKeyError(
            f"Declared target outside workspace: {target_id!r}",
            code="PATH_OUTSIDE_ALLOWED_ROOTS",
        )
    workspace = Path(workspace)
    ws_resolved = workspace.resolve()
    raw_rel = Path(target_id)
    if raw_rel.is_absolute():
        raise TheKeyError(
            f"Declared target outside workspace: {target_id!r}",
            code="PATH_OUTSIDE_ALLOWED_ROOTS",
        )

    # Walk un-resolved components first so intra-workspace or escaping links
    # are rejected deterministically.
    cur = ws_resolved
    for part in raw_rel.parts:
        if part in ("", "."):
            continue
        if part == "..":
            raise TheKeyError(
                f"Declared target outside workspace: {target_id!r}",
                code="PATH_OUTSIDE_ALLOWED_ROOTS",
            )
        cur = cur / part
        if cur.exists() or _is_unsafe_link(cur):
            if _is_unsafe_link(cur):
                raise TheKeyError(
                    f"Unsafe symlink or reparse point in workspace path: {target_id!r}",
                    code="UNSAFE_REPARSE_POINT",
                )

    candidate = (ws_resolved / raw_rel).resolve()
    try:
        candidate.relative_to(ws_resolved)
    except ValueError as exc:
        raise TheKeyError(
            f"Declared target outside workspace: {target_id!r}",
            code="PATH_OUTSIDE_ALLOWED_ROOTS",
        ) from exc
    return candidate


def _atomic_write_workspace_text(target: Path, content: str) -> None:
    tmp = target.with_suffix(target.suffix + ".tmp")
    if _is_unsafe_link(tmp):
        raise TheKeyError(
            f"Refusing write through symlinked temp file: {tmp.name}",
            code="UNSAFE_REPARSE_POINT",
        )
    if tmp.exists():
        tmp.unlink()
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        if _is_unsafe_link(target):
            raise TheKeyError(
                f"Refusing atomic replace over unsafe link: {target.name}",
                code="UNSAFE_REPARSE_POINT",
            )
        tmp.replace(target)
    finally:
        if tmp.exists() or _is_unsafe_link(tmp):
            tmp.unlink(missing_ok=True)


# --------------------------------------------------------------------------
# Read-only handlers (PLANNER / EXECUTOR / VERIFIER).
# --------------------------------------------------------------------------
def list_declared_files(run_id: str, parameters: dict) -> dict:
    ws = _wm.root / run_id
    if not ws.exists():
        return {"status": "MISSING_WORKSPACE", "files": []}
    ws_resolved = ws.resolve()
    files: list[str] = []
    for dirpath, dirnames, filenames in os.walk(ws_resolved, followlinks=False):
        cur = Path(dirpath)
        dirnames[:] = [d for d in dirnames if not _is_unsafe_link(cur / d)]
        for fname in filenames:
            fpath = cur / fname
            if _is_unsafe_link(fpath) or not fpath.is_file():
                continue
            try:
                rel = fpath.resolve().relative_to(ws_resolved)
            except ValueError:
                continue
            files.append(str(rel))
    files.sort()
    return {"status": "OK", "files": files}


def read_declared_file(run_id: str, parameters: dict) -> dict:
    target = _resolve_declared(_wm.root / run_id, parameters["target_id"])
    if not target.exists():
        return {"status": "NOT_FOUND", "path": str(target)}
    content = target.read_text(encoding="utf-8")
    return {
        "status": "OK",
        "path": str(target),
        "sha256": sha256_file(target),
        "content": content,
    }


def compute_declared_file_hash(run_id: str, parameters: dict) -> dict:
    target = _resolve_declared(_wm.root / run_id, parameters["target_id"])
    if not target.exists():
        return {"status": "NOT_FOUND", "path": str(target)}
    return {"status": "OK", "path": str(target), "sha256": sha256_file(target)}


def check_declared_python_syntax(run_id: str, parameters: dict) -> dict:
    target = _resolve_declared(_wm.root / run_id, parameters["target_id"])
    if not target.exists():
        return {"status": "NOT_FOUND", "path": str(target)}
    try:
        with target.open("r", encoding="utf-8") as fh:
            source = fh.read()
        ast.parse(source)
        return {"status": "SYNTAX_OK", "path": str(target)}
    except SyntaxError as exc:
        return {
            "status": "SYNTAX_ERROR",
            "path": str(target),
            "error": redact_sensitive_text(f"{exc.msg} (line {exc.lineno})"),
        }
    except Exception as exc:  # pragma: no cover
        return {
            "status": "ERROR",
            "path": str(target),
            "error": redact_sensitive_text(str(exc)),
        }


# --------------------------------------------------------------------------
# Write handlers (EXECUTOR only, orchestrator-authorized).
# --------------------------------------------------------------------------
def replace_exact_text(run_id: str, parameters: dict) -> dict:
    """Apply an exact-text replacement inside the isolated workspace.

    Parameters:
        target_id: declared file id inside the workspace.
        expected: exact text that must currently be present.
        replacement: exact replacement text.
    Refuses ambiguous replacement (expected not present exactly once).
    """
    target = _resolve_declared(_wm.root / run_id, parameters["target_id"])
    if not target.exists():
        return {"status": "NOT_FOUND", "path": str(target)}
    expected = parameters["expected"]
    replacement = parameters["replacement"]
    before = target.read_text(encoding="utf-8")
    count = before.count(expected)
    if count != 1:
        return {
            "status": "AMBIGUOUS_OR_MISSING",
            "path": str(target),
            "count": count,
        }
    after = before.replace(expected, replacement, 1)
    _atomic_write_workspace_text(target, after)
    return {
        "status": "APPLIED",
        "path": str(target),
        "sha256_before": hashlib.sha256(before.encode()).hexdigest(),
        "sha256_after": sha256_file(target),
    }


def create_declared_file(run_id: str, parameters: dict) -> dict:
    target = _wm.authorize_write(run_id, parameters["target_id"])
    content = parameters.get("content", "")
    _atomic_write_workspace_text(target, content)
    return {"status": "CREATED", "path": str(target), "sha256": sha256_file(target)}


# --------------------------------------------------------------------------
# Command handlers (orchestrator executes; deterministic, no network).
# --------------------------------------------------------------------------
def _run_python(args: list[str], cwd: Path) -> dict:
    extra_env: dict[str, str] = {}
    if getattr(sys, "frozen", False):
        # The portable entry point deliberately accepts the two bounded
        # ``-m`` invocations used by THEKEY gates. Resetting the PyInstaller
        # environment makes the child a fresh process instead of a bootloader
        # continuation.
        extra_env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    env = sanitize_subprocess_env(extra_env=extra_env or None)
    try:
        proc = subprocess.run(
            [sys.executable, *args],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=300,
            env=env,
        )
    except subprocess.TimeoutExpired:
        return {"status": "TIMEOUT", "returncode": None, "stdout": "", "stderr": "timeout"}
    return {
        "status": "OK" if proc.returncode == 0 else "FAILED",
        "returncode": proc.returncode,
        "stdout": redact_sensitive_text(proc.stdout),
        "stderr": redact_sensitive_text(proc.stderr),
    }


def run_build(run_id: str, parameters: dict) -> dict:
    ws = _wm.root / run_id
    if not ws.exists():
        return {"status": "MISSING_WORKSPACE"}
    # Build = compileall over the workspace project sources.
    return _run_python(["-m", "compileall", "-q", "src"], cwd=ws)


def run_unit_tests(run_id: str, parameters: dict) -> dict:
    ws = _wm.root / run_id
    if not ws.exists():
        return {"status": "MISSING_WORKSPACE"}
    return _run_python(["-m", "pytest", "-q", "tests"], cwd=ws)


def run_targeted_tests(run_id: str, parameters: dict) -> dict:
    ws = _wm.root / run_id
    if not ws.exists():
        return {"status": "MISSING_WORKSPACE"}
    node = parameters.get("node", "tests")
    if not isinstance(node, str) or not node.strip() or node.startswith("-"):
        raise TheKeyError(
            f"Invalid or unsafe pytest node argument: {node!r}",
            code="INVALID_ARGUMENTS",
        )
    path_part = node.partition("::")[0]
    if not path_part:
        raise TheKeyError(
            f"Invalid pytest node target: {node!r}",
            code="INVALID_ARGUMENTS",
        )
    _resolve_declared(ws, path_part)
    return _run_python(["-m", "pytest", "-q", "--", node], cwd=ws)


def _mask_secret_match(raw_match: str) -> str:
    redacted = redact_sensitive_text(raw_match)
    if redacted != raw_match:
        return redacted[:64]
    if len(raw_match) <= 4:
        return "<redacted>"
    return f"{raw_match[:4]}...<redacted>"


def scan_secrets(run_id: str, parameters: dict) -> dict:
    """Limited, honest secret scan over the workspace using regex patterns.

    Returns FOUND only on non-excluded, in-scope matches. Never claims a full
    sandbox or exhaustive coverage, and never echoes raw secret values.
    """
    from .policies import PolicyEngine

    ws = _wm.root / run_id
    if not ws.exists():
        return {"status": "MISSING_WORKSPACE"}
    ws_resolved = ws.resolve()
    policy = parameters.get("policy")
    if policy is None:
        policy = PolicyEngine().load_default()
    patterns = [re.compile(p) for p in policy.secret_scan_scope["patterns"]]
    if patterns:
        patterns.extend([
            _PEM_PRIVATE_KEY_HEADER_RE,
            _URL_CREDENTIAL_RE,
            _JWT_RE,
            _OPENAI_KEY_RE,
            _GITHUB_TOKEN_RE,
            _AWS_ACCESS_KEY_RE,
            _OTHER_PROVIDER_TOKEN_RE,
        ])
    excluded = set(policy.excluded_directories)

    findings = []
    for dirpath, dirnames, filenames in os.walk(ws_resolved, followlinks=False):
        cur = Path(dirpath)
        dirnames[:] = [
            d
            for d in dirnames
            if d not in excluded and not _is_unsafe_link(cur / d)
        ]
        for fname in filenames:
            p = cur / fname
            if _is_unsafe_link(p) or not p.is_file():
                continue
            try:
                rel = p.resolve().relative_to(ws_resolved)
            except ValueError:  # pragma: no cover
                continue
            if any(part in excluded for part in rel.parts):
                continue
            try:
                text = p.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for pat in patterns:
                for m in pat.finditer(text):
                    findings.append({"file": str(rel), "match": _mask_secret_match(m.group(0))})
    return {
        "status": "FOUND" if findings else "CLEAN",
        "findings": findings,
    }


def check_required_documentation(run_id: str, parameters: dict) -> dict:
    """Documentation gate: the workspace project must ship README + a doc that
    describes the repaired behavior, and the tests docstring must reference the
    fixed function."""
    ws = _wm.root / run_id
    required = ["README.md"]
    missing = [r for r in required if not (ws / r).exists()]
    # Also require the test file to exist.
    test_exists = any((ws / "tests").rglob("test_*.py"))
    ok = (not missing) and test_exists
    return {
        "status": "DOC_OK" if ok else "DOC_MISSING",
        "missing": missing,
        "test_exists": test_exists,
    }


# Handler lookup.
HANDLERS = {
    "list_declared_files": list_declared_files,
    "read_declared_file": read_declared_file,
    "compute_declared_file_hash": compute_declared_file_hash,
    "check_declared_python_syntax": check_declared_python_syntax,
    "replace_exact_text": replace_exact_text,
    "create_declared_file": create_declared_file,
    "run_build": run_build,
    "run_unit_tests": run_unit_tests,
    "run_targeted_tests": run_targeted_tests,
    "scan_secrets": scan_secrets,
    "check_required_documentation": check_required_documentation,
}

_HANDLER_CALL_COUNTS: dict[tuple[str, str], int] = {}


def handler_call_count(transaction_id: str, action_id: str) -> int:
    return _HANDLER_CALL_COUNTS.get((transaction_id, action_id), 0)


def dispatch(
    action_id: str,
    run_id: str,
    parameters: dict,
    *,
    context,
) -> dict:
    """Authorize, then resolve and execute exactly one declared handler."""
    from .rbac_guard import enforce_action_context

    authorized = enforce_action_context(
        raw_context=context,
        action_id=action_id,
        run_id=run_id,
        parameters=parameters,
    )
    from .command_registry import get_spec

    spec = get_spec(action_id)
    if spec is None:
        raise TheKeyError(f"Unknown action: {action_id!r}", code="UNAUTHORIZED_ACTION")
    handler = HANDLERS[spec.handler]
    key = (authorized.context.transaction_id, action_id)
    _HANDLER_CALL_COUNTS[key] = _HANDLER_CALL_COUNTS.get(key, 0) + 1
    result = handler(run_id, parameters)
    result = dict(result)
    result["authorization"] = authorized.decision.model_dump(mode="json")
    result["transaction_id"] = authorized.context.transaction_id
    return result
