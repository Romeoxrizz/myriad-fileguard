"""Folder scanning, duplicate detection and storage analysis.

The scan runs in a background thread and publishes progress so the web UI can
poll it. Duplicate detection uses a three stage funnel:

1. group files by exact byte size (a duplicate must share the size),
2. compare a cheap "quick hash" of the first/last 16 KB,
3. confirm with a full SHA-256 stream over the file.
"""

from __future__ import annotations

import os
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .hasher import compute_full_sha256, compute_quick_hash
from .safety import is_protected_path
from .utils import categorize, dedupe_roots, human_size

DEFAULT_EXCLUDED_DIRS = {
    ".git", ".hg", ".svn", "node_modules", "__pycache__", ".mypy_cache",
    ".pytest_cache", ".venv", "venv", "env", ".tox", "build", "dist",
    "$RECYCLE.BIN", "System Volume Information", ".Trash", ".Trashes",
    ".Spotlight-V100", ".fseventsd", ".cache", ".gradle", ".m2", ".npm",
}

DEFAULT_MIN_SIZE = 1
DEFAULT_LARGE_THRESHOLD = 50 * 1024 * 1024  # 50 MB
MAX_LARGE_FILES = 2000


@dataclass
class ScanOptions:
    """User adjustable knobs for a scan."""

    include_hidden: bool = False
    follow_symlinks: bool = False
    min_size: int = DEFAULT_MIN_SIZE
    large_threshold: int = DEFAULT_LARGE_THRESHOLD
    excluded_dirs: set[str] = field(default_factory=lambda: set(DEFAULT_EXCLUDED_DIRS))
    verify_duplicates: bool = True  # full SHA-256 confirmation

    @classmethod
    def from_payload(cls, payload: dict[str, Any] | None) -> "ScanOptions":
        """Build options from untrusted JSON, clamping every field to a sane range."""
        payload = payload or {}
        opts = cls()

        opts.include_hidden = bool(payload.get("include_hidden", False))
        opts.follow_symlinks = bool(payload.get("follow_symlinks", False))
        opts.verify_duplicates = bool(payload.get("verify_duplicates", True))

        try:
            opts.min_size = max(0, int(payload.get("min_size", DEFAULT_MIN_SIZE)))
        except (TypeError, ValueError):
            opts.min_size = DEFAULT_MIN_SIZE

        try:
            threshold = int(payload.get("large_threshold", DEFAULT_LARGE_THRESHOLD))
        except (TypeError, ValueError):
            threshold = DEFAULT_LARGE_THRESHOLD
        opts.large_threshold = max(1, threshold)

        raw_excluded = payload.get("excluded_dirs")
        if isinstance(raw_excluded, list):
            extra = {str(x).strip() for x in raw_excluded if str(x).strip()}
            opts.excluded_dirs = set(DEFAULT_EXCLUDED_DIRS) | extra
        return opts

    def to_dict(self) -> dict[str, Any]:
        return {
            "include_hidden": self.include_hidden,
            "follow_symlinks": self.follow_symlinks,
            "min_size": self.min_size,
            "large_threshold": self.large_threshold,
            "excluded_dirs": sorted(self.excluded_dirs),
            "verify_duplicates": self.verify_duplicates,
        }


def _iso(ts: float | None) -> str | None:
    if ts is None:
        return None
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(timespec="seconds")


