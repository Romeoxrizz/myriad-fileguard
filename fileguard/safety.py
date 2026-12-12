"""Safety checks and protected directory guards.

Ensures that scanning and file deletion operations cannot touch critical
system directories or cause unintended operating system damage.
"""

from __future__ import annotations

import os
from pathlib import Path
import sys

# Critical system directories that cannot be deleted or mass-scanned recklessly
LINUX_PROTECTED = {
    "/bin", "/boot", "/dev", "/etc", "/lib", "/lib32", "/lib64",
    "/proc", "/root", "/run", "/sbin", "/sys", "/usr", "/usr/bin",
    "/usr/lib", "/usr/sbin", "/var",
}

WINDOWS_PROTECTED = {
    "c:\\windows",
    "c:\\windows\\system32",
    "c:\\program files",
    "c:\\program files (x86)",
    "c:\\programdata",
}

MACOS_PROTECTED = {
    "/system",
    "/library",
    "/applications",
    "/cores",
    "/private",
}


def is_protected_path(path: Path | str) -> bool:
    """Return True if the given path is a protected operating system directory or critical file."""
    try:
        resolved = Path(path).resolve()
    except Exception:
        return True

    # Root directory check
    if resolved == resolved.parent and str(resolved) in ("/", "C:\\", "c:\\"):
        return True

    posix_str = resolved.as_posix().lower()
    native_str = str(resolved).lower()

    for prot in LINUX_PROTECTED:
        if posix_str == prot or posix_str.startswith(prot + "/"):
            # Allow user home directory inside /home
            if posix_str.startswith("/home/") or posix_str.startswith("/var/tmp/"):
                continue
            return True

    for prot in WINDOWS_PROTECTED:
        if native_str == prot or native_str.startswith(prot + "\\"):
            return True

    for prot in MACOS_PROTECTED:
        if posix_str == prot or posix_str.startswith(prot + "/"):
            return True

    return False


def validate_delete_target(path: Path | str) -> tuple[bool, str]:
    """Validate whether a file can be safely considered for deletion.

    Returns (can_delete, reason).
    """
    try:
        p = Path(path).resolve()
    except Exception as exc:
        return False, f"Invalid path: {exc}"

    if not p.exists():
        return False, "File does not exist."

    if not p.is_file():
        return False, "Only regular files can be deleted (directories cannot be deleted directly)."

    if is_protected_path(p):
        return False, f"Refusing to delete file in protected system path: {p}"

    # Verify write / unlink permission on parent directory
    parent = p.parent
    if not os.access(parent, os.W_OK):
        return False, f"Parent directory is not writable: {parent}"

    return True, "OK"
