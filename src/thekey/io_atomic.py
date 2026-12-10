"""Windows- and POSIX-safe atomic file writes.

On Windows, antivirus or file indexers can briefly lock a temporary or target
file around ``os.replace``, raising a transient ``PermissionError``. We write to
a unique temporary file in the destination directory, ``flush()`` + ``os.fsync()``
its descriptor before closing, retry ``os.replace`` with bounded short backoff on
``PermissionError``, and guarantee removal of the temporary file on any failure
so orphan ``*.tmp`` artifacts and leaked descriptors never accumulate.
"""

from __future__ import annotations

import codecs
import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any


def atomic_write_text(
    path: Path,
    text: str,
    *,
    encoding: str = "utf-8",
    max_retries: int = 8,
) -> Path:
    """Write ``text`` to ``path`` atomically with fsync and Windows lock retry."""
    if not isinstance(text, str):
        raise TypeError(f"atomic_write_text expected str, got {type(text).__name__}")
    # Validate codec and encode-ability before creating any on-disk temp file.
    codecs.lookup(encoding)
    text.encode(encoding)

    target = Path(path)
    parent = target.parent
    parent.mkdir(parents=True, exist_ok=True)

    attempts = max(1, int(max_retries))
    fd, tmp_name = tempfile.mkstemp(
        dir=str(parent),
        prefix=f"{target.name}.",
        suffix=".tmp",
    )
    fd_owned = True
    replaced = False
    try:
        fh = os.fdopen(fd, "w", encoding=encoding)
        fd_owned = False
        with fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())

        last_err: PermissionError | None = None
        for attempt in range(attempts):
            try:
                os.replace(tmp_name, target)
                replaced = True
                return target
            except PermissionError as exc:
                last_err = exc
                if attempt + 1 < attempts:
                    time.sleep(0.02 * (attempt + 1))
        if last_err is not None:
            raise last_err
        raise RuntimeError("atomic write failed")  # pragma: no cover
    finally:
        if fd_owned:
            try:
                os.close(fd)
            except OSError:
                pass
        if not replaced:
            for cleanup_attempt in range(3):
                try:
                    os.unlink(tmp_name)
                    break
                except FileNotFoundError:
                    break
                except PermissionError:  # pragma: no cover - Windows AV lock
                    if cleanup_attempt < 2:
                        time.sleep(0.01 * (cleanup_attempt + 1))
                except OSError:
                    break


def atomic_write_json(
    path: Path,
    payload: Any,
    *,
    encoding: str = "utf-8",
) -> Path:
    """Serialize ``payload`` deterministically and write it atomically.

    Serialization happens before creating any temporary file so non-serializable
    payloads fail cleanly without touching the filesystem.
    """
    text = json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True)
    return atomic_write_text(path, text, encoding=encoding)
