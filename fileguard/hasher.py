"""SHA-256 and quick hashing utilities for fast duplicate detection."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Callable, Optional

# 64 KB block size for file reading
CHUNK_SIZE: int = 64 * 1024
# 16 KB sample size for quick candidate matching
QUICK_HASH_SAMPLE_SIZE: int = 16 * 1024


def compute_quick_hash(path: Path | str) -> str:
    """Compute a fast preliminary hash over the first and last chunks of a file.

    Used to quickly filter out files of identical size that differ in contents
    without having to read hundreds of megabytes.
    """
    p = Path(path)
    try:
        size = p.stat().st_size
    except (OSError, PermissionError):
        return ""

    hasher = hashlib.sha256()
    try:
        with p.open("rb") as f:
            if size <= QUICK_HASH_SAMPLE_SIZE * 2:
                # File is small enough; read it entirely
                data = f.read()
                hasher.update(data)
            else:
                head = f.read(QUICK_HASH_SAMPLE_SIZE)
                hasher.update(head)
                f.seek(-QUICK_HASH_SAMPLE_SIZE, 2)
                tail = f.read(QUICK_HASH_SAMPLE_SIZE)
                hasher.update(tail)
    except (OSError, PermissionError):
        return ""

    return hasher.hexdigest()


def compute_full_sha256(
    path: Path | str,
    progress_callback: Optional[Callable[[int], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> Optional[str]:
    """Compute the full SHA-256 checksum of a file.

    Parameters
    ----------
    path : Path | str
        Path to the target file.
    progress_callback : callable, optional
        Invoked with bytes read per chunk.
    cancel_check : callable, optional
        Returns True if hashing should be aborted.
    """
    p = Path(path)
    hasher = hashlib.sha256()
    try:
        with p.open("rb") as f:
            while True:
                if cancel_check and cancel_check():
                    return None
                chunk = f.read(CHUNK_SIZE)
                if not chunk:
                    break
                hasher.update(chunk)
                if progress_callback:
                    progress_callback(len(chunk))
    except (OSError, PermissionError):
        return None

    return hasher.hexdigest()
