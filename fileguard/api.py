"""HTTP API served on localhost only, plus static asset hosting.

No third-party dependencies: everything here is the Python standard library.
The server binds to 127.0.0.1 and requires a per-session token on API calls so
another web page open in the browser cannot drive it.
"""

from __future__ import annotations

import csv
import io
import json
import mimetypes
import os
import platform
import secrets
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from . import __app_name__, __version__
from .safety import is_protected_path, validate_delete_target
from .scanner import MAX_LARGE_FILES, ScanJob, ScanOptions, resolve_roots
from .store import DeletePlans, Quarantine, Settings, app_data_dir
from .utils import human_size, normalize_root

STATIC_DIR = Path(__file__).parent / "static"
MAX_BODY_BYTES = 1 * 1024 * 1024
MAX_SCANS_HELD = 3
PREVIEW_LIMIT_BYTES = 64 * 1024
MAX_EXPORT_FILES = 50000


class AppState:
    """Shared, thread-safe application state."""

    def __init__(self) -> None:
        self.data_dir = app_data_dir()
        self.settings_path = self.data_dir / "settings.json"
        self.settings = Settings.load(self.settings_path)
        self.quarantine = Quarantine(self.data_dir / "quarantine")
        self.plans = DeletePlans()
        self.token = secrets.token_urlsafe(24)
        self.scans: dict[str, ScanJob] = {}
        self._lock = threading.Lock()
        self.started_at = time.time()

    # --------------------------------------------------------------- settings
    def save_settings(self) -> None:
        with self._lock:
            self.settings.save(self.settings_path)

    def add_recent_root(self, path: str) -> None:
        recent = [p for p in self.settings.recent_roots if p != path]
        recent.insert(0, path)
        self.settings.recent_roots = recent[:12]

    # ------------------------------------------------------------------ scans
    def register(self, job: ScanJob) -> None:
        with self._lock:
            self.scans[job.id] = job
            # Keep memory bounded: drop the oldest finished scans first.
            if len(self.scans) > MAX_SCANS_HELD:
                finished = [
                    (sid, s) for sid, s in self.scans.items()
                    if s.state in ("done", "error", "cancelled") and sid != job.id
                ]
                finished.sort(key=lambda pair: pair[1].started_at)
                for sid, _ in finished[: max(1, len(self.scans) - MAX_SCANS_HELD)]:
                    self.scans.pop(sid, None)

    def get_scan(self, scan_id: str) -> ScanJob:
        job = self.scans.get(scan_id)
        if job is None:
            raise LookupError("Scan not found. It may have expired; please run the scan again.")
        return job


STATE: AppState | None = None


def get_state() -> AppState:
    global STATE
    if STATE is None:
        STATE = AppState()
    return STATE


# --------------------------------------------------------------------- helpers
def json_bytes(payload: Any) -> bytes:
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


def reveal_in_file_manager(path: Path) -> tuple[bool, str]:
    """Open the containing folder and select the file where the OS allows it."""
    try:
        target = Path(path)
        if not target.exists():
            return False, "That file no longer exists on disk."
        if sys.platform == "win32":
            subprocess.Popen(["explorer", "/select,", str(target)])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(target)])
        else:
            opener = shutil.which("xdg-open")
            if not opener:
                return False, "xdg-open is not installed, so the folder cannot be opened."
            subprocess.Popen([opener, str(target.parent)])
        return True, "Opened the file location."
    except OSError as exc:
        return False, f"Could not open the file location: {exc}"


def read_text_preview(path: Path, limit: int = PREVIEW_LIMIT_BYTES) -> dict[str, Any]:
    """Return a short, safe text preview for text-like files."""
    try:
        size = path.stat().st_size
        with path.open("rb") as fh:
            raw = fh.read(limit)
    except OSError as exc:
        return {"available": False, "reason": f"Cannot read file: {exc}"}

    if b"\x00" in raw[:4096]:
        return {"available": False, "reason": "Binary file", "truncated": size > limit}

    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("utf-8", errors="replace")
    return {
        "available": True,
        "text": text,
        "truncated": size > limit,
        "bytes_read": len(raw),
    }