class ScanJob:
    """A single scan run. Thread safe progress reporting."""

    def __init__(self, roots: Iterable[Path], options: ScanOptions):
        self.id = uuid.uuid4().hex[:12]
        self.roots = list(roots)
        self.options = options
        self.started_at = time.time()
        self.finished_at: float | None = None
        self.state = "queued"  # queued | running | done | cancelled | error
        self.message = "Queued"
        self.error: str | None = None
        self.cancel_event = threading.Event()
        self._lock = threading.Lock()
        self.progress: dict[str, Any] = {
            "phase": "queued",
            "message": "Queued",
            "directories_seen": 0,
            "files_seen": 0,
            "bytes_seen": 0,
            "files_to_hash": 0,
            "files_hashed": 0,
            "hash_bytes_total": 0,
            "hash_bytes_done": 0,
            "current": "",
            "percent": 0.0,
        }
        self.result: dict[str, Any] | None = None

    # ---------------------------------------------------------------- progress
    def bump(self, **fields: Any) -> None:
        with self._lock:
            self.progress.update(fields)

    def inc(self, **fields: int) -> None:
        with self._lock:
            for key, value in fields.items():
                self.progress[key] = self.progress.get(key, 0) + value

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            data = dict(self.progress)
        data.update(
            {
                "scan_id": self.id,
                "state": self.state,
                "message": self.message,
                "error": self.error,
                "roots": [str(r) for r in self.roots],
                "started_at": _iso(self.started_at),
                "finished_at": _iso(self.finished_at),
                "elapsed_seconds": round((self.finished_at or time.time()) - self.started_at, 2),
            }
        )
        return data

    def is_cancelled(self) -> bool:
        return self.cancel_event.is_set()

    # ------------------------------------------------------------------- run
    def run(self) -> None:
        self.state = "running"
        self.message = "Discovering files"
        self.bump(phase="discovering", message="Discovering files")
        try:
            self.result = self._execute()
            if self.is_cancelled():
                self.state = "cancelled"
                self.message = "Scan cancelled"
            else:
                self.state = "done"
                self.message = "Scan complete"
        except Exception as exc:  # noqa: BLE001 - surfaced to the UI
            self.state = "error"
            self.error = f"{type(exc).__name__}: {exc}"
            self.message = "Scan failed"
        finally:
            self.finished_at = time.time()
            self.bump(
                phase=self.state,
                message=self.message,
                percent=100.0 if self.state == "done" else self.progress.get("percent", 0.0),
                current="",
            )

    # --------------------------------------------------------------- internals
    def _execute(self) -> dict[str, Any]:
        files: list[dict[str, Any]] = []
        skipped: dict[str, Any] = {
            "excluded_dirs": 0,
            "unreadable_dirs": 0,
            "unreadable_files": 0,
            "filtered_small": 0,
            "symlinks": 0,
            "protected_roots": [],
            "missing_roots": [],
        }

        roots: list[Path] = []
        for root in self.roots:
            if not root.exists() or not root.is_dir():
                skipped["missing_roots"].append(str(root))
                continue
            if is_protected_path(root):
                skipped["protected_roots"].append(str(root))
                continue
            roots.append(root)

        if not roots:
            raise ValueError(
                "No scannable folders. Choose an existing folder that is not a protected system path."
            )

        # -- stage 1: walk -------------------------------------------------
        for root in roots:
            if self.is_cancelled():
                break
            self._walk(root, files, skipped)

        # -- stage 2/3: duplicate funnel -----------------------------------
        groups = self._find_duplicates(files)

        self.bump(phase="finalizing", message="Summarising results")

        result_files = [self._public_file(f) for f in files]
        result = {
            "scan_id": self.id,
            "created_at": _iso(self.started_at),
            "finished_at": _iso(time.time()),
            "duration_seconds": round(time.time() - self.started_at, 2),
            "roots": [str(r) for r in roots],
            "options": self.options.to_dict(),
            "cancelled": self.is_cancelled(),
            "skipped": skipped,
            "summary": self._summarise(result_files, roots),
            "duplicates": groups,
            "large_files": self._large_files(result_files),
            "files": result_files,
        }
        return result

    def _walk(self, root: Path, files: list[dict[str, Any]], skipped: dict[str, Any]) -> None:
        stack: list[str] = [str(root)]
        visited_dirs: set[tuple[int, int]] = set()
        try:
            root_stat = root.stat()
            visited_dirs.add((getattr(root_stat, "st_dev", 0), getattr(root_stat, "st_ino", 0)))
        except OSError:
            pass
        while stack:
            if self.is_cancelled():
                return
            current = stack.pop()
            try:
                with os.scandir(current) as it:
                    entries = list(it)
            except (PermissionError, OSError):
                skipped["unreadable_dirs"] += 1
                continue

            self.inc(directories_seen=1)
            for entry in entries:
                if self.is_cancelled():
                    return
                try:
                    is_dir = entry.is_dir(follow_symlinks=self.options.follow_symlinks)
                    is_symlink = entry.is_symlink()
                except OSError:
                    continue

                name = entry.name
                if is_symlink and not self.options.follow_symlinks:
                    skipped["symlinks"] += 1
                    continue
                if not self.options.include_hidden and name.startswith("."):
                    continue

                if is_dir:
                    if name in self.options.excluded_dirs:
                        skipped["excluded_dirs"] += 1
                        continue
                    if self.options.follow_symlinks:
                        try:
                            child_stat = entry.stat(follow_symlinks=True)
                            identity = (getattr(child_stat, "st_dev", 0), getattr(child_stat, "st_ino", 0))
                        except OSError:
                            skipped["unreadable_dirs"] += 1
                            continue
                        if identity in visited_dirs:
                            continue
                        visited_dirs.add(identity)
                    stack.append(entry.path)
                    continue

                try:
                    if not entry.is_file(follow_symlinks=self.options.follow_symlinks):
                        continue
                    st = entry.stat()
                except (OSError, PermissionError):
                    skipped["unreadable_files"] += 1
                    continue

                if st.st_size < self.options.min_size:
                    skipped["filtered_small"] += 1
                    continue

                path = Path(entry.path)
                ext = path.suffix.lower().lstrip(".")
                files.append(
                    {
                        "path": str(path),
                        "name": path.name,
                        "directory": str(path.parent),
                        "size": int(st.st_size),
                        "mtime": st.st_mtime,
                        "mtime_iso": _iso(st.st_mtime),
                        "ext": f".{ext}" if ext else "",
                        "category": categorize(ext),
                        "dev": getattr(st, "st_dev", 0),
                        "inode": getattr(st, "st_ino", 0),
                        "quick_hash": None,
                        "sha256": None,
                        "root": self._owning_root(path),
                    }
                )
                self.inc(files_seen=1, bytes_seen=int(st.st_size))
                if self.progress["files_seen"] % 64 == 0:
                    self.bump(current=str(path))

    def _owning_root(self, path: Path) -> str:
        best = ""
        for root in self.roots:
            try:
                if root in path.parents or root == path:
                    if len(str(root)) > len(best):
                        best = str(root)
            except OSError:
                continue
        return best

    def _find_duplicates(self, files: list[dict[str, Any]]) -> dict[str, Any]:
        """Size -> quick hash -> full hash funnel, then build duplicate groups."""
        by_size: dict[int, list[dict[str, Any]]] = {}
        for f in files:
            if f["size"] <= 0:
                continue  # empty files carry no wasted space
            by_size.setdefault(f["size"], []).append(f)

        candidates = [group for group in by_size.values() if len(group) > 1]
        candidate_files = [f for group in candidates for f in group]
        self.bump(
            phase="hashing",
            message="Comparing same-size files",
            files_to_hash=len(candidate_files),
            hash_bytes_total=sum(f["size"] for f in candidate_files),
        )

        # stage 2: quick hash
        quick_groups: list[list[dict[str, Any]]] = []
        for group in candidates:
            buckets: dict[str, list[dict[str, Any]]] = {}
            for f in group:
                if self.is_cancelled():
                    return self._empty_dups()
                quick = compute_quick_hash(f["path"])
                if not quick:
                    continue
                f["quick_hash"] = quick
                buckets.setdefault(quick, []).append(f)
                self.inc(files_hashed=1)
                self._update_percent()
            for bucket in buckets.values():
                if len(bucket) > 1:
                    quick_groups.append(bucket)

        if not self.options.verify_duplicates:
            # quick hash only: still useful, but flagged as unverified
            groups = self._build_groups(quick_groups, key="quick_hash", verified=False)
            return groups

        # stage 3: full SHA-256, only over files that survived the quick filter
        survivors = [f for group in quick_groups for f in group]
        self.bump(
            phase="hashing",
            message="Verifying with SHA-256",
            files_to_hash=len(survivors),
            files_hashed=0,
            hash_bytes_total=sum(f["size"] for f in survivors),
            hash_bytes_done=0,
        )

        final_buckets: dict[str, list[dict[str, Any]]] = {}
        for group in quick_groups:
            local: dict[str, list[dict[str, Any]]] = {}
            for f in group:
                if self.is_cancelled():
                    return self._empty_dups()
                digest = compute_full_sha256(
                    f["path"],
                    progress_callback=lambda n: self._hash_progress(n),
                    cancel_check=self.is_cancelled,
                )
                if digest is None:
                    continue
                f["sha256"] = digest
                local.setdefault(digest, []).append(f)
                self.inc(files_hashed=1)
                self.bump(current=f["path"])
                self._update_percent()
            for digest, bucket in local.items():
                if len(bucket) > 1:
                    final_buckets[digest] = bucket

        flat = [bucket for bucket in final_buckets.values()]
        return self._build_groups(flat, key="sha256", verified=True)

    def _hash_progress(self, chunk_bytes: int) -> None:
        self.inc(hash_bytes_done=chunk_bytes)

    def _update_percent(self) -> None:
        total = self.progress.get("hash_bytes_total") or 0
        done = self.progress.get("hash_bytes_done") or 0
        if total > 0:
            pct = min(99.0, done / total * 100.0)
        else:
            count = self.progress.get("files_to_hash") or 0
            hashed = self.progress.get("files_hashed") or 0
            pct = min(99.0, hashed / count * 100.0) if count else 0.0
        self.bump(percent=round(pct, 1))

    def _empty_dups(self) -> dict[str, Any]:
        return {
            "groups": [],
            "group_count": 0,
            "file_count": 0,
            "wasted_bytes": 0,
            "verified": self.options.verify_duplicates,
        }

    def _build_groups(
        self, buckets: list[list[dict[str, Any]]], key: str, verified: bool
    ) -> dict[str, Any]:
        groups: list[dict[str, Any]] = []
        total_wasted = 0
        total_files = 0

        for bucket in buckets:
            bucket = sorted(bucket, key=lambda f: f["path"].lower())
            size = bucket[0]["size"]
            distinct_inodes = {(f["dev"], f["inode"]) for f in bucket}
            hardlinked = len(distinct_inodes) < len(bucket)
            # Reclaimable bytes count unique physical copies, not extra hard-link names.
            wasted = size * max(0, len(distinct_inodes) - 1)
            total_wasted += wasted
            total_files += len(bucket)
            groups.append(
                {
                    "id": f"dup-{bucket[0][key][:12]}" if bucket[0][key] else f"dup-{len(groups)}",
                    "hash": bucket[0][key],
                    "size": size,
                    "size_human": human_size(size),
                    "count": len(bucket),
                    "wasted_bytes": wasted,
                    "wasted_human": human_size(wasted),
                    "hardlinked": hardlinked,
                    "verified": verified,
                    "files": [self._public_file(f) for f in bucket],
                }
            )

        groups.sort(key=lambda g: (-g["wasted_bytes"], -g["size"], g["files"][0]["name"].lower()))
        return {
            "groups": groups,
            "group_count": len(groups),
            "file_count": total_files,
            "wasted_bytes": total_wasted,
            "verified": verified,
        }

    def _public_file(self, f: dict[str, Any]) -> dict[str, Any]:
        """Strip internal fields and add display helpers."""
        return {
            "path": f["path"],
            "name": f["name"],
            "directory": f["directory"],
            "size": f["size"],
            "size_human": human_size(f["size"]),
            "mtime": f["mtime"],
            "mtime_iso": f["mtime_iso"],
            "ext": f["ext"],
            "category": f["category"],
            "sha256": f.get("sha256"),
            "root": f.get("root", ""),
        }

    def _large_files(self, files: list[dict[str, Any]]) -> dict[str, Any]:
        threshold = self.options.large_threshold
        big = [f for f in files if f["size"] >= threshold]
        big.sort(key=lambda f: -f["size"])
        return {
            "threshold": threshold,
            "threshold_human": human_size(threshold),
            "count": len(big),
            "total_bytes": sum(f["size"] for f in big),
            "items": big[:MAX_LARGE_FILES],
            "truncated": len(big) > MAX_LARGE_FILES,
        }

    def _summarise(self, files: list[dict[str, Any]], roots: list[Path]) -> dict[str, Any]:
        total_bytes = sum(f["size"] for f in files)
        by_category: dict[str, dict[str, Any]] = {}
        by_ext: dict[str, dict[str, Any]] = {}
        by_root: dict[str, dict[str, Any]] = {}

        for f in files:
            cat = by_category.setdefault(f["category"], {"count": 0, "bytes": 0})
            cat["count"] += 1
            cat["bytes"] += f["size"]

            if f["ext"]:
                ext = by_ext.setdefault(f["ext"], {"count": 0, "bytes": 0})
                ext["count"] += 1
                ext["bytes"] += f["size"]

            root_key = f.get("root") or str(roots[0])
            rt = by_root.setdefault(root_key, {"count": 0, "bytes": 0})
            rt["count"] += 1
            rt["bytes"] += f["size"]

        def with_human(mapping: dict[str, dict[str, Any]], label: str) -> list[dict[str, Any]]:
            rows = [
                {label: key, "count": val["count"], "bytes": val["bytes"], "human": human_size(val["bytes"])}
                for key, val in mapping.items()
            ]
            rows.sort(key=lambda r: -r["bytes"])
            return rows

        return {
            "file_count": len(files),
            "total_bytes": total_bytes,
            "total_human": human_size(total_bytes),
            "categories": with_human(by_category, "name"),
            "extensions": with_human(by_ext, "name")[:12],
            "roots": with_human(by_root, "path"),
            "distinct_extensions": len(by_ext),
        }


def resolve_roots(raw_roots: Any) -> list[Path]:
    """Validate and normalise the requested root folders."""
    if not isinstance(raw_roots, list) or not raw_roots:
        raise ValueError("Select at least one folder to scan.")
    if len(raw_roots) > 20:
        raise ValueError("Please scan at most 20 folders at a time.")

    from .utils import normalize_root

    resolved: list[Path] = []
    for raw in raw_roots:
        if not isinstance(raw, str) or not raw.strip():
            raise ValueError("Folder paths must be non-empty strings.")
        if len(raw) > 4096:
            raise ValueError("Folder path is too long.")
        path = normalize_root(raw)
        if not path.exists():
            raise ValueError(f"That folder does not exist: {path}")
        if not path.is_dir():
            raise ValueError(f"That path is a file, not a folder: {path}")
        if is_protected_path(path):
            raise ValueError(f"That folder is a protected system location: {path}")
        resolved.append(path)

    return dedupe_roots(resolved)
