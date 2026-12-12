"""Persistent state: app data dir, settings, quarantine and pending delete plans.

Nothing here ever removes a file permanently. Deletions are *moved* into a
quarantine folder so the user can restore them; permanent removal only happens
when the user explicitly purges a batch.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .safety import is_protected_path

APP_DIR_NAME = "myriad-fileguard"
DELETE_TOKEN_TTL = 300  # seconds a prepared delete plan stays confirmable


def app_data_dir() -> Path:
    """Return the per-user data directory, honouring FILEGUARD_DATA_DIR."""
    override = os.environ.get("FILEGUARD_DATA_DIR")
    if override:
        path = Path(override).expanduser().resolve()
    elif os.name == "nt":
        base = os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming")
        path = Path(base) / APP_DIR_NAME
    elif sys.platform == "darwin":
        path = Path.home() / "Library" / "Application Support" / APP_DIR_NAME
    else:
        base = os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share")
        path = Path(base) / APP_DIR_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def _now_iso() -> str:
    return datetime.now(tz=timezone.utc).isoformat(timespec="seconds")


def _write_json_atomic(path: Path, payload: Any) -> None:
    """Write JSON via a temp file + replace so a crash cannot truncate state."""
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


@dataclass
class Settings:
    """User preferences that survive restarts."""

    theme: str = "system"  # system | dark | light
    large_threshold_mb: int = 50
    min_size_bytes: int = 1
    include_hidden: bool = False
    follow_symlinks: bool = False
    verify_duplicates: bool = True
    excluded_dirs: list[str] = field(default_factory=list)
    recent_roots: list[str] = field(default_factory=list)

    @classmethod
    def load(cls, path: Path) -> "Settings":
        if not path.exists():
            return cls()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return cls()
        settings = cls()
        for key, value in raw.items():
            if not hasattr(settings, key):
                continue
            current = getattr(settings, key)
            try:
                if isinstance(current, bool):
                    setattr(settings, key, bool(value))
                elif isinstance(current, int):
                    setattr(settings, key, max(0, int(value)))
                elif isinstance(current, list):
                    setattr(settings, key, [str(v) for v in value if str(v).strip()][:30])
                else:
                    setattr(settings, key, str(value))
            except (TypeError, ValueError):
                continue
        settings.theme = settings.theme if settings.theme in ("system", "dark", "light") else "system"
        settings.large_threshold_mb = max(1, min(settings.large_threshold_mb, 1024 * 1024))
        return settings

    def save(self, path: Path) -> None:
        _write_json_atomic(path, asdict(self))


class Quarantine:
    """Move-to-quarantine storage with manifest driven restore/purge."""

    def __init__(self, root: Path):
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ write
    def add_batch(self, files: list[dict[str, Any]], note: str = "") -> dict[str, Any]:
        """Move the given files into a new quarantine batch.

        Each file entry needs at least {"path": str}. Returns a batch summary.
        """
        batch_id = f"{datetime.now(tz=timezone.utc).strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
        batch_dir = self.root / batch_id
        batch_dir.mkdir(parents=True, exist_ok=True)
        files_dir = batch_dir / "files"
        files_dir.mkdir(exist_ok=True)

        moved: list[dict[str, Any]] = []
        failed: list[dict[str, Any]] = []

        with self._lock:
            for index, entry in enumerate(files):
                source = Path(str(entry.get("path", "")))
                try:
                    if not source.exists() or not source.is_file():
                        failed.append({"path": str(source), "error": "File not found or not a regular file."})
                        continue
                    if is_protected_path(source):
                        failed.append({"path": str(source), "error": "Protected system path."})
                        continue
                    size = source.stat().st_size
                    # Keep the original name, prefixed with an index to stay unique.
                    target = files_dir / f"{index:04d}__{source.name}"
                    self._move(source, target)
                    moved.append(
                        {
                            "path": str(source),
                            "name": source.name,
                            "stored_as": target.name,
                            "size": size,
                            "sha256": entry.get("sha256"),
                            "moved_at": _now_iso(),
                        }
                    )
                except (OSError, PermissionError, shutil.Error) as exc:
                    failed.append({"path": str(source), "error": str(exc)})

            manifest = {
                "id": batch_id,
                "created_at": _now_iso(),
                "note": note,
                "file_count": len(moved),
                "total_bytes": sum(m["size"] for m in moved),
                "files": moved,
                "failed": failed,
            }
            _write_json_atomic(batch_dir / "manifest.json", manifest)

        if not moved:
            shutil.rmtree(batch_dir, ignore_errors=True)
        return manifest

    @staticmethod
    def _move(source: Path, target: Path) -> None:
        """Move a file, falling back to copy+unlink across filesystems."""
        try:
            os.replace(source, target)
        except OSError:
            shutil.copy2(source, target)
            # copy2 succeeded, now remove the original source
            os.unlink(source)

    # ------------------------------------------------------------------- read
    def list_batches(self) -> list[dict[str, Any]]:
        batches: list[dict[str, Any]] = []
        for manifest_path in sorted(self.root.glob("*/manifest.json"), reverse=True):
            try:
                data = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                continue
            data["exists"] = True
            data["restorable"] = sum(
                1 for f in data.get("files", []) if (manifest_path.parent / "files" / f["stored_as"]).exists()
            )
            batches.append(data)
        return batches

    def _manifest(self, batch_id: str) -> tuple[Path, dict[str, Any]]:
        if not batch_id or "/" in batch_id or "\\" in batch_id or ".." in batch_id:
            raise ValueError("Invalid batch id.")
        batch_dir = self.root / batch_id
        manifest_path = batch_dir / "manifest.json"
        if not manifest_path.exists():
            raise FileNotFoundError("Batch not found.")
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        return batch_dir, data

    def restore(self, batch_id: str) -> dict[str, Any]:
        """Restore every file in a batch to its original location."""
        batch_dir, data = self._manifest(batch_id)
        restored: list[str] = []
        conflicts: list[str] = []
        missing: list[str] = []

        with self._lock:
            for entry in data.get("files", []):
                stored = batch_dir / "files" / entry["stored_as"]
                original = Path(entry["path"])
                if not stored.exists():
                    missing.append(str(original))
                    continue
                target = original
                if target.exists():
                    # Never overwrite an existing file.
                    stem, suffix = target.stem, target.suffix
                    n = 1
                    while True:
                        candidate = target.with_name(f"{stem}.restored-{n}{suffix}")
                        if not candidate.exists():
                            target = candidate
                            break
                        n += 1
                    conflicts.append(str(target))
                try:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    self._move(stored, target)
                    restored.append(str(target))
                except (OSError, shutil.Error) as exc:
                    missing.append(f"{original} ({exc})")

            # Drop the batch if nothing is left in it.
            leftover = list((batch_dir / "files").glob("*")) if (batch_dir / "files").exists() else []
            if not leftover:
                shutil.rmtree(batch_dir, ignore_errors=True)
            else:
                data["files"] = [f for f in data.get("files", []) if (batch_dir / "files" / f["stored_as"]).exists()]
                data["file_count"] = len(data["files"])
                data["restored_at"] = _now_iso()
                _write_json_atomic(batch_dir / "manifest.json", data)

        return {"restored": restored, "renamed": conflicts, "failed": missing, "batch_id": batch_id}

    def purge(self, batch_id: str) -> dict[str, Any]:
        """Permanently delete a quarantine batch. Irreversible."""
        batch_dir, data = self._manifest(batch_id)
        with self._lock:
            shutil.rmtree(batch_dir, ignore_errors=True)
        return {"purged": batch_id, "file_count": data.get("file_count", 0), "freed_bytes": data.get("total_bytes", 0)}

    def purge_all(self) -> dict[str, Any]:
        total = 0
        freed = 0
        with self._lock:
            for batch in self.list_batches():
                shutil.rmtree(self.root / batch["id"], ignore_errors=True)
                total += 1
                freed += int(batch.get("total_bytes", 0))
        return {"purged_batches": total, "freed_bytes": freed}

    def stats(self) -> dict[str, Any]:
        batches = self.list_batches()
        return {
            "batch_count": len(batches),
            "file_count": sum(int(b.get("file_count", 0)) for b in batches),
            "total_bytes": sum(int(b.get("total_bytes", 0)) for b in batches),
            "root": str(self.root),
        }


class DeletePlans:
    """Short-lived, single-use confirmation tokens for file deletions."""

    def __init__(self, ttl: int = DELETE_TOKEN_TTL):
        self.ttl = ttl
        self._plans: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    def prepare(self, files: list[dict[str, Any]], note: str = "") -> dict[str, Any]:
        token = uuid.uuid4().hex
        plan = {
            "token": token,
            "files": files,
            "note": note,
            "created": time.time(),
            "expires": time.time() + self.ttl,
            "file_count": len(files),
            "total_bytes": sum(int(f.get("size") or 0) for f in files),
        }
        with self._lock:
            # Drop expired plans so the dict cannot grow forever.
            now = time.time()
            for key in [k for k, v in self._plans.items() if v["expires"] < now]:
                self._plans.pop(key, None)
            self._plans[token] = plan
        return plan

    def take(self, token: str) -> dict[str, Any]:
        """Consume a plan; raises if unknown or expired."""
        with self._lock:
            plan = self._plans.pop(token, None)
        if plan is None:
            raise ValueError("This confirmation has expired. Please review the files again.")
        if plan["expires"] < time.time():
            raise ValueError("This confirmation has expired. Please review the files again.")
        return plan