class FileGuardHandler(BaseHTTPRequestHandler):
    server_version = f"MyriadFileGuard/{__version__}"
    protocol_version = "HTTP/1.1"

    # ------------------------------------------------------------------ plumbing
    def log_message(self, fmt: str, *args: Any) -> None:  # quieter console
        if os.environ.get("FILEGUARD_VERBOSE"):
            sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _send(self, status: int, body: bytes, content_type: str, extra: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
            "font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'",
        )
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, payload: Any, status: int = 200) -> None:
        self._send(status, json_bytes(payload), "application/json; charset=utf-8")

    def _error(self, message: str, status: int = 400, **extra: Any) -> None:
        self._json({"error": message, **extra}, status)

    def _read_json(self) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise ValueError("Invalid Content-Length header.")
        if length > MAX_BODY_BYTES:
            raise ValueError("Request body is too large.")
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise ValueError("Request body must be valid JSON.")
        if not isinstance(data, dict):
            raise ValueError("Request body must be a JSON object.")
        return data

    def _host_ok(self) -> bool:
        raw = (self.headers.get("Host") or "").strip().lower()
        # Accept only exact loopback host names with an optional numeric port.
        if raw.startswith("["):
            closing = raw.find("]")
            if closing < 0:
                return False
            hostname = raw[: closing + 1]
            suffix = raw[closing + 1 :]
            return hostname == "[::1]" and (not suffix or (suffix.startswith(":") and suffix[1:].isdigit()))
        if raw.count(":") > 1:
            return False
        hostname, sep, port = raw.partition(":")
        return hostname in ("127.0.0.1", "localhost") and (not sep or port.isdigit())

    def _token_ok(self, query: dict[str, list[str]]) -> bool:
        sent = self.headers.get("X-FileGuard-Token")
        if not sent:
            sent = (query.get("token") or [""])[0]
        return bool(sent) and secrets.compare_digest(sent, get_state().token)

    # -------------------------------------------------------------------- verbs
    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path, query = parsed.path, parse_qs(parsed.query)
        try:
            if path.startswith("/api/"):
                if not self._host_ok():
                    return self._error("Unexpected Host header.", 403)
                if path != "/api/health" and not self._token_ok(query):
                    return self._error("Missing or invalid session token.", 403)
                return self._route_get(path, query)
            return self._serve_static(path)
        except LookupError as exc:
            self._error(str(exc), 404)
        except ValueError as exc:
            self._error(str(exc), 400)
        except BrokenPipeError:
            return
        except Exception as exc:  # noqa: BLE001 - last resort, never crash the server
            self._error(f"Internal error: {type(exc).__name__}: {exc}", 500)

    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path, query = parsed.path, parse_qs(parsed.query)
        try:
            if not path.startswith("/api/"):
                return self._error("Not found.", 404)
            if not self._host_ok():
                return self._error("Unexpected Host header.", 403)
            if not self._token_ok(query):
                return self._error("Missing or invalid session token.", 403)
            payload = self._read_json()
            return self._route_post(path, payload, query)
        except LookupError as exc:
            self._error(str(exc), 404)
        except ValueError as exc:
            self._error(str(exc), 400)
        except PermissionError as exc:
            self._error(f"Permission denied: {exc}", 403)
        except BrokenPipeError:
            return
        except Exception as exc:  # noqa: BLE001
            self._error(f"Internal error: {type(exc).__name__}: {exc}", 500)

    def do_OPTIONS(self) -> None:  # noqa: N802
        # No CORS: this server is for the local UI only.
        self.send_response(HTTPStatus.NO_CONTENT)
        self.send_header("Allow", "GET, HEAD, POST, OPTIONS")
        self.send_header("Content-Length", "0")
        self.end_headers()

    # ------------------------------------------------------------------- static
    def _serve_static(self, path: str) -> None:
        if path in ("/", "/index.html"):
            rel = "index.html"
        else:
            rel = path.lstrip("/")
            if rel.startswith("static/"):
                rel = rel[len("static/"):]

        candidate = (STATIC_DIR / rel).resolve()
        if not str(candidate).startswith(str(STATIC_DIR.resolve())) or not candidate.is_file():
            return self._error("Not found.", 404)

        if candidate.name == "index.html":
            html = candidate.read_text(encoding="utf-8")
            # Inject the session token so the UI can authenticate its API calls.
            html = html.replace("__FILEGUARD_TOKEN__", get_state().token)
            body = html.encode("utf-8")
        else:
            body = candidate.read_bytes()

        content_type = mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
        if content_type.startswith("text/") or content_type in ("application/javascript", "application/json"):
            content_type += "; charset=utf-8"
        self._send(200, body, content_type)

    # --------------------------------------------------------------- GET routes
    def _route_get(self, path: str, query: dict[str, list[str]]) -> None:
        state = get_state()

        if path == "/api/health":
            return self._json({"ok": True, "app": __app_name__, "version": __version__})

        if path == "/api/bootstrap":
            return self._json(self._bootstrap_payload())

        if path == "/api/settings":
            return self._json({"settings": self._settings_payload()})

        if path == "/api/quarantine":
            return self._json(
                {"batches": state.quarantine.list_batches(), "stats": state.quarantine.stats()}
            )

        if path.startswith("/api/scan/"):
            parts = path.strip("/").split("/")
            # /api/scan/<id>[/result|/files|/export]
            if len(parts) < 3:
                raise LookupError("Not found.")
            job = state.get_scan(parts[2])
            if len(parts) == 3:
                return self._json({"progress": job.snapshot()})
            action = parts[3]
            if action == "result":
                result = self._require_result(job)
                return self._json({"result": self._trim_result(result), "progress": job.snapshot()})
            if action == "files":
                return self._json(self._files_page(job, query))
            if action == "export":
                return self._export(job, query)
            raise LookupError("Not found.")

        if path == "/api/file":
            raw = (query.get("path") or [""])[0]
            if not raw:
                raise ValueError("A file path is required.")
            return self._json(self._file_details(Path(raw)))

        raise LookupError("Not found.")

    def _require_result(self, job: ScanJob) -> dict[str, Any]:
        if job.state in ("queued", "running"):
            raise ValueError("The scan is still running.")
        if job.state == "error":
            raise ValueError(job.error or "The scan failed.")
        if job.result is None:
            raise ValueError("No results are available for this scan.")
        return job.result

    def _trim_result(self, result: dict[str, Any]) -> dict[str, Any]:
        """Result payload without the (potentially huge) flat file list."""
        return {k: v for k, v in result.items() if k != "files"}

    def _files_page(self, job: ScanJob, query: dict[str, list[str]]) -> dict[str, Any]:
        result = self._require_result(job)
        files = result["files"]

        kind = (query.get("kind") or ["all"])[0]
        search = (query.get("q") or [""])[0].strip().lower()
        sort = (query.get("sort") or ["size"])[0]

        if kind == "large":
            threshold = result["large_files"]["threshold"]
            rows = [f for f in files if f["size"] >= threshold]
        elif kind == "duplicates":
            dup_paths = {f["path"] for g in result["duplicates"]["groups"] for f in g["files"]}
            rows = [f for f in files if f["path"] in dup_paths]
        else:
            rows = list(files)

        if search:
            rows = [
                f for f in rows
                if search in f["name"].lower() or search in f["path"].lower()
            ]

        sort_keys = {
            "size": lambda f: (-f["size"], f["name"].lower()),
            "name": lambda f: (f["name"].lower(), -f["size"]),
            "date": lambda f: (-(f["mtime"] or 0), f["name"].lower()),
            "type": lambda f: (f["category"], -f["size"]),
        }
        rows.sort(key=sort_keys.get(sort, sort_keys["size"]))

        try:
            offset = max(0, int((query.get("offset") or ["0"])[0]))
        except ValueError:
            offset = 0
        try:
            limit = min(500, max(1, int((query.get("limit") or ["100"])[0])))
        except ValueError:
            limit = 100

        window = rows[offset : offset + limit]
        return {
            "total": len(rows),
            "offset": offset,
            "limit": limit,
            "items": window,
            "has_more": offset + limit < len(rows),
        }

    def _export(self, job: ScanJob, query: dict[str, list[str]]) -> None:
        fmt = (query.get("format") or ["json"])[0].lower()
        result = self._require_result(job)
        stamp = datetime.now().strftime("%Y%m%d-%H%M")

        if fmt == "json":
            payload = self._trim_result(result)
            body = json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8")
            return self._send(
                200, body, "application/json; charset=utf-8",
                {"Content-Disposition": f'attachment; filename="fileguard-report-{stamp}.json"'},
            )

        if fmt == "csv":
            buffer = io.StringIO()
            writer = csv.writer(buffer)
            writer.writerow(["section", "path", "size_bytes", "size", "modified", "category", "sha256"])
            for group in result["duplicates"]["groups"][:MAX_EXPORT_FILES]:
                for f in group["files"]:
                    writer.writerow([
                        "duplicate", f["path"], f["size"], f["size_human"],
                        f["mtime_iso"] or "", f["category"], f["sha256"] or "",
                    ])
            for f in result["large_files"]["items"]:
                writer.writerow([
                    "large", f["path"], f["size"], f["size_human"],
                    f["mtime_iso"] or "", f["category"], f["sha256"] or "",
                ])
            body = buffer.getvalue().encode("utf-8-sig")  # BOM keeps Excel happy
            return self._send(
                200, body, "text/csv; charset=utf-8",
                {"Content-Disposition": f'attachment; filename="fileguard-report-{stamp}.csv"'},
            )

        if fmt == "markdown":
            body = self._markdown_report(result).encode("utf-8")
            return self._send(
                200, body, "text/markdown; charset=utf-8",
                {"Content-Disposition": f'attachment; filename="fileguard-report-{stamp}.md"'},
            )

        raise ValueError("Unsupported export format. Use json, csv or markdown.")

    def _markdown_report(self, result: dict[str, Any]) -> str:
        s = result["summary"]
        d = result["duplicates"]
        large = result["large_files"]
        lines = [
            f"# {__app_name__} report",
            "",
            f"- Generated: {result['created_at']}",
            f"- Folders: {', '.join(result['roots'])}",
            f"- Files scanned: {s['file_count']:,}",
            f"- Total size: {s['total_human']}",
            f"- Duplicate groups: {d['group_count']:,} ({d['file_count']:,} files)",
            f"- Reclaimable from duplicates: {human_size(d['wasted_bytes'])}",
            f"- Large files (>= {large['threshold_human']}): {large['count']:,} ({human_size(large['total_bytes'])})",
            "",
            "## Duplicate groups",
            "",
        ]
        if not d["groups"]:
            lines.append("_No duplicates found._")
        for index, group in enumerate(d["groups"][:200], start=1):
            lines.append(f"### {index}. {group['files'][0]['name']} — {group['size_human']} × {group['count']}")
            lines.append("")
            for f in group["files"]:
                lines.append(f"- `{f['path']}` (modified {f['mtime_iso'] or 'unknown'})")
            lines.append(f"- Reclaimable: {group['wasted_human']}")
            lines.append("")

        lines += ["## Large files", ""]
        if not large["items"]:
            lines.append("_No files above the threshold._")
        for f in large["items"][:200]:
            lines.append(f"- {f['size_human']}: `{f['path']}`")
        lines.append("")
        return "\n".join(lines)

    def _file_details(self, path: Path) -> dict[str, Any]:
        try:
            resolved = path.resolve()
        except OSError as exc:
            raise ValueError(f"Invalid path: {exc}")
        if not resolved.exists():
            raise LookupError("That file does not exist.")
        if not resolved.is_file():
            raise ValueError("Only regular files can be previewed.")

        stat = resolved.stat()
        from .utils import TEXT_PREVIEW_EXTENSIONS
        ext = resolved.suffix.lower().lstrip(".")
        preview = None
        if ext in TEXT_PREVIEW_EXTENSIONS:
            preview = read_text_preview(resolved)

        return {
            "file": {
                "path": str(resolved),
                "name": resolved.name,
                "directory": str(resolved.parent),
                "size": stat.st_size,
                "size_human": human_size(stat.st_size),
                "mtime_iso": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(timespec="seconds"),
                "ext": f".{ext}" if ext else "",
                "readable": os.access(resolved, os.R_OK),
                "writable": os.access(resolved, os.W_OK),
                "protected": is_protected_path(resolved),
            },
            "preview": preview,
        }

    def _settings_payload(self) -> dict[str, Any]:
        state = get_state()
        s = state.settings
        return {
            "theme": s.theme,
            "large_threshold_mb": s.large_threshold_mb,
            "min_size_bytes": s.min_size_bytes,
            "include_hidden": s.include_hidden,
            "follow_symlinks": s.follow_symlinks,
            "verify_duplicates": s.verify_duplicates,
            "excluded_dirs": s.excluded_dirs,
            "recent_roots": s.recent_roots,
        }

    def _bootstrap_payload(self) -> dict[str, Any]:
        state = get_state()
        home = Path.home()
        suggestions: list[dict[str, str]] = []
        for candidate in (home / "Downloads", home / "Documents", home / "Desktop", home / "Pictures"):
            if candidate.is_dir():
                suggestions.append({"path": str(candidate), "label": candidate.name})

        return {
            "app": {
                "name": __app_name__,
                "version": __version__,
                "platform": platform.system(),
                "python": platform.python_version(),
                "home": str(home),
                "data_dir": str(state.data_dir),
                "uptime_seconds": round(time.time() - state.started_at, 1),
            },
            "settings": self._settings_payload(),
            "suggestions": suggestions,
            "supported_drives": self._list_drives(),
            "limits": {
                "max_roots": 20,
                "max_large_files": MAX_LARGE_FILES,
                "default_excluded": sorted(ScanOptions().excluded_dirs),
            },
        }

    @staticmethod
    def _list_drives() -> list[dict[str, str]]:
        drives: list[dict[str, str]] = []
        if sys.platform == "win32":
            import string
            for letter in string.ascii_uppercase:
                root = Path(f"{letter}:\\")
                if root.exists():
                    drives.append({"path": str(root), "label": f"{letter}:"})
        elif sys.platform == "darwin":
            volumes = Path("/Volumes")
            if volumes.is_dir():
                try:
                    for entry in sorted(volumes.iterdir()):
                        if entry.is_dir():
                            drives.append({"path": str(entry), "label": entry.name})
                except OSError:
                    pass
        else:
            home = Path.home()
            for parent in (home, Path("/media"), Path("/mnt"), Path("/run/media")):
                if parent.is_dir():
                    drives.append({"path": str(parent), "label": parent.name or "/"})
        return drives

    # -------------------------------------------------------------- POST routes
    def _route_post(self, path: str, payload: dict[str, Any], query: dict[str, list[str]]) -> None:
        state = get_state()

        if path == "/api/settings":
            return self._json({"settings": self._apply_settings(payload)})

        if path == "/api/browse":
            return self._json(self._browse(payload))

        if path == "/api/scan":
            return self._start_scan(payload)

        if path.startswith("/api/scan/") and path.endswith("/cancel"):
            scan_id = path.strip("/").split("/")[2]
            job = state.get_scan(scan_id)
            job.cancel_event.set()
            job.message = "Cancelling"
            return self._json({"cancelled": True, "progress": job.snapshot()})

        if path == "/api/reveal":
            raw = payload.get("path")
            if not isinstance(raw, str) or not raw.strip():
                raise ValueError("A file path is required.")
            ok, message = reveal_in_file_manager(Path(raw))
            return self._json({"ok": ok, "message": message}, 200 if ok else 422)

        if path == "/api/delete/prepare":
            return self._json(self._prepare_delete(payload))

        if path == "/api/delete/confirm":
            return self._json(self._confirm_delete(payload))

        if path == "/api/quarantine/restore":
            batch_id = payload.get("batch_id")
            if not isinstance(batch_id, str) or not batch_id:
                raise ValueError("A batch id is required.")
            return self._json(state.quarantine.restore(batch_id))

        if path == "/api/quarantine/purge":
            batch_id = payload.get("batch_id")
            if not isinstance(batch_id, str) or not batch_id:
                raise ValueError("A batch id is required.")
            if payload.get("confirm") is not True:
                raise ValueError("Permanent deletion must be confirmed explicitly.")
            return self._json(state.quarantine.purge(batch_id))

        if path == "/api/quarantine/purge-all":
            if payload.get("confirm") is not True:
                raise ValueError("Permanent deletion must be confirmed explicitly.")
            return self._json(state.quarantine.purge_all())

        raise LookupError("Not found.")

    def _apply_settings(self, payload: dict[str, Any]) -> dict[str, Any]:
        state = get_state()
        s = state.settings

        theme = payload.get("theme")
        if isinstance(theme, str):
            if theme not in ("system", "dark", "light"):
                raise ValueError("Theme must be system, dark or light.")
            s.theme = theme

        if "large_threshold_mb" in payload:
            try:
                value = int(payload["large_threshold_mb"])
            except (TypeError, ValueError):
                raise ValueError("Large file threshold must be a whole number of megabytes.")
            if not 1 <= value <= 1024 * 1024:
                raise ValueError("Large file threshold must be between 1 and 1048576 MB.")
            s.large_threshold_mb = value

        if "min_size_bytes" in payload:
            try:
                value = int(payload["min_size_bytes"])
            except (TypeError, ValueError):
                raise ValueError("Minimum size must be a whole number of bytes.")
            if not 0 <= value <= 10 * 1024 * 1024 * 1024:
                raise ValueError("Minimum size must be between 0 and 10 GB.")
            s.min_size_bytes = value

        for key in ("include_hidden", "follow_symlinks", "verify_duplicates"):
            if key in payload:
                setattr(s, key, bool(payload[key]))

        excluded = payload.get("excluded_dirs")
        if excluded is not None:
            if not isinstance(excluded, list):
                raise ValueError("Excluded folders must be a list of names.")
            cleaned = []
            for item in excluded[:200]:
                if not isinstance(item, str):
                    raise ValueError("Excluded folder names must be text.")
                name = item.strip()
                if not name:
                    continue
                if "/" in name or "\\" in name or name in (".", ".."):
                    raise ValueError("Excluded folders must be plain folder names, not paths.")
                cleaned.append(name)
            s.excluded_dirs = cleaned

        state.save_settings()
        return self._settings_payload()

    def _browse(self, payload: dict[str, Any]) -> dict[str, Any]:
        raw = payload.get("path")
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            base = Path.home()
        elif isinstance(raw, str):
            base = normalize_root(raw)
        else:
            raise ValueError("Path must be text.")

        if not base.exists():
            raise LookupError(f"That folder does not exist: {base}")
        if not base.is_dir():
            raise ValueError("That path is a file, not a folder.")

        folders: list[dict[str, str]] = []
        try:
            with os.scandir(base) as it:
                for entry in it:
                    try:
                        if entry.is_dir(follow_symlinks=False) and not entry.name.startswith("."):
                            folders.append({"name": entry.name, "path": entry.path})
                    except OSError:
                        continue
        except PermissionError:
            raise PermissionError(f"Cannot read that folder: {base}")

        folders.sort(key=lambda f: f["name"].lower())
        return {
            "path": str(base),
            "parent": str(base.parent) if base.parent != base else None,
            "home": str(Path.home()),
            "folders": folders[:500],
            "truncated": len(folders) > 500,
        }

    def _start_scan(self, payload: dict[str, Any]) -> None:
        state = get_state()
        roots = resolve_roots(payload.get("roots"))
        options = ScanOptions.from_payload(payload.get("options"))

        # Honour saved settings when the UI did not send explicit options.
        if not isinstance(payload.get("options"), dict):
            options.include_hidden = state.settings.include_hidden
            options.follow_symlinks = state.settings.follow_symlinks
            options.verify_duplicates = state.settings.verify_duplicates
            options.min_size = max(0, state.settings.min_size_bytes)
            options.large_threshold = max(1, state.settings.large_threshold_mb * 1024 * 1024)
            options.excluded_dirs |= set(state.settings.excluded_dirs)

        job = ScanJob(roots, options)
        state.register(job)

        for root in roots:
            state.add_recent_root(str(root))
        state.save_settings()

        thread = threading.Thread(target=job.run, name=f"scan-{job.id}", daemon=True)
        thread.start()
        self._json({"scan_id": job.id, "progress": job.snapshot()}, 202)

    # ------------------------------------------------------------ delete flow
    def _prepare_delete(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Validate the requested paths and hand back a single-use token."""
        raw_paths = payload.get("paths")
        if not isinstance(raw_paths, list) or not raw_paths:
            raise ValueError("Select at least one file.")
        if len(raw_paths) > 5000:
            raise ValueError("At most 5000 files can be deleted in one action.")

        accepted: list[dict[str, Any]] = []
        rejected: list[dict[str, str]] = []
        seen: set[str] = set()

        for raw in raw_paths:
            if not isinstance(raw, str) or not raw.strip():
                rejected.append({"path": str(raw), "reason": "Invalid path."})
                continue
            try:
                resolved = Path(raw).resolve()
            except (OSError, ValueError):
                rejected.append({"path": raw, "reason": "Invalid path."})
                continue
            key = str(resolved)
            if key in seen:
                continue
            seen.add(key)

            ok, reason = validate_delete_target(resolved)
            if not ok:
                rejected.append({"path": key, "reason": reason})
                continue
            stat = resolved.stat()
            accepted.append({
                "path": key,
                "name": resolved.name,
                "size": stat.st_size,
                "size_human": human_size(stat.st_size),
                "_identity": {
                    "dev": getattr(stat, "st_dev", 0),
                    "inode": getattr(stat, "st_ino", 0),
                    "mtime_ns": getattr(stat, "st_mtime_ns", int(stat.st_mtime * 1_000_000_000)),
                    "size": stat.st_size,
                },
            })

        if not accepted:
            raise ValueError("None of the selected files can be removed. " + (
                rejected[0]["reason"] if rejected else ""
            ))

        plan = get_state().plans.prepare(accepted, note=str(payload.get("note") or ""))
        return {
            "token": plan["token"],
            "expires_in": get_state().plans.ttl,
            "file_count": plan["file_count"],
            "total_bytes": plan["total_bytes"],
            "total_human": human_size(plan["total_bytes"]),
            "files": accepted,
            "rejected": rejected,
        }

    def _confirm_delete(self, payload: dict[str, Any]) -> dict[str, Any]:
        token = payload.get("token")
        if not isinstance(token, str) or not token:
            raise ValueError("A confirmation token is required.")
        if payload.get("confirm") is not True:
            raise ValueError("Deletion requires explicit confirmation.")

        plan = get_state().plans.take(token)
        # Re-validate at execution time: files may have changed since review.
        rechecked: list[dict[str, Any]] = []
        skipped: list[dict[str, str]] = []
        for entry in plan["files"]:
            ok, reason = validate_delete_target(entry["path"])
            if ok:
                try:
                    current = Path(entry["path"]).stat()
                    identity = entry.get("_identity", {})
                    current_identity = {
                        "dev": getattr(current, "st_dev", 0),
                        "inode": getattr(current, "st_ino", 0),
                        "mtime_ns": getattr(current, "st_mtime_ns", int(current.st_mtime * 1_000_000_000)),
                        "size": current.st_size,
                    }
                    if identity and current_identity != identity:
                        skipped.append({"path": entry["path"], "reason": "File changed after review; review it again before removing it."})
                        continue
                    rechecked.append(entry)
                except OSError as exc:
                    skipped.append({"path": entry["path"], "reason": f"Could not re-check file: {exc}"})
            else:
                skipped.append({"path": entry["path"], "reason": reason})

        if not rechecked:
            raise ValueError("None of the confirmed files are still removable.")

        batch = get_state().quarantine.add_batch(rechecked, note=plan.get("note", ""))
        return {
            "batch": batch,
            "moved": len(batch["files"]),
            "skipped": skipped + [{"path": f["path"], "reason": f["error"]} for f in batch.get("failed", [])],
            "freed_bytes": batch["total_bytes"],
            "freed_human": human_size(batch["total_bytes"]),
        }


def run_server(host: str = "127.0.0.1", port: int = 8765, open_browser: bool = True) -> None:
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("FileGuard only listens on the loopback interface.")

    state = get_state()
    httpd = ThreadingHTTPServer((host, port), FileGuardHandler)
    httpd.daemon_threads = True

    url = f"http://{host}:{port}/"
    print(f"{__app_name__} {__version__}")
    print(f"  UI:       {url}")
    print(f"  Data dir: {state.data_dir}")
    print("  Press Ctrl+C to stop.")

    if open_browser:
        threading.Timer(0.6, lambda: _open_browser(url)).start()

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.")
    finally:
        httpd.server_close()


def _open_browser(url: str) -> None:
    import webbrowser
    try:
        webbrowser.open(url)
    except Exception:  # noqa: BLE001 - opening a browser is best effort
        pass
